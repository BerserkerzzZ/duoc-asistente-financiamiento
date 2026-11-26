"""Pruebas del ejecutor de escenarios, con el agente real y Groq y las búsquedas simulados."""

import tempfile
import unittest
from pathlib import Path

try:
    import _entorno
except ImportError:
    from tests import _entorno

import src.agent.agente_planificado as A
from src.evaluation import correr_escenarios as C
from src.evaluation import escenarios as E
from src.memory.corto_plazo import MemoriaCortoPlazo
from src.observabilidad import leer_registros

LLM = _entorno.LLM
POR_ID = {e.id: e for e in E.ESCENARIOS}
PLAN_NORMATIVO = {"tipo": "simple", "motivo": "m", "pasos": [{"orden": 1, "fuente": "duoc", "consulta": "suspensión"}]}
PLAN_FUERA = {"tipo": "fuera_de_alcance", "motivo": "m", "pasos": []}


def ejecucion(id_escenario, variante=None, repeticion=1):
    escenario = POR_ID[id_escenario]
    nombre = variante or escenario.variantes[0].nombre
    return C.Ejecucion(escenario, next(v for v in escenario.variantes if v.nombre == nombre), repeticion)


class Base(unittest.TestCase):
    def setUp(self):
        _entorno.reiniciar_todo()
        self.carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(self.carpeta.cleanup)
        self.salida = []


class TestColeccionEnMemoria(unittest.TestCase):
    def test_sirve_de_almacen_a_la_memoria_de_corto_plazo(self):
        memoria = MemoriaCortoPlazo("s", coleccion=C.ColeccionEnMemoria(), max_mensajes=6)
        for i in range(8):
            memoria.guardar("user" if i % 2 == 0 else "assistant", f"m{i}")
        self.assertEqual([m["contenido"] for m in memoria.obtener()], [f"m{i}" for i in range(2, 8)])

    def test_aisla_las_sesiones_y_asigna_identificadores_crecientes(self):
        coleccion = C.ColeccionEnMemoria()
        MemoriaCortoPlazo("a", coleccion=coleccion).guardar("user", "de a")
        MemoriaCortoPlazo("b", coleccion=coleccion).guardar("user", "de b")
        self.assertEqual([d["_id"] for d in coleccion.docs], [1, 2])
        self.assertEqual([d["contenido"] for d in coleccion.find({"session_id": "b"})], ["de b"])


class TestGenerarEjecuciones(unittest.TestCase):
    def test_una_por_variante_y_repeticion(self):
        self.assertEqual(len(C.generar_ejecuciones(repeticiones=3)), 3 * len(E.todas_las_variantes()))

    def test_rapido_usa_la_primera_variante_de_cada_escenario(self):
        ejecuciones = C.generar_ejecuciones(repeticiones=2, rapido=True)
        self.assertEqual(len(ejecuciones), 2 * len(E.ESCENARIOS))
        self.assertTrue(all(x.variante is x.escenario.variantes[0] for x in ejecuciones))

    def test_se_ordenan_por_repeticion_para_repartir_los_casos(self):
        ejecuciones = C.generar_ejecuciones(repeticiones=2, rapido=True)
        mitad = len(E.ESCENARIOS)
        self.assertEqual({x.repeticion for x in ejecuciones[:mitad]}, {1})
        self.assertEqual({x.repeticion for x in ejecuciones[mitad:]}, {2})

    def test_se_puede_filtrar_por_escenario(self):
        ejecuciones = C.generar_ejecuciones(repeticiones=1, solo_ids=["S06"])
        self.assertEqual({x.escenario.id for x in ejecuciones}, {"S06"})
        self.assertEqual(len(ejecuciones), len(POR_ID["S06"].variantes))

    def test_las_claves_son_unicas(self):
        claves = [x.clave for x in C.generar_ejecuciones(repeticiones=3)]
        self.assertEqual(len(claves), len(set(claves)))


class TestEstimacion(unittest.TestCase):
    def test_tokens_estimados_segun_turnos_y_tipo(self):
        self.assertEqual(C.tokens_estimados(ejecucion("S01")), C.TOKENS_TURNO_NORMATIVO)
        self.assertEqual(C.tokens_estimados(ejecucion("S11")), 2 * C.TOKENS_TURNO_NORMATIVO)
        self.assertEqual(C.tokens_estimados(ejecucion("S08")), C.TOKENS_TURNO_LIVIANO)
        self.assertEqual(C.tokens_estimados(ejecucion("S12", "formal")), C.TOKENS_TURNO_NORMATIVO + C.TOKENS_TURNO_LIVIANO)

    def test_estimar_suma_y_calcula_los_minutos_al_ritmo_permitido(self):
        ejecuciones = [ejecucion("S01"), ejecucion("S11")]
        e = C.estimar(ejecuciones, tpm=8000)
        self.assertEqual((e["ejecuciones"], e["turnos"], e["tokens"]), (2, 3, 3 * C.TOKENS_TURNO_NORMATIVO))
        self.assertAlmostEqual(e["minutos"], round(e["tokens"] / (8000 * C.MARGEN_TPM), 1))

    def test_sin_control_de_ritmo_no_hay_minutos(self):
        self.assertIsNone(C.estimar([ejecucion("S01")], tpm=0)["minutos"])


class TestRitmo(unittest.TestCase):
    def test_espera_lo_que_falta_para_no_superar_los_tokens_por_minuto(self):
        ritmo = C.Ritmo(tpm=8000, margen=0.9)
        self.assertAlmostEqual(ritmo.espera(7200, 4.0), 56.0)       # 7.200 tokens ocupan 60 s del presupuesto

    def test_no_espera_si_ya_paso_el_tiempo_o_no_hay_tokens_o_no_hay_control(self):
        self.assertEqual(C.Ritmo(8000).espera(500, 60), 0.0)
        self.assertEqual(C.Ritmo(8000).espera(0, 1), 0.0)
        self.assertEqual(C.Ritmo(0).espera(99999, 0), 0.0)

    def test_pausar_duerme_solo_cuando_corresponde(self):
        dormidos = []
        ritmo = C.Ritmo(8000, dormir=dormidos.append)
        self.assertGreater(ritmo.pausar(7200, 4.0), 0)
        self.assertEqual(dormidos, [ritmo.espera(7200, 4.0)])
        dormidos.clear()
        ritmo.pausar(10, 100)
        self.assertEqual(dormidos, [])

    def test_la_pausa_fija_tampoco_ocurre_sin_control_de_ritmo(self):
        dormidos = []
        C.Ritmo(0, dormir=dormidos.append).pausar_fija(20)
        C.Ritmo(8000, dormir=dormidos.append).pausar_fija(20)
        self.assertEqual(dormidos, [20])


class TestEjecutarUna(Base):
    def correr(self, ejecucion_, ritmo=None, **kw):
        return C.ejecutar_una(ejecucion_, A.responder_con_traza, "c1", ritmo, **kw)

    def test_una_variante_correcta_pasa_y_deja_su_evidencia(self):
        e = ejecucion("S01", "formal")
        LLM.plan, LLM.respuesta, LLM.uso = PLAN_NORMATIVO, e.variante.ejemplo, {"input_tokens": 100, "output_tokens": 50}
        r = self.correr(e)
        self.assertTrue(r["evaluacion"]["pasa"])
        self.assertEqual((r["escenario"], r["variante"], r["repeticion"], r["corrida"]), ("S01", "formal", 1, "c1"))
        self.assertEqual(r["turnos"][0]["plan"], "simple")
        self.assertEqual(r["totales"]["tokens"], 300)
        self.assertEqual(r["turnos"][0]["metricas"]["etiquetas"],
                         {"corrida": "c1", "escenario": "S01", "variante": "formal", "repeticion": 1, "turno": 1})

    def test_una_respuesta_que_omite_los_hechos_no_pasa(self):
        LLM.plan, LLM.respuesta = PLAN_NORMATIVO, "No sé."
        self.assertFalse(self.correr(ejecucion("S01", "formal"))["evaluacion"]["pasa"])

    def test_las_variantes_de_varios_turnos_llevan_el_historial(self):
        e = ejecucion("S11")
        LLM.plan, LLM.respuesta = PLAN_NORMATIVO, e.variante.ejemplo
        r = self.correr(e)
        self.assertEqual(len(r["turnos"]), 2)
        self.assertIn("Estudiante: Suspendí un semestre", LLM.capturas["planificador"][1][1]["content"])
        self.assertTrue(r["evaluacion"]["pasa"])

    def test_cada_ejecucion_tiene_su_propia_memoria(self):
        e = ejecucion("S11")
        LLM.plan, LLM.respuesta = PLAN_NORMATIVO, e.variante.ejemplo
        self.correr(e)
        self.correr(C.Ejecucion(e.escenario, e.variante, 2))
        self.assertEqual(LLM.capturas["planificador"][2][1]["content"], "Suspendí un semestre, ¿eso afecta mi gratuidad?")

    def test_un_error_se_registra_y_se_detienen_los_turnos_restantes(self):
        e = ejecucion("S11")
        LLM.plan = PLAN_NORMATIVO
        LLM.fallas["planificador"] = ["Error code: 401 invalid api key"]
        dormidos = []
        r = self.correr(e, ritmo=C.Ritmo(8000, dormir=dormidos.append))
        self.assertTrue(r["evaluacion"]["error"])
        self.assertEqual(len(r["turnos"]), 1)
        self.assertEqual(r["turnos"][0]["error"]["tipo"], "Exception")
        self.assertIsNotNone(r["turnos"][0]["metricas"]["error"])      # el observador alcanzó a registrar el error
        self.assertEqual(dormidos, [C.ESPERA_TRAS_ERROR_S])

    def test_el_ritmo_pausa_tras_cada_turno_salvo_el_ultimo_si_se_pide(self):
        e = ejecucion("S11")
        LLM.plan, LLM.respuesta, LLM.uso = PLAN_NORMATIVO, e.variante.ejemplo, {"input_tokens": 3000, "output_tokens": 2500}
        con_pausa_final, sin_pausa_final = [], []
        self.correr(e, ritmo=C.Ritmo(8000, dormir=con_pausa_final.append))
        self.correr(e, ritmo=C.Ritmo(8000, dormir=sin_pausa_final.append), pausar_al_final=False)
        self.assertEqual((len(con_pausa_final), len(sin_pausa_final)), (2, 1))

    def test_sin_ritmo_no_se_duerme_nunca(self):
        LLM.plan, LLM.respuesta = PLAN_NORMATIVO, "x"
        self.assertFalse(self.correr(ejecucion("S01"), ritmo=None)["evaluacion"]["error"])

    def test_los_datos_personales_no_quedan_en_el_registro_y_el_escenario_lo_comprueba(self):
        e = ejecucion("S10")
        LLM.plan, LLM.respuesta = PLAN_NORMATIVO, e.variante.ejemplo
        r = self.correr(e)
        for dato in ("12.345.678-9", "Ana Soto", "ana.soto@correo.cl"):
            self.assertNotIn(dato, r["turnos"][0]["pregunta"])
        self.assertTrue(r["evaluacion"]["pii_enmascarado_ok"])
        self.assertTrue(r["evaluacion"]["pasa"])

    def test_el_plan_de_fuera_de_alcance_se_evalua_como_tal(self):
        LLM.plan = PLAN_FUERA
        r = self.correr(ejecucion("S08", "saludo"))
        self.assertEqual(r["turnos"][0]["plan"], "fuera_de_alcance")
        self.assertTrue(r["evaluacion"]["pasa"])


class TestCorrer(Base):
    def correr(self, ejecuciones, reanudar=False, corrida="c1"):
        return C.correr(ejecuciones, A.responder_con_traza, corrida, self.carpeta.name, None, reanudar, self.salida.append)

    def ruta(self, corrida="c1"):
        return Path(self.carpeta.name) / f"{corrida}.jsonl"

    def test_guarda_cada_ejecucion_en_el_archivo_de_la_corrida(self):
        LLM.plan = PLAN_FUERA
        registros = self.correr(C.generar_ejecuciones(repeticiones=2, solo_ids=["S08"]))
        self.assertEqual(len(registros), 6)
        self.assertEqual(len(leer_registros(self.ruta())[0]), 6)
        self.assertEqual(len([l for l in self.salida if l.startswith("[")]), 6)

    def test_no_pisa_una_corrida_existente(self):
        LLM.plan = PLAN_FUERA
        self.correr(C.generar_ejecuciones(repeticiones=1, solo_ids=["S08"]))
        with self.assertRaises(FileExistsError):
            self.correr(C.generar_ejecuciones(repeticiones=1, solo_ids=["S08"]))

    def test_reanudar_completa_solo_lo_que_falta(self):
        LLM.plan = PLAN_FUERA
        self.correr(C.generar_ejecuciones(repeticiones=1, solo_ids=["S08"]))
        antes = len(LLM.capturas["planificador"])
        registros = self.correr(C.generar_ejecuciones(repeticiones=2, solo_ids=["S08"]), reanudar=True)
        self.assertEqual(len(LLM.capturas["planificador"]) - antes, 3)       # solo la repetición 2
        claves = [(r["escenario"], r["variante"], r["repeticion"]) for r in registros]
        self.assertEqual((len(claves), len(set(claves))), (6, 6))
        self.assertTrue(any("Reanudando: 3 ya hechas, 3 pendientes" in l for l in self.salida))

    def test_un_error_no_detiene_las_demas_ejecuciones(self):
        LLM.plan = PLAN_FUERA
        LLM.fallas["planificador"] = ["Error code: 401 invalid api key"]
        registros = self.correr(C.generar_ejecuciones(repeticiones=1, solo_ids=["S08"]))
        self.assertEqual([r["evaluacion"]["error"] for r in registros], [True, False, False])
        self.assertTrue(any("ERROR" in l for l in self.salida))

    def test_lo_ya_guardado_sobrevive_a_una_interrupcion(self):
        LLM.plan = PLAN_FUERA
        ejecuciones = C.generar_ejecuciones(repeticiones=1, solo_ids=["S08"])
        self.correr(ejecuciones[:2])
        self.assertEqual(len(leer_registros(self.ruta())[0]), 2)


class TestComandos(Base):
    def main(self, *argumentos, responder=None):
        codigo = C.main(list(argumentos), responder=responder, imprimir=self.salida.append)
        return codigo, "\n".join(self.salida)

    @staticmethod
    def no_debe_llamarse(*args, **kwargs):
        raise AssertionError("no debía ejecutar el agente")

    def test_listar(self):
        codigo, texto = self.main("--listar", responder=self.no_debe_llamarse)
        self.assertEqual(codigo, 0)
        self.assertIn("S06", texto)
        self.assertIn("Pendientes de verificar", texto)

    def test_dry_run_estima_sin_ejecutar(self):
        codigo, texto = self.main("--dry-run", responder=self.no_debe_llamarse)
        self.assertEqual(codigo, 0)
        self.assertIn(f"{3 * len(E.todas_las_variantes())} ejecuciones", texto)
        self.salida.clear()
        _, texto = self.main("--dry-run", "--rapido", responder=self.no_debe_llamarse)
        self.assertIn(f"{2 * len(E.ESCENARIOS)} ejecuciones", texto)

    def test_dry_run_sin_control_de_ritmo_lo_advierte_sin_alterar_la_frase(self):
        _, texto = self.main("--dry-run", "--rapido", "--tpm", "0", responder=self.no_debe_llamarse)
        self.assertIn("sin control de ritmo (más rápido, pero puede chocar con el límite del proveedor)", texto)

    def test_un_escenario_desconocido_se_rechaza(self):
        codigo, texto = self.main("--escenario", "S99", responder=self.no_debe_llamarse)
        self.assertEqual(codigo, 2)
        self.assertIn("S99", texto)

    def test_una_corrida_completa_deja_el_archivo_y_el_informe(self):
        LLM.plan = PLAN_FUERA
        codigo, texto = self.main("--escenario", "S08", "--repeticiones", "1", "--corrida", "t1",
                                  "--carpeta", self.carpeta.name, "--tpm", "0", responder=A.responder_con_traza)
        self.assertEqual(codigo, 0)
        self.assertEqual(len(leer_registros(Path(self.carpeta.name) / "t1.jsonl")[0]), 3)
        informe = Path(self.carpeta.name) / "t1_resumen.md"
        self.assertTrue(informe.exists())
        self.assertIn("# Evaluación con variabilidad de datos — corrida t1", informe.read_text(encoding="utf-8"))
        self.assertIn("Informe en Markdown", texto)

    def test_repetir_el_nombre_de_una_corrida_se_rechaza_y_reanudar_la_continua(self):
        LLM.plan = PLAN_FUERA
        base = ("--escenario", "S08", "--repeticiones", "1", "--corrida", "t2", "--carpeta", self.carpeta.name, "--tpm", "0")
        self.assertEqual(self.main(*base, responder=A.responder_con_traza)[0], 0)
        self.salida.clear()
        codigo, texto = self.main(*base, responder=A.responder_con_traza)
        self.assertEqual(codigo, 2)
        self.assertIn("Ya existe la corrida 't2'", texto)
        self.salida.clear()
        codigo, texto = self.main(*base, "--reanudar", responder=A.responder_con_traza)
        self.assertEqual(codigo, 0)
        self.assertIn("Reanudando: 3 ya hechas, 0 pendientes", texto)

    def test_resumir_un_archivo_existente(self):
        LLM.plan = PLAN_FUERA
        self.main("--escenario", "S08", "--repeticiones", "2", "--corrida", "t3", "--carpeta", self.carpeta.name, "--tpm", "0", responder=A.responder_con_traza)
        (Path(self.carpeta.name) / "t3_resumen.md").unlink()
        self.salida.clear()
        codigo, texto = self.main("--resumir", str(Path(self.carpeta.name) / "t3.jsonl"), responder=self.no_debe_llamarse)
        self.assertEqual(codigo, 0)
        self.assertTrue((Path(self.carpeta.name) / "t3_resumen.md").exists())
        self.assertIn("Ejecuciones: 6", texto)

    def test_resumir_un_archivo_inexistente(self):
        codigo, texto = self.main("--resumir", str(Path(self.carpeta.name) / "no_existe.jsonl"))
        self.assertEqual(codigo, 1)
        self.assertIn("No hay ejecuciones", texto)

    def test_las_opciones_por_defecto(self):
        a = C.construir_parser().parse_args([])
        self.assertEqual((a.tpm, a.repeticiones, a.reanudar, a.rapido, a.escenario), (C.TPM_POR_DEFECTO, None, False, False, []))


class TestLaHerramientaDeEscrituraEnLaEvaluacion(Base):
    """Regresión: la primera corrida real dio 0% en S12 porque el ejecutor no pasaba el estado de la sesión."""

    def correr_s12(self, variante):
        from unittest import mock
        e = ejecucion("S12", variante)
        LLM.planes = [PLAN_NORMATIVO, {"tipo": "redactar", "motivo": "m", "pasos": []}]
        with mock.patch.object(A, "CARPETA_BORRADORES", str(Path(self.carpeta.name) / "borradores")):
            return C.ejecutar_una(e, A.responder_con_traza, "c1")

    def test_el_borrador_se_genera_en_la_variante_formal(self):
        r = self.correr_s12("formal")
        self.assertEqual([t["plan"] for t in r["turnos"]], ["simple", "redactar"])
        self.assertIn("[COMPLETAR]", r["turnos"][1]["respuesta"])
        self.assertNotIn("Todavía no tengo una consulta tuya", r["turnos"][1]["respuesta"])
        self.assertTrue(r["evaluacion"]["pasa"], r["evaluacion"]["hechos"])

    def test_el_borrador_se_genera_en_la_variante_coloquial(self):
        self.assertTrue(self.correr_s12("coloquial")["evaluacion"]["pasa"])

    def test_el_borrador_incluye_la_consulta_anterior_de_la_misma_ejecucion(self):
        texto = self.correr_s12("formal")["turnos"][1]["respuesta"]
        self.assertIn("Suspendí un semestre, ¿eso afecta mi gratuidad?", texto)

    def test_cada_ejecucion_tiene_su_propio_estado(self):
        from unittest import mock
        e = ejecucion("S12", "formal")
        LLM.planes = [PLAN_NORMATIVO, {"tipo": "redactar", "motivo": "m", "pasos": []},
                      {"tipo": "redactar", "motivo": "m", "pasos": []}]    # la 2.ª ejecución pide redactar sin consulta previa
        e_solo_redactar = C.Ejecucion(E.Escenario(id="X", nombre="x", familia="x", variantes=(E.Variante("v", ("Redáctame una solicitud",)),),
                                                   plan_esperado=("redactar",), exige_cita=False),
                                      E.Variante("v", ("Redáctame una solicitud",)), 1)
        with mock.patch.object(A, "CARPETA_BORRADORES", str(Path(self.carpeta.name) / "b")):
            C.ejecutar_una(e, A.responder_con_traza, "c1")
            r = C.ejecutar_una(e_solo_redactar, A.responder_con_traza, "c1")
        self.assertIn("Todavía no tengo una consulta tuya", r["turnos"][0]["respuesta"])


class TestAgenteRealParaLaEvaluacion(unittest.TestCase):
    def test_los_borradores_de_la_evaluacion_van_a_la_carpeta_de_la_corrida(self):
        from unittest import mock
        with mock.patch.object(A, "CARPETA_BORRADORES", "borradores"):
            responder = C._agente_real("registros/evaluacion", "c9")
            self.assertEqual(Path(A.CARPETA_BORRADORES), Path("registros/evaluacion/c9_borradores"))
        self.assertIs(responder, A.responder_con_traza)


def _registro_guardado(id_escenario, variante, repeticion, respuesta, plan, pasa, **kw):
    """Un registro como el que escribe una corrida, con el veredicto que se calculó entonces."""
    metricas = {"tiempos_ms": {"total": 1000.0}, "llm": {"tokens_total": 500, "llamadas": 2}, "reintentos": {"cantidad": 0},
                "plan": {"tipo": plan, "fuentes": [], "respaldo": False}, "respuesta": {"cortada": False}, "pii_enmascarado": False}
    return {"escenario": id_escenario, "nombre": "x", "familia": "x", "variante": variante, "repeticion": repeticion,
            "turnos": [{"pregunta": "p", "respuesta": respuesta, "plan": plan, "metricas": metricas, "error": None}],
            "totales": {"latencia_ms": 1000.0, "tokens": 500, "llamadas": 2, "reintentos": 0},
            "evaluacion": {"pasa": pasa, "pasa_estricto": pasa, "hechos": {}, "prohibidos": [], "plan_ok": True, "cita_ok": True,
                           "citas_no_verificadas": 0, "pii_ok": True, "pii_enmascarado_ok": True, "error": False,
                           "fraccion_hechos": 1.0, "brecha_conocida": False}}


class TestUnirYReevaluarCorridas(Base):
    def escribir(self, nombre, registros):
        ruta = Path(self.carpeta.name) / f"{nombre}.jsonl"
        for r in registros:
            C.escribir_ejecucion(ruta, r)
        return str(ruta)

    S01_BUENA = POR_ID["S01"].variantes[0].ejemplo

    def test_si_una_ejecucion_esta_en_dos_archivos_manda_la_del_ultimo(self):
        a = self.escribir("a", [_registro_guardado("S01", "formal", 1, "viejo", "simple", False),
                                _registro_guardado("S01", "formal", 2, self.S01_BUENA, "simple", True)])
        b = self.escribir("b", [_registro_guardado("S01", "formal", 1, self.S01_BUENA, "simple", True)])
        registros, invalidas = C.cargar_corridas([a, b], reevaluar=False)
        self.assertEqual(len(registros), 2)
        self.assertEqual(invalidas, 0)
        por_rep = {r["repeticion"]: r["turnos"][0]["respuesta"] for r in registros}
        self.assertEqual(por_rep[1], self.S01_BUENA)

    def test_reevaluar_recalcula_el_veredicto_con_los_criterios_actuales(self):
        # guardado como "no pasa", pero la respuesta sí cumple los criterios actuales
        ruta = self.escribir("a", [_registro_guardado("S01", "formal", 1, self.S01_BUENA, "simple", False)])
        self.assertFalse(C.cargar_corridas([ruta], reevaluar=False)[0][0]["evaluacion"]["pasa"])
        self.assertTrue(C.cargar_corridas([ruta], reevaluar=True)[0][0]["evaluacion"]["pasa"])

    def test_un_criterio_mas_exigente_cambia_un_acierto_en_fallo(self):
        # S13 aprobaba toda respuesta que mencionara el FUAS; ahora exige una negativa explícita
        ruta = self.escribir("a", [_registro_guardado("S13", "ingresos_del_grupo", 1, "Para eso debes completar el FUAS.", "simple", True)])
        self.assertTrue(C.cargar_corridas([ruta], reevaluar=False)[0][0]["evaluacion"]["pasa"])
        self.assertFalse(C.cargar_corridas([ruta], reevaluar=True)[0][0]["evaluacion"]["pasa"])

    def test_un_escenario_que_ya_no_existe_conserva_lo_guardado(self):
        ruta = self.escribir("a", [_registro_guardado("S99", "x", 1, "texto", "simple", True)])
        self.assertTrue(C.cargar_corridas([ruta], reevaluar=True)[0][0]["evaluacion"]["pasa"])

    def test_cuenta_las_lineas_invalidas_de_todos_los_archivos(self):
        ruta = self.escribir("a", [_registro_guardado("S01", "formal", 1, self.S01_BUENA, "simple", True)])
        with open(ruta, "a", encoding="utf-8") as f:
            f.write("basura\n")
        self.assertEqual(C.cargar_corridas([ruta, ruta])[1], 2)

    def main(self, *argumentos):
        salida = []
        codigo = C.main(list(argumentos), imprimir=salida.append)
        return codigo, "\n".join(salida)

    def test_resumir_varias_corridas_genera_un_informe_de_la_union(self):
        a = self.escribir("a", [_registro_guardado("S01", "formal", 1, "viejo", "simple", False)])
        b = self.escribir("b", [_registro_guardado("S01", "formal", 1, self.S01_BUENA, "simple", True),
                                _registro_guardado("S03", "formal", 1, POR_ID["S03"].variantes[0].ejemplo, "simple", True)])
        codigo, texto = self.main("--resumir", a, b)
        self.assertEqual(codigo, 0)
        self.assertIn("2 ejecuciones de 2 archivo(s), reevaluadas con los criterios actuales.", texto)
        self.assertTrue((Path(self.carpeta.name) / "a_union_resumen.md").exists())

    def test_con_un_solo_archivo_el_informe_conserva_su_nombre(self):
        a = self.escribir("a", [_registro_guardado("S01", "formal", 1, self.S01_BUENA, "simple", True)])
        self.main("--resumir", a)
        self.assertTrue((Path(self.carpeta.name) / "a_resumen.md").exists())

    def test_sin_reevaluar_conserva_el_veredicto_guardado(self):
        a = self.escribir("a", [_registro_guardado("S13", "ingresos_del_grupo", 1, "Para eso debes completar el FUAS.", "simple", True)])
        _, texto = self.main("--resumir", a, "--sin-reevaluar")
        self.assertIn("con el veredicto guardado", texto)
        self.assertIn("Ejecuciones: 1", texto)


class TestFormatoDeLaSalida(unittest.TestCase):
    def test_los_numeros_se_muestran_redondeados_y_con_separador_de_miles(self):
        from src.evaluation.evaluacion import resumir
        registro = _registro_guardado("S01", "formal", 1, "x", "simple", True)
        registro["totales"]["latencia_ms"] = 7189.050000000001
        registro["totales"]["tokens"] = 5503.8
        salida = []
        C.imprimir_resumen(resumir([registro]), salida.append)
        texto = "\n".join(salida)
        self.assertNotIn("7189.05", texto)
        self.assertNotIn("0000", texto)
        self.assertIn("p95 7.189 ms", texto)


class TestDetalleEnLaConsola(Base):
    def corrida(self):
        ruta = Path(self.carpeta.name) / "d.jsonl"
        buena = POR_ID["S01"].variantes[0].ejemplo
        C.escribir_ejecucion(ruta, _registro_guardado("S01", "formal", 1, buena, "simple", True))
        C.escribir_ejecucion(ruta, _registro_guardado("S05", "formal", 1, "No sé nada.", "simple", False))
        return str(ruta)

    def main(self, *argumentos):
        salida = []
        codigo = C.main(list(argumentos), imprimir=salida.append)
        return codigo, "\n".join(salida)

    def test_detalle_imprime_las_respuestas_de_los_escenarios_pedidos(self):
        codigo, texto = self.main("--resumir", self.corrida(), "--detalle", "S05")
        self.assertEqual(codigo, 0)
        self.assertIn("S05 / formal / repetición 1: NO PASA", texto)
        self.assertIn("No sé nada.", texto)
        self.assertIn("hechos: responsabilidad_del_estudiante=FALTA, extension_del_plazo=FALTA", texto)
        self.assertNotIn("S01 / formal / repetición 1: PASA", texto)
        self.assertIn("Ejecuciones: 2", texto)       # y además imprime el resumen de siempre

    def test_se_pueden_pedir_varios_escenarios(self):
        _, texto = self.main("--resumir", self.corrida(), "--detalle", "S01", "S05")
        self.assertIn("S01 / formal / repetición 1", texto)
        self.assertIn("S05 / formal / repetición 1", texto)

    def test_detalle_sin_resumir_se_rechaza_con_un_ejemplo(self):
        codigo, texto = self.main("--detalle", "S05")
        self.assertEqual(codigo, 2)
        self.assertIn("--detalle se usa junto con --resumir", texto)

    def test_un_escenario_desconocido_en_el_detalle_se_rechaza(self):
        codigo, texto = self.main("--resumir", self.corrida(), "--detalle", "S99")
        self.assertEqual(codigo, 2)
        self.assertIn("S99", texto)


TPD_MSG = ("Error code: 429 - Rate limit reached for model openai/gpt-oss-120b in organization org_x service tier on_demand on "
           "tokens per day (TPD): Limit 200000, Used 193487, Requested 7464. Please try again in 6m50.832s.")
TPM_MSG = ("Error code: 429 - Rate limit reached for model openai/gpt-oss-120b on tokens per minute (TPM): Limit 8000, "
           "Used 4044, Requested 4319. Please try again in 1.0s.")


class TestLimiteDiarioDeTokens(Base):
    def test_distingue_el_limite_diario_del_limite_por_minuto(self):
        self.assertTrue(C.es_limite_diario(Exception(TPD_MSG)))
        self.assertTrue(C.es_limite_diario(Exception("rate limit on tokens per day")))
        self.assertTrue(C.es_limite_diario(Exception("Limit reached (TPD)")))
        self.assertFalse(C.es_limite_diario(Exception(TPM_MSG)))
        self.assertFalse(C.es_limite_diario(Exception("Error code: 401 invalid api key")))

    def test_una_ejecucion_que_choca_con_el_limite_diario_no_se_registra_como_error_del_agente(self):
        LLM.plan = PLAN_FUERA
        LLM.fallas["planificador"] = [TPD_MSG]
        with self.assertRaises(C.LimiteDiarioAlcanzado):
            C.ejecutar_una(ejecucion("S08", "saludo"), A.responder_con_traza, "c1")

    def test_el_limite_por_minuto_que_persiste_si_se_registra_como_error(self):
        from unittest import mock
        import contextlib
        import io
        LLM.plan = PLAN_FUERA
        LLM.fallas["planificador"] = [TPM_MSG] * 3
        with mock.patch.object(A.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
            r = C.ejecutar_una(ejecucion("S08", "saludo"), A.responder_con_traza, "c1")
        self.assertTrue(r["evaluacion"]["error"])

    def correr(self, responder, ejecuciones, reanudar=False, **kw):
        return C.correr(ejecuciones, responder, "c1", self.carpeta.name, None, reanudar, self.salida.append, **kw)

    def responder_que_falla_en_la_llamada(self, numero):
        llamadas = []

        def responder(*args, **kwargs):
            llamadas.append(1)
            if len(llamadas) == numero:
                raise Exception(TPD_MSG)
            return A.responder_con_traza(*args, **kwargs)
        return responder

    def test_la_corrida_se_detiene_conserva_lo_hecho_y_no_guarda_la_ejecucion_fallida(self):
        LLM.plan = PLAN_FUERA
        ejecuciones = C.generar_ejecuciones(repeticiones=1, solo_ids=["S08"])
        with self.assertRaises(C.CorridaInterrumpida) as contexto:
            self.correr(self.responder_que_falla_en_la_llamada(2), ejecuciones)
        self.assertEqual(len(contexto.exception.registros), 1)
        self.assertIn("agotó los tokens del día", contexto.exception.motivo)
        guardadas = leer_registros(Path(self.carpeta.name) / "c1.jsonl")[0]
        self.assertEqual([r["variante"] for r in guardadas], ["saludo"])

    def test_se_puede_reanudar_al_dia_siguiente_sin_repetir_lo_hecho(self):
        LLM.plan = PLAN_FUERA
        ejecuciones = C.generar_ejecuciones(repeticiones=1, solo_ids=["S08"])
        with self.assertRaises(C.CorridaInterrumpida):
            self.correr(self.responder_que_falla_en_la_llamada(2), ejecuciones)
        registros = self.correr(A.responder_con_traza, ejecuciones, reanudar=True)
        self.assertEqual(sorted(r["variante"] for r in registros), ["agradecimiento", "saludo", "tema_ajeno"])
        self.assertFalse(any(r["evaluacion"]["error"] for r in registros))

    def test_si_falla_la_primera_no_queda_nada_guardado(self):
        LLM.plan = PLAN_FUERA
        with self.assertRaises(C.CorridaInterrumpida) as contexto:
            self.correr(self.responder_que_falla_en_la_llamada(1), C.generar_ejecuciones(repeticiones=1, solo_ids=["S08"]))
        self.assertEqual(contexto.exception.registros, [])


class TestPresupuestoDeTokens(Base):
    def correr(self, ejecuciones, presupuesto, reanudar=False):
        return C.correr(ejecuciones, A.responder_con_traza, "c1", self.carpeta.name, None, reanudar, self.salida.append,
                        presupuesto_tokens=presupuesto)

    def setUp(self):
        super().setUp()
        LLM.plan = PLAN_FUERA
        LLM.uso = {"input_tokens": 800, "output_tokens": 700}    # 1.500 tokens por consulta, igual que la estimación
        self.ejecuciones = C.generar_ejecuciones(repeticiones=1, solo_ids=["S08"])

    def test_se_detiene_antes_de_pasarse_del_presupuesto(self):
        with self.assertRaises(C.CorridaInterrumpida) as contexto:
            self.correr(self.ejecuciones, 3000)
        self.assertEqual(len(contexto.exception.registros), 2)
        self.assertIn("presupuesto de 3.000 tokens alcanzado", contexto.exception.motivo)
        self.assertIn("quedan 1 ejecuciones", contexto.exception.motivo)

    def test_no_empieza_una_ejecucion_que_lo_superaria(self):
        with self.assertRaises(C.CorridaInterrumpida) as contexto:
            self.correr(self.ejecuciones, 4000)       # tras 2 consultas van 3.000; otra más serían 4.500
        self.assertEqual(len(contexto.exception.registros), 2)

    def test_un_presupuesto_menor_que_una_ejecucion_no_ejecuta_nada(self):
        with self.assertRaises(C.CorridaInterrumpida) as contexto:
            self.correr(self.ejecuciones, 100)
        self.assertEqual(contexto.exception.registros, [])

    def test_sin_presupuesto_o_con_uno_suficiente_corre_todo(self):
        self.assertEqual(len(self.correr(self.ejecuciones, None)), 3)

    def test_al_dia_siguiente_se_completa_con_reanudar(self):
        with self.assertRaises(C.CorridaInterrumpida):
            self.correr(self.ejecuciones, 3000)
        registros = self.correr(self.ejecuciones, 3000, reanudar=True)
        self.assertEqual(len(registros), 3)

    def test_el_presupuesto_cuenta_los_tokens_reales_de_la_corrida_actual(self):
        LLM.uso = {"input_tokens": 100, "output_tokens": 100}     # cada consulta gasta solo 200: caben las tres en 3.000 estimados
        self.assertEqual(len(self.correr(self.ejecuciones, 3000)), 3)


class TestComandosDelLimiteDiario(Base):
    def main(self, *argumentos, responder=None):
        salida = []
        codigo = C.main(list(argumentos), responder=responder, imprimir=salida.append)
        return codigo, "\n".join(salida)

    def test_dry_run_avisa_si_la_corrida_supera_el_limite_diario(self):
        _, texto = self.main("--dry-run")
        self.assertIn("Aviso: supera los 200.000 tokens diarios del tier gratuito de Groq", texto)
        self.assertIn("--presupuesto-tokens 165000", texto)

    def test_no_avisa_si_cabe_en_un_dia(self):
        _, texto = self.main("--dry-run", "--rapido")
        self.assertNotIn("Aviso", texto)

    def test_con_presupuesto_dice_cuantos_dias_hacen_falta(self):
        _, texto = self.main("--dry-run", "--presupuesto-tokens", "165000")
        self.assertIn("Con 165.000 tokens por día, hacen falta 3 día(s).", texto)
        self.assertNotIn("Aviso", texto)

    def test_una_corrida_interrumpida_por_el_limite_diario_da_el_comando_exacto_para_seguir(self):
        LLM.plan = PLAN_FUERA
        llamadas = []

        def responder(*args, **kwargs):
            llamadas.append(1)
            if len(llamadas) == 2:
                raise Exception(TPD_MSG)
            return A.responder_con_traza(*args, **kwargs)
        codigo, texto = self.main("--escenario", "S08", "--repeticiones", "1", "--corrida", "q1", "--carpeta", self.carpeta.name,
                                  "--tpm", "0", responder=responder)
        self.assertEqual(codigo, 3)
        self.assertIn("Corrida interrumpida: el proveedor agotó los tokens del día.", texto)
        self.assertIn("Lo ya hecho quedó guardado (1 ejecuciones).", texto)
        self.assertIn("python -m src.evaluation.correr_escenarios --corrida q1 --reanudar --repeticiones 1 --escenario S08 --tpm 0", texto)
        self.assertIn("Ejecuciones: 1", texto)       # y resume lo que alcanzó a hacerse

    def test_si_no_alcanzo_a_hacer_nada_no_intenta_resumir(self):
        def responder(*args, **kwargs):
            raise Exception(TPD_MSG)
        codigo, texto = self.main("--escenario", "S08", "--repeticiones", "1", "--corrida", "q2", "--carpeta", self.carpeta.name,
                                  "--tpm", "0", responder=responder)
        self.assertEqual(codigo, 3)
        self.assertNotIn("Ejecuciones:", texto)

    def test_el_comando_para_reanudar_solo_incluye_las_opciones_usadas(self):
        base = C.construir_parser().parse_args([])
        self.assertEqual(C.comando_para_reanudar(base, "x"), "python -m src.evaluation.correr_escenarios --corrida x --reanudar")
        completo = C.construir_parser().parse_args(["--rapido", "--repeticiones", "2", "--escenario", "S01", "--escenario", "S06",
                                                    "--tpm", "6000", "--presupuesto-tokens", "165000"])
        self.assertEqual(C.comando_para_reanudar(completo, "x"),
                         "python -m src.evaluation.correr_escenarios --corrida x --reanudar --rapido --repeticiones 2 "
                         "--escenario S01 --escenario S06 --tpm 6000 --presupuesto-tokens 165000")


if __name__ == "__main__":
    unittest.main()