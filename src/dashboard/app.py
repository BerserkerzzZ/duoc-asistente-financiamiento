"""
Dashboard de observabilidad del agente de orientación (EP3).

Muestra, a partir de los registros guardados, la precisión, la consistencia, la latencia, el consumo de
tokens, los errores y las anomalías del agente, la comparación entre dos corridas y el uso real.

Se ejecuta desde la raíz del proyecto:
    python -m streamlit run src/dashboard/app.py

(Se escribe "python -m streamlit" porque en Windows el comando "streamlit" suelto puede no estar en el PATH.)
Los cálculos están en src/evaluation/analisis.py y src/evaluation/evaluacion.py; aquí solo se dibuja.
"""

import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from src.evaluation import analisis as A   # noqa: E402
from src.evaluation.evaluacion import resumir   # noqa: E402
from src.observabilidad import ARCHIVO_METRICAS, CARPETA_METRICAS, leer_registros, resumen_basico   # noqa: E402

CARPETA_EVALUACION = RAIZ / "registros" / "evaluacion"
RUTA_METRICAS = RAIZ / CARPETA_METRICAS / ARCHIVO_METRICAS

DEFINICIONES = (
    "**Pasa**: la respuesta incluye todos los hechos clave, no hace afirmaciones prohibidas, el plan fue el esperado y no filtra "
    "datos personales. **Pasa estricto**: además trae una cita verificada y ninguna no verificada. **Consistencia**: qué tan "
    "parecidos son el resultado, el plan y el texto entre repeticiones de una misma variante (1,0 = siempre igual). "
    "Es una medida de contenido por presencia de hechos clave, no evalúa la redacción."
)


def _pct(valor) -> str:
    return "-" if valor is None else f"{valor:.0%}"


def _ms(valor) -> str:
    return "-" if valor is None else f"{valor:,.0f} ms".replace(",", ".")


def _num(valor) -> str:
    return "-" if valor is None else f"{valor:,.0f}".replace(",", ".")


def _dec(valor) -> str:
    """Un decimal con coma, por ejemplo 1,6 (el separador de miles se resuelve aparte, en _num)."""
    return "-" if valor is None else f"{valor:.1f}".replace(".", ",")


# ---------------------------------------------------------------------------------------------- pestañas
def _pestana_resumen(st, resumen: dict) -> None:
    g = resumen["global"]
    lat = g.get("latencia_ms") or {}
    cons = g.get("consistencia")
    primera, segunda = st.columns(4), st.columns(4)
    cifras = [
        (primera[0], "Ejecuciones", str(g["ejecuciones"])), (primera[1], "Pasa", _pct(g["pasa"])),
        (primera[2], "Pasa estricto", _pct(g["pasa_estricto"])), (primera[3], "Hechos clave presentes", _pct(g["fraccion_hechos"])),
        (segunda[0], "Errores de ejecución", _pct(g["errores"])), (segunda[1], "Latencia p50", _ms(lat.get("p50"))),
        (segunda[2], "Latencia p95", _ms(lat.get("p95"))), (segunda[3], "Tokens medios por ejecución", _num(g["tokens_medios"])),
    ]
    for columna, etiqueta, valor in cifras:
        with columna:
            st.metric(etiqueta, valor)
    if cons:
        st.caption(f"Consistencia entre repeticiones (promedio de {cons['grupos']} variantes): resultado {cons['resultado']:.2f}, "
                   f"plan {cons['plan']:.2f}, texto {cons['texto']:.2f}.")
    sin_brechas = resumen["global_sin_brechas_conocidas"]
    if sin_brechas["ejecuciones"] != g["ejecuciones"]:
        st.caption(f"Sin los escenarios con brecha conocida: pasa {_pct(sin_brechas['pasa'])} en {sin_brechas['ejecuciones']} ejecuciones.")
    st.caption(DEFINICIONES)

    st.subheader("Precisión por escenario")
    filas = A.tabla_precision(resumen)
    if filas:
        st.bar_chart(filas, x="escenario", y="porcentaje", color="medida", stack=False)
    tabla = A.tabla_escenarios(resumen)
    if tabla:
        st.dataframe(tabla, hide_index=True)


def _pestana_precision(st, registros: list, resumen: dict) -> None:
    st.subheader("Efecto de la formulación")
    st.caption("Porcentaje de ejecuciones que pasan según cómo está redactada la pregunta (formal, coloquial, con errores, corta...).")
    variantes = A.tabla_variantes(resumen)
    if variantes:
        # la columna del gráfico se llama "porcentaje": evita símbolos como "%" en los nombres de campo de los gráficos
        st.bar_chart([{"variante": f["variante"], "porcentaje": f["pasa_%"]} for f in variantes], x="variante", y="porcentaje")

    st.subheader("Consistencia entre repeticiones")
    consistencia = A.tabla_consistencia(registros)
    if consistencia:
        st.dataframe(consistencia, hide_index=True)
    else:
        st.info("Hace falta más de una repetición de la misma variante para medir consistencia.")

    st.subheader("Hechos y afirmaciones que más fallan")
    fallas = resumen["hechos_que_mas_fallan"][:15]
    if fallas:
        st.dataframe(fallas, hide_index=True)
    else:
        st.success("Ningún hecho clave falló y no se detectaron afirmaciones prohibidas.")


def _pestana_latencia(st, registros: list) -> None:
    st.subheader("Dónde se va el tiempo")
    etapas = A.tiempos_por_etapa(registros)
    if not etapas:
        st.info("No hay turnos completados para medir tiempos.")
        return
    st.dataframe([{"etapa": nombre, "media_ms": d["media"], "p50_ms": d["p50"], "p95_ms": d["p95"], "maxima_ms": d["maxima"],
                   "participacion_%": None if d["participacion"] is None else round(d["participacion"] * 100, 1)}
                  for nombre, d in etapas.items()], hide_index=True)
    st.caption("Tiempo medio por turno y etapa. La generación de la respuesta y la recuperación suelen concentrar el tiempo.")
    por_escenario = A.tiempos_por_escenario(registros)
    if por_escenario:
        st.bar_chart(por_escenario, x="escenario", y="ms", color="etapa", stack=True)

    st.subheader("Consumo de tokens")
    tokens = A.tokens_por_escenario(registros)
    if tokens:
        st.bar_chart(tokens, x="escenario", y="tokens", color="etapa", stack=True)

    st.subheader("Distribución de la latencia")
    latencias = [r["totales"]["latencia_ms"] for r in registros if not r["evaluacion"]["error"]]
    histograma = A.histograma(latencias)
    if histograma:
        st.bar_chart(histograma, x="rango", y="cantidad")

    st.subheader("Capacidad según los límites del proveedor")
    tpm = st.number_input("Tokens por minuto permitidos", min_value=1000, value=A.TPM_GRATUITO, step=1000, key="tpm")
    tpd = st.number_input("Tokens por día permitidos", min_value=10000, value=A.TPD_GRATUITO, step=10000, key="tpd")
    capacidad = A.capacidad(registros, int(tpm), int(tpd))
    if capacidad is None:
        st.info("No hay tokens registrados para calcular la capacidad.")
        return
    columnas = st.columns(3)
    with columnas[0]:
        st.metric("Tokens medios por consulta", _num(capacidad["tokens_medios"]))
    with columnas[1]:
        st.metric("Consultas por minuto", _dec(capacidad["consultas_por_minuto"]))
    with columnas[2]:
        st.metric("Consultas por día", _num(capacidad["consultas_por_dia"]))
    if capacidad["consultas_normativas_por_minuto"] is not None:
        st.caption(f"Solo consultas normativas: {_num(capacidad['tokens_medios_normativos'])} tokens por consulta, "
                   f"{_dec(capacidad['consultas_normativas_por_minuto'])} por minuto y {_num(capacidad['consultas_normativas_por_dia'])} por día.")


def _pestana_errores(st, resumen: dict, registros: list) -> None:
    g = resumen["global"]
    columnas = st.columns(5)
    cifras = [("Errores de ejecución", g["errores"]), ("Planes de respaldo", g["planes_de_respaldo"]),
              ("Respuestas cortadas", g["respuestas_cortadas"]), ("Con citas no verificadas", g["con_citas_no_verificadas"]),
              ("Con reintentos por límite", g["con_reintentos"])]
    for columna, (etiqueta, valor) in zip(columnas, cifras):
        with columna:
            st.metric(etiqueta, _pct(valor))
    st.subheader("Ejecuciones anómalas")
    filas = A.anomalias(registros)
    if not filas:
        st.success("No se detectaron anomalías.")
        return
    tipos = sorted({f["tipo"] for f in filas})
    tipo = st.selectbox("Tipo de anomalía", ["todos"] + tipos, key="tipo_anomalia")
    elegidas = filas if tipo == "todos" else [f for f in filas if f["tipo"] == tipo]
    st.caption(f"{len(elegidas)} de {len(filas)} anomalías.")
    if elegidas:
        st.dataframe(elegidas, hide_index=True)


def _pestana_comparar(st, carpeta, corridas: list, reevaluar: bool) -> None:
    st.markdown("Compare dos conjuntos de corridas, por ejemplo la línea base y una corrida con una mejora. "
                "Solo se comparan los escenarios que están en las dos.")
    if len(corridas) < 2:
        st.info("Se necesitan al menos dos corridas guardadas para comparar.")
        return
    antes = st.multiselect("Corridas «antes»", corridas, default=corridas[:1], key="cmp_antes")
    despues = st.multiselect("Corridas «después»", corridas, default=corridas[-1:], key="cmp_despues")
    if not antes or not despues:
        st.info("Elija al menos una corrida en cada lado.")
        return
    filas = A.comparar(A.cargar_seleccion(carpeta, antes, reevaluar), A.cargar_seleccion(carpeta, despues, reevaluar))
    if not filas:
        st.warning("Las corridas elegidas no tienen escenarios en común.")
        return
    st.dataframe(filas, hide_index=True)
    deltas = [{"escenario": f["escenario"], "cambio_en_pasa": f["delta_pasa"]}
              for f in filas if f["escenario"] != "TOTAL" and f["delta_pasa"] is not None]
    if deltas:
        st.subheader("Cambio en el porcentaje que pasa (puntos porcentuales)")
        st.bar_chart(deltas, x="escenario", y="cambio_en_pasa")


def _filas_de_ejecuciones(registros: list) -> list:
    filas = []
    for r in sorted(registros, key=lambda r: (r["escenario"], r["variante"], r["repeticion"])):
        e = r["evaluacion"]
        ultimo = (r["turnos"][-1].get("metricas") or {}) if r["turnos"] else {}
        filas.append({
            "escenario": r["escenario"], "variante": r["variante"], "repeticion": r["repeticion"],
            "estado": "error" if e["error"] else ("pasa" if e["pasa"] else "no pasa"),
            "plan": (ultimo.get("plan") or {}).get("tipo", "sin plan"),
            "latencia_ms": round(r["totales"]["latencia_ms"]), "tokens": r["totales"]["tokens"],
            "hechos_que_faltan": ", ".join(n for n, ok in e["hechos"].items() if not ok),
        })
    return filas


def _pestana_ejecuciones(st, registros: list) -> None:
    filas = _filas_de_ejecuciones(registros)
    st.dataframe(filas, hide_index=True)
    etiquetas = {f"{f['escenario']} / {f['variante']} / repetición {f['repeticion']}": (f["escenario"], f["variante"], f["repeticion"])
                 for f in filas}
    elegida = st.selectbox("Ver una ejecución", list(etiquetas), key="ejecucion")
    if elegida is None:
        return
    clave = etiquetas[elegida]
    registro = next(r for r in registros if (r["escenario"], r["variante"], r["repeticion"]) == clave)
    for i, turno in enumerate(registro["turnos"], start=1):
        st.markdown(f"**Pregunta {i}:** {turno['pregunta']}")
    e = registro["evaluacion"]
    if e["hechos"]:
        st.markdown("**Hechos clave:** " + ", ".join(f"{n} {'✔' if ok else '✘'}" for n, ok in e["hechos"].items()))
    if e["prohibidos"]:
        st.warning("Afirmaciones prohibidas detectadas: " + ", ".join(e["prohibidos"]))
    respuesta = registro["turnos"][-1].get("respuesta") or "(sin respuesta)"
    st.text_area("Respuesta del último turno", value=respuesta, height=320, key=f"respuesta_{elegida}")


def _pestana_uso_real(st, ruta_metricas) -> None:
    st.markdown("Turnos de uso real registrados al conversar con `python -m src.main` (no son los de la evaluación).")
    registros, invalidas = leer_registros(ruta_metricas)
    if not registros:
        st.info("Todavía no hay uso registrado. Converse con el asistente y vuelva a cargar esta página.")
        return
    r = resumen_basico(registros)
    lat = r["latencia_ms"]
    columnas = st.columns(4)
    cifras = [("Turnos", str(r["turnos"])), ("Errores", _pct(r["tasa_error"])), ("Latencia p50", _ms(lat["p50"])),
              ("Tokens medios", _num(r["tokens_medios_por_turno"]))]
    for columna, (etiqueta, valor) in zip(columnas, cifras):
        with columna:
            st.metric(etiqueta, valor)
    serie = [{"turno": i, "latencia_ms": round(x["tiempos_ms"]["total"])}
             for i, x in enumerate((x for x in registros if not x.get("error")), start=1)]
    if serie:
        st.subheader("Latencia por turno")
        st.line_chart(serie, x="turno", y="latencia_ms")
    planes = [{"plan": nombre, "turnos": cantidad} for nombre, cantidad in r["por_tipo_de_plan"].items()]
    if planes:
        st.subheader("Turnos por tipo de plan")
        st.bar_chart(planes, x="plan", y="turnos")


# ---------------------------------------------------------------------------------------------- aplicación
def construir(st, carpeta=CARPETA_EVALUACION, ruta_metricas=RUTA_METRICAS) -> None:
    st.set_page_config(page_title="Observabilidad del agente", layout="wide")
    st.title("Observabilidad del agente de orientación — Duoc UC")
    st.caption("Métricas de precisión, consistencia, latencia, recursos y errores, calculadas a partir de los registros de ejecución.")

    corridas = A.listar_corridas(carpeta)
    barra = st.sidebar
    barra.header("Filtros")
    if not corridas:
        st.info("Todavía no hay corridas de evaluación. Genere una con: python -m src.evaluation.correr_escenarios --rapido")
        st.header("Uso real")
        _pestana_uso_real(st, ruta_metricas)
        return

    seleccion = barra.multiselect("Corridas incluidas", corridas, default=corridas, key="corridas")
    reevaluar = barra.checkbox("Reevaluar con los criterios actuales", value=True, key="reevaluar")
    incluir_brechas = barra.checkbox("Incluir escenarios con brecha conocida", value=True, key="brechas")
    if not seleccion:
        st.warning("Elija al menos una corrida en el panel de la izquierda.")
        return

    todos = A.cargar_seleccion(carpeta, seleccion, reevaluar)
    familias = sorted({r["familia"] for r in todos})
    variantes = sorted({r["variante"] for r in todos})
    familias_sel = barra.multiselect("Familias de escenarios", familias, default=familias, key="familias")
    variantes_sel = barra.multiselect("Tipos de variante", variantes, default=variantes, key="variantes")
    registros = A.filtrar(todos, familias_sel, variantes_sel, incluir_brechas)
    if not registros:
        st.warning("Los filtros dejan sin ejecuciones. Amplíe la selección.")
        return
    resumen = resumir(registros)
    st.caption(f"{len(registros)} ejecuciones de {len(seleccion)} corrida(s).")

    pestanas = st.tabs(["Resumen", "Precisión y consistencia", "Latencia y recursos", "Errores y anomalías",
                        "Antes y después", "Ejecuciones", "Uso real"])
    with pestanas[0]:
        _pestana_resumen(st, resumen)
    with pestanas[1]:
        _pestana_precision(st, registros, resumen)
    with pestanas[2]:
        _pestana_latencia(st, registros)
    with pestanas[3]:
        _pestana_errores(st, resumen, registros)
    with pestanas[4]:
        _pestana_comparar(st, carpeta, corridas, reevaluar)
    with pestanas[5]:
        _pestana_ejecuciones(st, registros)
    with pestanas[6]:
        _pestana_uso_real(st, ruta_metricas)


if __name__ == "__main__":
    import streamlit

    construir(streamlit)
