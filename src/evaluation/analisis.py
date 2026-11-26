"""
Análisis de los registros de ejecución (EP3): dónde se va el tiempo y los tokens, qué ejecuciones son
anómalas, cuánta capacidad da el límite del proveedor y cómo cambian los resultados entre dos corridas.

Es Python puro (sin pandas): lo usa el dashboard, que se limita a dibujar lo que se calcula aquí.
Las tablas "en formato largo" (una fila por escenario y medida) son las que consumen los gráficos.
"""

from pathlib import Path

from src.evaluation.correr_escenarios import cargar_corridas
from src.evaluation.evaluacion import agregado, consistencia_de_grupo
from src.observabilidad import percentil

ETAPAS = ("planificador", "memoria", "recuperacion", "generacion", "escritura")
TPM_GRATUITO = 8000
TPD_GRATUITO = 200_000
PLANES_NORMATIVOS = ("simple", "mixta", "multietapa")
FACTOR_LATENCIA_ANOMALA = 2.0     # una ejecución es anómala si tarda más del doble que la mediana de su variante...
PISO_LATENCIA_ANOMALA_MS = 1500   # ...y además la diferencia supera este mínimo (evita falsas alarmas con tiempos muy cortos)


def _turnos(registros: list[dict]):
    """(registro, turno, métricas) de cada turno que terminó sin error."""
    for r in registros:
        for t in r.get("turnos", []):
            m = t.get("metricas")
            if m and not m.get("error"):
                yield r, t, m


def _media(valores: list[float]):
    return round(sum(valores) / len(valores), 1) if valores else None


def _redondeado(valor):
    return None if valor is None else round(valor, 1)


# ------------------------------------------------------------------ tiempos y tokens
def tiempos_por_etapa(registros: list[dict]) -> dict:
    """Por etapa: media, p50, p95, máxima y participación en el tiempo total, por turno. Vacío si no hay datos."""
    valores = {e: [] for e in ETAPAS}
    totales = []
    for _, _, m in _turnos(registros):
        for etapa in ETAPAS:
            valores[etapa].append(m["tiempos_ms"].get(etapa, 0.0))
        totales.append(m["tiempos_ms"]["total"])
    if not totales:
        return {}
    total_medio = sum(totales) / len(totales)
    resultado = {}
    for etapa, lista in valores.items():
        media = sum(lista) / len(lista)
        resultado[etapa] = {
            "media": round(media, 1), "p50": _redondeado(percentil(lista, 50)), "p95": _redondeado(percentil(lista, 95)),
            "maxima": round(max(lista), 1), "participacion": round(media / total_medio, 3) if total_medio else None,
        }
    return resultado


def tiempos_por_escenario(registros: list[dict]) -> list[dict]:
    """Formato largo: tiempo medio por turno de cada etapa y escenario (solo etapas que alguna vez tomaron tiempo)."""
    por_escenario: dict = {}
    for r, _, m in _turnos(registros):
        por_escenario.setdefault(r["escenario"], []).append(m["tiempos_ms"])
    filas = []
    for escenario in sorted(por_escenario):
        tiempos = por_escenario[escenario]
        for etapa in ETAPAS:
            media = sum(t.get(etapa, 0.0) for t in tiempos) / len(tiempos)
            if media > 0:
                filas.append({"escenario": escenario, "etapa": etapa, "ms": round(media, 1)})
    return filas


def tokens_por_escenario(registros: list[dict]) -> list[dict]:
    """Formato largo: tokens medios por ejecución, separados entre planificador y respuesta."""
    acumulado: dict = {}
    for r in registros:
        plan = resp = 0
        hay = False
        for t in r.get("turnos", []):
            m = t.get("metricas")
            if m and not m.get("error"):
                hay = True
                plan += m["llm"]["tokens_por_etapa"]["planificador"]
                resp += m["llm"]["tokens_por_etapa"]["respuesta"]
        if hay:
            acumulado.setdefault(r["escenario"], []).append((plan, resp))
    filas = []
    for escenario in sorted(acumulado):
        pares = acumulado[escenario]
        filas.append({"escenario": escenario, "etapa": "planificador", "tokens": round(sum(p for p, _ in pares) / len(pares))})
        filas.append({"escenario": escenario, "etapa": "respuesta", "tokens": round(sum(r for _, r in pares) / len(pares))})
    return filas


def capacidad(registros: list[dict], tpm: int = TPM_GRATUITO, tpd: int = TPD_GRATUITO) -> dict | None:
    """Cuántas consultas por minuto y por día permiten los límites del proveedor, según los tokens medios por turno."""
    todos = [m["llm"]["tokens_total"] for _, _, m in _turnos(registros) if m["llm"]["tokens_total"] > 0]
    if not todos:
        return None
    normativos = [m["llm"]["tokens_total"] for _, t, m in _turnos(registros)
                  if t.get("plan") in PLANES_NORMATIVOS and m["llm"]["tokens_total"] > 0]
    media = sum(todos) / len(todos)
    media_norm = sum(normativos) / len(normativos) if normativos else None
    return {
        "turnos": len(todos), "tokens_medios": round(media),
        "consultas_por_minuto": round(tpm / media, 2), "consultas_por_dia": int(tpd // media),
        "tokens_medios_normativos": None if media_norm is None else round(media_norm),
        "consultas_normativas_por_minuto": None if media_norm is None else round(tpm / media_norm, 2),
        "consultas_normativas_por_dia": None if media_norm is None else int(tpd // media_norm),
        "tpm": tpm, "tpd": tpd,
    }


def histograma(valores: list[float], divisiones: int = 8, unidad: str = "s", factor: float = 1000.0) -> list[dict]:
    """Cuenta de valores en rangos iguales. Las etiquetas llevan un número para que se ordenen bien."""
    if not valores:
        return []
    minimo, maximo = min(valores), max(valores)
    if minimo == maximo:
        return [{"rango": f"01 · {minimo / factor:.1f} {unidad}", "cantidad": len(valores)}]
    ancho = (maximo - minimo) / divisiones
    cuentas = [0] * divisiones
    for v in valores:
        cuentas[min(int((v - minimo) / ancho), divisiones - 1)] += 1
    return [{"rango": f"{i + 1:02d} · {(minimo + i * ancho) / factor:.1f}-{(minimo + (i + 1) * ancho) / factor:.1f} {unidad}",
             "cantidad": c} for i, c in enumerate(cuentas)]


# ------------------------------------------------------------------ precisión y consistencia
def tabla_precision(resumen: dict) -> list[dict]:
    """Formato largo para el gráfico: por escenario, el porcentaje de cada medida de precisión."""
    medidas = (("pasa", "pasa"), ("pasa_estricto", "pasa estricto"), ("fraccion_hechos", "hechos presentes"))
    filas = []
    for escenario, d in resumen["por_escenario"].items():
        for clave, nombre in medidas:
            if d.get(clave) is not None:
                filas.append({"escenario": escenario, "medida": nombre, "porcentaje": round(d[clave] * 100, 1)})
    return filas


def tabla_escenarios(resumen: dict) -> list[dict]:
    """Una fila por escenario con las cifras principales (para mostrar como tabla)."""
    filas = []
    for escenario, d in resumen["por_escenario"].items():
        c = d.get("consistencia") or {}
        lat = d.get("latencia_ms") or {}
        filas.append({
            "escenario": escenario, "nombre": d["nombre"], "ejecuciones": d["ejecuciones"],
            "pasa_%": None if d["pasa"] is None else round(d["pasa"] * 100, 1),
            "estricto_%": None if d["pasa_estricto"] is None else round(d["pasa_estricto"] * 100, 1),
            "hechos_%": None if d["fraccion_hechos"] is None else round(d["fraccion_hechos"] * 100, 1),
            "errores_%": None if d["errores"] is None else round(d["errores"] * 100, 1),
            "latencia_p50_ms": _redondeado(lat.get("p50")), "tokens_medios": d.get("tokens_medios"),
            "consistencia_resultado": c.get("resultado"), "brecha_conocida": d["brecha_conocida"],
        })
    return filas


def tabla_variantes(resumen: dict) -> list[dict]:
    """Efecto de la formulación: porcentaje que pasa por tipo de variante."""
    return [{"variante": nombre, "pasa_%": round(d["pasa"] * 100, 1), "ejecuciones": d["ejecuciones"]}
            for nombre, d in resumen["por_variante"].items() if d.get("pasa") is not None]


def tabla_consistencia(registros: list[dict]) -> list[dict]:
    """Consistencia entre repeticiones, por variante con al menos dos repeticiones."""
    grupos: dict = {}
    for r in registros:
        grupos.setdefault((r["escenario"], r["variante"]), []).append(r)
    filas = []
    for (escenario, variante), grupo in sorted(grupos.items()):
        c = consistencia_de_grupo(grupo)
        if c:
            filas.append({"escenario": escenario, "variante": variante, "repeticiones": len(grupo),
                          "resultado": c["resultado"], "plan": c["plan"], "texto": c["texto"]})
    return filas


# ------------------------------------------------------------------ anomalías
def anomalias(registros: list[dict]) -> list[dict]:
    """Ejecuciones que merecen una mirada: errores, planes de respaldo, cortes, citas, reintentos, latencia, inconsistencia."""
    filas = []

    def fila(r, tipo, detalle):
        filas.append({"escenario": r["escenario"], "variante": r["variante"], "repeticion": r["repeticion"],
                      "tipo": tipo, "detalle": detalle})

    for r in registros:
        e = r["evaluacion"]
        if e["error"]:
            error = next((t["error"] for t in r["turnos"] if t.get("error")), {}) or {}
            fila(r, "error", f"{error.get('tipo', '?')}: {error.get('mensaje', '')}".strip())
        metricas = [t["metricas"] for t in r["turnos"] if t.get("metricas")]
        if any((m.get("plan") or {}).get("respaldo") for m in metricas):
            fila(r, "plan de respaldo", "el planificador no devolvió un plan legible")
        if any((m.get("respuesta") or {}).get("cortada") for m in metricas):
            fila(r, "respuesta cortada", "se alcanzó el máximo de tokens de la respuesta")
        if e["citas_no_verificadas"]:
            fila(r, "citas no verificadas", f"{e['citas_no_verificadas']} cita(s) sin respaldo en los fragmentos")
        if r["totales"]["reintentos"]:
            fila(r, "reintentos", f"{r['totales']['reintentos']} reintento(s) por límite de tasa")
        if not e["plan_ok"] and not e["error"]:
            plan = ((r["turnos"][-1].get("metricas") or {}).get("plan") or {}).get("tipo", "sin plan")
            fila(r, "plan inesperado", f"el agente eligió '{plan}'")

    grupos: dict = {}
    for r in registros:
        grupos.setdefault((r["escenario"], r["variante"]), []).append(r)
    for (escenario, variante), grupo in sorted(grupos.items()):
        if len(grupo) < 2:
            continue
        latencias = [r["totales"]["latencia_ms"] for r in grupo if not r["evaluacion"]["error"]]
        if len(latencias) >= 2:
            mediana = percentil(latencias, 50)
            for r in grupo:
                lat = r["totales"]["latencia_ms"]
                if (not r["evaluacion"]["error"] and lat > FACTOR_LATENCIA_ANOMALA * mediana
                        and lat - mediana > PISO_LATENCIA_ANOMALA_MS):
                    fila(r, "latencia alta", f"{lat:,.0f} ms frente a una mediana de {mediana:,.0f} ms".replace(",", "."))
        if len({r["evaluacion"]["pasa"] for r in grupo}) > 1:
            filas.append({"escenario": escenario, "variante": variante, "repeticion": "-", "tipo": "resultado inconsistente",
                          "detalle": f"de {len(grupo)} repeticiones, {sum(r['evaluacion']['pasa'] for r in grupo)} pasan"})
    return sorted(filas, key=lambda f: (f["escenario"], f["variante"], str(f["repeticion"]), f["tipo"]))


# ------------------------------------------------------------------ comparación entre corridas
def _por_escenario(registros: list[dict]) -> dict:
    grupos: dict = {}
    for r in registros:
        grupos.setdefault(r["escenario"], []).append(r)
    return {k: (agregado(v), v[0].get("nombre", k)) for k, v in grupos.items()}


def _delta(antes, despues):
    return None if antes is None or despues is None else round(despues - antes, 1)


def comparar(antes: list[dict], despues: list[dict]) -> list[dict]:
    """Por escenario presente en ambas corridas: precisión, tokens y latencia antes y después, y su diferencia."""
    a, d = _por_escenario(antes), _por_escenario(despues)
    comunes = sorted(set(a) & set(d))
    filas = []

    def construir(nombre_fila, ag_a, ag_d, n_a, n_d, etiqueta):
        pa = None if ag_a.get("pasa") is None else round(ag_a["pasa"] * 100, 1)
        pd = None if ag_d.get("pasa") is None else round(ag_d["pasa"] * 100, 1)
        la = (ag_a.get("latencia_ms") or {}).get("p50")
        ld = (ag_d.get("latencia_ms") or {}).get("p50")
        return {"escenario": nombre_fila, "nombre": etiqueta, "ejecuciones_antes": n_a, "ejecuciones_despues": n_d,
                "pasa_antes_%": pa, "pasa_despues_%": pd, "delta_pasa": _delta(pa, pd),
                "tokens_antes": ag_a.get("tokens_medios"), "tokens_despues": ag_d.get("tokens_medios"),
                "delta_tokens": _delta(ag_a.get("tokens_medios"), ag_d.get("tokens_medios")),
                "latencia_p50_antes": _redondeado(la), "latencia_p50_despues": _redondeado(ld), "delta_latencia": _delta(la, ld)}

    for escenario in comunes:
        filas.append(construir(escenario, a[escenario][0], d[escenario][0], a[escenario][0]["ejecuciones"],
                               d[escenario][0]["ejecuciones"], a[escenario][1]))
    if comunes:
        ra = [r for r in antes if r["escenario"] in comunes]
        rd = [r for r in despues if r["escenario"] in comunes]
        filas.append(construir("TOTAL", agregado(ra), agregado(rd), len(ra), len(rd), "todos los escenarios en común"))
    return filas


# ------------------------------------------------------------------ carga y filtros
def listar_corridas(carpeta) -> list[str]:
    """Nombres de las corridas guardadas (sin los informes), de la más antigua a la más reciente."""
    carpeta = Path(carpeta)
    if not carpeta.exists():
        return []
    archivos = [p for p in carpeta.glob("*.jsonl")]
    return [p.stem for p in sorted(archivos, key=lambda p: (p.stat().st_mtime, p.name))]


def cargar_seleccion(carpeta, nombres: list[str], reevaluar: bool = True) -> list[dict]:
    """Une las corridas elegidas (si una ejecución se repite, manda la última) y las reevalúa con los criterios actuales."""
    rutas = [str(Path(carpeta) / f"{n}.jsonl") for n in nombres]
    registros, _ = cargar_corridas(rutas, reevaluar=reevaluar)
    return registros


def filtrar(registros: list[dict], familias=None, variantes=None, incluir_brechas: bool = True) -> list[dict]:
    """Filtra por familia, por tipo de variante y por si se incluyen los escenarios con brecha conocida."""
    return [r for r in registros
            if (familias is None or r.get("familia") in familias)
            and (variantes is None or r["variante"] in variantes)
            and (incluir_brechas or not r["evaluacion"]["brecha_conocida"])]
