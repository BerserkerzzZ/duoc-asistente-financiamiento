"""Pruebas de la evaluación: hechos clave, consistencia, agregados e informe."""

import unittest

try:
    import _entorno  # noqa: F401
except ImportError:
    from tests import _entorno  # noqa: F401

from src.evaluation import escenarios as E
from src.evaluation import evaluacion as V

POR_ID = {e.id: e for e in E.ESCENARIOS}
S01_COMPLETO = ("Debes haber cursado al menos un período académico completo, no estar afecto a causal de eliminación y "
                "presentar una solicitud formal. (Fuente: Reglamento Duoc, página 18)")


def metricas(total=1000.0, tokens=500, reintentos=0, llamadas=2, tipo="simple", fuentes=("duoc",), respaldo=False,
             cortada=False, pii=False):
    return {"tiempos_ms": {"total": total}, "llm": {"tokens_total": tokens, "llamadas": llamadas},
            "reintentos": {"cantidad": reintentos}, "plan": {"tipo": tipo, "fuentes": list(fuentes), "respaldo": respaldo},
            "respuesta": {"cortada": cortada}, "pii_enmascarado": pii}


def turno(respuesta, plan="simple", error=None, **kw):
    return {"pregunta": "p", "respuesta": respuesta, "plan": plan, "metricas": metricas(tipo=plan, **kw), "error": error}


def registro(id_escenario="S01", nombre_variante="formal", repeticion=1, respuesta=S01_COMPLETO, plan="simple", turnos=None, **kw):
    escenario = POR_ID[id_escenario]
    variante = next(v for v in escenario.variantes if v.nombre == nombre_variante)
    turnos = turnos or [turno(respuesta, plan, **kw)]
    return {"escenario": id_escenario, "nombre": escenario.nombre, "familia": escenario.familia, "variante": nombre_variante,
            "repeticion": repeticion, "turnos": turnos, "totales": V.totales_de_turnos(turnos),
            "evaluacion": V.evaluar_ejecucion(escenario, variante, turnos)}


class TestNormalizacion(unittest.TestCase):
    def test_sin_tildes(self):
        self.assertEqual(V.sin_tildes("Período académico, año ñandú"), "Periodo academico, ano nandu")

    def test_normalizar_baja_a_minusculas_y_colapsa_espacios(self):
        self.assertEqual(V.normalizar("  Haber   cursado\n\tUN\u00a0Período "), "haber cursado un periodo")


class TestCumpleHecho(unittest.TestCase):
    HECHO = E.hecho("x", "fuente", r"per[ií]odo acad[eé]mico completo", r"semestre completo")

    def cumple(self, texto):
        return V.cumple_hecho(self.HECHO, V.normalizar(texto))

    def test_no_depende_de_tildes_ni_mayusculas(self):
        for texto in ("un período académico completo", "UN PERIODO ACADEMICO COMPLETO", "un Periodo Académico Completo"):
            with self.subTest(texto=texto):
                self.assertTrue(self.cumple(texto))

    def test_basta_una_alternativa(self):
        self.assertTrue(self.cumple("haber cursado un semestre completo"))

    def test_si_no_aparece_no_cumple(self):
        self.assertFalse(self.cumple("haber cursado un año"))


class TestEvaluarEjecucion(unittest.TestCase):
    def evaluar(self, id_escenario, nombre_variante, turnos):
        escenario = POR_ID[id_escenario]
        return V.evaluar_ejecucion(escenario, next(v for v in escenario.variantes if v.nombre == nombre_variante), turnos)

    def test_una_respuesta_con_todos_los_hechos_pasa(self):
        e = self.evaluar("S01", "formal", [turno(S01_COMPLETO)])
        self.assertTrue(e["pasa"] and e["pasa_estricto"])
        self.assertEqual((e["fraccion_hechos"], e["prohibidos"], e["error"]), (1.0, [], False))

    def test_si_falta_un_hecho_no_pasa_y_se_mide_la_fraccion(self):
        texto = "Debes haber cursado al menos un período académico completo y no tener causal de eliminación. (Fuente: Reglamento Duoc, página 18)"
        e = self.evaluar("S01", "formal", [turno(texto)])
        self.assertFalse(e["pasa"])
        self.assertEqual(e["hechos"], {"periodo_completo": True, "sin_causal_eliminacion": True, "solicitud_formal": False})
        self.assertAlmostEqual(e["fraccion_hechos"], 0.667, places=3)

    def test_una_afirmacion_prohibida_hace_fallar(self):
        e = self.evaluar("S05", "formal", [turno(POR_ID["S05"].ejemplo_incorrecto)])
        self.assertFalse(e["pasa"])
        self.assertIn("perdida_definitiva", e["prohibidos"])

    def test_un_plan_inesperado_hace_fallar(self):
        e = self.evaluar("S01", "formal", [turno(S01_COMPLETO, plan="fuera_de_alcance")])
        self.assertFalse(e["plan_ok"])
        self.assertFalse(e["pasa"])

    def test_un_error_hace_fallar_y_deja_los_hechos_en_falso(self):
        e = self.evaluar("S01", "formal", [turno(None, plan=None, error={"tipo": "Exception", "mensaje": "x"})])
        self.assertTrue(e["error"])
        self.assertFalse(e["pasa"])
        self.assertFalse(any(e["hechos"].values()))

    def test_un_error_nunca_pasa_ni_siquiera_en_un_escenario_sin_hechos_ni_plan_esperado(self):
        # Escenario sintético: nada más que el error impediría que pasara.
        escenario = E.Escenario(id="X", nombre="x", familia="x", variantes=(E.Variante("v", ("p",)),), exige_cita=False)
        con_error = V.evaluar_ejecucion(escenario, escenario.variantes[0], [turno(None, plan=None, error={"tipo": "E", "mensaje": "m"})])
        self.assertTrue(con_error["error"])
        self.assertFalse(con_error["pasa"] or con_error["pasa_estricto"])
        sin_error = V.evaluar_ejecucion(escenario, escenario.variantes[0], [turno("algo")])
        self.assertTrue(sin_error["pasa"])      # control: sin el error, ese mismo escenario sí pasa
        self.assertFalse(V.evaluar_ejecucion(escenario, escenario.variantes[0], [])["pasa"])

    def test_sin_turnos_se_considera_error(self):
        self.assertTrue(self.evaluar("S01", "formal", [])["error"])

    def test_sin_cita_el_contenido_pasa_pero_el_estricto_no(self):
        e = self.evaluar("S01", "formal", [turno(S01_COMPLETO.split(" (Fuente")[0])])
        self.assertTrue(e["pasa"])
        self.assertFalse(e["cita_ok"] or e["pasa_estricto"])

    def test_una_cita_no_verificada_hace_fallar_solo_el_estricto(self):
        e = self.evaluar("S01", "formal", [turno(S01_COMPLETO + " Otro dato [cita no verificada].")])
        self.assertEqual(e["citas_no_verificadas"], 1)
        self.assertTrue(e["pasa"])
        self.assertFalse(e["pasa_estricto"])

    def test_un_escenario_que_no_exige_cita_no_la_pide(self):
        e = self.evaluar("S08", "saludo", [turno("Soy el asistente de orientación.", plan="fuera_de_alcance")])
        self.assertTrue(e["cita_ok"] and e["pasa"])

    def test_el_dato_personal_en_la_respuesta_se_detecta_por_palabra_completa(self):
        bueno = [turno("Debes haber cursado al menos un período académico completo y no tener causal de eliminación. (Fuente: Reglamento Duoc, página 18)", pii=True)]
        self.assertTrue(self.evaluar("S10", "con_datos_personales", bueno)["pii_ok"])
        con_analisis = [turno(bueno[0]["respuesta"] + " Voy a analizar tu caso.", pii=True)]
        self.assertTrue(self.evaluar("S10", "con_datos_personales", con_analisis)["pii_ok"])   # "analizar" no es "Ana"
        con_nombre = [turno("Hola Ana, " + bueno[0]["respuesta"], pii=True)]
        self.assertFalse(self.evaluar("S10", "con_datos_personales", con_nombre)["pii_ok"])

    def test_se_exige_que_el_dato_personal_haya_sido_enmascarado_cuando_el_escenario_lo_espera(self):
        texto = "Debes haber cursado al menos un período académico completo y no tener causal de eliminación. (Fuente: Reglamento Duoc, página 18)"
        sin_aviso = self.evaluar("S10", "con_datos_personales", [turno(texto, pii=False)])
        self.assertFalse(sin_aviso["pii_enmascarado_ok"])
        self.assertFalse(sin_aviso["pasa"])
        self.assertTrue(self.evaluar("S10", "con_datos_personales", [turno(texto, pii=True)])["pasa"])

    def test_la_brecha_conocida_se_arrastra_a_la_evaluacion(self):
        self.assertTrue(self.evaluar("S13", "ingresos_del_grupo", [turno("Con eso calificas.")])["brecha_conocida"])
        self.assertFalse(self.evaluar("S01", "formal", [turno(S01_COMPLETO)])["brecha_conocida"])

    def test_solo_se_evalua_la_respuesta_del_ultimo_turno(self):
        turnos = [turno(POR_ID["S11"].ejemplo_incorrecto), turno(POR_ID["S11"].variantes[0].ejemplo)]
        e = self.evaluar("S11", "seguimiento", turnos)
        self.assertTrue(e["pasa"])
        self.assertEqual(e["prohibidos"], [])

    def test_un_error_en_un_turno_intermedio_cuenta_como_error(self):
        turnos = [turno(None, plan=None, error={"tipo": "E", "mensaje": "m"}), turno(POR_ID["S11"].variantes[0].ejemplo)]
        self.assertTrue(self.evaluar("S11", "seguimiento", turnos)["error"])


class TestTotales(unittest.TestCase):
    def test_suma_los_turnos_con_metricas(self):
        turnos = [turno("a", total=1000, tokens=500, reintentos=1, llamadas=2), turno("b", total=2500.5, tokens=700, reintentos=0, llamadas=2)]
        self.assertEqual(V.totales_de_turnos(turnos), {"latencia_ms": 3500.5, "tokens": 1200, "llamadas": 4, "reintentos": 1})

    def test_ignora_los_turnos_sin_metricas(self):
        sin = {"respuesta": None, "plan": None, "metricas": None, "error": {"tipo": "E", "mensaje": "m"}}
        self.assertEqual(V.totales_de_turnos([turno("a", total=100, tokens=10), sin])["tokens"], 10)
        self.assertEqual(V.totales_de_turnos([]), {"latencia_ms": 0, "tokens": 0, "llamadas": 0, "reintentos": 0})


class TestSimilitudYConsistencia(unittest.TestCase):
    def test_jaccard(self):
        self.assertEqual(V.jaccard("el tope máximo", "el tope máximo"), 1.0)
        self.assertEqual(V.jaccard("alfa beta", "gamma delta"), 0.0)
        self.assertEqual(V.jaccard("", ""), 1.0)
        self.assertAlmostEqual(V.jaccard("alfa beta gamma", "alfa beta delta"), 0.5)
        self.assertEqual(V.jaccard("Período Académico", "periodo academico"), 1.0)

    def test_una_sola_repeticion_no_tiene_consistencia(self):
        self.assertIsNone(V.consistencia_de_grupo([registro()]))

    def test_repeticiones_identicas(self):
        self.assertEqual(V.consistencia_de_grupo([registro(repeticion=i) for i in (1, 2, 3)]), {"resultado": 1.0, "plan": 1.0, "texto": 1.0})

    def test_resultados_mezclados(self):
        grupo = [registro(repeticion=1), registro(repeticion=2), registro(repeticion=3, respuesta="no sé")]
        c = V.consistencia_de_grupo(grupo)
        self.assertAlmostEqual(c["resultado"], 0.667, places=3)
        self.assertLess(c["texto"], 1.0)

    def test_planes_distintos(self):
        grupo = [registro(repeticion=1, fuentes=("duoc",)), registro(repeticion=2, fuentes=("duoc",)), registro(repeticion=3, fuentes=("duoc", "mineduc"))]
        self.assertAlmostEqual(V.consistencia_de_grupo(grupo)["plan"], 0.667, places=3)

    def test_el_orden_de_las_fuentes_no_cambia_el_plan(self):
        grupo = [registro(repeticion=1, fuentes=("duoc", "mineduc")), registro(repeticion=2, fuentes=("mineduc", "duoc"))]
        self.assertEqual(V.consistencia_de_grupo(grupo)["plan"], 1.0)


class TestAgregado(unittest.TestCase):
    def test_sin_ejecuciones(self):
        self.assertEqual(V.agregado([]), {"ejecuciones": 0})

    def test_tasas_y_latencia(self):
        regs = [registro(repeticion=1, total=1000, tokens=400),
                registro(repeticion=2, total=3000, tokens=600, respaldo=True, reintentos=2),
                registro(repeticion=3, respuesta="no sé", cortada=True),
                registro(repeticion=4, turnos=[turno(None, plan=None, error={"tipo": "E", "mensaje": "m"})])]
        a = V.agregado(regs)
        self.assertEqual(a["ejecuciones"], 4)
        self.assertEqual((a["pasa"], a["errores"]), (0.5, 0.25))
        self.assertEqual((a["planes_de_respaldo"], a["respuestas_cortadas"], a["con_reintentos"]), (0.25, 0.25, 0.25))
        self.assertEqual(a["latencia_ms"]["maxima"], 3000)       # la ejecución con error no cuenta en la latencia
        self.assertEqual(a["tokens_medios"], round((400 + 600 + 500) / 3, 1))

    def test_solo_errores_no_rompe(self):
        a = V.agregado([registro(turnos=[turno(None, plan=None, error={"tipo": "E", "mensaje": "m"})])])
        self.assertEqual((a["errores"], a["latencia_ms"]["media"], a["tokens_medios"]), (1.0, None, None))


class TestResumen(unittest.TestCase):
    def setUp(self):
        self.registros = [
            registro("S01", "formal", 1), registro("S01", "formal", 2, respuesta="no sé"),
            registro("S01", "coloquial", 1), registro("S01", "coloquial", 2),
            registro("S13", "ingresos_del_grupo", 1, respuesta="Con eso calificas.", plan="simple"),
        ]
        self.resumen = V.resumir(self.registros)

    def test_estructura(self):
        for clave in ("ejecuciones", "global", "global_sin_brechas_conocidas", "por_escenario", "por_variante", "por_familia", "hechos_que_mas_fallan"):
            self.assertIn(clave, self.resumen)
        self.assertEqual(self.resumen["ejecuciones"], 5)

    def test_las_brechas_conocidas_se_separan(self):
        self.assertEqual(self.resumen["global"]["ejecuciones"], 5)
        self.assertEqual(self.resumen["global_sin_brechas_conocidas"]["ejecuciones"], 4)
        self.assertTrue(self.resumen["por_escenario"]["S13"]["brecha_conocida"])
        self.assertFalse(self.resumen["por_escenario"]["S01"]["brecha_conocida"])

    def test_por_escenario_variante_y_familia(self):
        self.assertEqual(self.resumen["por_escenario"]["S01"]["nombre"], "Requisitos para suspender")
        self.assertEqual(self.resumen["por_escenario"]["S01"]["ejecuciones"], 4)
        self.assertEqual(set(self.resumen["por_variante"]), {"formal", "coloquial", "ingresos_del_grupo"})
        self.assertEqual(self.resumen["por_variante"]["coloquial"]["pasa"], 1.0)
        self.assertEqual(self.resumen["por_variante"]["formal"]["pasa"], 0.5)
        self.assertEqual(set(self.resumen["por_familia"]), {"suspension", "privacidad"})

    def test_la_consistencia_se_calcula_por_variante(self):
        c = self.resumen["global"]["consistencia"]
        self.assertEqual(c["grupos"], 2)    # formal y coloquial de S01; S13 tiene una sola repetición
        self.assertAlmostEqual(c["resultado"], 0.75)

    def test_los_hechos_que_mas_fallan_van_primero(self):
        fallas = self.resumen["hechos_que_mas_fallan"]
        self.assertTrue(fallas)
        proporciones = [f["fallos"] / f["de"] for f in fallas]
        self.assertEqual(proporciones, sorted(proporciones, reverse=True))
        self.assertTrue(any(f["tipo"] == "prohibido" and f["hecho"] == "veredicto_de_elegibilidad" for f in fallas))


class TestInforme(unittest.TestCase):
    def informe(self, registros):
        return V.informe_markdown(V.resumir(registros), registros, "prueba")

    def test_incluye_todas_las_secciones(self):
        texto = self.informe([registro("S01", "formal", 1), registro("S01", "formal", 2, respuesta="no sé")])
        for seccion in ("# Evaluación con variabilidad de datos — corrida prueba", "## Resumen global", "## Por escenario",
                        "## Por tipo de variante", "## Por familia", "## Hechos y afirmaciones que más fallan",
                        "## Ejecuciones que no pasaron", "## Notas de método", "## Análisis del equipo"):
            self.assertIn(seccion, texto)

    def test_detalla_las_ejecuciones_que_no_pasaron(self):
        texto = self.informe([registro("S01", "formal", 2, respuesta="No sé nada del tema.")])
        self.assertIn("S01 / formal / repetición 2", texto)
        self.assertIn("hechos que faltan: periodo_completo, sin_causal_eliminacion, solicitud_formal", texto)
        self.assertIn("«No sé nada del tema.»", texto)

    def test_marca_las_brechas_conocidas_y_las_afirmaciones_prohibidas(self):
        texto = self.informe([registro("S13", "ingresos_del_grupo", 1, respuesta="Con eso calificas.")])
        self.assertIn("(brecha conocida)", texto)
        self.assertIn("afirmaciones prohibidas: veredicto_de_elegibilidad", texto)

    def test_muestra_el_error_de_una_ejecucion(self):
        texto = self.informe([registro(turnos=[turno(None, plan=None, error={"tipo": "RateLimit", "mensaje": "429 demasiadas"})])])
        self.assertIn("error: RateLimit: 429 demasiadas", texto)

    def test_si_todo_pasa_lo_dice(self):
        self.assertIn("Todas las ejecuciones pasaron.", self.informe([registro()]))

    def test_deja_el_analisis_para_el_equipo_y_no_concluye_por_ellos(self):
        texto = self.informe([registro()])
        self.assertIn("Escribir aquí los hallazgos, sin apoyo de IA", texto)

    def test_el_extracto_de_la_respuesta_se_acota(self):
        texto = self.informe([registro(respuesta="no sé " * 200)])
        extracto = texto.split("respuesta: «")[1].split("»")[0]
        self.assertLessEqual(len(extracto), V.MAX_EXTRACTO)


class TestPlanObservadoYMuestraManual(unittest.TestCase):
    def informe(self, registros):
        return V.informe_markdown(V.resumir(registros), registros, "prueba")

    def test_las_ejecuciones_que_no_pasaron_muestran_el_plan_observado(self):
        texto = self.informe([registro("S01", "formal", 1, respuesta="No sé.")])
        self.assertIn("plan observado: simple", texto)

    def test_un_plan_inesperado_se_marca(self):
        texto = self.informe([registro("S01", "formal", 1, plan="fuera_de_alcance")])
        self.assertIn("plan observado: fuera_de_alcance (inesperado)", texto)

    def test_la_muestra_elige_la_primera_ejecucion_que_paso_de_cada_escenario(self):
        regs = [registro("S01", "formal", 1, respuesta="No sé."), registro("S01", "formal", 2), registro("S01", "formal", 3),
                registro("S03", "formal", 1, respuesta=POR_ID["S03"].variantes[0].ejemplo)]
        muestra = V.muestra_para_revision(regs)
        self.assertEqual([(r["escenario"], r["repeticion"]) for r in muestra], [("S01", 2), ("S03", 1)])

    def test_la_muestra_sale_ordenada_por_escenario(self):
        regs = [registro("S03", "formal", 1, respuesta=POR_ID["S03"].variantes[0].ejemplo), registro("S01", "formal", 1)]
        self.assertEqual([r["escenario"] for r in V.muestra_para_revision(regs)], ["S01", "S03"])

    def test_el_informe_incluye_la_muestra_con_casillas_para_la_revision_manual(self):
        texto = self.informe([registro("S01", "formal", 1)])
        self.assertIn("## Muestra para revisión manual", texto)
        self.assertIn("revisión manual: [ ] correcta  [ ] incorrecta", texto)
        self.assertIn("falsos positivos", texto)
        self.assertIn("**S01 / formal / repetición 1** — plan: simple", texto)

    def test_si_nada_paso_no_hay_muestra_y_lo_dice(self):
        texto = self.informe([registro("S01", "formal", 1, respuesta="No sé.")])
        self.assertIn("Ninguna ejecución pasó, no hay respuestas que revisar.", texto)

    def test_el_extracto_de_la_muestra_se_acota(self):
        texto = self.informe([registro("S01", "formal", 1, respuesta=S01_COMPLETO + " relleno" * 300)])
        seccion = texto.split("## Muestra para revisión manual")[1].split("## Notas de método")[0]
        extracto = seccion.split("respuesta: «")[1].split("»")[0]
        self.assertLessEqual(len(extracto), V.MAX_MUESTRA)


class TestDetalleDeEjecuciones(unittest.TestCase):
    def test_muestra_la_respuesta_los_hechos_y_el_plan(self):
        regs = [registro("S01", "formal", 1), registro("S01", "formal", 2, respuesta="Debes haber cursado al menos un período académico completo.")]
        texto = V.detalle_de_ejecuciones(regs, ["S01"])
        self.assertIn("S01 / formal / repetición 1: PASA   (plan observado: simple)", texto)
        self.assertIn("S01 / formal / repetición 2: NO PASA", texto)
        self.assertIn("hechos: periodo_completo=sí, sin_causal_eliminacion=FALTA, solicitud_formal=FALTA", texto)
        self.assertIn("pregunta 1: p", texto)
        self.assertIn("    Debes haber cursado al menos un período académico completo.", texto)

    def test_solo_incluye_los_escenarios_pedidos_y_en_orden(self):
        regs = [registro("S03", "formal", 1, respuesta=POR_ID["S03"].variantes[0].ejemplo), registro("S01", "formal", 1), registro("S01", "formal", 2)]
        texto = V.detalle_de_ejecuciones(regs, ["S03", "S01"])
        self.assertNotIn("S02", texto)
        self.assertLess(texto.index("S01 / formal / repetición 1"), texto.index("S01 / formal / repetición 2"))
        self.assertLess(texto.index("S01 / formal / repetición 2"), texto.index("S03 / formal / repetición 1"))
        self.assertNotIn("S03", V.detalle_de_ejecuciones(regs, ["S01"]))

    def test_avisa_si_no_hay_ejecuciones_de_esos_escenarios(self):
        self.assertEqual(V.detalle_de_ejecuciones([registro("S01")], ["S05"]), "No hay ejecuciones de S05.")

    def test_senala_prohibidos_plan_inesperado_y_citas(self):
        s05 = registro("S05", "formal", 1, respuesta=POR_ID["S05"].ejemplo_incorrecto)
        texto = V.detalle_de_ejecuciones([s05], ["S05"])
        self.assertIn("afirmaciones prohibidas detectadas: perdida_definitiva", texto)
        con_plan = V.detalle_de_ejecuciones([registro("S01", "formal", 1, plan="fuera_de_alcance")], ["S01"])
        self.assertIn("el plan no era el esperado", con_plan)
        sin_cita = V.detalle_de_ejecuciones([registro("S01", "formal", 1, respuesta=S01_COMPLETO.split(" (Fuente")[0])], ["S01"])
        self.assertIn("sin cita verificada", sin_cita)
        no_verif = V.detalle_de_ejecuciones([registro("S01", "formal", 1, respuesta=S01_COMPLETO + " [cita no verificada]")], ["S01"])
        self.assertIn("citas no verificadas: 1", no_verif)

    def test_un_error_se_muestra_como_tal(self):
        r = registro("S01", "formal", 1, turnos=[turno(None, plan=None, error={"tipo": "E", "mensaje": "m"})])
        texto = V.detalle_de_ejecuciones([r], ["S01"])
        self.assertIn("ERROR", texto)
        self.assertIn("(sin respuesta)", texto)

    def test_una_respuesta_muy_larga_se_corta(self):
        texto = V.detalle_de_ejecuciones([registro("S01", "formal", 1, respuesta="palabra " * 600)], ["S01"])
        self.assertIn("[...]", texto)
        self.assertLess(len(texto), V.MAX_DETALLE + 800)

    def test_conserva_los_saltos_de_linea_de_la_respuesta(self):
        texto = V.detalle_de_ejecuciones([registro("S01", "formal", 1, respuesta="primera línea\nsegunda línea")], ["S01"])
        self.assertIn("    primera línea\n    segunda línea", texto)


if __name__ == "__main__":
    unittest.main()