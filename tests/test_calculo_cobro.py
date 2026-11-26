"""Pruebas de la calculadora del tope de cobro por exceder la duración nominal (Artículo 29, Decreto 333)."""

import unittest

try:
    import _entorno  # noqa: F401
except ImportError:
    from tests import _entorno  # noqa: F401

from src.tools.calculo_cobro import (
    FUENTE_CALCULO, _pct, calcular_tope_cobro_exceso as calc, describir_calculo as desc,
    fragmento_de_calculo, nota_lectura_alternativa as nota,
)


class TestCalculo(unittest.TestCase):
    def test_un_semestre_es_la_letra_a_con_50_por_ciento(self):
        r = calc(1, 1_000_000)
        self.assertEqual((r["tramo"], r["porcentaje_tope"], r["tope"], r["por_tramos"]), ("a", 50, 500_000, None))

    def test_un_ano_exacto_sigue_en_la_letra_a(self):
        r = calc(2, 1_000_000)
        self.assertEqual((r["tramo"], r["porcentaje_tope"]), ("a", 50))

    def test_tres_semestres_son_la_letra_b_con_dos_lecturas(self):
        r = calc(3, 3_000_000)
        self.assertEqual((r["tramo"], r["porcentaje_tope"], r["tope"]), ("b", 100, 3_000_000))
        self.assertAlmostEqual(r["por_tramos"]["tope"], 2_000_000)
        self.assertAlmostEqual(r["por_tramos"]["porcentaje"], 200 / 3)

    def test_cuatro_semestres_por_tramos_es_tres_cuartos(self):
        self.assertAlmostEqual(calc(4, 4_000_000)["por_tramos"]["tope"], 3_000_000)

    def test_sin_valor_solo_hay_porcentajes(self):
        r = calc(3)
        self.assertEqual((r["tope"], r["por_tramos"]["tope"], r["porcentaje_tope"]), (None, None, 100))

    def test_cero_semestres_no_aplica(self):
        self.assertFalse(calc(0)["aplica"])

    def test_acepta_un_numero_escrito_como_texto(self):
        self.assertEqual(calc("3")["semestres_de_exceso"], 3)

    def test_entradas_invalidas_dan_error(self):
        for semestres in (2.5, -1, "tres", True):
            with self.subTest(semestres=semestres), self.assertRaises(ValueError):
                calc(semestres)
        for valor in (-5, "mucho", True):
            with self.subTest(valor=valor), self.assertRaises(ValueError):
                calc(2, valor)


class TestTextos(unittest.TestCase):
    def test_letra_a(self):
        texto = desc(calc(1, 1_000_000))
        for esperado in ("TOPE MÁXIMO", "letra a", "50%", "$500.000"):
            self.assertIn(esperado, texto)
        self.assertNotIn("alternativa", texto)

    def test_letra_b_muestra_ambas_lecturas_con_sus_montos(self):
        texto = desc(calc(3, 3_000_000))
        self.assertIn("lectura literal", texto.lower())
        for esperado in ("Lectura alternativa", "$3.000.000", "$2.000.000", "66,7%"):
            self.assertIn(esperado, texto)

    def test_aclara_que_cada_institucion_fija_el_porcentaje(self):
        self.assertIn("cada institución adscrita determina el porcentaje", desc(calc(3, 3_000_000)))

    def test_con_valor_explicita_la_suposicion_sobre_el_periodo(self):
        texto = desc(calc(3, 3_000_000))
        self.assertIn("Se supone que $3.000.000 corresponde a la suma del arancel regulado y los derechos básicos de matrícula de todo el período adicional (3 semestres)", texto)
        self.assertIn("no de un solo semestre ni de un año", texto)

    def test_sin_valor_lo_dice_y_no_supone_un_monto(self):
        texto = desc(calc(3))
        self.assertIn("No se indicó el valor", texto)
        self.assertNotIn("Se supone que $", texto)

    def test_cero_semestres(self):
        self.assertIn("no corresponde este cálculo", desc(calc(0)))

    def test_formato_de_pesos_con_puntos(self):
        self.assertIn("$12.345.678", desc(calc(1, 24_691_356)))

    def test_formato_de_porcentajes(self):
        self.assertEqual((_pct(75), _pct(75.0), _pct(100), _pct(200 / 3), _pct(62.5)), ("75%", "75%", "100%", "66,7%", "62,5%"))
        self.assertIn("hasta 75% de esa suma", desc(calc(4, 4_000_000)))


class TestNotaDeLecturaAlternativa(unittest.TestCase):
    def test_con_valor_trae_porcentaje_y_ambos_montos(self):
        n = nota(calc(3, 3_000_000))
        for esperado in ("por tramos", "66,7%", "$2.000.000", "$3.000.000"):
            self.assertIn(esperado, n)
        self.assertTrue(n.endswith("(Fuente: Cálculo según el Artículo 29 del Decreto 333)"))

    def test_sin_valor_solo_porcentaje(self):
        n = nota(calc(4))
        self.assertNotIn("$", n)
        self.assertIn("hasta 75% de esa suma", n)
        self.assertNotIn("75,0", n)

    def test_no_hay_nota_si_no_hay_segunda_lectura(self):
        self.assertEqual(nota(calc(1, 1_000_000)), "")
        self.assertEqual(nota(calc(0)), "")


class TestFragmentoDeCalculo(unittest.TestCase):
    def test_tiene_el_formato_de_un_fragmento_recuperado_sin_pagina(self):
        f = fragmento_de_calculo({"semestres_de_exceso": 3, "valor_periodo_adicional": 3_000_000})
        self.assertTrue({"texto", "fuente", "pagina", "score", "datos"} <= set(f))
        self.assertEqual((f["pagina"], f["fuente"]), (None, FUENTE_CALCULO))

    def test_el_valor_es_opcional(self):
        self.assertIn("No se indicó el valor", fragmento_de_calculo({"semestres_de_exceso": 3})["texto"])

    def test_trae_los_datos_estructurados_para_la_nota(self):
        f = fragmento_de_calculo({"semestres_de_exceso": 4, "valor_periodo_adicional": 4_000_000})
        self.assertEqual(f["datos"]["por_tramos"]["tope"], 3_000_000)


if __name__ == "__main__":
    unittest.main()
