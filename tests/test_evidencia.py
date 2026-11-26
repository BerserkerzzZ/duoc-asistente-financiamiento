"""Pruebas del registro de evidencia en Markdown, por sesión."""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS

try:
    import _entorno  # noqa: F401
except ImportError:
    from tests import _entorno  # noqa: F401

from src.evidencia import registrar_turno

AHORA = datetime(2026, 10, 18, 15, 30, 5)


def plan(tipo="mixta", motivo="m", pasos=(), crudo=""):
    return NS(tipo=tipo, motivo=motivo, pasos=list(pasos), crudo=crudo)


def paso(orden, fuente, consulta="", parametros=None):
    return NS(orden=orden, fuente=fuente, consulta=consulta, parametros=parametros or {})


SALIDA = {
    "respuesta": "Línea uno\n\nLínea tres con RUT 12.345.678-9",
    "plan": plan(pasos=[paso(1, "duoc", "suspensión y gratuidad"), paso(2, "calculo", "tope", {"semestres_de_exceso": 3})]),
    "resultados": [
        {"orden": 1, "fuente": "duoc", "consulta": "q", "fragmentos": [
            {"id": "F1", "fuente": "Reglamento Duoc", "pagina": 19}, {"id": "F2", "fuente": "Reglamento Duoc", "pagina": 18}]},
        {"orden": 2, "fuente": "calculo", "consulta": "tope", "fragmentos": [
            {"id": "F3", "fuente": "Cálculo según el Artículo 29 del Decreto 333", "pagina": None}]},
    ],
    "recuperados": [{"pregunta": "pregunta de antes con ana@correo.cl", "resumen": "r", "score": 0.71}],
}


class TestRegistroDeEvidencia(unittest.TestCase):
    def setUp(self):
        self.carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(self.carpeta.cleanup)
        self.dir = Path(self.carpeta.name) / "sesiones"

    def registrar(self, sesion="abc123", pregunta="Suspendí un semestre. Mi RUT es 12.345.678-9", salida=None, **kw):
        kw.setdefault("ahora", AHORA)
        return registrar_turno(self.dir, sesion, pregunta, salida or SALIDA, **kw)

    def leer(self, ruta):
        return ruta.read_text(encoding="utf-8")

    def test_crea_un_archivo_por_sesion_con_encabezado_y_turno(self):
        ruta = self.registrar(usuario="ana")
        t = self.leer(ruta)
        self.assertEqual(ruta.name, "abc123.md")
        self.assertTrue(t.startswith("# Sesión abc123 (usuario: ana)"))
        self.assertIn("## Turno 1 — 2026-10-18 15:30:05", t)

    def test_enmascara_el_rut_en_la_pregunta_y_en_la_respuesta(self):
        t = self.leer(self.registrar())
        self.assertIn("**Pregunta:** Suspendí un semestre. Mi RUT es [RUT]", t)
        self.assertIn("Línea tres con RUT [RUT]", t)
        self.assertNotIn("12.345.678-9", t)

    def test_plan_pasos_y_parametros_del_calculo(self):
        t = self.leer(self.registrar())
        self.assertIn("**Plan:** mixta — m", t)
        self.assertIn("1. [duoc] suspensión y gratuidad", t)
        self.assertIn("2. [calculo] {'semestres_de_exceso': 3}", t)

    def test_fragmentos_con_documento_y_pagina_y_el_calculo_sin_pagina(self):
        t = self.leer(self.registrar())
        self.assertIn("F1 Reglamento Duoc, p.19; F2 Reglamento Duoc, p.18", t)
        self.assertIn("F3 Cálculo según el Artículo 29 del Decreto 333", t)
        self.assertNotIn("p.None", t)

    def test_memoria_de_largo_plazo_con_puntaje_y_enmascarada(self):
        t = self.leer(self.registrar())
        self.assertIn("(0.71) pregunta de antes con [CORREO]", t)
        self.assertNotIn("ana@correo.cl", t)

    def test_la_respuesta_se_registra_como_cita_conservando_las_lineas_en_blanco(self):
        self.assertIn("> Línea uno\n>\n> Línea tres", self.leer(self.registrar()))

    def test_los_turnos_siguientes_se_agregan_al_mismo_archivo(self):
        ruta = self.registrar(usuario="ana")
        self.registrar(pregunta="¿y si fueran dos?", salida={"respuesta": "otra", "plan": plan(tipo="fuera_de_alcance", motivo="saludo"), "resultados": []}, usuario="ana")
        t = self.leer(ruta)
        self.assertEqual(t.count("## Turno"), 2)
        self.assertIn("## Turno 2", t)
        self.assertEqual(t.count("# Sesión abc123"), 1)
        self.assertNotIn("Fragmentos recuperados", t.split("## Turno 2")[1])

    def test_muestra_la_salida_cruda_del_planificador_cuando_hubo_respaldo(self):
        ruta = self.registrar(salida={"respuesta": "x", "plan": plan(crudo="salida rara"), "resultados": []})
        self.assertIn("salida cruda del planificador: 'salida rara'", self.leer(ruta))

    def test_otra_sesion_va_a_otro_archivo_y_sin_usuario_no_hay_parentesis(self):
        primera = self.registrar()
        otra = self.registrar(sesion="otra", salida={"respuesta": "r", "plan": plan(), "resultados": []})
        self.assertNotEqual(primera, otra)
        self.assertTrue(self.leer(otra).startswith("# Sesión otra\n"))

    def test_el_archivo_es_utf8(self):
        ruta = self.registrar(pregunta="¿y si fueran dos?")
        self.assertIn("¿y si fueran dos?", self.leer(ruta))

    def test_con_cita_no_verificada_registra_el_texto_original_del_modelo(self):
        ruta = self.registrar(salida={"plan": plan(), "resultados": [], "respuesta": "Dato [cita no verificada].",
                                      "texto_crudo": "Dato [F99]. Mi RUT 12.345.678-9"})
        t = self.leer(ruta)
        self.assertIn("Texto original del modelo (antes de resolver las citas)", t)
        self.assertIn("> Dato [F99].", t)
        self.assertNotIn("12.345.678-9", t)

    def test_sin_citas_no_verificadas_no_agrega_esa_seccion(self):
        ruta = self.registrar(salida={"plan": plan(), "resultados": [], "respuesta": "Dato (Fuente: X, página 1).", "texto_crudo": "Dato [F1]."})
        self.assertNotIn("Texto original del modelo", self.leer(ruta))

    def test_un_turno_sin_texto_crudo_no_falla(self):
        ruta = self.registrar(salida={"plan": plan(), "resultados": [], "respuesta": "Dato [cita no verificada]."})
        self.assertNotIn("Texto original del modelo", self.leer(ruta))


if __name__ == "__main__":
    unittest.main()
