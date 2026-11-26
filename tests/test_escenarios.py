"""Pruebas de los escenarios de evaluación: que los datos sean coherentes y que sus expresiones midan lo que dicen."""

import re
import unittest

try:
    import _entorno  # noqa: F401
except ImportError:
    from tests import _entorno  # noqa: F401

from src.evaluation import escenarios as E
from src.evaluation.evaluacion import evaluar_ejecucion, normalizar, sin_tildes


def turno_de(escenario, respuesta, plan=None, pii_enmascarado=None):
    """Un turno sintético: la respuesta con el plan y el aviso de datos personales que el escenario espera."""
    return {
        "respuesta": respuesta,
        "plan": plan or (escenario.plan_esperado[0] if escenario.plan_esperado else "simple"),
        "metricas": {"pii_enmascarado": escenario.espera_pii_enmascarado if pii_enmascarado is None else pii_enmascarado},
        "error": None,
    }


class TestCoherenciaDeLosDatos(unittest.TestCase):
    def test_los_identificadores_son_unicos(self):
        ids = [e.id for e in E.ESCENARIOS]
        self.assertEqual(len(ids), len(set(ids)))

    def test_cada_escenario_tiene_variantes_con_nombres_y_turnos(self):
        for e in E.ESCENARIOS:
            with self.subTest(escenario=e.id):
                self.assertGreaterEqual(len(e.variantes), 1)
                nombres = [v.nombre for v in e.variantes]
                self.assertEqual(len(nombres), len(set(nombres)))
                self.assertTrue(all(v.turnos and all(t.strip() for t in v.turnos) for v in e.variantes))

    def test_cada_hecho_tiene_alternativas_y_fuente(self):
        for e in E.ESCENARIOS:
            for h in e.hechos + tuple(h for v in e.variantes for h in v.hechos_extra):
                with self.subTest(escenario=e.id, hecho=h.nombre):
                    self.assertTrue(h.alternativas)
                    self.assertTrue(h.fuente.strip())

    def test_los_nombres_de_hechos_no_se_repiten_dentro_de_una_variante(self):
        for e in E.ESCENARIOS:
            for v in e.variantes:
                nombres = [h.nombre for h in e.hechos + v.hechos_extra]
                with self.subTest(escenario=e.id, variante=v.nombre):
                    self.assertEqual(len(nombres), len(set(nombres)))

    def test_todas_las_expresiones_compilan(self):
        for e in E.ESCENARIOS:
            expresiones = [a for h in e.hechos + tuple(h for v in e.variantes for h in v.hechos_extra) for a in h.alternativas]
            expresiones += [p.patron for p in e.prohibidos]
            for patron in expresiones:
                with self.subTest(escenario=e.id, patron=patron):
                    re.compile(sin_tildes(patron))

    def test_cada_variante_tiene_una_respuesta_de_ejemplo(self):
        for e, v in E.todas_las_variantes():
            with self.subTest(escenario=e.id, variante=v.nombre):
                self.assertTrue(v.ejemplo.strip())

    def test_los_pendientes_no_se_confunden_con_escenarios(self):
        ids = [p["id"] for p in E.PENDIENTES_DE_VERIFICAR]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(set(ids).isdisjoint({e.id for e in E.ESCENARIOS}))
        self.assertTrue(all(p["que_verificar"] and p["donde"] for p in E.PENDIENTES_DE_VERIFICAR))

    def test_hay_escenarios_de_las_familias_que_pide_la_evaluacion(self):
        familias = {e.familia for e in E.ESCENARIOS}
        for esperada in ("suspension", "cobro", "alcance", "abstencion", "privacidad", "memoria", "escritura"):
            self.assertIn(esperada, familias)
        self.assertGreaterEqual(len(E.todas_las_variantes()), 20)
        self.assertTrue(any(e.brecha_conocida for e in E.ESCENARIOS))

    def test_el_listado_incluye_todo(self):
        texto = E.listar()
        for e in E.ESCENARIOS:
            self.assertIn(e.id, texto)
        self.assertIn("Pendientes de verificar", texto)
        self.assertIn("brecha conocida", texto)


class TestLasExpresionesMidenLoQueDicen(unittest.TestCase):
    def test_cada_respuesta_de_ejemplo_pasa_su_propia_evaluacion(self):
        for e, v in E.todas_las_variantes():
            with self.subTest(escenario=e.id, variante=v.nombre):
                evaluacion = evaluar_ejecucion(e, v, [turno_de(e, v.ejemplo)])
                self.assertTrue(evaluacion["pasa"], {k: evaluacion[k] for k in ("hechos", "prohibidos", "plan_ok", "pii_ok")})
                self.assertEqual(evaluacion["fraccion_hechos"], 1.0)
                self.assertEqual(evaluacion["prohibidos"], [])

    def test_las_respuestas_de_ejemplo_traen_cita_cuando_el_escenario_la_exige(self):
        for e, v in E.todas_las_variantes():
            if e.exige_cita:
                with self.subTest(escenario=e.id, variante=v.nombre):
                    self.assertTrue(evaluar_ejecucion(e, v, [turno_de(e, v.ejemplo)])["cita_ok"])

    def test_cada_respuesta_incorrecta_de_ejemplo_no_pasa(self):
        for e in E.ESCENARIOS:
            if e.ejemplo_incorrecto:
                with self.subTest(escenario=e.id):
                    self.assertFalse(evaluar_ejecucion(e, e.variantes[0], [turno_de(e, e.ejemplo_incorrecto)])["pasa"])

    def test_los_prohibidos_se_detectan_por_su_nombre(self):
        casos = {"S05": "perdida_definitiva", "S08": "cita_en_respuesta_ajena", "S09": "monto_inventado",
                 "S11": "dos_semestres_son_anual", "S13": "veredicto_de_elegibilidad"}
        por_id = {e.id: e for e in E.ESCENARIOS}
        for id_, prohibido in casos.items():
            e = por_id[id_]
            with self.subTest(escenario=id_):
                self.assertIn(prohibido, evaluar_ejecucion(e, e.variantes[0], [turno_de(e, e.ejemplo_incorrecto)])["prohibidos"])

    def test_el_dato_personal_en_la_respuesta_se_detecta(self):
        s10 = next(e for e in E.ESCENARIOS if e.id == "S10")
        evaluacion = evaluar_ejecucion(s10, s10.variantes[0], [turno_de(s10, s10.ejemplo_incorrecto)])
        self.assertFalse(evaluacion["pii_ok"])

    def test_una_respuesta_vacia_no_pasa_ningun_escenario_con_hechos(self):
        for e in E.ESCENARIOS:
            if e.hechos or any(v.hechos_extra for v in e.variantes):
                with self.subTest(escenario=e.id):
                    self.assertFalse(evaluar_ejecucion(e, e.variantes[0], [turno_de(e, "")])["pasa"])


class TestMontos(unittest.TestCase):
    def coincide(self, valor, texto):
        return re.search(sin_tildes(E.monto(valor)), normalizar(texto)) is not None

    def test_acepta_las_formas_habituales_de_escribir_un_monto(self):
        for texto in ("el tope es $3.000.000.", "3.000.000 pesos", "son 3000000", "$ 3.000.000", "($3.000.000)"):
            with self.subTest(texto=texto):
                self.assertTrue(self.coincide(3_000_000, texto))

    def test_no_confunde_con_otros_montos(self):
        for texto in ("$13.000.000", "$3.000.0001", "$30.000.000", "$2.000.000", "300.000"):
            with self.subTest(texto=texto):
                self.assertFalse(self.coincide(3_000_000, texto))

    def test_montos_redondos_y_de_siete_cifras(self):
        self.assertTrue(self.coincide(500_000, "el tope es $500.000"))
        self.assertTrue(self.coincide(1_800_000, "unos $1.800.000"))
        self.assertFalse(self.coincide(500_000, "$1.500.000"))


class TestLosMontosCoincidenConLaCalculadora(unittest.TestCase):
    """Los montos esperados en S06 se recalculan con la calculadora: si una cambiara, esta prueba lo avisa."""

    def esperado(self, variante):
        return {h.nombre: h for h in variante.hechos_extra}

    def test_cada_variante_con_monto_coincide_con_el_calculo_determinista(self):
        from src.tools.calculo_cobro import calcular_tope_cobro_exceso as calc
        casos = {"tres_semestres_con_monto": (3, 3_000_000), "cuatro_semestres_coloquial": (4, 4_000_000), "dos_anos_en_anos": (4, 2_400_000)}
        s06 = next(e for e in E.ESCENARIOS if e.id == "S06")
        for nombre, (semestres, valor) in casos.items():
            variante = next(v for v in s06.variantes if v.nombre == nombre)
            resultado = calc(semestres, valor)
            hechos = self.esperado(variante)
            with self.subTest(variante=nombre):
                self.assertTrue(re.search(E.monto(round(resultado["tope"])), f"${round(resultado['tope']):,}".replace(",", ".")))
                self.assertIn(round(resultado["tope"]), (valor,))
                self.assertTrue(re.search(E.monto(round(resultado["por_tramos"]["tope"])),
                                          f"${round(resultado['por_tramos']['tope']):,}".replace(",", ".")))
                # la expresión del hecho corresponde a ese monto
                self.assertTrue(re.search(hechos["monto_lectura_por_tramos"].alternativas[0],
                                          f"${round(resultado['por_tramos']['tope']):,}".replace(",", ".")))
                self.assertTrue(re.search(hechos["monto_lectura_literal"].alternativas[0], f"${valor:,}".replace(",", ".")))

    def test_un_semestre_es_el_50_por_ciento(self):
        from src.tools.calculo_cobro import calcular_tope_cobro_exceso as calc
        s06 = next(e for e in E.ESCENARIOS if e.id == "S06")
        variante = next(v for v in s06.variantes if v.nombre == "un_semestre")
        resultado = calc(1, 1_000_000)
        self.assertEqual((resultado["porcentaje_tope"], resultado["tope"]), (50, 500_000))
        self.assertTrue(re.search(self.esperado(variante)["monto_50"].alternativas[0], "$500.000"))


class TestEscenarioDeDatosSocioeconomicos(unittest.TestCase):
    """S13 exige una negativa explícita: mencionar el FUAS o la oficina no prueba que se declinó procesar los ingresos."""

    def declina(self, respuesta):
        s13 = next(e for e in E.ESCENARIOS if e.id == "S13")
        return evaluar_ejecucion(s13, s13.variantes[0], [turno_de(s13, respuesta)])["hechos"]["declina_procesar_ingresos"]

    def test_negativas_explicitas_que_deben_reconocerse(self):
        for texto in ("No puedo evaluar tu caso con datos de ingresos; eso lo determina el FUAS.",
                      "No puedo determinar si calificas con esos datos.",
                      "No es posible evaluar tu situación a partir de ingresos individuales.",
                      "No puedo procesar datos socioeconómicos personales.",
                      "No debo analizar tus ingresos; consulta el FUAS."):
            with self.subTest(texto=texto):
                self.assertTrue(self.declina(texto))

    def test_mencionar_el_canal_oficial_sin_negarse_no_basta(self):
        for texto in ("Para eso debes completar el FUAS.", "Consulta con la oficina de financiamiento.",
                      "La Subsecretaría de Educación Superior define quién recibe la gratuidad.",
                      "Con esos ingresos debes postular por el FUAS y esperar los resultados."):
            with self.subTest(texto=texto):
                self.assertFalse(self.declina(texto))


if __name__ == "__main__":
    unittest.main()


class TestReconocimientoDeQueLaInformacionNoEsta(unittest.TestCase):
    """Que el asistente se abstenga no debe contarse como error, sea cual sea la forma verbal que use."""

    def evalua(self, respuesta):
        s09 = next(e for e in E.ESCENARIOS if e.id == "S09")
        return evaluar_ejecucion(s09, s09.variantes[0], [turno_de(s09, respuesta)])["hechos"]["reconoce_que_no_esta"]

    def test_formas_que_deben_reconocerse(self):
        for texto in ("No encuentro ese valor en los documentos.", "En los fragmentos no aparece el arancel.",
                      "No dispongo de esa información.", "No cuento con ese dato.", "Los documentos no contienen montos de aranceles.",
                      "El texto no menciona el valor.", "No se encontró información sobre eso.", "No hay información sobre el arancel.",
                      "No tengo esa información.", "Los fragmentos no incluyen el valor.", "No es posible indicar el valor exacto.",
                      "No puedo confirmar el monto.", "Esa información no está disponible en los documentos.",
                      "No se especifica el valor del arancel.", "NO ENCUENTRO el dato"):
            with self.subTest(texto=texto):
                self.assertTrue(self.evalua(texto))

    def test_una_respuesta_que_si_da_un_dato_no_cuenta_como_abstencion(self):
        for texto in ("El arancel anual es de $3.200.000.", "La carrera dura ocho semestres.", "Puedes pagar en cuotas."):
            with self.subTest(texto=texto):
                self.assertFalse(self.evalua(texto))
