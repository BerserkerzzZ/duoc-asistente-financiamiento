"""Pruebas de integración del agente planificado (con Groq y las búsquedas simulados)."""

import contextlib
import io
import tempfile
import types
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
BUSQUEDAS = _entorno.BUSQUEDAS

PQ = "Me pasé 3 semestres de la duración nominal y el arancel más matrícula del período es $3.000.000, ¿cuánto pueden cobrarme como máximo?"


def paso(orden, fuente, consulta):
    return {"orden": orden, "fuente": fuente, "consulta": consulta}


def calculo(orden, **parametros):
    return {"orden": orden, "fuente": "calculo", "parametros": parametros}


class Base(unittest.TestCase):
    def setUp(self):
        _entorno.reiniciar_todo()

    def con_plan(self, tipo, pasos=(), motivo="m"):
        LLM.plan = {"tipo": tipo, "motivo": motivo, "pasos": list(pasos)}

    def busquedas(self):
        return list(BUSQUEDAS)


class TestRepartoDeFragmentos(unittest.TestCase):
    def test_presupuesto_general(self):
        self.assertEqual([A.fragmentos_por_paso(n) for n in (1, 2, 3, 4)], [20, 10, 6, 5])

    def test_duoc_con_cinco_pasos_sigue_en_cuatro(self):
        self.assertEqual(A.fragmentos_por_paso(5, "duoc"), 4)

    def test_mineduc_tiene_un_minimo_propio(self):
        self.assertEqual([A.fragmentos_por_paso(n, "mineduc") for n in (1, 2, 3, 5)], [20, 10, 6, 6])


class TestEjecucionDelPlan(Base):
    def test_plan_simple_trae_veinte_fragmentos(self):
        self.con_plan("simple", [paso(1, "mineduc", "calculo ingresos")])
        A.responder_con_traza("¿cómo se calcula el ingreso?")
        self.assertEqual(self.busquedas(), [("mineduc", "calculo ingresos", 20)])

    def test_plan_mixto_busca_en_orden_con_diez_cada_una(self):
        self.con_plan("mixta", [paso(1, "duoc", "suspension"), paso(2, "mineduc", "efecto en gratuidad")])
        A.responder_con_traza("Suspendí un semestre, ¿afecta mi gratuidad?")
        self.assertEqual(self.busquedas(), [("duoc", "suspension — efecto en gratuidad", 10), ("mineduc", "efecto en gratuidad", 10)])

    def test_multietapa_de_tres_pasos(self):
        self.con_plan("multietapa", [paso(1, "duoc", "a"), paso(2, "duoc", "b"), paso(3, "mineduc", "c")])
        A.responder_con_traza("pregunta sin beneficio")
        self.assertEqual([k for _, _, k in self.busquedas()], [6, 6, 6])

    def test_plan_de_cinco_pasos_suma_26_fragmentos(self):
        pasos = [paso(1, "duoc", "a"), paso(2, "duoc", "b"), paso(3, "mineduc", "c"), paso(4, "mineduc", "d"), paso(5, "mineduc", "e")]
        self.con_plan("multietapa", pasos)
        A.responder_con_traza("pregunta sin beneficio")
        self.assertEqual([k for _, _, k in self.busquedas()], [4, 4, 6, 6, 6])

    def test_el_calculo_no_consume_presupuesto_de_busqueda(self):
        self.con_plan("simple", [calculo(1, semestres_de_exceso=3), paso(2, "mineduc", "cobro máximo")])
        A.responder_con_traza("Me pasé 3 semestres, ¿qué me pueden cobrar?")
        self.assertEqual(self.busquedas(), [("mineduc", "cobro máximo", 20)])

    def test_calculo_con_dos_consultas_reparte_diez_y_diez(self):
        self.con_plan("mixta", [calculo(1, semestres_de_exceso=3), paso(2, "duoc", "exceso"), paso(3, "mineduc", "cobro")])
        A.responder_con_traza("Me pasé 3 semestres, ¿qué me pueden cobrar?")
        self.assertEqual([k for _, _, k in self.busquedas()], [10, 10])

    def test_los_fragmentos_tienen_marcas_unicas_y_consecutivas(self):
        self.con_plan("mixta", [paso(1, "duoc", "a"), calculo(2, semestres_de_exceso=3), paso(3, "mineduc", "c")])
        salida = A.responder_con_traza("Me pasé 3 semestres, ¿qué me pueden cobrar?")
        ids = [f["id"] for r in salida["resultados"] for f in r["fragmentos"]]
        self.assertEqual(ids, ["F1", "F2", "F3"])

    def test_el_contexto_llega_al_modelo_por_paso_con_su_marca(self):
        self.con_plan("mixta", [paso(1, "duoc", "suspension"), paso(2, "mineduc", "efecto")])
        A.responder_con_traza("Suspendí un semestre, ¿afecta mi gratuidad?")
        usuario = LLM.capturas["respuesta"][0][1]["content"]
        self.assertIn("### Paso 1", usuario)
        self.assertIn("### Paso 2", usuario)
        self.assertIn("[F1 | Reglamento Duoc, página 19]", usuario)
        self.assertIn("[F2 | Requisitos Mineduc, página 12]", usuario)


RESULTADOS = [
    {"orden": 1, "fuente": "duoc", "consulta": "q", "fragmentos": [
        {"id": "F1", "texto": "a", "fuente": "Reglamento Duoc", "pagina": 19},
        {"id": "F2", "texto": "b", "fuente": "Reglamento Duoc", "pagina": 28}]},
    {"orden": 2, "fuente": "mineduc", "consulta": "q", "fragmentos": [
        {"id": "F3", "texto": "c", "fuente": "Requisitos Mineduc", "pagina": 12},
        {"id": "F4", "texto": "d", "fuente": "Requisitos Mineduc", "pagina": 13}]},
]


class TestResolucionDeCitas(unittest.TestCase):
    def resolver(self, texto):
        return A.resolver_citas(texto, RESULTADOS)

    def test_una_marca(self):
        texto, citados = self.resolver("Dato [F3].")
        self.assertEqual(texto, "Dato (Fuente: Requisitos Mineduc, página 12).")
        self.assertEqual([c["id"] for c in citados], ["F3"])

    def test_varias_marcas_en_una_lista(self):
        texto, _ = self.resolver("Dato [F1, F3].")
        self.assertEqual(texto, "Dato (Fuentes: Reglamento Duoc, página 19; Requisitos Mineduc, página 12).")

    def test_marca_inexistente(self):
        texto, citados = self.resolver("Dato [F9].")
        self.assertEqual((texto, citados), ("Dato [cita no verificada].", []))

    def test_mezcla_de_validas_e_invalidas_conserva_las_validas(self):
        texto, citados = self.resolver("Dato [F1, F9].")
        self.assertEqual(texto, "Dato (Fuente: Reglamento Duoc, página 19).")
        self.assertEqual(len(citados), 1)

    def test_la_pagina_sale_del_fragmento_no_del_modelo(self):
        texto, _ = self.resolver("Página 99 inventada (F1).")
        self.assertIn("página 19", texto)

    def test_formatos_que_usan_los_modelos(self):
        casos = {
            "Dato (F2).": "Dato (Fuente: Reglamento Duoc, página 28).",
            "Dato【F3】.": "Dato (Fuente: Requisitos Mineduc, página 12).",
            "Dato【F1, F3】.": "Dato (Fuentes: Reglamento Duoc, página 19; Requisitos Mineduc, página 12).",
            "Dato【F3†L2-L4】.": "Dato (Fuente: Requisitos Mineduc, página 12).",
            "Dato ［F2］ y （F4）.": "Dato (Fuente: Reglamento Duoc, página 28) y (Fuente: Requisitos Mineduc, página 13).",
            "Dato【F9】.": "Dato[cita no verificada].",
        }
        for entrada, esperado in casos.items():
            with self.subTest(entrada=entrada):
                self.assertEqual(self.resolver(entrada)[0], esperado)

    def test_citas_adyacentes_se_unen_sin_repetir(self):
        self.assertEqual(self.resolver("A [F1][F4].")[0], "A (Fuentes: Reglamento Duoc, página 19; Requisitos Mineduc, página 13).")
        self.assertEqual(self.resolver("A [F1][F1].")[0], "A (Fuente: Reglamento Duoc, página 19).")
        self.assertEqual(self.resolver("A [F1] [F1] B.")[0], "A (Fuente: Reglamento Duoc, página 19) B.")
        self.assertEqual(self.resolver("A [F1][F2][F1].")[0], "A (Fuentes: Reglamento Duoc, página 19; Reglamento Duoc, página 28).")

    def test_citas_separadas_por_salto_de_linea_no_se_unen(self):
        self.assertEqual(self.resolver("A [F1].\n[F3] B.")[0].count("(Fuente:"), 2)

    def test_separa_con_espacio_la_cita_pegada_al_texto(self):
        self.assertEqual(self.resolver("institucionales【F3】 y más.")[0], "institucionales (Fuente: Requisitos Mineduc, página 12) y más.")

    def test_no_inserta_espacio_tras_un_parentesis_de_apertura(self):
        self.assertNotIn("( (Fuente", self.resolver("A ([F1]).")[0])

    def test_texto_sin_marcas_queda_igual(self):
        texto = "Texto sin citas, con [corchetes] y (paréntesis)."
        self.assertEqual(self.resolver(texto), (texto, []))


class TestPieDeFuentes(unittest.TestCase):
    def test_vacio_sin_citas(self):
        self.assertEqual(A.pie_de_fuentes([]), "")

    def test_agrupa_por_documento_ordena_y_no_repite(self):
        _, citados = A.resolver_citas("x [F4] y [F3] z [F1] w [F3]", RESULTADOS)
        self.assertEqual(A.pie_de_fuentes(citados), "\n\nFuentes citadas: Requisitos Mineduc, páginas 12, 13; Reglamento Duoc, página 19")

    def test_no_lista_fragmentos_no_citados(self):
        _, citados = A.resolver_citas("x [F4] y [F3] z [F1]", RESULTADOS)
        self.assertNotIn("28", A.pie_de_fuentes(citados))

    def test_documentos_con_y_sin_pagina(self):
        pie = A.pie_de_fuentes([{"id": "F1", "fuente": "Cálculo", "pagina": None}, {"id": "F2", "fuente": "Duoc", "pagina": 19}, {"id": "F3", "fuente": "Duoc", "pagina": None}])
        self.assertEqual(pie, "\n\nFuentes citadas: Cálculo; Duoc, página 19")

    def test_etiqueta(self):
        self.assertEqual(A._etiqueta({"fuente": "X", "pagina": None}), "X")
        self.assertEqual(A._etiqueta({"fuente": "X", "pagina": ""}), "X")
        self.assertEqual(A._etiqueta({"fuente": "X", "pagina": 5}), "X, página 5")


class TestFlujoDeRespuesta(Base):
    def test_plan_normativo_devuelve_la_respuesta_del_modelo(self):
        self.con_plan("simple", [paso(1, "duoc", "suspension")])
        salida = A.responder_con_traza("¿qué pasa si suspendo?")
        self.assertEqual(salida["respuesta"], "RESPUESTA SIMULADA")
        self.assertEqual(salida["texto_crudo"], "RESPUESTA SIMULADA")
        self.assertEqual(len(LLM.capturas["respuesta"]), 1)

    def test_fuera_de_alcance_responde_con_mensaje_fijo_sin_buscar(self):
        self.con_plan("fuera_de_alcance", motivo="saludo")
        salida = A.responder_con_traza("hola")
        self.assertEqual(salida["respuesta"], A.MENSAJE_FUERA_DE_ALCANCE)
        self.assertEqual((self.busquedas(), LLM.capturas["respuesta"], salida["texto_crudo"]), ([], [], None))

    def test_salida_ilegible_del_planificador_consulta_las_dos_fuentes(self):
        LLM.plan = "texto que no es un plan"
        A.responder_con_traza("pregunta")
        self.assertEqual([f for f, _, _ in self.busquedas()], ["duoc", "mineduc"])

    def test_respuesta_cortada_agrega_aviso_antes_del_pie(self):
        self.con_plan("simple", [paso(1, "mineduc", "q")])
        LLM.respuesta = "El ingreso se obtiene sumando, para cada [F1]"
        LLM.finish_reason = "length"
        salida = A.responder_con_traza("pregunta")
        self.assertTrue(salida["cortada"])
        self.assertIn(A.NOTA_RESPUESTA_CORTADA, salida["respuesta"])
        self.assertLess(salida["respuesta"].index("[La respuesta se cortó"), salida["respuesta"].index("Fuentes citadas"))

    def test_sin_corte_no_hay_aviso(self):
        self.con_plan("simple", [paso(1, "mineduc", "q")])
        for motivo in ("stop", None):
            with self.subTest(motivo=motivo):
                LLM.finish_reason = motivo
                salida = A.responder_con_traza("pregunta")
                self.assertFalse(salida["cortada"])
                self.assertNotIn("[La respuesta se cortó", salida["respuesta"])

    def test_el_modelo_recibe_las_reglas_de_respuesta(self):
        self.con_plan("simple", [paso(1, "mineduc", "suspensión de dos semestres")])
        A.responder_con_traza("¿y si fueran dos semestres?")
        sistema = LLM.capturas["respuesta"][0][0]["content"]
        for regla in ("No afirmes que dos semestres son una suspensión anual", "usa sus cifras tal cual",
                      '"normalmente", "generalmente" ni "suele"', "CITAS: cada fragmento"):
            with self.subTest(regla=regla):
                self.assertIn(regla, sistema)

    def test_reglas_sobre_citas_y_ambiguedad(self):
        reglas = A.INSTRUCCIONES_RESPUESTA
        self.assertIn("el Artículo 34 no define qué es una suspensión anual", reglas)
        self.assertIn("di que la norma no lo especifica", reglas)
        self.assertIn("señala que es ambigua", reglas)
        self.assertIn("Distingue a quién afecta cada disposición", reglas)


class TestCalculoDentroDelAgente(Base):
    def con_calculo(self, semestres=3, valor=3000000):
        self.con_plan("simple", [calculo(1, semestres_de_exceso=semestres, valor_periodo_adicional=valor),
                                 paso(2, "mineduc", "cobro máximo por exceder la duración nominal")])

    def test_la_cita_al_calculo_no_inventa_pagina(self):
        self.con_calculo()
        LLM.respuesta = "El tope es $3.000.000 [F1]. La norma está en el Decreto [F2]."
        salida = A.responder_con_traza(PQ)
        self.assertIn("(Fuente: Cálculo según el Artículo 29 del Decreto 333)", salida["respuesta"])
        self.assertIn("(Fuente: Requisitos Mineduc, página 12)", salida["respuesta"])
        self.assertNotIn("página None", salida["respuesta"])
        self.assertTrue(salida["respuesta"].endswith("Fuentes citadas: Cálculo según el Artículo 29 del Decreto 333; Requisitos Mineduc, página 12"))

    def test_el_modelo_recibe_el_calculo_con_ambas_lecturas(self):
        self.con_calculo()
        A.responder_con_traza(PQ)
        usuario = LLM.capturas["respuesta"][0][1]["content"]
        self.assertIn("[F1 | Cálculo según el Artículo 29 del Decreto 333]", usuario)
        self.assertIn("$3.000.000", usuario)
        self.assertIn("$2.000.000", usuario)
        self.assertNotIn("página None", usuario)

    def test_si_el_modelo_da_una_sola_lectura_se_agrega_la_nota(self):
        self.con_calculo()
        LLM.respuesta = "El tope máximo es $3.000.000 [F1]."
        respuesta = A.responder_con_traza(PQ)["respuesta"]
        self.assertIn("Nota del cálculo: la letra b) admite otra lectura, por tramos", respuesta)
        self.assertIn("$2.000.000", respuesta)
        self.assertLess(respuesta.index("Nota del cálculo"), respuesta.index("Fuentes citadas"))

    def test_si_el_modelo_ya_explico_los_tramos_no_se_duplica(self):
        self.con_calculo()
        LLM.respuesta = "El tope es $3.000.000 con la lectura literal [F1], o $2.000.000 si se lee por tramos [F1]."
        self.assertNotIn("Nota del cálculo", A.responder_con_traza(PQ)["respuesta"])

    def test_exceso_de_hasta_un_ano_no_tiene_nota(self):
        self.con_plan("simple", [calculo(1, semestres_de_exceso=1, valor_periodo_adicional=3000000), paso(2, "mineduc", "cobro")])
        LLM.respuesta = "El tope es $1.500.000 [F1]."
        salida = A.responder_con_traza("Me pasé 1 semestre y el arancel más matrícula es $3.000.000, ¿cuánto pueden cobrarme?")
        self.assertNotIn("Nota del cálculo", salida["respuesta"])

    def test_la_nota_agrega_el_calculo_al_pie_aunque_el_modelo_no_lo_citara(self):
        self.con_calculo()
        LLM.respuesta = "La norma indica un tope [F2]."
        salida = A.responder_con_traza(PQ)
        self.assertIn("Cálculo según el Artículo 29 del Decreto 333", salida["respuesta"].split("Fuentes citadas:")[1])
        self.assertIn("F1", [c["id"] for c in salida["citas"]])

    def test_el_calculo_aparece_una_sola_vez_en_el_pie(self):
        self.con_calculo()
        LLM.respuesta = "El tope máximo es $3.000.000 [F1]."
        pie = A.responder_con_traza(PQ)["respuesta"].split("Fuentes citadas:")[1]
        self.assertEqual(pie.count("Cálculo según el Artículo 29 del Decreto 333"), 1)

    def test_plan_solo_de_calculo_no_consulta_ninguna_fuente(self):
        self.con_plan("simple", [calculo(1, semestres_de_exceso=3)])
        LLM.respuesta = "Tope [F1]."
        salida = A.responder_con_traza("¿cuánto pueden cobrarme si me pasé 3 semestres?")
        self.assertEqual(self.busquedas(), [])
        self.assertIn("(Fuente: Cálculo según el Artículo 29 del Decreto 333)", salida["respuesta"])

    def test_detecta_la_lectura_por_tramos_por_su_porcentaje(self):
        d4 = A.fragmento_de_calculo({"semestres_de_exceso": 4})["datos"]
        d3 = A.fragmento_de_calculo({"semestres_de_exceso": 3})["datos"]
        casos = [
            ("Con la lectura por tramos queda en 75%.", d4, True), ("Un máximo de 75 %.", d4, True),
            ("Sería hasta 75% del total.", d4, True), ("Sería 66,7 % de la suma.", d3, True),
            ("Sería 67% de la suma.", d3, True), ("Sería 66.67% de la suma.", d3, True),
            ("El tope es el 100 % de la suma.", d4, False), ("El tope es el 50 % de la suma.", d3, False),
            ("Son 175 % de algo.", d4, False), ("Dice que el exceso es de 4 semestres.", d4, False),
        ]
        for texto, datos, esperado in casos:
            with self.subTest(texto=texto):
                self.assertIs(A._menciona_lectura_por_tramos(texto, datos), esperado)

    def test_notas_de_lecturas_directo(self):
        resultados = [{"orden": 1, "fuente": "calculo", "consulta": "", "fragmentos": [dict(A.fragmento_de_calculo({"semestres_de_exceso": 4}), id="F1")]}]
        self.assertEqual(len(A.notas_de_lecturas(resultados, "Dice que son 100%.")[0]), 1)
        self.assertEqual(A.notas_de_lecturas(resultados, "También por tramos: 75%.")[0], [])
        sin_calculo = [{"orden": 1, "fuente": "mineduc", "consulta": "q", "fragmentos": [{"id": "F1", "texto": "t", "fuente": "X", "pagina": 1}]}]
        self.assertEqual(A.notas_de_lecturas(sin_calculo, "texto"), ([], []))


class TestReintentos(unittest.TestCase):
    MSG_429 = "Error code: 429 - Rate limit reached ... Please try again in 1.0s. Need more tokens?"

    class LlmFalla:
        def __init__(self, errores):
            self.errores = list(errores)
            self.llamadas = 0

        def invoke(self, mensajes):
            self.llamadas += 1
            if self.errores:
                raise Exception(self.errores.pop(0))
            return types.SimpleNamespace(content="ok")

    def test_lectura_del_tiempo_de_espera(self):
        self.assertAlmostEqual(A._segundos_de_espera("Please try again in 2.7225s."), 3.2225)
        self.assertAlmostEqual(A._segundos_de_espera("try again in 885ms."), 1.385)
        self.assertGreater(A._segundos_de_espera("try again in 1m3.2s"), 60)
        self.assertEqual(A._segundos_de_espera("error raro"), 5.0)

    def test_un_429_se_reintenta_y_devuelve_la_respuesta(self):
        llm = self.LlmFalla([self.MSG_429])
        with mock.patch.object(A.time, "sleep") as dormir, contextlib.redirect_stdout(io.StringIO()):
            respuesta = A._ConReintento(llm).invoke([])
        self.assertEqual((respuesta.content, llm.llamadas, dormir.call_count), ("ok", 2, 1))

    def test_otros_errores_no_se_reintentan(self):
        llm = self.LlmFalla(["Error code: 401 invalid api key"])
        with mock.patch.object(A.time, "sleep") as dormir, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Exception):
                A._ConReintento(llm).invoke([])
        self.assertEqual((llm.llamadas, dormir.call_count), (1, 0))

    def test_un_429_persistente_propaga_el_error_tras_tres_intentos(self):
        llm = self.LlmFalla([self.MSG_429] * 3)
        with mock.patch.object(A.time, "sleep") as dormir, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Exception):
                A._ConReintento(llm).invoke([])
        self.assertEqual((llm.llamadas, dormir.call_count), (3, 2))

    def test_una_espera_larga_no_deja_el_programa_colgado(self):
        llm = self.LlmFalla(["Error code: 429 rate_limit_exceeded Please try again in 1m3.2s"])
        with mock.patch.object(A.time, "sleep") as dormir, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Exception):
                A._ConReintento(llm).invoke([])
        self.assertEqual((llm.llamadas, dormir.call_count), (1, 0))


class TestEscrituraYEstadoDeSesion(Base):
    def test_el_estado_acumula_las_citas_sin_repetir(self):
        estado = A.EstadoSesion()
        estado.registrar("p1", [{"fuente": "Reglamento Duoc", "pagina": 19}, {"fuente": "Reglamento Duoc", "pagina": 19}])
        estado.registrar("p2", [{"fuente": "Reglamento Duoc", "pagina": 19}, {"fuente": "Requisitos Mineduc", "pagina": 12}])
        self.assertEqual(estado.citas, [{"fuente": "Reglamento Duoc", "pagina": 19}, {"fuente": "Requisitos Mineduc", "pagina": 12}])
        self.assertEqual(estado.preguntas, ["p1", "p2"])

    def test_una_respuesta_normativa_entra_al_estado_y_un_saludo_no(self):
        estado = A.EstadoSesion()
        self.con_plan("simple", [paso(1, "duoc", "suspensión")])
        A.responder_con_traza("Suspendí un semestre, ¿afecta mi gratuidad?", estado=estado)
        self.con_plan("fuera_de_alcance")
        A.responder_con_traza("hola", estado=estado)
        self.assertEqual(estado.preguntas, ["Suspendí un semestre, ¿afecta mi gratuidad?"])

    def test_redactar_genera_el_borrador_sin_llamar_al_modelo_de_respuesta(self):
        estado = A.EstadoSesion()
        estado.registrar("Suspendí un semestre, ¿afecta mi gratuidad?", [{"fuente": "Reglamento Duoc", "pagina": 19}])
        self.con_plan("redactar")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(A, "CARPETA_BORRADORES", str(Path(d) / "borradores")):
            salida = A.responder_con_traza("Redáctame una solicitud para la oficina", estado=estado)
            ruta = Path(salida["respuesta"].split("lo guardé en: ")[1].split("\n")[0])
            self.assertTrue(ruta.exists())
            self.assertEqual(ruta.parent, Path(d) / "borradores")
        respuesta = salida["respuesta"]
        for texto in ("Nombre completo: [COMPLETAR]", "Suspendí un semestre, ¿afecta mi gratuidad?", "Reglamento Duoc, página 19"):
            self.assertIn(texto, respuesta)
        self.assertEqual(respuesta.count("campos entre corchetes"), 1)
        self.assertEqual((LLM.capturas["respuesta"], salida["resultados"]), ([], []))
        self.assertEqual(estado.preguntas, ["Suspendí un semestre, ¿afecta mi gratuidad?"])

    def test_redactar_sin_consulta_previa_pide_hacer_primero_la_pregunta(self):
        self.con_plan("redactar")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(A, "CARPETA_BORRADORES", str(Path(d) / "borradores")):
            con_estado_vacio = A.responder_con_traza("Redáctame una solicitud", estado=A.EstadoSesion())
            sin_estado = A.responder_con_traza("Redáctame una solicitud")
            self.assertFalse((Path(d) / "borradores").exists())
        self.assertEqual(con_estado_vacio["respuesta"], A.MENSAJE_SIN_CONTEXTO_PARA_BORRADOR)
        self.assertEqual(sin_estado["respuesta"], A.MENSAJE_SIN_CONTEXTO_PARA_BORRADOR)


class LargoPlazoFalso:
    def __init__(self, recuperados):
        self.recuperados, self.pedidos, self.guardados = recuperados, [], []

    def recuperar(self, pregunta, excluir_sesion=None):
        self.pedidos.append((pregunta, excluir_sesion))
        return self.recuperados

    def guardar_turno(self, session_id, pregunta, respuesta):
        self.guardados.append((session_id, pregunta, respuesta))


class TestMemoriasDentroDelAgente(Base):
    def memoria(self, sesion, mensajes=()):
        m = MemoriaCortoPlazo(sesion, coleccion=_entorno.ColeccionFalsa())
        for rol, texto in mensajes:
            m.guardar(rol, texto)
        return m

    def test_el_historial_llega_al_planificador_y_a_la_respuesta_y_se_guarda_el_turno(self):
        memoria = self.memoria("s1", [("user", "¿qué pasa si suspendo un semestre?"), ("assistant", "Respuesta previa")])
        self.con_plan("simple", [paso(1, "duoc", "suspensión de dos semestres")])
        A.responder_con_traza("¿y si fueran dos?", memoria=memoria)
        planificador = LLM.capturas["planificador"][0][1]["content"]
        self.assertIn("HISTORIAL RECIENTE", planificador)
        self.assertIn("PREGUNTA ACTUAL:\n¿y si fueran dos?", planificador)
        self.assertIn("Estudiante: ¿qué pasa si suspendo un semestre?", planificador)
        self.assertIn("HISTORIAL RECIENTE (solo para entender referencias", LLM.capturas["respuesta"][0][1]["content"])
        self.assertIn("nunca de respuestas anteriores", LLM.capturas["respuesta"][0][0]["content"])
        guardados = [(m["rol"], m["contenido"]) for m in memoria.obtener()]
        self.assertEqual(guardados[-2:], [("user", "¿y si fueran dos?"), ("assistant", "RESPUESTA SIMULADA")])

    def test_sin_memoria_el_planificador_recibe_solo_la_pregunta(self):
        self.con_plan("simple", [paso(1, "duoc", "q")])
        A.responder_con_traza("¿qué pasa si suspendo?")
        self.assertEqual(LLM.capturas["planificador"][0][1]["content"], "¿qué pasa si suspendo?")
        self.assertNotIn("HISTORIAL RECIENTE", LLM.capturas["respuesta"][0][1]["content"])

    def test_un_saludo_tambien_queda_en_la_memoria_de_corto_plazo(self):
        memoria = self.memoria("s2")
        self.con_plan("fuera_de_alcance")
        A.responder_con_traza("gracias", memoria=memoria)
        self.assertEqual(memoria.obtener()[-2]["contenido"], "gracias")

    PREVIOS = [{"pregunta": "¿Qué pasa si suspendo dos semestres?", "resumen": "Respuesta de otra sesión", "score": 0.77}]

    def test_largo_plazo_excluye_la_sesion_actual_y_agrega_el_bloque_despues_del_historial(self):
        largo = LargoPlazoFalso(self.PREVIOS)
        memoria = self.memoria("sesE", [("user", "pregunta de esta sesión"), ("assistant", "respuesta de esta sesión")])
        self.con_plan("simple", [paso(1, "duoc", "suspensión")])
        salida = A.responder_con_traza("Lo de la suspensión que consulté, ¿sigue igual?", memoria=memoria, largo_plazo=largo)
        self.assertEqual(largo.pedidos, [("Lo de la suspensión que consulté, ¿sigue igual?", "sesE")])
        planificador = LLM.capturas["planificador"][0][1]["content"]
        self.assertLess(planificador.index("pregunta de esta sesión"), planificador.index("CONVERSACIONES ANTERIORES"))
        self.assertIn("¿Qué pasa si suspendo dos semestres?", LLM.capturas["respuesta"][0][1]["content"])
        self.assertIn("no son fuente de normas", LLM.capturas["respuesta"][0][1]["content"])
        self.assertEqual(salida["recuperados"], self.PREVIOS)
        self.assertEqual(largo.guardados, [("sesE", "Lo de la suspensión que consulté, ¿sigue igual?", salida["respuesta"])])

    def test_sin_recuperados_no_se_agrega_el_bloque(self):
        self.con_plan("simple", [paso(1, "duoc", "suspensión")])
        A.responder_con_traza("¿Qué pasa si suspendo?", memoria=self.memoria("sesF"), largo_plazo=LargoPlazoFalso([]))
        self.assertEqual(LLM.capturas["planificador"][0][1]["content"], "¿Qué pasa si suspendo?")

    def test_largo_plazo_sin_corto_plazo_no_excluye_ninguna_sesion(self):
        largo = LargoPlazoFalso(self.PREVIOS)
        self.con_plan("simple", [paso(1, "duoc", "q")])
        A.responder_con_traza("¿Qué pasa si suspendo?", largo_plazo=largo)
        self.assertIsNone(largo.pedidos[0][1])
        self.assertIn("CONVERSACIONES ANTERIORES", LLM.capturas["planificador"][0][1]["content"])

    def test_solo_las_consultas_normativas_se_guardan_en_el_largo_plazo(self):
        largo = LargoPlazoFalso(self.PREVIOS)
        self.con_plan("fuera_de_alcance")
        A.responder_con_traza("hola", memoria=self.memoria("a"), largo_plazo=largo)
        self.con_plan("redactar")
        A.responder_con_traza("redáctame una solicitud", memoria=self.memoria("b"), largo_plazo=largo, estado=A.EstadoSesion())
        self.assertEqual(largo.guardados, [])
        self.con_plan("mixta", [paso(1, "duoc", "a"), paso(2, "mineduc", "b")])
        A.responder_con_traza("¿suspender afecta mi gratuidad?", memoria=self.memoria("c"), largo_plazo=largo)
        self.assertEqual(len(largo.guardados), 1)


if __name__ == "__main__":
    unittest.main()
