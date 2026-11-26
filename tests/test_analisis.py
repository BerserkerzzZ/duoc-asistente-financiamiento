"""Pruebas del análisis de registros: tiempos, tokens, capacidad, anomalías, consistencia y comparaciones."""

import os
import tempfile
import unittest
from pathlib import Path

try:
    import _entorno  # noqa: F401
except ImportError:
    from tests import _entorno  # noqa: F401

from src.evaluation import analisis as A
from src.evaluation import correr_escenarios as C
from src.evaluation import escenarios as E
from src.evaluation.evaluacion import resumir


try:
    from _registros import TURNO_CON_ERROR, metricas, reg, turno
except ImportError:
    from tests._registros import TURNO_CON_ERROR, metricas, reg, turno


class TestTiemposPorEtapa(unittest.TestCase):
    def test_estadisticas_por_etapa(self):
        regs = [reg(rep=i, planificador=p) for i, p in enumerate((800, 1000, 1200), start=1)]
        e = A.tiempos_por_etapa(regs)["planificador"]
        self.assertEqual((e["media"], e["p50"], e["maxima"]), (1000.0, 1000.0, 1200.0))
        self.assertAlmostEqual(e["p95"], 1180.0)

    def test_la_participacion_suma_uno_cuando_las_etapas_suman_el_total(self):
        t = A.tiempos_por_etapa([reg(planificador=1000, memoria=100, recuperacion=500, generacion=2400, escritura=0)])
        self.assertAlmostEqual(sum(d["participacion"] for d in t.values()), 1.0, places=2)
        self.assertEqual(max(t, key=lambda e: t[e]["participacion"]), "generacion")

    def test_sin_datos_devuelve_vacio(self):
        self.assertEqual(A.tiempos_por_etapa([]), {})
        self.assertEqual(A.tiempos_por_etapa([reg(error=True)]), {})

    def test_ignora_los_turnos_con_error_aunque_traigan_metricas(self):
        con_error = {"pregunta": "p", "respuesta": None, "plan": None, "error": {"tipo": "E", "mensaje": "m"},
                     "metricas": metricas(planificador=99999, error={"tipo": "E", "mensaje": "m"})}
        t = A.tiempos_por_etapa([reg(planificador=1000), reg(turnos=[con_error], error=True)])
        self.assertEqual(t["planificador"]["maxima"], 1000.0)

    def test_en_las_variantes_de_varios_turnos_cada_turno_cuenta_por_separado(self):
        r = reg(turnos=[turno(planificador=1000), turno(planificador=3000)])
        self.assertEqual(A.tiempos_por_etapa([r])["planificador"]["media"], 2000.0)


class TestTiemposYTokensPorEscenario(unittest.TestCase):
    def test_formato_largo_sin_etapas_que_nunca_tomaron_tiempo(self):
        filas = A.tiempos_por_escenario([reg("S01"), reg("S12", escritura=40)])
        self.assertIn({"escenario": "S01", "etapa": "generacion", "ms": 1500.0}, filas)
        self.assertNotIn({"escenario": "S01", "etapa": "escritura", "ms": 0.0}, filas)
        self.assertTrue(any(f["escenario"] == "S12" and f["etapa"] == "escritura" for f in filas))

    def test_ordena_por_escenario(self):
        escenarios = [f["escenario"] for f in A.tiempos_por_escenario([reg("S03"), reg("S01"), reg("S02")])]
        self.assertEqual(escenarios, sorted(escenarios))

    def test_tokens_se_suman_por_ejecucion_y_se_promedian_por_escenario(self):
        multi = reg("S11", turnos=[turno(tok_plan=1000, tok_resp=4000), turno(tok_plan=1500, tok_resp=5500)])
        simple = reg("S11", rep=2, tok_plan=1000, tok_resp=4000)
        filas = A.tokens_por_escenario([multi, simple])
        planificador = next(f for f in filas if f["etapa"] == "planificador")
        respuesta = next(f for f in filas if f["etapa"] == "respuesta")
        self.assertEqual(planificador["tokens"], round((2500 + 1000) / 2))
        self.assertEqual(respuesta["tokens"], round((9500 + 4000) / 2))

    def test_las_ejecuciones_con_error_no_cuentan_en_los_tokens(self):
        filas = A.tokens_por_escenario([reg("S01"), reg("S01", rep=2, error=True)])
        self.assertEqual(next(f for f in filas if f["etapa"] == "planificador")["tokens"], 1200)


class TestCapacidad(unittest.TestCase):
    def test_consultas_por_minuto_y_por_dia(self):
        c = A.capacidad([reg(tok_plan=1000, tok_resp=4000)] * 2, tpm=8000, tpd=200_000)
        self.assertEqual((c["tokens_medios"], c["consultas_por_minuto"], c["consultas_por_dia"]), (5000, 1.6, 40))
        self.assertEqual((c["tpm"], c["tpd"]), (8000, 200_000))

    def test_separa_las_consultas_normativas_de_las_livianas(self):
        regs = [reg(tok_plan=1000, tok_resp=4500), reg("S08", tipo="fuera_de_alcance", tok_plan=1200, tok_resp=0)]
        c = A.capacidad(regs)
        self.assertEqual(c["tokens_medios_normativos"], 5500)
        self.assertEqual(c["tokens_medios"], round((5500 + 1200) / 2))
        self.assertLess(c["consultas_normativas_por_minuto"], c["consultas_por_minuto"])

    def test_sin_tokens_devuelve_none(self):
        self.assertIsNone(A.capacidad([]))
        self.assertIsNone(A.capacidad([reg(tok_plan=0, tok_resp=0)]))

    def test_sin_consultas_normativas_esos_campos_son_none(self):
        c = A.capacidad([reg("S08", tipo="fuera_de_alcance", tok_plan=1200, tok_resp=0)])
        self.assertIsNone(c["tokens_medios_normativos"])
        self.assertIsNone(c["consultas_normativas_por_minuto"])


class TestHistograma(unittest.TestCase):
    def test_casos_vacios_y_de_un_solo_valor(self):
        self.assertEqual(A.histograma([]), [])
        self.assertEqual(A.histograma([2500, 2500]), [{"rango": "01 · 2.5 s", "cantidad": 2}])

    def test_reparte_en_rangos_iguales_sin_perder_valores(self):
        valores = [1000, 1500, 2000, 2500, 3000, 4000, 5000, 9000]
        h = A.histograma(valores, divisiones=4)
        self.assertEqual(len(h), 4)
        self.assertEqual(sum(b["cantidad"] for b in h), len(valores))
        # ancho = (9000 - 1000) / 4 = 2000: [1000,3000) [3000,5000) [5000,7000) [7000,9000]; el máximo cae en el último rango
        self.assertEqual([b["cantidad"] for b in h], [4, 2, 1, 1])

    def test_las_etiquetas_se_ordenan_como_los_rangos(self):
        etiquetas = [b["rango"] for b in A.histograma(list(range(1000, 21000, 1000)), divisiones=12)]
        self.assertEqual(etiquetas, sorted(etiquetas))

    def test_cambia_la_unidad(self):
        self.assertIn("ms", A.histograma([1, 5, 9], unidad="ms", factor=1.0)[0]["rango"])


class TestTablas(unittest.TestCase):
    def setUp(self):
        self.regs = [reg("S01", "formal", 1, pasa=True), reg("S01", "formal", 2, pasa=False, hechos=0.5),
                     reg("S01", "coloquial", 1, pasa=True), reg("S01", "coloquial", 2, pasa=True),
                     reg("S13", "ingresos", 1, pasa=False, brecha=True, familia="privacidad")]
        self.resumen = resumir(self.regs)

    def test_tabla_de_precision_en_formato_largo(self):
        filas = A.tabla_precision(self.resumen)
        s01 = {f["medida"]: f["porcentaje"] for f in filas if f["escenario"] == "S01"}
        self.assertEqual(s01, {"pasa": 75.0, "pasa estricto": 75.0, "hechos presentes": 87.5})

    def test_tabla_de_escenarios(self):
        fila = next(f for f in A.tabla_escenarios(self.resumen) if f["escenario"] == "S01")
        self.assertEqual((fila["ejecuciones"], fila["pasa_%"], fila["errores_%"]), (4, 75.0, 0.0))
        self.assertEqual(fila["latencia_p50_ms"], 2950.0)
        self.assertFalse(fila["brecha_conocida"])
        self.assertTrue(next(f for f in A.tabla_escenarios(self.resumen) if f["escenario"] == "S13")["brecha_conocida"])

    def test_efecto_de_la_formulacion(self):
        filas = {f["variante"]: f for f in A.tabla_variantes(self.resumen)}
        self.assertEqual((filas["formal"]["pasa_%"], filas["coloquial"]["pasa_%"]), (50.0, 100.0))

    def test_consistencia_solo_de_variantes_con_dos_o_mas_repeticiones(self):
        filas = A.tabla_consistencia(self.regs)
        self.assertEqual({(f["escenario"], f["variante"]) for f in filas}, {("S01", "formal"), ("S01", "coloquial")})
        self.assertEqual(next(f for f in filas if f["variante"] == "formal")["resultado"], 0.5)
        self.assertEqual(next(f for f in filas if f["variante"] == "coloquial")["resultado"], 1.0)


class TestAnomalias(unittest.TestCase):
    def tipos(self, regs):
        return [(f["escenario"], f["tipo"]) for f in A.anomalias(regs)]

    def test_detecta_cada_tipo_de_anomalia(self):
        casos = {
            "error": reg("S01", error=True, pasa=False),
            "plan de respaldo": reg("S02", respaldo=True),
            "respuesta cortada": reg("S03", cortada=True),
            "citas no verificadas": reg("S04", no_verificadas=2),
            "reintentos": reg("S05", reintentos=1),
            "plan inesperado": reg("S06", plan_ok=False, pasa=False),
        }
        for tipo, r in casos.items():
            with self.subTest(tipo=tipo):
                self.assertIn((r["escenario"], tipo), self.tipos([r]))

    def test_una_ejecucion_sana_no_genera_anomalias(self):
        self.assertEqual(A.anomalias([reg()]), [])

    def test_detalle_del_error_y_de_las_citas(self):
        fila = A.anomalias([reg("S01", error=True, pasa=False)])[0]
        self.assertEqual(fila["detalle"], "RateLimit: 429")
        self.assertIn("2 cita(s)", A.anomalias([reg("S04", no_verificadas=2)])[0]["detalle"])

    def test_latencia_alta_respecto_de_su_propia_variante(self):
        regs = [reg(rep=1, planificador=800), reg(rep=2, planificador=800), reg(rep=3, planificador=800, generacion=9000)]
        fila = next(f for f in A.anomalias(regs) if f["tipo"] == "latencia alta")
        self.assertEqual(fila["repeticion"], 3)

    def altas(self, regs):
        return [f for f in A.anomalias(regs) if f["tipo"] == "latencia alta"]

    def test_no_se_marca_latencia_si_la_diferencia_es_pequena_en_terminos_absolutos(self):
        # 1.200 ms es 4 veces la mediana (300), pero solo 900 ms más: bajo el piso de 1.500 ms
        self.assertEqual(self.altas([reg(rep=1, total=300), reg(rep=2, total=300), reg(rep=3, total=1200)]), [])

    def test_con_la_misma_proporcion_pero_una_diferencia_grande_si_se_marca(self):
        # control del caso anterior: 2.000 ms es más del doble de la mediana y 1.700 ms más
        fila = self.altas([reg(rep=1, total=300), reg(rep=2, total=300), reg(rep=3, total=2000)])
        self.assertEqual([f["repeticion"] for f in fila], [3])

    def test_una_latencia_algo_mayor_que_la_mediana_no_es_anomala(self):
        # 3.600 ms supera a la mediana (3.000) pero no llega al doble
        self.assertEqual(self.altas([reg(rep=1, total=3000), reg(rep=2, total=3600), reg(rep=3, total=3000)]), [])

    def test_justo_en_el_doble_de_la_mediana_todavia_no_es_anomala(self):
        self.assertEqual(self.altas([reg(rep=1, total=3000), reg(rep=2, total=3000), reg(rep=3, total=6000)]), [])

    def test_con_una_sola_repeticion_no_se_evalua_latencia_ni_consistencia(self):
        self.assertEqual(A.anomalias([reg(generacion=90000)]), [])

    def test_resultado_inconsistente_entre_repeticiones(self):
        regs = [reg(rep=1, pasa=True), reg(rep=2, pasa=False)]
        fila = next(f for f in A.anomalias(regs) if f["tipo"] == "resultado inconsistente")
        self.assertEqual((fila["repeticion"], fila["detalle"]), ("-", "de 2 repeticiones, 1 pasan"))

    def test_no_hay_inconsistencia_si_todas_repiten_el_resultado(self):
        self.assertEqual([f for f in A.anomalias([reg(rep=1, pasa=False), reg(rep=2, pasa=False)]) if f["tipo"] == "resultado inconsistente"], [])

    def test_las_ejecuciones_con_error_no_cuentan_como_latencia_alta(self):
        regs = [reg(rep=1), reg(rep=2), reg(rep=3, error=True, pasa=False)]
        self.assertNotIn("latencia alta", [f["tipo"] for f in A.anomalias(regs)])

    def test_salen_ordenadas_por_escenario(self):
        orden = [f["escenario"] for f in A.anomalias([reg("S03", cortada=True), reg("S01", cortada=True), reg("S02", cortada=True)])]
        self.assertEqual(orden, ["S01", "S02", "S03"])


class TestComparar(unittest.TestCase):
    def setUp(self):
        self.antes = [reg("S01", rep=1, pasa=True, tok_plan=1000, tok_resp=4500), reg("S01", rep=2, pasa=False, tok_plan=1000, tok_resp=4500),
                      reg("S09", rep=1, pasa=False, tok_plan=1200, tok_resp=0, tipo="fuera_de_alcance"),
                      reg("S99", rep=1, pasa=True)]
        self.despues = [reg("S01", rep=1, pasa=True, tok_plan=800, tok_resp=2700), reg("S01", rep=2, pasa=True, tok_plan=800, tok_resp=2700),
                        reg("S09", rep=1, pasa=True, tok_plan=1200, tok_resp=4300),
                        reg("S77", rep=1, pasa=True)]

    def test_solo_compara_los_escenarios_presentes_en_ambas(self):
        self.assertEqual([f["escenario"] for f in A.comparar(self.antes, self.despues)], ["S01", "S09", "TOTAL"])

    def test_diferencias_de_precision_y_tokens(self):
        s01 = next(f for f in A.comparar(self.antes, self.despues) if f["escenario"] == "S01")
        self.assertEqual((s01["pasa_antes_%"], s01["pasa_despues_%"], s01["delta_pasa"]), (50.0, 100.0, 50.0))
        self.assertEqual((s01["tokens_antes"], s01["tokens_despues"], s01["delta_tokens"]), (5500.0, 3500.0, -2000.0))
        self.assertEqual((s01["ejecuciones_antes"], s01["ejecuciones_despues"]), (2, 2))

    def test_una_mejora_de_precision_con_mas_tokens_se_ve_en_los_signos(self):
        s09 = next(f for f in A.comparar(self.antes, self.despues) if f["escenario"] == "S09")
        self.assertEqual((s09["delta_pasa"], s09["delta_tokens"]), (100.0, 4300.0))

    def test_la_fila_total_agrega_solo_los_escenarios_en_comun(self):
        total = next(f for f in A.comparar(self.antes, self.despues) if f["escenario"] == "TOTAL")
        self.assertEqual((total["ejecuciones_antes"], total["ejecuciones_despues"]), (3, 3))
        self.assertEqual(total["pasa_antes_%"], round(1 / 3 * 100, 1))
        self.assertEqual(total["pasa_despues_%"], 100.0)

    def test_sin_escenarios_en_comun_no_hay_filas(self):
        self.assertEqual(A.comparar([reg("S01")], [reg("S02")]), [])
        self.assertEqual(A.comparar([], []), [])


class TestCargaYFiltros(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.carpeta = Path(self.d.name)

    def escribir(self, nombre, registros, antiguedad=0):
        ruta = self.carpeta / f"{nombre}.jsonl"
        for r in registros:
            C.escribir_ejecucion(ruta, r)
        os.utime(ruta, (1_700_000_000 + antiguedad, 1_700_000_000 + antiguedad))
        return ruta

    def test_lista_las_corridas_de_la_mas_antigua_a_la_mas_reciente_y_sin_informes(self):
        self.escribir("nueva", [reg()], antiguedad=100)
        self.escribir("vieja", [reg()], antiguedad=0)
        (self.carpeta / "vieja_resumen.md").write_text("informe", encoding="utf-8")
        self.assertEqual(A.listar_corridas(self.carpeta), ["vieja", "nueva"])

    def test_una_carpeta_inexistente_no_tiene_corridas(self):
        self.assertEqual(A.listar_corridas(self.carpeta / "no_existe"), [])

    def test_une_corridas_y_manda_la_ultima(self):
        s01 = E.ESCENARIOS[0]
        buena = s01.variantes[0].ejemplo
        vieja = reg("S01", "formal", 1, turnos=[{"pregunta": "p", "respuesta": "No sé.", "plan": "simple", "metricas": metricas(), "error": None}])
        nueva = reg("S01", "formal", 1, turnos=[{"pregunta": "p", "respuesta": buena, "plan": "simple", "metricas": metricas(), "error": None}])
        self.escribir("a", [vieja], 0)
        self.escribir("b", [nueva], 10)
        registros = A.cargar_seleccion(self.carpeta, ["a", "b"])
        self.assertEqual(len(registros), 1)
        self.assertTrue(registros[0]["evaluacion"]["pasa"])         # la de b, reevaluada con los criterios actuales

    def test_se_puede_cargar_sin_reevaluar(self):
        r = reg("S01", "formal", 1, pasa=True)      # guardada como "pasa" aunque su respuesta no cumpla
        self.escribir("a", [r])
        self.assertTrue(A.cargar_seleccion(self.carpeta, ["a"], reevaluar=False)[0]["evaluacion"]["pasa"])
        self.assertFalse(A.cargar_seleccion(self.carpeta, ["a"], reevaluar=True)[0]["evaluacion"]["pasa"])

    def test_filtros(self):
        regs = [reg("S01", "formal", familia="suspension"), reg("S06", "sin_monto", familia="cobro"),
                reg("S13", "ingresos", familia="privacidad", brecha=True)]
        self.assertEqual(len(A.filtrar(regs)), 3)
        self.assertEqual([r["escenario"] for r in A.filtrar(regs, familias=["cobro"])], ["S06"])
        self.assertEqual([r["escenario"] for r in A.filtrar(regs, variantes=["formal"])], ["S01"])
        self.assertEqual([r["escenario"] for r in A.filtrar(regs, incluir_brechas=False)], ["S01", "S06"])
        self.assertEqual(A.filtrar(regs, familias=[]), [])

    def test_filtrar_no_modifica_la_lista_original(self):
        regs = [reg("S01"), reg("S13", brecha=True)]
        A.filtrar(regs, incluir_brechas=False)
        self.assertEqual(len(regs), 2)


if __name__ == "__main__":
    unittest.main()
