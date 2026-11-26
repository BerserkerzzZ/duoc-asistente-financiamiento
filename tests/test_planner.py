"""Pruebas del planificador: lectura y validación del plan que devuelve el modelo."""

import json
import types
import unittest

try:
    import _entorno
except ImportError:
    from tests import _entorno

from src.agent.planner import (
    MAX_PASOS, PROMPT_PLANIFICADOR, TIPOS_SIN_PASOS, TIPOS_VALIDOS,
    _consulta_de_respaldo, crear_plan, parsear_plan,
)

P = "Suspendí un semestre, ¿eso afecta mi gratuidad?"


def pj(pasos, tipo="simple", motivo="m"):
    return json.dumps({"tipo": tipo, "motivo": motivo, "pasos": pasos})


def duoc(orden, consulta):
    return {"orden": orden, "fuente": "duoc", "consulta": consulta}


def mineduc(orden, consulta):
    return {"orden": orden, "fuente": "mineduc", "consulta": consulta}


class TestLecturaDelPlan(unittest.TestCase):
    def test_reordena_por_orden(self):
        plan = parsear_plan(pj([mineduc(2, "efecto en gratuidad"), duoc(1, "suspensión")], tipo="mixta"), P)
        self.assertEqual([p.fuente for p in plan.pasos], ["duoc", "mineduc"])

    def test_extrae_el_json_entre_bloques_de_codigo(self):
        texto = 'Claro:\n```json\n' + pj([mineduc(1, "cálculo de ingresos")]) + '\n```'
        plan = parsear_plan(texto, P)
        self.assertEqual((plan.tipo, len(plan.pasos)), ("simple", 1))

    def test_mixta_incompleta_agrega_la_fuente_faltante(self):
        plan = parsear_plan(pj([mineduc(1, "gratuidad")], tipo="mixta"), P)
        self.assertEqual(sorted(p.fuente for p in plan.pasos), ["duoc", "mineduc"])

    def test_salidas_ilegibles_usan_el_respaldo(self):
        for entrada in ("no puedo ayudar con eso", None, '{"tipo": "mixta", "pasos": [', "[1, 2, 3]",
                        '{"tipo": "mixta", "pasos": "no es una lista"}'):
            with self.subTest(entrada=entrada):
                plan = parsear_plan(entrada, P)
                self.assertIn("respaldo", plan.motivo)
                self.assertEqual([p.fuente for p in plan.pasos], ["duoc", "mineduc"])

    def test_tipo_o_fuente_invalidos_o_sin_pasos_usan_el_respaldo(self):
        casos = [
            '{"tipo": "otro", "motivo": "m", "pasos": []}',
            pj([{"orden": 1, "fuente": "wikipedia", "consulta": "q"}]),
            pj([]),
        ]
        for entrada in casos:
            with self.subTest(entrada=entrada):
                self.assertIn("respaldo", parsear_plan(entrada, P).motivo)

    def test_fuera_de_alcance_no_tiene_pasos_ni_respaldo(self):
        plan = parsear_plan(pj([duoc(1, "q")], tipo="fuera_de_alcance"), "hola")
        self.assertEqual((plan.tipo, plan.pasos), ("fuera_de_alcance", []))

    def test_se_recorta_a_max_pasos(self):
        pasos = [duoc(i, f"q{i}") for i in range(1, MAX_PASOS + 4)]
        self.assertEqual(len(parsear_plan(pj(pasos, tipo="multietapa"), P).pasos), MAX_PASOS)

    def test_conserva_cinco_pasos(self):
        pasos = [duoc(1, "a"), duoc(2, "b"), mineduc(3, "c"), mineduc(4, "d"), mineduc(5, "e")]
        plan = parsear_plan(pj(pasos, tipo="multietapa"), P)
        self.assertEqual([p.orden for p in plan.pasos], [1, 2, 3, 4, 5])
        self.assertEqual(MAX_PASOS, 5)

    def test_descarta_pasos_con_consulta_vacia(self):
        plan = parsear_plan(pj([duoc(1, "  "), mineduc(2, "ok")]), P)
        self.assertEqual([p.fuente for p in plan.pasos], ["mineduc"])

    def test_tolera_mayusculas_espacios_y_orden_como_texto(self):
        texto = ('{"tipo": "Mixta", "motivo": "m", "pasos": [{"orden": "2", "fuente": " Mineduc ", "consulta": "x"},'
                 ' {"orden": "1", "fuente": "DUOC", "consulta": "y"}]}')
        plan = parsear_plan(texto, P)
        self.assertEqual((plan.tipo, [p.fuente for p in plan.pasos], [p.orden for p in plan.pasos]),
                         ("mixta", ["duoc", "mineduc"], [1, 2]))

    def test_salida_cortada_guarda_la_salida_cruda(self):
        salida = 'Claro: {"tipo": "multietapa", "pasos": [{"orden": 1, "fuente": "duoc", "consulta": "suspens'
        plan = parsear_plan(salida, P)
        self.assertIn("respaldo", plan.motivo)
        self.assertEqual(plan.crudo, salida)

    def test_plan_valido_no_guarda_salida_cruda(self):
        self.assertEqual(parsear_plan(pj([duoc(1, "q")]), P).crudo, "")

    def test_la_salida_cruda_se_limita_a_600_caracteres(self):
        self.assertEqual(len(parsear_plan("x" * 5000, P).crudo), 600)


class TestBeneficioEnDuoc(unittest.TestCase):
    def test_agrega_el_beneficio_a_la_consulta_duoc_que_lo_omite(self):
        plan = parsear_plan(pj([duoc(1, "suspensión de estudios y sus efectos"), mineduc(2, "efecto en la gratuidad")], tipo="mixta"), P)
        self.assertIn("gratuidad", plan.pasos[0].consulta.lower())

    def test_no_duplica_si_ya_lo_menciona(self):
        plan = parsear_plan(pj([duoc(1, "suspensión y su impacto en la gratuidad"), mineduc(2, "efecto en la gratuidad")], tipo="mixta"), P)
        self.assertEqual(plan.pasos[0].consulta.lower().count("gratuidad"), 1)

    def test_sin_beneficio_en_la_pregunta_ni_en_el_plan_no_toca_la_consulta(self):
        plan = parsear_plan(pj([duoc(1, "suspensión de estudios y sus efectos")]), "¿qué pasa si suspendo un semestre?")
        self.assertEqual(plan.pasos[0].consulta, "suspensión de estudios y sus efectos")

    def test_en_una_pregunta_de_seguimiento_toma_el_beneficio_del_paso_mineduc(self):
        plan = parsear_plan(pj([duoc(1, "suspensión de dos semestres"), mineduc(2, "suspensión de dos semestres y gratuidad")], tipo="mixta"), "¿y si fueran dos?")
        self.assertIn("gratuidad", plan.pasos[0].consulta.lower())

    def test_multietapa_conserva_el_beneficio_en_ambos_pasos_duoc(self):
        pasos = [duoc(1, "suspensión de estudios"), duoc(2, "cambio de carrera"), mineduc(3, "efecto en la gratuidad")]
        plan = parsear_plan(pj(pasos, tipo="multietapa"), "Suspendí y después me cambié de carrera, ¿qué pasa con mi gratuidad?")
        self.assertTrue(all("gratuidad" in p.consulta.lower() for p in plan.pasos if p.fuente == "duoc"))

    def test_no_confunde_palabras_parecidas_con_un_beneficio(self):
        plan = parsear_plan(pj([duoc(1, "caída de asignatura")]), "se me cae un ramo")
        self.assertEqual(plan.pasos[0].consulta, "caída de asignatura")


class TestPasoDeCalculo(unittest.TestCase):
    NORMA = mineduc(2, "cobro máximo por exceder la duración nominal")
    PREGUNTA = "Me pasé 3 semestres de la duración nominal y el arancel más matrícula del período es $2.400.000, ¿cuánto pueden cobrarme?"

    def calculo(self, parametros, orden=1):
        return {"orden": orden, "fuente": "calculo", "parametros": parametros}

    def plan(self, parametros, pregunta=None, contexto=""):
        return parsear_plan(pj([self.calculo(parametros), self.NORMA]), pregunta or self.PREGUNTA, contexto=contexto)

    def pasos_calculo(self, plan):
        return [p for p in plan.pasos if p.fuente == "calculo"]

    def test_calculo_valido_se_conserva_con_sus_parametros(self):
        plan = self.plan({"semestres_de_exceso": 3, "valor_periodo_adicional": 2400000})
        self.assertEqual(self.pasos_calculo(plan)[0].parametros, {"semestres_de_exceso": 3, "valor_periodo_adicional": 2400000.0})
        self.assertNotEqual(self.pasos_calculo(plan)[0].consulta, "")

    def test_el_calculo_no_cuenta_como_fuente_de_consulta(self):
        plan = self.plan({"semestres_de_exceso": 3})
        self.assertEqual([p.fuente for p in plan.pasos], ["calculo", "mineduc"])

    def test_valor_escrito_como_texto_se_interpreta_y_verifica(self):
        plan = self.plan({"semestres_de_exceso": 3, "valor_periodo_adicional": "$2.400.000"})
        self.assertEqual(self.pasos_calculo(plan)[0].parametros["valor_periodo_adicional"], 2400000.0)

    def test_valor_que_el_estudiante_no_dijo_se_descarta_y_el_calculo_se_conserva(self):
        plan = self.plan({"semestres_de_exceso": 3, "valor_periodo_adicional": 5000000})
        self.assertEqual(self.pasos_calculo(plan)[0].parametros, {"semestres_de_exceso": 3})

    def test_sin_semestres_se_descarta_el_calculo(self):
        plan = self.plan({"valor_periodo_adicional": 2400000})
        self.assertEqual([p.fuente for p in plan.pasos], ["mineduc"])

    def test_sin_mencion_de_semestres_o_anos_se_descarta_el_calculo(self):
        plan = self.plan({"semestres_de_exceso": 3}, pregunta="¿cuánto cobra Duoc por repetir?")
        self.assertEqual([p.fuente for p in plan.pasos], ["mineduc"])

    def test_semestres_invalidos_se_descartan(self):
        for malo in (0, -2, 2.5, "tres", True, None):
            with self.subTest(semestres=malo):
                self.assertEqual([p.fuente for p in self.plan({"semestres_de_exceso": malo}).pasos], ["mineduc"])

    def test_parametros_que_no_son_un_diccionario_se_descartan(self):
        plan = parsear_plan(pj([self.calculo("no es un dict"), self.NORMA]), self.PREGUNTA)
        self.assertEqual([p.fuente for p in plan.pasos], ["mineduc"])

    def test_un_plan_solo_de_calculo_valido_se_acepta(self):
        plan = parsear_plan(pj([self.calculo({"semestres_de_exceso": 3})]), "¿cuánto pueden cobrarme si me pasé 3 semestres?")
        self.assertEqual([p.fuente for p in plan.pasos], ["calculo"])

    def test_un_plan_cuyo_unico_paso_es_un_calculo_invalido_usa_el_respaldo(self):
        plan = parsear_plan(pj([self.calculo({"semestres_de_exceso": 0})]), self.PREGUNTA)
        self.assertIn("respaldo", plan.motivo)

    def test_el_valor_dicho_en_un_turno_anterior_no_se_reutiliza(self):
        historial = "Estudiante: Me pasé 2 semestres y el arancel más matrícula es $1.800.000\nAsistente: ..."
        plan = self.plan({"semestres_de_exceso": 4, "valor_periodo_adicional": 1800000}, pregunta="¿y si fueran 4?", contexto=historial)
        self.assertEqual(self.pasos_calculo(plan)[0].parametros, {"semestres_de_exceso": 4})

    def test_un_valor_nuevo_en_el_mensaje_actual_se_acepta(self):
        historial = "Estudiante: Me pasé 2 semestres de la duración nominal\nAsistente: ..."
        plan = self.plan({"semestres_de_exceso": 4, "valor_periodo_adicional": 4000000},
                         pregunta="¿y si fueran 4 semestres y el valor del período adicional fuera $4.000.000?", contexto=historial)
        self.assertEqual(self.pasos_calculo(plan)[0].parametros, {"semestres_de_exceso": 4, "valor_periodo_adicional": 4000000.0})

    def test_seguimiento_sin_ninguna_mencion_de_semestres_descarta_el_calculo(self):
        plan = self.plan({"semestres_de_exceso": 4}, pregunta="¿y si fueran 4?")
        self.assertEqual([p.fuente for p in plan.pasos], ["mineduc"])


class TestTipoRedactar(unittest.TestCase):
    def test_se_acepta_con_pasos_vacios_sin_respaldo(self):
        plan = parsear_plan('{"tipo": "redactar", "motivo": "pide una solicitud", "pasos": []}', "Redáctame una solicitud")
        self.assertEqual((plan.tipo, plan.pasos), ("redactar", []))
        self.assertNotIn("respaldo", plan.motivo)

    def test_descarta_los_pasos_que_agregue_el_modelo(self):
        plan = parsear_plan(pj([duoc(1, "q")], tipo="redactar"), "Redáctame una solicitud")
        self.assertEqual((plan.tipo, plan.pasos), ("redactar", []))

    def test_tolera_mayusculas_y_espacios(self):
        self.assertEqual(parsear_plan('{"tipo": " Redactar ", "pasos": []}', "x").tipo, "redactar")

    def test_el_prompt_describe_el_tipo_y_exige_que_sea_explicito(self):
        self.assertIn("redactar", TIPOS_VALIDOS)
        self.assertIn("redactar", TIPOS_SIN_PASOS)
        self.assertIn("EXPLÍCITAMENTE", PROMPT_PLANIFICADOR)
        self.assertIn("No uses este tipo si solo pregunta cómo hacer un trámite", PROMPT_PLANIFICADOR)


class TestRespaldoConHistorial(unittest.TestCase):
    HISTORIAL = "Estudiante: Suspendí un semestre, ¿eso afecta mi gratuidad?\nAsistente: Respuesta larga\nEstudiante: ¿y si fueran dos?\nAsistente: Otra"

    def test_junta_las_preguntas_previas_con_la_actual(self):
        self.assertEqual(_consulta_de_respaldo("¿y si me cambio de carrera?", self.HISTORIAL),
                         "Suspendí un semestre, ¿eso afecta mi gratuidad? ¿y si fueran dos? ¿y si me cambio de carrera?")

    def test_sin_historial_usa_solo_la_pregunta(self):
        self.assertEqual(_consulta_de_respaldo("hola", ""), "hola")

    def test_crear_plan_con_salida_ilegible_busca_con_el_contexto(self):
        class LlmBasura:
            def invoke(self, mensajes):
                return types.SimpleNamespace(content="no pude armar un plan")
        plan = crear_plan("¿y si me cambio de carrera?", LlmBasura(), self.HISTORIAL)
        self.assertEqual(len(plan.pasos), 2)
        self.assertTrue(all("Suspendí un semestre" in p.consulta and "¿y si me cambio de carrera?" in p.consulta for p in plan.pasos))

    def test_crear_plan_envia_el_historial_al_modelo(self):
        enviado = {}

        class LlmEspia:
            def invoke(self, mensajes):
                enviado["usuario"] = mensajes[1]["content"]
                return types.SimpleNamespace(content=pj([duoc(1, "q")]))
        crear_plan("¿y si fueran dos?", LlmEspia(), "Estudiante: hola")
        self.assertIn("HISTORIAL RECIENTE", enviado["usuario"])
        self.assertIn("PREGUNTA ACTUAL:\n¿y si fueran dos?", enviado["usuario"])


if __name__ == "__main__":
    unittest.main()
