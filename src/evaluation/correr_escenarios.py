"""
Ejecuta los escenarios de evaluación contra el agente y guarda un registro por ejecución (EP3).

Uso (desde la raíz del proyecto):
    python -m src.evaluation.correr_escenarios --listar              # escenarios, hechos clave y pendientes
    python -m src.evaluation.correr_escenarios --dry-run --rapido    # cuántas ejecuciones y cuánto tardaría
    python -m src.evaluation.correr_escenarios --rapido              # una variante por escenario, 2 repeticiones
    python -m src.evaluation.correr_escenarios                       # todas las variantes, 3 repeticiones
    python -m src.evaluation.correr_escenarios --corrida prueba1 --reanudar    # continúa una corrida interrumpida
    python -m src.evaluation.correr_escenarios --resumir registros/evaluacion/prueba1.jsonl

Cada ejecución se guarda apenas termina (registros/evaluacion/<corrida>.jsonl): si se interrumpe,
no se pierde lo hecho. El ritmo se controla por tokens para no chocar con el límite por minuto
del proveedor (--tpm 0 lo desactiva, por ejemplo para medir qué pasa bajo carga).
"""

import argparse
import math
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from src.evaluation.escenarios import ESCENARIOS, listar
from src.evaluation.evaluacion import detalle_de_ejecuciones, evaluar_ejecucion, informe_markdown, resumir, totales_de_turnos
from src.observabilidad import leer_registros
from src.tools.privacidad import enmascarar_datos_personales

CARPETA_EVALUACION = "registros/evaluacion"
VERSION_REGISTRO = 1
REPETICIONES = 3
REPETICIONES_RAPIDO = 2
TPM_POR_DEFECTO = 8000
MARGEN_TPM = 0.9
TOKENS_TURNO_NORMATIVO = 5500   # medido en las primeras corridas reales
TOKENS_TURNO_LIVIANO = 1500
ESPERA_TRAS_ERROR_S = 20
TPD_GRATUITO = 200_000   # tokens por día del tier gratuito de Groq para gpt-oss-120b (console.groq.com/docs/rate-limits); confirmar en su cuenta
MAX_MENSAJE_ERROR = 200


class ColeccionEnMemoria:
    """Colección mínima con la interfaz de pymongo que usa la memoria de corto plazo (no toca MongoDB)."""

    class _Cursor:
        def __init__(self, docs):
            self.docs = docs

        def sort(self, campo, orden):
            self.docs = sorted(self.docs, key=lambda d: d[campo], reverse=(orden == -1))
            return self

        def limit(self, n):
            self.docs = self.docs[:n]
            return self

        def __iter__(self):
            return iter(self.docs)

    def __init__(self):
        self.docs, self._siguiente = [], 0

    def insert_one(self, doc):
        self._siguiente += 1
        self.docs.append({**doc, "_id": self._siguiente})

    def find(self, filtro):
        return self._Cursor([d for d in self.docs if all(d.get(k) == v for k, v in filtro.items())])


class LimiteDiarioAlcanzado(Exception):
    """El proveedor rechazó la consulta porque se agotaron los tokens del día."""


class CorridaInterrumpida(Exception):
    """La corrida se detuvo antes de terminar; lo ya hecho quedó guardado y se puede reanudar."""

    def __init__(self, registros: list, motivo: str):
        super().__init__(motivo)
        self.registros, self.motivo = registros, motivo


def es_limite_diario(error: BaseException) -> bool:
    """Un 429 por tokens POR DÍA no se arregla esperando unos segundos: hay que parar y seguir otro día."""
    texto = str(error).lower()
    return "tokens per day" in texto or "(tpd)" in texto


def _miles(numero: int) -> str:
    return f"{numero:,}".replace(",", ".")


@dataclass(frozen=True)
class Ejecucion:
    escenario: object
    variante: object
    repeticion: int

    @property
    def clave(self):
        return (self.escenario.id, self.variante.nombre, self.repeticion)


def generar_ejecuciones(escenarios=ESCENARIOS, repeticiones: int = REPETICIONES, solo_ids=None, rapido: bool = False):
    """Una ejecución por (escenario, variante, repetición). Se ordenan por repetición para repartir los casos."""
    elegidos = [e for e in escenarios if not solo_ids or e.id in solo_ids]
    ejecuciones = []
    for repeticion in range(1, repeticiones + 1):
        for escenario in elegidos:
            for variante in (escenario.variantes[:1] if rapido else escenario.variantes):
                ejecuciones.append(Ejecucion(escenario, variante, repeticion))
    return ejecuciones


def tokens_estimados(ejecucion: Ejecucion) -> int:
    turnos = len(ejecucion.variante.turnos)
    liviano = ejecucion.escenario.plan_esperado in (("fuera_de_alcance",), ("redactar",))
    return (turnos - 1) * TOKENS_TURNO_NORMATIVO + (TOKENS_TURNO_LIVIANO if liviano else TOKENS_TURNO_NORMATIVO)


def estimar(ejecuciones: list, tpm: float = TPM_POR_DEFECTO) -> dict:
    """Cuánto costaría una corrida: ejecuciones, turnos, tokens y minutos al ritmo permitido."""
    tokens = sum(tokens_estimados(e) for e in ejecuciones)
    return {
        "ejecuciones": len(ejecuciones),
        "turnos": sum(len(e.variante.turnos) for e in ejecuciones),
        "tokens": tokens,
        "minutos": round(tokens / (tpm * MARGEN_TPM), 1) if tpm > 0 else None,
    }


class Ritmo:
    """Espera lo necesario para no superar los tokens por minuto, usando los tokens realmente consumidos."""

    def __init__(self, tpm: float = TPM_POR_DEFECTO, margen: float = MARGEN_TPM, dormir=time.sleep):
        self.tpm, self.margen, self._dormir = tpm, margen, dormir

    def espera(self, tokens: int, segundos_transcurridos: float) -> float:
        if self.tpm <= 0 or tokens <= 0:
            return 0.0
        return max(0.0, tokens / (self.tpm * self.margen / 60) - segundos_transcurridos)

    def pausar(self, tokens: int, segundos_transcurridos: float) -> float:
        espera = self.espera(tokens, segundos_transcurridos)
        if espera > 0:
            self._dormir(espera)
        return espera

    def pausar_fija(self, segundos: float) -> None:
        if self.tpm > 0:
            self._dormir(segundos)


def ejecutar_una(ejecucion: Ejecucion, responder, corrida: str, ritmo: Ritmo | None = None, pausar_al_final: bool = True) -> dict:
    """Corre todos los turnos de una variante con una memoria propia y evalúa la última respuesta."""
    from src.agent.agente_planificado import EstadoSesion   # aquí y no arriba: listar, estimar y resumir no cargan el agente
    from src.memory.corto_plazo import MemoriaCortoPlazo    # ni necesitan MongoDB
    escenario, variante, repeticion = ejecucion.escenario, ejecucion.variante, ejecucion.repeticion
    memoria = MemoriaCortoPlazo(f"eval-{corrida}-{escenario.id}-{variante.nombre}-{repeticion}", coleccion=ColeccionEnMemoria())
    estado = EstadoSesion()   # sin esto la herramienta de escritura no sabe qué se consultó antes
    turnos = []
    for numero, mensaje in enumerate(variante.turnos, start=1):
        capturadas: list = []
        etiquetas = {"corrida": corrida, "escenario": escenario.id, "variante": variante.nombre,
                     "repeticion": repeticion, "turno": numero}
        inicio = time.perf_counter()
        try:
            salida = responder(mensaje, memoria=memoria, estado=estado, observador=capturadas.append, etiquetas=etiquetas)
            turno = {"pregunta": salida.get("pregunta_enmascarada", mensaje), "respuesta": salida["respuesta"],
                     "plan": salida["plan"].tipo, "metricas": salida["metricas"], "error": None}
        except Exception as error:
            if es_limite_diario(error):
                raise LimiteDiarioAlcanzado(str(error)) from error   # no se registra: no es un fallo del agente
            turno = {"pregunta": enmascarar_datos_personales(mensaje), "respuesta": None, "plan": None,
                     "metricas": capturadas[-1] if capturadas else None,
                     "error": {"tipo": type(error).__name__, "mensaje": enmascarar_datos_personales(str(error))[:MAX_MENSAJE_ERROR]}}
        turnos.append(turno)
        duracion = time.perf_counter() - inicio
        if turno["error"]:
            if ritmo is not None:
                ritmo.pausar_fija(ESPERA_TRAS_ERROR_S)
            break
        if ritmo is not None and (pausar_al_final or numero < len(variante.turnos)):
            ritmo.pausar(turno["metricas"]["llm"]["tokens_total"], duracion)
    return {
        "version": VERSION_REGISTRO, "corrida": corrida, "ts": datetime.now().isoformat(timespec="seconds"),
        "escenario": escenario.id, "nombre": escenario.nombre, "familia": escenario.familia,
        "variante": variante.nombre, "repeticion": repeticion,
        "turnos": turnos, "totales": totales_de_turnos(turnos), "evaluacion": evaluar_ejecucion(escenario, variante, turnos),
    }


def escribir_ejecucion(ruta: Path, registro: dict) -> None:
    import json
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "a", encoding="utf-8") as archivo:
        archivo.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")


def _reevaluar(registro: dict) -> dict:
    """Recalcula la evaluación con los escenarios actuales a partir de las respuestas guardadas."""
    escenario = next((e for e in ESCENARIOS if e.id == registro["escenario"]), None)
    variante = next((v for v in escenario.variantes if v.nombre == registro["variante"]), None) if escenario else None
    if variante is None:
        return registro   # el escenario ya no existe: se conserva lo guardado
    return {**registro, "nombre": escenario.nombre, "familia": escenario.familia,
            "totales": totales_de_turnos(registro["turnos"]), "evaluacion": evaluar_ejecucion(escenario, variante, registro["turnos"])}


def cargar_corridas(rutas, reevaluar: bool = True) -> tuple:
    """
    Une varias corridas en una lista de registros. Si una misma ejecución (escenario, variante, repetición)
    aparece en más de un archivo, manda la del último. Por defecto se reevalúan con los criterios actuales.
    """
    por_clave: dict = {}
    invalidas = 0
    for ruta in rutas:
        registros, malas = leer_registros(ruta)
        invalidas += malas
        for r in registros:
            por_clave[(r["escenario"], r["variante"], r["repeticion"])] = r
    registros = list(por_clave.values())
    return ([_reevaluar(r) for r in registros] if reevaluar else registros), invalidas


def _agente_real(carpeta: str, corrida: str):
    """Carga el agente real y desvía los borradores de la evaluación a la carpeta de la corrida."""
    import src.agent.agente_planificado as agente
    agente.CARPETA_BORRADORES = str(Path(carpeta) / f"{corrida}_borradores")
    return agente.responder_con_traza


def correr(ejecuciones: list, responder, corrida: str, carpeta: str = CARPETA_EVALUACION, ritmo: Ritmo | None = None,
           reanudar: bool = False, imprimir=print, presupuesto_tokens: int | None = None) -> list:
    """
    Corre las ejecuciones pendientes, guardando cada una al terminar. Devuelve todos los registros de la corrida.
    Si se agota el presupuesto de tokens o el proveedor agota los del día, lanza CorridaInterrumpida con lo ya hecho.
    """
    ruta = Path(carpeta) / f"{corrida}.jsonl"
    if ruta.exists() and not reanudar:
        raise FileExistsError(f"Ya existe la corrida '{corrida}'. Use --reanudar para continuarla o --corrida con otro nombre.")
    previos = leer_registros(ruta)[0] if reanudar else []
    hechas = {(r["escenario"], r["variante"], r["repeticion"]) for r in previos}
    pendientes = [e for e in ejecuciones if e.clave not in hechas]
    if hechas:
        imprimir(f"Reanudando: {len(previos)} ya hechas, {len(pendientes)} pendientes.")
    nuevos = []
    consumidos = 0
    for i, ejecucion in enumerate(pendientes, start=1):
        if presupuesto_tokens is not None and consumidos + tokens_estimados(ejecucion) > presupuesto_tokens:
            raise CorridaInterrumpida(previos + nuevos, f"presupuesto de {_miles(presupuesto_tokens)} tokens alcanzado "
                                      f"({_miles(consumidos)} usados); quedan {len(pendientes) - i + 1} ejecuciones")
        inicio = time.perf_counter()
        ultimo = i == len(pendientes)
        try:
            registro = ejecutar_una(ejecucion, responder, corrida, ritmo, pausar_al_final=not ultimo)
        except LimiteDiarioAlcanzado as error:
            raise CorridaInterrumpida(previos + nuevos, "el proveedor agotó los tokens del día") from error
        escribir_ejecucion(ruta, registro)
        nuevos.append(registro)
        consumidos += registro["totales"]["tokens"]
        e, t = registro["evaluacion"], registro["totales"]
        estado = "ERROR" if e["error"] else ("pasa" if e["pasa"] else "no pasa")
        imprimir(f"[{i}/{len(pendientes)}] {ejecucion.escenario.id}/{ejecucion.variante.nombre} rep {ejecucion.repeticion}: "
                 f"{estado}  {t['latencia_ms'] / 1000:.1f} s, {t['tokens']} tokens, transcurrido {time.perf_counter() - inicio:.0f} s")
    return previos + nuevos


def imprimir_resumen(resumen: dict, imprimir=print) -> None:
    def pct(v):
        return "-" if v is None else f"{v:.0%}"

    def n(v):
        return "-" if v is None else f"{v:,.0f}".replace(",", ".")
    g, s = resumen["global"], resumen["global_sin_brechas_conocidas"]
    imprimir(f"\nEjecuciones: {resumen['ejecuciones']}")
    for nombre, a in (("Todas", g), ("Sin brechas conocidas", s)):
        lat = a.get("latencia_ms") or {}
        cons = a.get("consistencia")
        imprimir(f"  {nombre:<22} pasa {pct(a.get('pasa'))}  estricto {pct(a.get('pasa_estricto'))}  hechos {pct(a.get('fraccion_hechos'))}  "
                 f"errores {pct(a.get('errores'))}  p50 {n(lat.get('p50'))} ms  p95 {n(lat.get('p95'))} ms  tokens {n(a.get('tokens_medios'))}"
                 + (f"  consistencia resultado {cons['resultado']:.2f} plan {cons['plan']:.2f}" if cons else ""))
    imprimir("\nPor escenario:")
    for escenario, d in resumen["por_escenario"].items():
        imprimir(f"  {escenario} {d['nombre'][:42]:<42} pasa {pct(d['pasa']):>4}  hechos {pct(d['fraccion_hechos']):>4}"
                 + ("  (brecha conocida)" if d["brecha_conocida"] else ""))


def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Evaluación con variabilidad de datos")
    p.add_argument("--listar", action="store_true", help="muestra los escenarios, sus hechos clave y los pendientes de verificar")
    p.add_argument("--dry-run", action="store_true", help="muestra cuántas ejecuciones y cuánto tardaría, sin correr nada")
    p.add_argument("--rapido", action="store_true", help="una variante por escenario y 2 repeticiones")
    p.add_argument("--repeticiones", type=int, default=None, help=f"repeticiones por variante (por defecto {REPETICIONES}; {REPETICIONES_RAPIDO} con --rapido)")
    p.add_argument("--escenario", action="append", default=[], help="solo este escenario, por ejemplo S06 (se puede repetir)")
    p.add_argument("--corrida", default=None, help="nombre de la corrida (por defecto, fecha y hora)")
    p.add_argument("--reanudar", action="store_true", help="continúa una corrida interrumpida con el mismo nombre")
    p.add_argument("--tpm", type=float, default=TPM_POR_DEFECTO, help="tokens por minuto permitidos; 0 desactiva el control de ritmo")
    p.add_argument("--presupuesto-tokens", type=int, default=None, metavar="N",
                   help="se detiene al llegar a N tokens, para repartir una corrida larga en varios días (se continúa con --reanudar)")
    p.add_argument("--carpeta", default=CARPETA_EVALUACION, help="carpeta donde se guardan las corridas")
    p.add_argument("--resumir", metavar="ARCHIVO", nargs="+",
                   help="resume una o varias corridas ya existentes, sin correr nada; si una ejecución se repite, manda la última")
    p.add_argument("--detalle", metavar="ESCENARIO", nargs="+",
                   help="con --resumir: imprime en la consola qué respondió el agente en esos escenarios (por ejemplo S05 S07)")
    p.add_argument("--sin-reevaluar", action="store_true", help="con --resumir: conserva el veredicto guardado en vez de recalcularlo")
    return p


def comando_para_reanudar(args, corrida: str) -> str:
    """El comando exacto para continuar una corrida interrumpida con las mismas opciones."""
    partes = ["python -m src.evaluation.correr_escenarios", f"--corrida {corrida}", "--reanudar"]
    if args.rapido:
        partes.append("--rapido")
    if args.repeticiones:
        partes.append(f"--repeticiones {args.repeticiones}")
    partes += [f"--escenario {e}" for e in args.escenario]
    if args.tpm != TPM_POR_DEFECTO:
        partes.append(f"--tpm {args.tpm:g}")
    if args.presupuesto_tokens:
        partes.append(f"--presupuesto-tokens {args.presupuesto_tokens}")
    return " ".join(partes)


def _resumir_y_guardar(registros: list, corrida: str, carpeta: str, imprimir=print) -> Path:
    resumen = resumir(registros)
    imprimir_resumen(resumen, imprimir)
    ruta = Path(carpeta) / f"{corrida}_resumen.md"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(informe_markdown(resumen, registros, corrida), encoding="utf-8")
    imprimir(f"\nInforme en Markdown: {ruta}")
    return ruta


def main(argv=None, responder=None, imprimir=print) -> int:
    args = construir_parser().parse_args(argv)

    if args.listar:
        imprimir(listar())
        return 0

    if args.detalle:
        if not args.resumir:
            imprimir("--detalle se usa junto con --resumir, por ejemplo: --resumir registros\\evaluacion\\corrida.jsonl --detalle S05 S07")
            return 2
        desconocidos = [i for i in args.detalle if i not in {e.id for e in ESCENARIOS}]
        if desconocidos:
            imprimir(f"Escenario(s) desconocido(s): {', '.join(desconocidos)}.")
            return 2

    if args.resumir:
        registros, invalidas = cargar_corridas(args.resumir, reevaluar=not args.sin_reevaluar)
        if not registros:
            imprimir(f"No hay ejecuciones en {', '.join(args.resumir)}.")
            return 1
        if invalidas:
            imprimir(f"({invalidas} líneas inválidas ignoradas)")
        primero = Path(args.resumir[0])
        imprimir(f"{len(registros)} ejecuciones de {len(args.resumir)} archivo(s)"
                 + (", reevaluadas con los criterios actuales." if not args.sin_reevaluar else ", con el veredicto guardado."))
        if args.detalle:
            imprimir(detalle_de_ejecuciones(registros, args.detalle))
        _resumir_y_guardar(registros, primero.stem + ("_union" if len(args.resumir) > 1 else ""), str(primero.parent), imprimir)
        return 0

    ids_validos = {e.id for e in ESCENARIOS}
    desconocidos = [i for i in args.escenario if i not in ids_validos]
    if desconocidos:
        imprimir(f"Escenario(s) desconocido(s): {', '.join(desconocidos)}. Válidos: {', '.join(sorted(ids_validos))}.")
        return 2

    repeticiones = args.repeticiones or (REPETICIONES_RAPIDO if args.rapido else REPETICIONES)
    ejecuciones = generar_ejecuciones(repeticiones=repeticiones, solo_ids=args.escenario, rapido=args.rapido)
    plan = estimar(ejecuciones, args.tpm)
    minutos = "sin control de ritmo (más rápido, pero puede chocar con el límite del proveedor)" if plan["minutos"] is None else f"unos {plan['minutos']} minutos"
    tokens = f"{plan['tokens']:,}".replace(",", ".")   # separador de miles chileno, solo en el número
    imprimir(f"{plan['ejecuciones']} ejecuciones, {plan['turnos']} turnos, ~{tokens} tokens: {minutos}.")
    if plan["tokens"] > TPD_GRATUITO and args.presupuesto_tokens is None:
        imprimir(f"Aviso: supera los {_miles(TPD_GRATUITO)} tokens diarios del tier gratuito de Groq (confirme el suyo en "
                 "console.groq.com/settings/limits). Use --presupuesto-tokens 165000 y continúe cada día con --reanudar.")
    elif args.presupuesto_tokens:
        imprimir(f"Con {_miles(args.presupuesto_tokens)} tokens por día, hacen falta {math.ceil(plan['tokens'] / args.presupuesto_tokens)} día(s).")
    if args.dry_run:
        return 0

    corrida = args.corrida or datetime.now().strftime("%Y%m%d_%H%M%S")
    if responder is None:
        responder = _agente_real(args.carpeta, corrida)   # carga el modelo y las conexiones
    try:
        registros = correr(ejecuciones, responder, corrida, args.carpeta, Ritmo(args.tpm), args.reanudar, imprimir,
                           presupuesto_tokens=args.presupuesto_tokens)
    except FileExistsError as error:
        imprimir(str(error))
        return 2
    except CorridaInterrumpida as parada:
        imprimir(f"\nCorrida interrumpida: {parada.motivo}.")
        imprimir(f"Lo ya hecho quedó guardado ({len(parada.registros)} ejecuciones). Para continuar:\n  {comando_para_reanudar(args, corrida)}")
        if parada.registros:
            _resumir_y_guardar(parada.registros, corrida, args.carpeta, imprimir)
        return 3
    _resumir_y_guardar(registros, corrida, args.carpeta, imprimir)
    return 0


if __name__ == "__main__":
    sys.exit(main())