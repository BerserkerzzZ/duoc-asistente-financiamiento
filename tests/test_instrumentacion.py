"""Pruebas de la instrumentación del agente: métricas por turno y enmascarado de datos personales en la entrada."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import _entorno
except ImportError:
    from tests import _entorno

import src.agent.agente_planificado as A
from src.memory.corto_plazo import MemoriaCortoPlazo

LLM = _entorno.LLM
MSG_429 = "Error code: 429 - Rate limit reached ... Please try again in 1.0s. Need more tokens?"
RUT = "12.345.678-9"
PREGUNTA_CON_RUT = f"Soy {RUT}, ¿suspender un semestre afecta mi gratuidad?"


def paso(orden, fuente, consulta):
    return {"orden": orden, "fuente": fuente, "consulta": consulta}


def calculo(orden, **parametros):
    return {"orden": orden, "fuente": "calculo", "parametros": parametros}


class LargoPlazoFalso:
    usuario = "ana"
    mejor_puntaje = 0.61

    def __init__(self):
        self.guardados = []

    def recuperar(self, pregunta, excluir_sesion=None):
        return [{"pregunta": "¿Qué pasa si suspendo?", "resumen": "r", "score": 0.61}]

    def guardar_turno(self, session_id, pregunta, respuesta):
        self.guardados.append((session_id, pregunta, respuesta))


class Base(unittest.TestCase):
    def setUp(self):
        _entorno.reiniciar_todo()
        self.registros = []

    def con_plan(self, tipo, pasos=(), motivo="m"):
        LLM.plan = {"tipo": tipo, "motivo": motivo, "pasos": list(pasos)}

    def turno(self, pregunta="¿Qué pasa si suspendo?", **kw):
        kw.setdefault("observador", self.registros.append)
        return A.responder_con_traza(pregunta, **kw)

    def mixta(self):
        self.con_plan("mixta", [paso(1, "duoc", "suspensión"), paso(2, "mineduc", "efecto en gratuidad")])


class TestRegistroDeMetricas(Base):
    def test_el_observador_recibe_el_mismo_registro_que_queda_en_la_salida(self):
        self.mixta()
        salida = self.turno("Suspendí un semestre, ¿afecta mi gratuidad?")
        self.assertEqual(len(self.registros), 1)
        self.assertIs(self.registros[0], salida["metricas"])
        self.assertEqual(self.registros[0]["version"], 1)

    def test_sin_observador_la_salida_trae_igual_las_metricas(self):
        self.mixta()
        self.assertIn("metricas", A.responder_con_traza("Suspendí un semestre, ¿afecta mi gratuidad?"))

    def test_datos_del_plan(self):
        self.mixta()
        plan = self.turno()["metricas"]["plan"]
        self.assertEqual(plan, {"tipo": "mixta", "n_pasos": 2, "fuentes": ["duoc", "mineduc"], "respaldo": False})

    def test_un_plan_de_respaldo_queda_marcado(self):
        LLM.plan = "esto no es un plan"
        plan = self.turno()["metricas"]["plan"]
        self.assertEqual((plan["tipo"], plan["respaldo"]), ("mixta", True))

    def test_tiempos_por_etapa_y_por_paso(self):
        self.mixta()
        t = self.turno()["metricas"]["tiempos_ms"]
        for etapa in ("planificador", "memoria", "recuperacion", "generacion", "escritura", "total"):
            self.assertGreaterEqual(t[etapa], 0)
        self.assertLessEqual(sum(t[e] for e in ("planificador", "memoria", "recuperacion", "generacion", "escritura")), t["total"] + 1)
        self.assertEqual([(p["orden"], p["fuente"]) for p in t["pasos"]], [(1, "duoc"), (2, "mineduc")])
        self.assertTrue(all(p["ms"] >= 0 for p in t["pasos"]))

    def test_tokens_de_cada_llamada_al_modelo(self):
        self.mixta()
        LLM.uso = {"input_tokens": 100, "output_tokens": 50}
        llm = self.turno()["metricas"]["llm"]
        self.assertEqual(llm, {"llamadas": 2, "tokens_entrada": 200, "tokens_salida": 100, "tokens_total": 300,
                               "llamadas_sin_uso": 0, "tokens_por_etapa": {"planificador": 150, "respuesta": 150}})

    def test_si_el_proveedor_no_informa_tokens_se_deja_constancia(self):
        self.mixta()
        llm = self.turno()["metricas"]["llm"]
        self.assertEqual((llm["llamadas"], llm["tokens_total"], llm["llamadas_sin_uso"]), (2, 0, 2))

    def test_el_consumo_es_por_turno_y_no_acumulado(self):
        self.mixta()
        LLM.uso = {"input_tokens": 10, "output_tokens": 5}
        primero = self.turno()["metricas"]["llm"]["tokens_total"]
        segundo = self.turno()["metricas"]["llm"]["tokens_total"]
        self.assertEqual((primero, segundo), (30, 30))

    def test_un_saludo_solo_usa_el_planificador(self):
        self.con_plan("fuera_de_alcance")
        m = self.turno("hola")["metricas"]
        self.assertEqual(m["llm"]["llamadas"], 1)
        self.assertEqual(m["respuesta"]["tipo"], "fuera_de_alcance")
        self.assertEqual(m["recuperacion"]["fragmentos"], 0)
        self.assertEqual(m["tiempos_ms"]["generacion"], 0.0)

    def test_un_borrador_registra_la_etapa_de_escritura(self):
        estado = A.EstadoSesion()
        estado.registrar("Suspendí un semestre, ¿afecta mi gratuidad?", [])
        self.con_plan("redactar")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(A, "CARPETA_BORRADORES", str(Path(d) / "b")):
            m = self.turno("Redáctame una solicitud", estado=estado)["metricas"]
        self.assertEqual(m["respuesta"]["tipo"], "borrador")
        self.assertGreaterEqual(m["tiempos_ms"]["escritura"], 0)
        self.assertEqual(m["llm"]["llamadas"], 1)

    def test_fragmentos_recuperados_por_fuente(self):
        self.mixta()
        self.assertEqual(self.turno()["metricas"]["recuperacion"]["por_fuente"], {"duoc": 1, "mineduc": 1})
        self.assertEqual(self.registros[0]["recuperacion"]["fragmentos"], 2)

    def test_el_calculo_no_cuenta_como_fragmento_recuperado(self):
        self.con_plan("simple", [calculo(1, semestres_de_exceso=3), paso(2, "mineduc", "cobro máximo")])
        r = self.turno("Me pasé 3 semestres, ¿cuánto pueden cobrarme?")["metricas"]["recuperacion"]
        self.assertEqual((r["fragmentos"], r["por_fuente"]), (1, {"mineduc": 1}))

    def test_estadisticas_de_la_respuesta(self):
        self.mixta()
        LLM.respuesta = "Dato [F1]. Otro dato [F99]."
        salida = self.turno()
        r = salida["metricas"]["respuesta"]
        self.assertEqual(r["tipo"], "normativa")
        self.assertEqual(r["caracteres"], len(salida["respuesta"]))
        self.assertEqual((r["citas_unicas"], r["citas_no_verificadas"]), (1, 1))
        self.assertFalse(r["cortada"])

    def test_respuesta_cortada_y_nota_de_lectura_alternativa(self):
        self.con_plan("simple", [calculo(1, semestres_de_exceso=3), paso(2, "mineduc", "cobro máximo")])
        LLM.respuesta = "El tope es el total [F1]"
        LLM.finish_reason = "length"
        r = self.turno("Me pasé 3 semestres, ¿cuánto pueden cobrarme?")["metricas"]["respuesta"]
        self.assertTrue(r["cortada"])
        self.assertTrue(r["nota_lectura_alternativa"])

    def test_etiquetas_sesion_y_usuario(self):
        self.mixta()
        memoria = MemoriaCortoPlazo("sx", coleccion=_entorno.ColeccionFalsa())
        m = self.turno(memoria=memoria, largo_plazo=LargoPlazoFalso(), etiquetas={"escenario": "e1", "repeticion": 3})["metricas"]
        self.assertEqual((m["session_id"], m["usuario"]), ("sx", "ana"))
        self.assertEqual(m["etiquetas"], {"escenario": "e1", "repeticion": 3})

    def test_datos_de_la_memoria_de_largo_plazo(self):
        self.mixta()
        r = self.turno(memoria=MemoriaCortoPlazo("sy", coleccion=_entorno.ColeccionFalsa()), largo_plazo=LargoPlazoFalso())["metricas"]["recuperacion"]
        self.assertEqual((r["largo_plazo_recuperados"], r["largo_plazo_mejor_similitud"]), (1, 0.61))

    def test_sin_memoria_de_largo_plazo_no_hay_similitud(self):
        self.mixta()
        r = self.turno()["metricas"]["recuperacion"]
        self.assertEqual((r["largo_plazo_recuperados"], r["largo_plazo_mejor_similitud"]), (0, None))

    def test_el_registro_enmascara_la_pregunta(self):
        self.mixta()
        m = self.turno(PREGUNTA_CON_RUT)["metricas"]
        self.assertNotIn(RUT, m["pregunta"])
        self.assertTrue(m["pii_enmascarado"])


class TestReintentosEnLasMetricas(Base):
    def test_un_429_queda_contado_con_su_espera(self):
        self.mixta()
        LLM.fallas["planificador"] = [MSG_429]
        with mock.patch.object(A.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
            m = self.turno()["metricas"]
        self.assertEqual(m["reintentos"], {"cantidad": 1, "espera_s": 1.5})
        self.assertEqual(m["llm"]["llamadas"], 2)   # el intento fallido no cuenta como llamada exitosa

    def test_un_turno_sin_limite_de_tasa_no_tiene_reintentos(self):
        self.mixta()
        self.assertEqual(self.turno()["metricas"]["reintentos"], {"cantidad": 0, "espera_s": 0})

    def test_los_reintentos_de_un_turno_no_pasan_al_siguiente(self):
        self.mixta()
        LLM.fallas["respuesta"] = [MSG_429]
        with mock.patch.object(A.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
            primero = self.turno()["metricas"]["reintentos"]["cantidad"]
            segundo = self.turno()["metricas"]["reintentos"]["cantidad"]
        self.assertEqual((primero, segundo), (1, 0))


class TestErroresEnLasMetricas(Base):
    def test_un_error_del_modelo_se_registra_y_se_propaga(self):
        self.mixta()
        LLM.fallas["planificador"] = ["Error code: 401 invalid api key"]
        with self.assertRaises(Exception):
            self.turno()
        self.assertEqual(len(self.registros), 1)
        registro = self.registros[0]
        self.assertEqual(registro["error"]["tipo"], "Exception")
        self.assertIn("401", registro["error"]["mensaje"])
        self.assertIsNone(registro["plan"])
        self.assertIsNone(registro["respuesta"])

    def test_el_error_ocurrido_en_la_generacion_conserva_el_plan_y_la_recuperacion(self):
        self.mixta()
        LLM.fallas["respuesta"] = ["Error code: 500 servidor caído"]
        with self.assertRaises(Exception):
            self.turno()
        registro = self.registros[0]
        self.assertEqual(registro["plan"]["tipo"], "mixta")
        self.assertIn("generacion", registro["tiempos_ms"])
        self.assertIsNotNone(registro["error"])

    def test_los_mensajes_de_error_se_enmascaran(self):
        self.mixta()
        LLM.fallas["planificador"] = [f"fallo con el RUT {RUT}"]
        with self.assertRaises(Exception):
            self.turno()
        self.assertNotIn(RUT, self.registros[0]["error"]["mensaje"])

    def test_si_el_observador_falla_el_agente_responde_igual(self):
        self.mixta()

        def observador_roto(registro):
            raise RuntimeError("disco lleno")
        errores = io.StringIO()
        with contextlib.redirect_stderr(errores):
            salida = A.responder_con_traza("¿Qué pasa si suspendo?", observador=observador_roto)
        self.assertEqual(salida["respuesta"], "RESPUESTA SIMULADA")
        self.assertIn("No se pudo registrar la métrica: disco lleno", errores.getvalue())

    def test_el_error_original_no_se_oculta_si_tambien_falla_el_observador(self):
        self.mixta()
        LLM.fallas["planificador"] = ["Error code: 401 invalid api key"]

        def observador_roto(registro):
            raise RuntimeError("disco lleno")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(Exception, "401"):
            A.responder_con_traza("¿Qué pasa si suspendo?", observador=observador_roto)


class TestEntradaEnmascarada(Base):
    def todo_lo_enviado_al_modelo(self):
        return str(LLM.capturas)

    def test_el_modelo_nunca_ve_el_rut(self):
        self.mixta()
        self.turno(PREGUNTA_CON_RUT, memoria=MemoriaCortoPlazo("s1", coleccion=_entorno.ColeccionFalsa()))
        enviado = self.todo_lo_enviado_al_modelo()
        self.assertNotIn(RUT, enviado)
        self.assertIn("[RUT]", LLM.capturas["planificador"][0][1]["content"])

    def test_la_memoria_de_corto_plazo_guarda_solo_la_version_enmascarada(self):
        self.mixta()
        coleccion = _entorno.ColeccionFalsa()
        self.turno(PREGUNTA_CON_RUT, memoria=MemoriaCortoPlazo("s2", coleccion=coleccion))
        self.assertTrue(all(RUT not in d["contenido"] for d in coleccion.docs))
        self.assertTrue(any("[RUT]" in d["contenido"] for d in coleccion.docs))

    def test_el_historial_que_ve_el_modelo_en_el_turno_siguiente_tambien_esta_enmascarado(self):
        self.mixta()
        memoria = MemoriaCortoPlazo("s3", coleccion=_entorno.ColeccionFalsa())
        self.turno(PREGUNTA_CON_RUT, memoria=memoria)
        self.turno("¿y si fueran dos?", memoria=memoria)
        self.assertNotIn(RUT, self.todo_lo_enviado_al_modelo())

    def test_el_estado_y_el_largo_plazo_reciben_la_version_enmascarada(self):
        self.mixta()
        estado, largo = A.EstadoSesion(), LargoPlazoFalso()
        self.turno(PREGUNTA_CON_RUT, estado=estado, largo_plazo=largo)
        self.assertNotIn(RUT, estado.preguntas[0])
        self.assertNotIn(RUT, largo.guardados[0][1])

    def test_la_salida_informa_que_se_enmascaro_y_cual_es_la_version_limpia(self):
        self.mixta()
        salida = self.turno(PREGUNTA_CON_RUT)
        self.assertTrue(salida["pii_enmascarado"])
        self.assertEqual(salida["pregunta_enmascarada"], "Soy [RUT], ¿suspender un semestre afecta mi gratuidad?")

    def test_sin_datos_personales_la_pregunta_pasa_igual(self):
        self.mixta()
        salida = self.turno("¿Qué pasa si suspendo?")
        self.assertFalse(salida["pii_enmascarado"])
        self.assertEqual(salida["pregunta_enmascarada"], "¿Qué pasa si suspendo?")
        self.assertFalse(salida["metricas"]["pii_enmascarado"])

    def test_correo_y_telefono_tambien_se_enmascaran(self):
        for dato in ("ana.perez@correo.cl", "+56 9 1234 5678", "912345678"):
            with self.subTest(dato=dato):
                _entorno.reiniciar_todo()
                self.mixta()
                salida = self.turno(f"Escríbanme a {dato}, ¿puedo suspender?")
                self.assertTrue(salida["pii_enmascarado"])
                self.assertNotIn(dato, self.todo_lo_enviado_al_modelo())

    def test_aunque_haya_un_error_la_pregunta_registrada_esta_enmascarada(self):
        self.mixta()
        LLM.fallas["planificador"] = ["Error code: 401 invalid api key"]
        with self.assertRaises(Exception):
            self.turno(PREGUNTA_CON_RUT)
        self.assertNotIn(RUT, self.registros[0]["pregunta"])
        self.assertTrue(self.registros[0]["pii_enmascarado"])

    def test_un_monto_de_dinero_no_se_enmascara(self):
        self.mixta()
        salida = self.turno("el arancel más matrícula es $3.000.000, ¿cuánto pueden cobrarme?")
        self.assertFalse(salida["pii_enmascarado"])


if __name__ == "__main__":
    unittest.main()
