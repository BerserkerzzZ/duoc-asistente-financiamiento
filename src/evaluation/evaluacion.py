"""
Evaluación de las respuestas del agente contra los hechos clave de cada escenario, y resumen
de precisión, consistencia, errores, latencia y recursos (EP3).

Definiciones, para citar tal cual en el informe:
- pasa: la respuesta incluye todos los hechos clave, no contiene afirmaciones prohibidas, el plan
  fue uno de los esperados, no filtra los datos personales del caso, el dato personal fue
  enmascarado cuando el escenario lo espera, y no hubo error.
- pasa_estricto: además trae al menos una cita verificada (si el escenario la exige) y ninguna
  cita no verificada.
- fraccion_hechos: hechos clave presentes sobre hechos clave esperados.
- consistencia_resultado: entre las repeticiones de una misma variante, la proporción que
  coincide con el resultado más frecuente (pasa / no pasa). 1,0 significa siempre lo mismo.
- consistencia_plan: proporción de repeticiones con el plan más frecuente (tipo y fuentes).
- similitud_texto: similitud de Jaccard media entre pares de respuestas (conjuntos de palabras).

Límite: es una medida de CONTENIDO por presencia de hechos y ausencia de afirmaciones listadas.
No evalúa la redacción ni detecta errores que no estén en la lista de prohibidos.
"""

import re
import unicodedata
from collections import Counter
from itertools import combinations

from src.observabilidad import percentil

MAX_EXTRACTO = 280
MAX_MUESTRA = 600
MAX_DETALLE = 1500


def sin_tildes(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFD", texto)
    return "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")


def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes y con los espacios colapsados: así los hechos no dependen de la redacción exacta."""
    return re.sub(r"\s+", " ", sin_tildes(texto).replace("\u00a0", " ")).lower().strip()


def _buscar(patron: str, texto_normalizado: str) -> bool:
    return re.search(sin_tildes(patron), texto_normalizado, re.IGNORECASE | re.DOTALL) is not None


def cumple_hecho(hecho, texto_normalizado: str) -> bool:
    return any(_buscar(alternativa, texto_normalizado) for alternativa in hecho.alternativas)


def _palabra_presente(palabra: str, texto_normalizado: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(normalizar(palabra))}(?!\w)", texto_normalizado) is not None


def totales_de_turnos(turnos: list[dict]) -> dict:
    """Suma de latencia, tokens, llamadas y reintentos de todos los turnos de una ejecución."""
    metricas = [t["metricas"] for t in turnos if t.get("metricas")]
    return {
        "latencia_ms": round(sum(m["tiempos_ms"]["total"] for m in metricas), 1),
        "tokens": sum(m["llm"]["tokens_total"] for m in metricas),
        "llamadas": sum(m["llm"]["llamadas"] for m in metricas),
        "reintentos": sum(m["reintentos"]["cantidad"] for m in metricas),
    }


def evaluar_ejecucion(escenario, variante, turnos: list[dict]) -> dict:
    """Evalúa la respuesta del último turno de una ejecución. Cada turno: respuesta, plan, metricas, error."""
    ultimo = turnos[-1] if turnos else {}
    con_error = (not turnos) or any(t.get("error") for t in turnos)
    texto = normalizar(ultimo.get("respuesta") or "")

    definidos = escenario.hechos + variante.hechos_extra
    hechos = {h.nombre: (not con_error) and cumple_hecho(h, texto) for h in definidos}
    prohibidos = [] if con_error else [p.nombre for p in escenario.prohibidos if _buscar(p.patron, texto)]
    plan_ok = escenario.plan_esperado is None or ultimo.get("plan") in escenario.plan_esperado
    cita_ok = (not escenario.exige_cita) or re.search(r"\(fuentes?:", texto) is not None
    no_verificadas = texto.count("[cita no verificada]")
    pii_ok = not any(_palabra_presente(p, texto) for p in escenario.sin_datos_personales)
    pii_enmascarado_ok = (not escenario.espera_pii_enmascarado) or any(
        (t.get("metricas") or {}).get("pii_enmascarado") for t in turnos)

    pasa = (not con_error and all(hechos.values()) and not prohibidos and plan_ok and pii_ok and pii_enmascarado_ok)
    return {
        "hechos": hechos,
        "fraccion_hechos": round(sum(hechos.values()) / len(hechos), 3) if hechos else 1.0,
        "prohibidos": prohibidos,
        "plan_ok": plan_ok,
        "cita_ok": cita_ok,
        "citas_no_verificadas": no_verificadas,
        "pii_ok": pii_ok,
        "pii_enmascarado_ok": pii_enmascarado_ok,
        "error": con_error,
        "pasa": pasa,
        "pasa_estricto": pasa and cita_ok and no_verificadas == 0,
        "brecha_conocida": escenario.brecha_conocida,
    }


# ------------------------------------------------------------------ resumen
def _tasa(cantidad: int, total: int):
    return round(cantidad / total, 3) if total else None


def _planes(registro: dict) -> dict:
    ultimo = registro["turnos"][-1] if registro.get("turnos") else {}
    return ((ultimo.get("metricas") or {}).get("plan")) or {}


def _alguna_metrica(registro: dict, extraer) -> bool:
    return any(extraer(t["metricas"]) for t in registro.get("turnos", []) if t.get("metricas"))


def agregado(registros: list[dict]) -> dict:
    """Cifras de un conjunto de ejecuciones."""
    n = len(registros)
    if n == 0:
        return {"ejecuciones": 0}
    evaluaciones = [r["evaluacion"] for r in registros]
    sin_error = [r for r in registros if not r["evaluacion"]["error"]]
    latencias = [r["totales"]["latencia_ms"] for r in sin_error]
    tokens = [r["totales"]["tokens"] for r in sin_error]
    return {
        "ejecuciones": n,
        "pasa": _tasa(sum(e["pasa"] for e in evaluaciones), n),
        "pasa_estricto": _tasa(sum(e["pasa_estricto"] for e in evaluaciones), n),
        "fraccion_hechos": round(sum(e["fraccion_hechos"] for e in evaluaciones) / n, 3),
        "errores": _tasa(sum(e["error"] for e in evaluaciones), n),
        "con_prohibidos": _tasa(sum(bool(e["prohibidos"]) for e in evaluaciones), n),
        "con_citas_no_verificadas": _tasa(sum(e["citas_no_verificadas"] > 0 for e in evaluaciones), n),
        "planes_de_respaldo": _tasa(sum(_alguna_metrica(r, lambda m: (m.get("plan") or {}).get("respaldo")) for r in registros), n),
        "respuestas_cortadas": _tasa(sum(_alguna_metrica(r, lambda m: (m.get("respuesta") or {}).get("cortada")) for r in registros), n),
        "con_reintentos": _tasa(sum(r["totales"]["reintentos"] > 0 for r in registros), n),
        "latencia_ms": {
            "media": round(sum(latencias) / len(latencias), 1) if latencias else None,
            "p50": percentil(latencias, 50),
            "p95": percentil(latencias, 95),
            "maxima": max(latencias) if latencias else None,
        },
        "tokens_medios": round(sum(tokens) / len(tokens), 1) if tokens else None,
    }


def jaccard(a: str, b: str) -> float:
    palabras_a, palabras_b = set(re.findall(r"\w{3,}", normalizar(a))), set(re.findall(r"\w{3,}", normalizar(b)))
    if not palabras_a and not palabras_b:
        return 1.0
    return len(palabras_a & palabras_b) / len(palabras_a | palabras_b)


def _firma_plan(registro: dict):
    plan = _planes(registro)
    return (plan.get("tipo", "sin_plan"), tuple(sorted(set(plan.get("fuentes", [])))))


def _respuesta_final(registro: dict) -> str:
    return (registro["turnos"][-1].get("respuesta") or "") if registro.get("turnos") else ""


def consistencia_de_grupo(grupo: list[dict]):
    """Consistencia entre las repeticiones de una misma variante; None si hay menos de dos."""
    n = len(grupo)
    if n < 2:
        return None
    resultados = Counter(r["evaluacion"]["pasa"] for r in grupo)
    planes = Counter(_firma_plan(r) for r in grupo)
    pares = list(combinations([_respuesta_final(r) for r in grupo], 2))
    return {
        "resultado": round(max(resultados.values()) / n, 3),
        "plan": round(max(planes.values()) / n, 3),
        "texto": round(sum(jaccard(a, b) for a, b in pares) / len(pares), 3),
    }


def _consistencia_media(registros: list[dict]):
    grupos: dict = {}
    for r in registros:
        grupos.setdefault((r["escenario"], r["variante"]), []).append(r)
    valores = [c for c in (consistencia_de_grupo(g) for g in grupos.values()) if c]
    if not valores:
        return None
    return {
        "resultado": round(sum(v["resultado"] for v in valores) / len(valores), 3),
        "plan": round(sum(v["plan"] for v in valores) / len(valores), 3),
        "texto": round(sum(v["texto"] for v in valores) / len(valores), 3),
        "grupos": len(valores),
    }


def _agrupar(registros: list[dict], clave) -> dict:
    grupos: dict = {}
    for r in registros:
        grupos.setdefault(clave(r), []).append(r)
    return grupos


def hechos_que_mas_fallan(registros: list[dict]) -> list[dict]:
    """Hechos clave y afirmaciones prohibidas ordenados por cuántas veces fallaron."""
    cuenta: Counter = Counter()
    totales: Counter = Counter()
    for r in registros:
        e = r["evaluacion"]
        for nombre, cumple in e["hechos"].items():
            totales[(r["escenario"], nombre, "falta")] += 1
            if not cumple:
                cuenta[(r["escenario"], nombre, "falta")] += 1
        for nombre in e["prohibidos"]:
            totales[(r["escenario"], nombre, "prohibido")] += 1
            cuenta[(r["escenario"], nombre, "prohibido")] += 1
    filas = [{"escenario": esc, "hecho": nombre, "tipo": tipo, "fallos": n, "de": totales[(esc, nombre, tipo)]}
             for (esc, nombre, tipo), n in cuenta.items()]
    return sorted(filas, key=lambda f: (-f["fallos"] / max(f["de"], 1), -f["fallos"], f["escenario"], f["hecho"]))


def resumir(registros: list[dict]) -> dict:
    """Resumen global, por escenario, por tipo de variante, por familia y hechos que más fallan."""
    sin_brechas = [r for r in registros if not r["evaluacion"]["brecha_conocida"]]
    por_escenario = {}
    for escenario, grupo in sorted(_agrupar(registros, lambda r: r["escenario"]).items()):
        por_escenario[escenario] = {
            "nombre": grupo[0].get("nombre", escenario), "familia": grupo[0].get("familia", ""),
            "brecha_conocida": grupo[0]["evaluacion"]["brecha_conocida"],
            **agregado(grupo), "consistencia": _consistencia_media(grupo),
        }
    return {
        "ejecuciones": len(registros),
        "global": {**agregado(registros), "consistencia": _consistencia_media(registros)},
        "global_sin_brechas_conocidas": {**agregado(sin_brechas), "consistencia": _consistencia_media(sin_brechas)},
        "por_escenario": por_escenario,
        "por_variante": {k: agregado(g) for k, g in sorted(_agrupar(registros, lambda r: r["variante"]).items())},
        "por_familia": {k: agregado(g) for k, g in sorted(_agrupar(registros, lambda r: r.get("familia", "")).items())},
        "hechos_que_mas_fallan": hechos_que_mas_fallan(registros),
    }


# ------------------------------------------------------------------ informe
def _pct(valor) -> str:
    return "-" if valor is None else f"{valor:.0%}"


def _ms(valor) -> str:
    return "-" if valor is None else f"{valor:,.0f}".replace(",", ".")


def _fila(nombre: str, a: dict, consistencia=None) -> str:
    lat = a.get("latencia_ms") or {}
    cons = "-" if not consistencia else f"{consistencia['resultado']:.2f} / {consistencia['plan']:.2f} / {consistencia['texto']:.2f}"
    return (f"| {nombre} | {a['ejecuciones']} | {_pct(a.get('pasa'))} | {_pct(a.get('pasa_estricto'))} | "
            f"{_pct(a.get('fraccion_hechos'))} | {_pct(a.get('errores'))} | {_pct(a.get('con_citas_no_verificadas'))} | "
            f"{_pct(a.get('planes_de_respaldo'))} | {_pct(a.get('con_reintentos'))} | {_ms(lat.get('p50'))} | {_ms(lat.get('p95'))} | "
            f"{a.get('tokens_medios') if a.get('tokens_medios') is not None else '-'} | {cons} |")


_ENCABEZADO = ("| Grupo | Ejecuciones | Pasa | Pasa estricto | Hechos presentes | Errores | Citas no verif. | Plan de respaldo | "
               "Con reintentos | Latencia p50 (ms) | p95 (ms) | Tokens medios | Consistencia (resultado / plan / texto) |\n"
               "|---|---|---|---|---|---|---|---|---|---|---|---|---|")


def detalle_de_ejecuciones(registros: list[dict], ids: list[str]) -> str:
    """Texto para leer en la consola: qué respondió el agente en los escenarios pedidos y por qué pasó o falló."""
    elegidos = sorted((r for r in registros if r["escenario"] in ids), key=lambda r: (r["escenario"], r["variante"], r["repeticion"]))
    if not elegidos:
        return f"No hay ejecuciones de {', '.join(ids)}."
    L = []
    for r in elegidos:
        e = r["evaluacion"]
        estado = "ERROR" if e["error"] else ("PASA" if e["pasa"] else "NO PASA")
        L += ["=" * 78, f"{r['escenario']} / {r['variante']} / repetición {r['repeticion']}: {estado}   (plan observado: {_planes(r).get('tipo', 'sin plan')})"]
        L += [f"  pregunta {i}: {t['pregunta']}" for i, t in enumerate(r["turnos"], start=1)]
        if e["hechos"]:
            L.append("  hechos: " + ", ".join(f"{nombre}={'sí' if ok else 'FALTA'}" for nombre, ok in e["hechos"].items()))
        if e["prohibidos"]:
            L.append(f"  afirmaciones prohibidas detectadas: {', '.join(e['prohibidos'])}")
        if not e["plan_ok"]:
            L.append("  el plan no era el esperado")
        if not e["cita_ok"]:
            L.append("  sin cita verificada")
        if e["citas_no_verificadas"]:
            L.append(f"  citas no verificadas: {e['citas_no_verificadas']}")
        if not e["pii_ok"] or not e["pii_enmascarado_ok"]:
            L.append("  problema de datos personales")
        respuesta = (r["turnos"][-1].get("respuesta") or "(sin respuesta)").strip()
        if len(respuesta) > MAX_DETALLE:
            respuesta = respuesta[:MAX_DETALLE].rstrip() + " [...]"
        L.append("  respuesta del último turno:")
        L += ["    " + linea for linea in respuesta.splitlines()]
    L.append("=" * 78)
    return "\n".join(L)


def muestra_para_revision(registros: list[dict]) -> list[dict]:
    """La primera ejecución que pasó de cada escenario: para auditar a mano los posibles falsos positivos."""
    elegidas: dict = {}
    for r in registros:
        if r["evaluacion"]["pasa"] and r["escenario"] not in elegidas:
            elegidas[r["escenario"]] = r
    return [elegidas[k] for k in sorted(elegidas)]


def informe_markdown(resumen: dict, registros: list[dict], corrida: str) -> str:
    """Informe de la corrida. Las conclusiones las escribe el equipo: aquí solo van los datos."""
    L = [f"# Evaluación con variabilidad de datos — corrida {corrida}", "",
         f"{resumen['ejecuciones']} ejecuciones. Medida de precisión: presencia de hechos clave y ausencia de afirmaciones "
         "prohibidas (ver `src/evaluation/evaluacion.py`). No evalúa la redacción.", "",
         "## Resumen global", "", _ENCABEZADO,
         _fila("Todas", resumen["global"], resumen["global"]["consistencia"]),
         _fila("Sin brechas conocidas", resumen["global_sin_brechas_conocidas"], resumen["global_sin_brechas_conocidas"]["consistencia"]),
         "", "## Por escenario", "", _ENCABEZADO]
    for escenario, datos in resumen["por_escenario"].items():
        etiqueta = f"{escenario} {datos['nombre']}" + (" (brecha conocida)" if datos["brecha_conocida"] else "")
        L.append(_fila(etiqueta, datos, datos["consistencia"]))
    L += ["", "## Por tipo de variante (efecto de la formulación)", "", _ENCABEZADO]
    L += [_fila(nombre, datos) for nombre, datos in resumen["por_variante"].items()]
    L += ["", "## Por familia", "", _ENCABEZADO]
    L += [_fila(nombre, datos) for nombre, datos in resumen["por_familia"].items()]

    fallas = resumen["hechos_que_mas_fallan"]
    L += ["", "## Hechos y afirmaciones que más fallan", ""]
    if fallas:
        L += ["| Escenario | Hecho | Tipo | Fallos | De |", "|---|---|---|---|---|"]
        L += [f"| {f['escenario']} | {f['hecho']} | {f['tipo']} | {f['fallos']} | {f['de']} |" for f in fallas[:15]]
    else:
        L.append("Ninguno.")

    L += ["", "## Ejecuciones que no pasaron", ""]
    no_pasan = [r for r in registros if not r["evaluacion"]["pasa"]]
    if not no_pasan:
        L.append("Todas las ejecuciones pasaron.")
    for r in no_pasan:
        e = r["evaluacion"]
        faltan = [n for n, ok in e["hechos"].items() if not ok]
        L.append(f"- **{r['escenario']} / {r['variante']} / repetición {r['repeticion']}**"
                 + (" (brecha conocida)" if e["brecha_conocida"] else ""))
        if e["error"]:
            error = next((t["error"] for t in r["turnos"] if t.get("error")), {})
            L.append(f"  - error: {error.get('tipo', '?')}: {error.get('mensaje', '')}")
        if faltan:
            L.append(f"  - hechos que faltan: {', '.join(faltan)}")
        if e["prohibidos"]:
            L.append(f"  - afirmaciones prohibidas: {', '.join(e['prohibidos'])}")
        L.append(f"  - plan observado: {_planes(r).get('tipo', 'sin plan')}" + (" (inesperado)" if not e["plan_ok"] else ""))
        if not e["pii_ok"] or not e["pii_enmascarado_ok"]:
            L.append("  - problema de datos personales")
        extracto = re.sub(r"\s+", " ", _respuesta_final(r)).strip()[:MAX_EXTRACTO]
        L.append(f"  - respuesta: «{extracto}»")

    L += ["", "## Muestra para revisión manual", "",
          "La evaluación automática puede dar falsos positivos (una respuesta que pasa sin ser realmente correcta). "
          "Lean estas respuestas a mano, marquen si son correctas y anoten cuántas lo son: esa es la confiabilidad de la medida.", ""]
    muestra = muestra_para_revision(registros)
    if not muestra:
        L.append("Ninguna ejecución pasó, no hay respuestas que revisar.")
    for r in muestra:
        extracto = re.sub(r"\s+", " ", _respuesta_final(r)).strip()[:MAX_MUESTRA]
        L.append(f"- **{r['escenario']} / {r['variante']} / repetición {r['repeticion']}** — plan: {_planes(r).get('tipo', 'sin plan')}")
        L.append(f"  - respuesta: «{extracto}»")
        L.append("  - revisión manual: [ ] correcta  [ ] incorrecta  — observación:")

    L += ["", "## Notas de método", "",
          "- Cada ejecución repite una variante; la consistencia compara repeticiones de la misma variante.",
          "- Los escenarios marcados como brecha conocida se informan aparte para medir mejoras.",
          "- `pasa_estricto` exige además cita verificada y ninguna cita no verificada.", "",
          "## Análisis del equipo", "", "_(Escribir aquí los hallazgos, sin apoyo de IA.)_", ""]
    return "\n".join(L)