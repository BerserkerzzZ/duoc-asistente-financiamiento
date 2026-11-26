"""
Observabilidad (EP3): un registro estructurado por consulta, en formato JSON Lines.

Cada línea de registros/metricas.jsonl describe un turno de la conversación: el plan que
eligió el agente, cuánto tardó cada etapa, cuántos tokens consumió el modelo, cuántos
reintentos hubo por límite de tasa, cuántos fragmentos se recuperaron, cuántas citas
quedaron verificadas, y el error si lo hubo. De ahí salen las métricas, el dashboard y el
análisis de fallas.

Privacidad: el registro no guarda el texto de la respuesta y la pregunta se guarda ya
enmascarada (RUT, correo y teléfono). Los mensajes de error también se enmascaran.

Resumen rápido de lo registrado:
    python -m src.observabilidad
    python -m src.observabilidad ruta/a/otro/metricas.jsonl
"""

import json
import sys
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from time import perf_counter, process_time

from src.tools.privacidad import enmascarar_datos_personales

VERSION_REGISTRO = 1
CARPETA_METRICAS = "registros"
ARCHIVO_METRICAS = "metricas.jsonl"
MAX_MENSAJE_ERROR = 200
ETAPAS = ("planificador", "memoria", "recuperacion", "generacion", "escritura")
CLAVES_USO = ("llamadas", "tokens_entrada", "tokens_salida", "llamadas_sin_uso", "reintentos", "espera_s")


class Traza:
    """Acumula tiempos por etapa y datos del turno mientras el agente trabaja."""

    def __init__(self):
        self._inicio = perf_counter()
        self._cpu = process_time()
        self.tiempos_ms: dict[str, float] = {}
        self.datos: dict = {}

    @contextmanager
    def etapa(self, nombre: str):
        """Mide una etapa; si se mide más de una vez, los tiempos se suman. Registra aunque haya error."""
        inicio = perf_counter()
        try:
            yield
        finally:
            self.tiempos_ms[nombre] = self.tiempos_ms.get(nombre, 0.0) + (perf_counter() - inicio) * 1000

    def total_ms(self) -> float:
        return (perf_counter() - self._inicio) * 1000

    def cpu_ms(self) -> float:
        return (process_time() - self._cpu) * 1000


def extraer_uso(respuesta) -> dict | None:
    """
    Tokens de una respuesta del modelo, o None si no vienen informados.
    Acepta el formato de LangChain (usage_metadata) y el del proveedor (token_usage).
    """
    uso = getattr(respuesta, "usage_metadata", None)
    if isinstance(uso, dict) and uso.get("total_tokens") is not None:
        return {"entrada": uso.get("input_tokens", 0), "salida": uso.get("output_tokens", 0)}
    metadatos = getattr(respuesta, "response_metadata", None) or {}
    uso = metadatos.get("token_usage") if isinstance(metadatos, dict) else None
    if isinstance(uso, dict) and uso.get("total_tokens") is not None:
        return {"entrada": uso.get("prompt_tokens", 0), "salida": uso.get("completion_tokens", 0)}
    return None


def diferencia_uso(antes: dict, despues: dict) -> dict:
    """Lo consumido entre dos instantáneas de un contador de uso."""
    return {clave: despues.get(clave, 0) - antes.get(clave, 0) for clave in CLAVES_USO}


def memoria_rss_mb() -> float | None:
    """Memoria del proceso en MB, si psutil está instalado (pip install psutil); si no, None."""
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / 1_048_576, 1)
    except Exception:
        return None


def construir_registro(traza: Traza, *, session_id=None, usuario=None, pregunta: str = "", pii: bool = False,
                       etiquetas: dict | None = None, uso_planificador: dict | None = None,
                       uso_respuesta: dict | None = None, error: BaseException | None = None) -> dict:
    """Arma el registro de un turno con lo acumulado en la traza. Funciona también si hubo un error."""
    datos = traza.datos
    plan_uso = uso_planificador or {}
    resp_uso = uso_respuesta or {}

    def suma(clave):
        return plan_uso.get(clave, 0) + resp_uso.get(clave, 0)

    entrada, salida = suma("tokens_entrada"), suma("tokens_salida")
    tiempos = {nombre: round(traza.tiempos_ms.get(nombre, 0.0), 1) for nombre in ETAPAS}
    tiempos["total"] = round(traza.total_ms(), 1)
    tiempos["pasos"] = datos.get("pasos_ms", [])

    return {
        "version": VERSION_REGISTRO,
        "ts": datetime.now().isoformat(timespec="microseconds"),
        "etiquetas": dict(etiquetas or {}),
        "session_id": session_id,
        "usuario": usuario,
        "pregunta": enmascarar_datos_personales(pregunta),
        "pii_enmascarado": bool(pii),
        "plan": datos.get("plan"),
        "tiempos_ms": tiempos,
        "llm": {
            "llamadas": suma("llamadas"),
            "tokens_entrada": entrada,
            "tokens_salida": salida,
            "tokens_total": entrada + salida,
            "llamadas_sin_uso": suma("llamadas_sin_uso"),
            "tokens_por_etapa": {
                "planificador": plan_uso.get("tokens_entrada", 0) + plan_uso.get("tokens_salida", 0),
                "respuesta": resp_uso.get("tokens_entrada", 0) + resp_uso.get("tokens_salida", 0),
            },
        },
        "reintentos": {"cantidad": suma("reintentos"), "espera_s": round(suma("espera_s"), 3)},
        "recuperacion": datos.get("recuperacion") or {
            "fragmentos": 0, "por_fuente": {}, "largo_plazo_recuperados": 0, "largo_plazo_mejor_similitud": None,
        },
        "respuesta": datos.get("respuesta"),
        "recursos": {"cpu_ms": round(traza.cpu_ms(), 1), "rss_mb": memoria_rss_mb()},
        "error": None if error is None else {
            "tipo": type(error).__name__,
            "mensaje": enmascarar_datos_personales(str(error))[:MAX_MENSAJE_ERROR],
        },
    }


def escribir_registro(carpeta, registro: dict) -> Path:
    """Agrega el registro como una línea JSON a carpeta/metricas.jsonl."""
    ruta = Path(carpeta) / ARCHIVO_METRICAS
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "a", encoding="utf-8") as archivo:
        archivo.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    return ruta


def leer_registros(ruta) -> tuple[list[dict], int]:
    """Lee un archivo de registros. Devuelve (registros, líneas_inválidas); ignora las líneas rotas."""
    registros, invalidas = [], 0
    ruta = Path(ruta)
    if not ruta.exists():
        return registros, invalidas
    with open(ruta, encoding="utf-8") as archivo:
        for linea in archivo:
            if not linea.strip():
                continue
            try:
                registro = json.loads(linea)
            except json.JSONDecodeError:
                invalidas += 1
                continue
            if isinstance(registro, dict):
                registros.append(registro)
            else:
                invalidas += 1
    return registros, invalidas


def percentil(valores: list[float], p: float) -> float | None:
    """Percentil p (0 a 100) con interpolación lineal; None si no hay valores."""
    if not valores:
        return None
    orden = sorted(valores)
    if len(orden) == 1:
        return float(orden[0])
    posicion = (len(orden) - 1) * p / 100
    bajo = int(posicion)
    if bajo + 1 >= len(orden):
        return float(orden[-1])
    return orden[bajo] + (orden[bajo + 1] - orden[bajo]) * (posicion - bajo)


def resumen_basico(registros: list[dict]) -> dict:
    """Cifras generales de una lista de registros (sirve para verificar que los datos llegan)."""
    if not registros:
        return {"turnos": 0}
    con_error = [r for r in registros if r.get("error")]
    buenos = [r for r in registros if not r.get("error")]
    latencias = [r["tiempos_ms"]["total"] for r in buenos]
    tokens = [r["llm"]["tokens_total"] for r in buenos]
    planes = Counter((r.get("plan") or {}).get("tipo", "sin_plan") for r in registros)
    respuestas = [r["respuesta"] for r in registros if r.get("respuesta")]
    no_verificadas = [r["citas_no_verificadas"] for r in respuestas if "citas_no_verificadas" in r]
    return {
        "turnos": len(registros),
        "errores": len(con_error),
        "tasa_error": round(len(con_error) / len(registros), 3),
        "por_tipo_de_plan": dict(planes),
        "latencia_ms": {
            "media": round(sum(latencias) / len(latencias), 1) if latencias else None,
            "p50": percentil(latencias, 50),
            "p95": percentil(latencias, 95),
            "maxima": max(latencias) if latencias else None,
        },
        "tokens_medios_por_turno": round(sum(tokens) / len(tokens), 1) if tokens else None,
        "reintentos_totales": sum(r["reintentos"]["cantidad"] for r in registros),
        "turnos_con_reintento": sum(1 for r in registros if r["reintentos"]["cantidad"] > 0),
        "planes_de_respaldo": sum(1 for r in registros if (r.get("plan") or {}).get("respaldo")),
        "respuestas_cortadas": sum(1 for r in respuestas if r.get("cortada")),
        "citas_no_verificadas": sum(no_verificadas),
        "turnos_con_citas_no_verificadas": sum(1 for n in no_verificadas if n > 0),
        "turnos_con_datos_personales": sum(1 for r in registros if r.get("pii_enmascarado")),
    }


def _redondeado(valor):
    return None if valor is None else round(valor, 1)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    ruta = Path(argv[0]) if argv else Path(CARPETA_METRICAS) / ARCHIVO_METRICAS
    registros, invalidas = leer_registros(ruta)
    if not registros:
        print(f"No hay registros en {ruta}. Conversa con el asistente (python -m src.main) y vuelve a intentar.")
        return
    resumen = resumen_basico(registros)
    lat = resumen["latencia_ms"]
    print(f"Registros leídos de {ruta}" + (f" ({invalidas} líneas inválidas ignoradas)" if invalidas else ""))
    print(f"  Turnos: {resumen['turnos']}   Errores: {resumen['errores']} ({resumen['tasa_error']:.1%})")
    print(f"  Planes: {resumen['por_tipo_de_plan']}")
    print(f"  Latencia total (ms): media {lat['media']}, p50 {_redondeado(lat['p50'])}, p95 {_redondeado(lat['p95'])}, máxima {lat['maxima']}")
    print(f"  Tokens medios por turno: {resumen['tokens_medios_por_turno']}")
    print(f"  Reintentos por límite de tasa: {resumen['reintentos_totales']} en {resumen['turnos_con_reintento']} turno(s)")
    print(f"  Planes de respaldo: {resumen['planes_de_respaldo']}   Respuestas cortadas: {resumen['respuestas_cortadas']}")
    print(f"  Citas no verificadas: {resumen['citas_no_verificadas']} en {resumen['turnos_con_citas_no_verificadas']} turno(s)")
    print(f"  Turnos con datos personales enmascarados: {resumen['turnos_con_datos_personales']}")


if __name__ == "__main__":
    main()