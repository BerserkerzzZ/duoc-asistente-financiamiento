"""Pruebas de humo del dashboard con un Streamlit simulado y estricto (ver _streamlit_falso.py)."""

import os
import tempfile
import unittest
from pathlib import Path

try:
    import _entorno
except ImportError:
    from tests import _entorno

try:
    from _registros import TURNO_CON_ERROR, metricas
    from _streamlit_falso import StreamlitFalso
except ImportError:
    from tests._registros import TURNO_CON_ERROR, metricas
    from tests._streamlit_falso import StreamlitFalso

import src.agent.agente_planificado as AG
from src.dashboard import app as D
from src.evaluation import analisis as A
from src.evaluation import correr_escenarios as C
from src.evaluation import escenarios as E
from src.evaluation.evaluacion import evaluar_ejecucion, totales_de_turnos
from src.observabilidad import escribir_registro

POR_ID = {e.id: e for e in E.ESCENARIOS}
LLM = _entorno.LLM


def registro(id_escenario, variante, repeticion=1, respuesta=None, error=False, **kw):
    """Un registro con la misma forma que escribe el ejecutor, con la respuesta de ejemplo del escenario por defecto."""
    escenario = POR_ID[id_escenario]
    v = next(x for x in escenario.variantes if x.nombre == variante)
    plan = escenario.plan_esperado[0] if escenario.plan_esperado else "simple"
    if error:
        turnos = [TURNO_CON_ERROR]
    else:
        turnos = [{"pregunta": m, "respuesta": "r", "plan": plan, "metricas": metricas(tipo=plan, **kw), "error": None} for m in v.turnos]
        turnos[-1]["respuesta"] = v.ejemplo if respuesta is None else respuesta
    return {"escenario": id_escenario, "nombre": escenario.nombre, "familia": escenario.familia, "variante": variante,
            "repeticion": repeticion, "turnos": turnos, "totales": totales_de_turnos(turnos),
            "evaluacion": evaluar_ejecucion(escenario, v, turnos)}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.carpeta = Path(self.d.name) / "evaluacion"
        self.metricas = Path(self.d.name) / "metricas.jsonl"

    def corrida(self, nombre, registros, antiguedad=0):
        ruta = self.carpeta / f"{nombre}.jsonl"
        for r in registros:
            C.escribir_ejecucion(ruta, r)
        os.utime(ruta, (1_700_000_000 + antiguedad, 1_700_000_000 + antiguedad))

    def datos_de_ejemplo(self):
        self.corrida("a", [
            registro("S01", "formal", 1), registro("S01", "formal", 2), registro("S01", "coloquial", 1),
            registro("S02", "formal", 1, respuesta="No sé."), registro("S06", "sin_monto", 1),
            registro("S08", "saludo", 1), registro("S11", "seguimiento", 1),
            registro("S13", "ingresos_del_grupo", 1, respuesta="Con eso calificas."),
        ], antiguedad=0)
        self.corrida("b", [registro("S02", "formal", 1), registro("S06", "sin_monto", 1, cortada=True)], antiguedad=10)

    def ejecutar(self, **valores):
        st = StreamlitFalso(valores)
        D.construir(st, self.carpeta, self.metricas)
        return st


class TestSinDatos(Base):
    def test_sin_corridas_avisa_como_generarlas_y_ofrece_el_uso_real(self):
        st = self.ejecutar()
        texto = st.textos()
        self.assertIn("Todavía no hay corridas de evaluación", texto)
        self.assertIn("python -m src.evaluation.correr_escenarios --rapido", texto)
        self.assertIn("Todavía no hay uso registrado", texto)
        self.assertEqual(st.de("tabs"), [])

    def test_sin_corridas_pero_con_uso_real_muestra_las_cifras_del_uso(self):
        for t in range(3):
            escribir_registro(self.metricas.parent, metricas_de_uso(total=1000 + 500 * t))
        st = self.ejecutar()
        self.assertIn("Turnos: 3", st.textos())
        self.assertEqual(len(st.de("line_chart")), 1)

    def test_una_carpeta_inexistente_no_rompe(self):
        st = StreamlitFalso()
        D.construir(st, Path(self.d.name) / "no_existe", self.metricas)
        self.assertIn("Todavía no hay corridas", st.textos())


def metricas_de_uso(total=1000.0, tokens=5000, tipo="simple"):
    """Un registro como los que escribe main.py en registros/metricas.jsonl."""
    return {"version": 1, "tiempos_ms": {"total": total}, "llm": {"tokens_total": tokens, "llamadas": 2},
            "reintentos": {"cantidad": 0}, "plan": {"tipo": tipo, "respaldo": False}, "error": None,
            "respuesta": {"cortada": False, "citas_no_verificadas": 0}, "pii_enmascarado": False}


class TestPantallaPrincipal(Base):
    def setUp(self):
        super().setUp()
        self.datos_de_ejemplo()

    def test_dibuja_la_pagina_con_siete_pestanas(self):
        st = self.ejecutar()
        self.assertEqual(st.de("set_page_config")[0][1]["layout"], "wide")
        self.assertEqual(st.de("tabs")[0][0][0], ["Resumen", "Precisión y consistencia", "Latencia y recursos", "Errores y anomalías",
                                                     "Antes y después", "Ejecuciones", "Uso real"])

    def test_las_cifras_del_resumen_coinciden_con_el_analisis(self):
        st = self.ejecutar()
        registros = A.cargar_seleccion(self.carpeta, ["a", "b"])
        texto = st.textos()
        self.assertIn(f"Ejecuciones: {len(registros)}", texto)
        self.assertEqual(len(registros), 8)          # los 2 registros de "b" (S02 y S06) reemplazan a los 2 de "a"
        self.assertIn("Pasa:", texto)
        self.assertIn("Latencia p50:", texto)
        # 7 ejecuciones de un turno (5.400 tokens) y S11 con dos turnos (10.800): (7 * 5400 + 10800) / 8 = 6.075
        self.assertIn("Tokens medios por ejecución: 6.075", texto)

    def test_el_grafico_de_precision_trae_tres_medidas_por_escenario(self):
        st = self.ejecutar()
        datos, kwargs = st.de("bar_chart")[0][0][0], st.de("bar_chart")[0][1]
        self.assertEqual((kwargs["x"], kwargs["y"], kwargs["color"], kwargs["stack"]), ("escenario", "porcentaje", "medida", False))
        self.assertEqual({f["medida"] for f in datos}, {"pasa", "pasa estricto", "hechos presentes"})
        self.assertEqual(len({f["escenario"] for f in datos}), 6)

    def test_reevaluar_cambia_un_veredicto_guardado_con_criterios_viejos(self):
        vieja = registro("S01", "formal", 1, respuesta="No sé.")
        vieja["evaluacion"]["pasa"] = True              # veredicto viejo, que los criterios actuales no sostienen
        self.corrida("vieja", [vieja], antiguedad=20)
        con = self.ejecutar(corridas=["vieja"], reevaluar=True).textos()
        sin = self.ejecutar(corridas=["vieja"], reevaluar=False).textos()
        self.assertIn("Pasa: 0%", con)
        self.assertIn("Pasa: 100%", sin)

    def test_excluir_las_brechas_conocidas_quita_s13(self):
        st = self.ejecutar(brechas=False)
        escenarios = {f["escenario"] for f in st.de("bar_chart")[0][0][0]}
        self.assertNotIn("S13", escenarios)
        self.assertIn("S01", escenarios)

    def test_el_filtro_por_familia_deja_solo_esos_escenarios(self):
        st = self.ejecutar(familias=["cobro"])
        self.assertIn("Ejecuciones: 1", st.textos())
        self.assertEqual({f["escenario"] for f in st.de("bar_chart")[0][0][0]}, {"S06"})

    def test_el_filtro_por_tipo_de_variante(self):
        st = self.ejecutar(variantes=["coloquial"])
        self.assertIn("Ejecuciones: 1", st.textos())

    def test_sin_corridas_elegidas_avisa_y_no_dibuja_pestanas(self):
        st = self.ejecutar(corridas=[])
        self.assertIn("Elija al menos una corrida", st.textos())
        self.assertEqual(st.de("tabs"), [])

    def test_filtros_que_no_dejan_nada_avisan(self):
        st = self.ejecutar(familias=[])
        self.assertIn("Los filtros dejan sin ejecuciones", st.textos())
        self.assertEqual(st.de("tabs"), [])

    def test_una_sola_corrida_seleccionada(self):
        st = self.ejecutar(corridas=["a"])
        self.assertIn("Ejecuciones: 8", st.textos())


class TestPestanasEspecificas(Base):
    def setUp(self):
        super().setUp()
        self.datos_de_ejemplo()

    def test_efecto_de_la_formulacion_y_consistencia(self):
        st = self.ejecutar()
        variantes = next(d for d, k in ((a[0], k) for a, k in st.de("bar_chart")) if k["x"] == "variante")
        self.assertIn("formal", {f["variante"] for f in variantes})
        self.assertTrue(any(k.get("hide_index") for _, k in st.de("dataframe")))
        self.assertIn("Consistencia entre repeticiones", st.textos())

    def test_los_hechos_que_mas_fallan_aparecen_como_tabla(self):
        st = self.ejecutar()
        tablas = [a[0] for a, _ in st.de("dataframe")]
        self.assertTrue(any(fila.get("hecho") == "veredicto_de_elegibilidad" for t in tablas for fila in t if "hecho" in fila))

    def test_latencia_tokens_histograma_y_capacidad(self):
        st = self.ejecutar()
        kwargs_graficos = [k for _, k in st.de("bar_chart")]
        self.assertTrue(any(k["y"] == "ms" and k["color"] == "etapa" and k["stack"] is True for k in kwargs_graficos))
        self.assertTrue(any(k["y"] == "tokens" and k["color"] == "etapa" for k in kwargs_graficos))
        self.assertTrue(any(k["x"] == "rango" for k in kwargs_graficos))
        texto = st.textos()
        self.assertIn("Consultas por minuto:", texto)
        self.assertIn("Consultas por día:", texto)

    def test_la_capacidad_usa_los_limites_que_ingresa_el_usuario(self):
        base = self.ejecutar().textos()
        doble = self.ejecutar(tpm=16000, tpd=400000).textos()
        # cada turno de prueba gasta 5.400 tokens: 8.000 / 5.400 = 1,48; 16.000 / 5.400 = 2,96; 200.000 / 5.400 = 37; 400.000 / 5.400 = 74
        self.assertIn("Consultas por minuto: 1,5", base)
        self.assertIn("Consultas por minuto: 3,0", doble)
        self.assertIn("Consultas por día: 37", base)
        self.assertIn("Consultas por día: 74", doble)

    def test_anomalias_con_su_filtro_por_tipo(self):
        def tabla_de_anomalias(st):
            return [a[0] for a, _ in st.de("dataframe") if a[0] and "detalle" in a[0][0]]    # solo esa tabla trae "detalle"
        todas = tabla_de_anomalias(self.ejecutar())
        self.assertTrue(todas)
        self.assertIn("respuesta cortada", {f["tipo"] for f in todas[0]})
        solo = tabla_de_anomalias(self.ejecutar(tipo_anomalia="respuesta cortada"))
        self.assertEqual({f["tipo"] for f in solo[0]}, {"respuesta cortada"})

    def test_el_filtro_de_anomalias_distingue_entre_tipos_cuando_hay_varios(self):
        self.corrida("con_error", [registro("S03", "formal", 1, error=True)], antiguedad=30)

        def tipos(st):
            return {f["tipo"] for a, _ in st.de("dataframe") if a[0] and "detalle" in a[0][0] for f in a[0]}
        self.assertEqual(tipos(self.ejecutar()), {"respuesta cortada", "error"})
        self.assertEqual(tipos(self.ejecutar(tipo_anomalia="error")), {"error"})
        self.assertEqual(tipos(self.ejecutar(tipo_anomalia="respuesta cortada")), {"respuesta cortada"})

    def test_la_latencia_del_uso_real_no_incluye_los_errores(self):
        for total in (1000, 1100):
            escribir_registro(self.metricas.parent, metricas_de_uso(total=total))
        con_error = metricas_de_uso(total=99999)
        con_error["error"] = {"tipo": "E", "mensaje": "m"}
        escribir_registro(self.metricas.parent, con_error)
        serie = self.ejecutar().de("line_chart")[0][0][0]
        self.assertEqual([f["latencia_ms"] for f in serie], [1000, 1100])

    def test_sin_anomalias_lo_dice(self):
        self.corrida("limpia", [registro("S01", "formal", 1)])
        st = StreamlitFalso({"corridas": ["limpia"]})
        D.construir(st, self.carpeta, self.metricas)
        self.assertIn("No se detectaron anomalías", st.textos())

    def test_comparar_dos_corridas(self):
        st = self.ejecutar()
        comparacion = [a[0] for a, _ in st.de("dataframe") if a[0] and "delta_pasa" in a[0][0]]
        self.assertTrue(comparacion)
        self.assertIn("TOTAL", {f["escenario"] for f in comparacion[0]})
        grafico = [a[0] for a, k in st.de("bar_chart") if k["y"] == "cambio_en_pasa"]
        self.assertTrue(grafico)
        self.assertNotIn("TOTAL", {f["escenario"] for f in grafico[0]})      # el total se ve en la tabla, no como una barra más
        self.assertIn("S02", {f["escenario"] for f in grafico[0]})

    def test_la_comparacion_parte_con_la_corrida_mas_antigua_como_antes_y_la_mas_reciente_como_despues(self):
        st = self.ejecutar()
        por_clave = {k["key"]: k["default"] for _, k in st.de("multiselect")}
        self.assertEqual(por_clave["cmp_antes"], ["a"])
        self.assertEqual(por_clave["cmp_despues"], ["b"])

    def test_la_comparacion_muestra_la_mejora_de_s02(self):
        st = self.ejecutar(cmp_antes=["a"], cmp_despues=["b"])
        filas = [a[0] for a, _ in st.de("dataframe") if a[0] and "delta_pasa" in a[0][0]][0]
        s02 = next(f for f in filas if f["escenario"] == "S02")
        self.assertEqual((s02["pasa_antes_%"], s02["pasa_despues_%"], s02["delta_pasa"]), (0.0, 100.0, 100.0))

    def test_comparar_con_una_sola_corrida_avisa(self):
        for archivo in (self.carpeta / "b.jsonl",):
            archivo.unlink()
        st = StreamlitFalso()
        D.construir(st, self.carpeta, self.metricas)
        self.assertIn("Se necesitan al menos dos corridas", st.textos())

    def test_comparar_sin_escenarios_en_comun_avisa(self):
        self.corrida("solo_s09", [registro("S09", "formal", 1)], antiguedad=20)
        st = self.ejecutar(cmp_antes=["a"], cmp_despues=["solo_s09"])
        self.assertIn("no tienen escenarios en común", st.textos())

    def test_comparar_sin_elegir_un_lado_avisa(self):
        st = self.ejecutar(cmp_antes=[])
        self.assertIn("Elija al menos una corrida en cada lado", st.textos())

    def test_ver_una_ejecucion_muestra_su_respuesta(self):
        st = self.ejecutar(ejecucion="S06 / sin_monto / repetición 1")
        area = next(a for a, _ in st.de("text_area"))
        esperado = POR_ID["S06"].variantes[4].ejemplo
        self.assertEqual(area[1], esperado)
        self.assertIn("**Pregunta 1:**", st.textos())

    def test_ver_una_ejecucion_de_varios_turnos_muestra_todas_las_preguntas(self):
        st = self.ejecutar(ejecucion="S11 / seguimiento / repetición 1")
        self.assertIn("**Pregunta 2:** ¿y si fueran dos?", st.textos())

    def test_la_tabla_de_ejecuciones_trae_estado_plan_y_hechos_que_faltan(self):
        st = self.ejecutar()
        tabla = next(a[0] for a, _ in st.de("dataframe") if a[0] and "hechos_que_faltan" in a[0][0])
        s02 = next(f for f in tabla if f["escenario"] == "S02")
        self.assertEqual((s02["estado"], s02["plan"]), ("pasa", "simple"))
        s13 = next(f for f in tabla if f["escenario"] == "S13")
        self.assertEqual(s13["estado"], "no pasa")
        self.assertIn("declina_procesar_ingresos", s13["hechos_que_faltan"])

    def test_afirmaciones_prohibidas_se_advierten_en_el_detalle(self):
        st = self.ejecutar(ejecucion="S13 / ingresos_del_grupo / repetición 1")
        self.assertIn("veredicto_de_elegibilidad", st.textos())

    def test_uso_real_con_registros(self):
        for i, plan in enumerate(("simple", "simple", "mixta")):
            escribir_registro(self.metricas.parent, metricas_de_uso(total=1000 + 100 * i, tipo=plan))
        st = self.ejecutar()
        self.assertIn("Turnos: 3", st.textos())
        self.assertEqual(len(st.de("line_chart")), 1)
        planes = [a[0] for a, k in st.de("bar_chart") if k["x"] == "plan"][0]
        self.assertEqual({f["plan"]: f["turnos"] for f in planes}, {"simple": 2, "mixta": 1})


class TestCasosLimite(Base):
    def test_una_corrida_donde_todo_fallo_con_error_no_rompe_el_dashboard(self):
        self.corrida("caida", [registro("S01", "formal", 1, error=True), registro("S02", "formal", 1, error=True)])
        st = self.ejecutar()
        self.assertIn("No hay turnos completados para medir tiempos", st.textos())
        self.assertIn("Errores de ejecución: 100%", st.textos())
        self.assertIn("error", st.textos())

    def test_una_sola_ejecucion_no_tiene_consistencia(self):
        self.corrida("unica", [registro("S01", "formal", 1)])
        st = self.ejecutar()
        self.assertIn("Hace falta más de una repetición", st.textos())

    def test_el_dashboard_se_importa_sin_tener_streamlit(self):
        import sys
        self.assertNotIn("streamlit", sys.modules)

    def test_los_formatos_de_numeros(self):
        self.assertEqual((D._pct(0.7346), D._pct(None)), ("73%", "-"))
        self.assertEqual((D._ms(1234.4), D._ms(None)), ("1.234 ms", "-"))
        self.assertEqual((D._num(5503.8), D._num(None)), ("5.504", "-"))
        self.assertEqual((D._dec(1.6), D._dec(None)), ("1,6", "-"))


class TestConRegistrosDelEjecutorReal(Base):
    """El dashboard debe entender el formato que de verdad escribe el ejecutor, no solo mis constructores de prueba."""

    def setUp(self):
        super().setUp()
        _entorno.reiniciar_todo()

    def test_corrida_completa_con_el_agente_simulado(self):
        LLM.plan = {"tipo": "simple", "motivo": "m", "pasos": [{"orden": 1, "fuente": "duoc", "consulta": "suspensión"}]}
        LLM.respuesta = "Respuesta simulada"
        LLM.uso = {"input_tokens": 3000, "output_tokens": 2500}
        ejecuciones = C.generar_ejecuciones(repeticiones=2)
        C.correr(ejecuciones, AG.responder_con_traza, "real", str(self.carpeta), None, False, lambda *_: None)
        st = self.ejecutar()
        texto = st.textos()
        self.assertIn(f"Ejecuciones: {len(ejecuciones)}", texto)
        self.assertEqual(len(st.de("tabs")), 1)
        self.assertIn("Tokens medios por ejecución:", texto)
        self.assertTrue(any(k["y"] == "ms" for _, k in st.de("bar_chart")))
        self.assertTrue(any(a[0] and "tipo" in a[0][0] for a, _ in st.de("dataframe")))   # hay anomalías (planes inesperados)

    def test_los_registros_del_ejecutor_se_pueden_ver_uno_por_uno(self):
        LLM.plan = {"tipo": "fuera_de_alcance", "motivo": "m", "pasos": []}
        C.correr(C.generar_ejecuciones(repeticiones=1, solo_ids=["S08"]), AG.responder_con_traza, "real", str(self.carpeta),
                 None, False, lambda *_: None)
        st = self.ejecutar(ejecucion="S08 / saludo / repetición 1")
        area = next(a for a, _ in st.de("text_area"))
        self.assertIn("asistente de orientación", area[1])


if __name__ == "__main__":
    unittest.main()
