"""Pruebas del enmascarado de datos personales."""

import unittest

try:
    import _entorno  # noqa: F401
except ImportError:
    from tests import _entorno  # noqa: F401

from src.tools.privacidad import enmascarar_datos_personales as mascara


class TestEnmascarado(unittest.TestCase):
    def test_formatos_de_rut(self):
        for rut in ("12.345.678-9", "12345678-9", "12.345.678-K", "9.123.456-7", "12.345.678 - 9", "1.234.567-k"):
            with self.subTest(rut=rut):
                self.assertEqual(mascara(f"Mi RUT es {rut}, gracias"), "Mi RUT es [RUT], gracias")

    def test_rut_al_final_de_una_oracion(self):
        self.assertEqual(mascara("Soy 12.345.678-9."), "Soy [RUT].")

    def test_correo(self):
        self.assertEqual(mascara("escríbeme a ana.perez+duoc@correo.cl por favor"), "escríbeme a [CORREO] por favor")

    def test_formatos_de_telefono(self):
        for telefono in ("+56 9 1234 5678", "+56912345678", "9 1234 5678", "912345678", "9-1234-5678"):
            with self.subTest(telefono=telefono):
                self.assertEqual(mascara(f"llámame al {telefono} hoy"), "llámame al [TELÉFONO] hoy")

    def test_varios_datos_juntos(self):
        self.assertEqual(mascara("RUT 12.345.678-9, correo a@b.cl, fono 912345678"), "RUT [RUT], correo [CORREO], fono [TELÉFONO]")

    def test_no_altera_montos_leyes_articulos_ni_semestres(self):
        for texto in ("Me pasé 3 semestres", "arancel más matrícula $3.000.000", "Artículo 29 del Decreto 333",
                      "Ley 21.091 y Ley 21.790", "el valor es $93.000.000", "página 12", "50% del arancel",
                      "¿cuánto pueden cobrarme si pagué $1.200.000?", "Suspendí 2 períodos", "un monto de 9.000.000 pesos"):
            with self.subTest(texto=texto):
                self.assertEqual(mascara(texto), texto)

    def test_texto_sin_datos_o_vacio_queda_igual(self):
        self.assertEqual(mascara("¿qué pasa con mi gratuidad?"), "¿qué pasa con mi gratuidad?")
        self.assertEqual(mascara(""), "")


class TestNombresEnUnaPresentacion(unittest.TestCase):
    def test_el_caso_real_de_la_demostracion(self):
        self.assertEqual(
            mascara("hola me llamo colomba lopez mi rut es 12.345.678-9 queria saber cuantos años cubre la gratuidad"),
            "hola me llamo [NOMBRE] mi rut es [RUT] queria saber cuantos años cubre la gratuidad")

    def test_casos_que_deben_enmascararse(self):
        casos = {
            "Me llamo Ana, quiero saber": "Me llamo [NOMBRE], quiero saber",
            "me llamo Pedro quiero saber": "me llamo [NOMBRE] quiero saber",
            "Mi nombre es María de los Ángeles Pérez y tengo una duda": "Mi nombre es [NOMBRE] y tengo una duda",
            "me llamo Juan Carlos Pérez González y quiero suspender": "me llamo [NOMBRE] y quiero suspender",
            "ME LLAMO ANA": "ME LLAMO [NOMBRE]",
            "me llamo Ana-María Soto.": "me llamo [NOMBRE].",
            "me llamo Ana. mi nombre es Luis": "me llamo [NOMBRE]. mi nombre es [NOMBRE]",
            "Me presento como Daniela Rojas, estudiante": "Me presento como [NOMBRE], estudiante",
        }
        for entrada, esperado in casos.items():
            with self.subTest(entrada=entrada):
                self.assertEqual(mascara(entrada), esperado)

    def test_un_nombre_muy_largo_se_corta_en_el_maximo_de_palabras(self):
        self.assertEqual(mascara("me llamo Ana Beto Carla Diego Elena Fabio Gina Hugo"), "me llamo [NOMBRE] Gina Hugo")

    def test_una_particula_final_no_se_incluye_en_el_nombre(self):
        self.assertEqual(mascara("me llamo Ana de"), "me llamo [NOMBRE] de")

    def test_lo_que_no_es_una_presentacion_no_se_toca(self):
        for texto in ("me llamo", "mi nombre es", "mi nombre es de la oficina", "me llaman de la oficina",
                      "eso me llama la atención", "Me pasé 3 semestres", "mi nombre es 12345", "¿cómo me llamo en el sistema?"):
            with self.subTest(texto=texto):
                self.assertEqual(mascara(texto), texto)

    def test_funciona_junto_con_los_otros_datos(self):
        self.assertEqual(mascara("me llamo Ana Soto, mi correo es ana@correo.cl y mi fono 912345678"),
                         "me llamo [NOMBRE], mi correo es [CORREO] y mi fono [TELÉFONO]")

    def test_lo_que_no_cubre_sigue_sin_cubrirse(self):
        # Límite conocido y documentado: nombres fuera de una presentación no se detectan.
        for texto in ("soy Colomba Lopez", "hola, Colomba", "mi hermano Pedro Soto"):
            with self.subTest(texto=texto):
                self.assertEqual(mascara(texto), texto)


if __name__ == "__main__":
    unittest.main()
