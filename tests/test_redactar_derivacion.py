"""Pruebas de la herramienta de escritura: borrador de solicitud con plantilla fija."""

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

try:
    import _entorno  # noqa: F401
except ImportError:
    from tests import _entorno  # noqa: F401

from src.tools.redactar_derivacion import MAX_PREGUNTAS, _lineas_de_normativa, construir_borrador, generar_borrador

CITAS = [{"fuente": "Reglamento Duoc", "pagina": 19}, {"fuente": "Reglamento Duoc", "pagina": 18},
         {"fuente": "Requisitos Mineduc", "pagina": 12}, {"fuente": "Cálculo según el Artículo 29 del Decreto 333", "pagina": None},
         {"fuente": "Reglamento Duoc", "pagina": 19}]
FECHA = "18-10-2026"


class TestContenidoDelBorrador(unittest.TestCase):
    def setUp(self):
        self.texto = construir_borrador(["Suspendí un semestre, ¿eso afecta mi gratuidad?", "¿y si fueran dos?"], CITAS, FECHA)

    def test_los_datos_personales_quedan_en_blanco_para_completar_a_mano(self):
        for campo in ("Nombre completo", "RUT", "Sede", "Carrera", "Correo de contacto"):
            self.assertIn(f"{campo}: [COMPLETAR]", self.texto)
        self.assertIn("[NOMBRE COMPLETO]", self.texto)

    def test_fecha_asunto_y_consultas(self):
        self.assertIn("Fecha: 18-10-2026", self.texto)
        self.assertIn("Asunto: Suspendí un semestre, ¿eso afecta mi gratuidad?", self.texto)
        self.assertIn("1. Suspendí un semestre, ¿eso afecta mi gratuidad?", self.texto)
        self.assertIn("2. ¿y si fueran dos?", self.texto)

    def test_la_normativa_se_agrupa_por_documento_sin_repetir_paginas(self):
        self.assertIn("- Reglamento Duoc, páginas 18, 19", self.texto)
        self.assertIn("- Requisitos Mineduc, página 12", self.texto)

    def test_una_cita_sin_pagina_aparece_solo_con_su_nombre(self):
        self.assertIn("- Cálculo según el Artículo 29 del Decreto 333", self.texto)
        self.assertNotIn("página None", self.texto)

    def test_advierte_que_es_un_borrador(self):
        self.assertIn("borrador generado automáticamente", self.texto)
        self.assertIn("no reemplazan la resolución oficial", self.texto)

    def test_no_incluye_las_respuestas_del_asistente(self):
        consultas = self.texto.split("Consultas que realicé")[1].split("Normativa")[0]
        self.assertNotIn("Respuesta", consultas)

    def test_enmascara_los_datos_personales_escritos_por_el_estudiante(self):
        texto = construir_borrador(["Mi RUT es 12.345.678-9 y mi correo ana@correo.cl, ¿qué pasa con mi gratuidad?"], [], FECHA)
        self.assertNotIn("12.345.678-9", texto)
        self.assertNotIn("ana@correo.cl", texto)
        self.assertIn("[RUT]", texto)
        self.assertIn("[CORREO]", texto)

    def test_sin_citas_no_hay_seccion_de_normativa(self):
        self.assertNotIn("Normativa que el asistente revisó", construir_borrador(["hola"], [], FECHA))

    def test_conserva_solo_las_ultimas_preguntas(self):
        texto = construir_borrador([f"pregunta {i}" for i in range(1, 9)], [], FECHA)
        self.assertEqual(MAX_PREGUNTAS, 5)
        self.assertIn("pregunta 8", texto)
        self.assertIn("pregunta 4", texto)
        self.assertNotIn("pregunta 3", texto)

    def test_un_asunto_largo_se_recorta(self):
        self.assertIn("Asunto: " + "x" * 100 + "...", construir_borrador(["x" * 300], [], FECHA))

    def test_ignora_las_preguntas_vacias(self):
        self.assertIn("1. hola", construir_borrador(["", "  ", "hola"], [], FECHA))

    def test_normativa_sin_citas(self):
        self.assertEqual(_lineas_de_normativa([]), [])


class TestArchivoDelBorrador(unittest.TestCase):
    def test_crea_la_carpeta_y_nombra_el_archivo_con_fecha_y_hora(self):
        with tempfile.TemporaryDirectory() as d:
            r = generar_borrador(["¿y si me cambio de carrera?"], CITAS, carpeta=os.path.join(d, "sub", "borradores"), ahora=datetime(2026, 10, 18, 15, 30, 5))
            self.assertTrue(r["ruta"].endswith("derivacion_20261018_153005.txt"))
            self.assertTrue(Path(r["ruta"]).exists())
            self.assertEqual(Path(r["ruta"]).read_text(encoding="utf-8"), r["texto"])
            self.assertIn("¿y si me cambio de carrera?", Path(r["ruta"]).read_text(encoding="utf-8"))

    def test_sin_preguntas_no_genera_archivo(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(generar_borrador([], CITAS, carpeta=d))
            self.assertIsNone(generar_borrador(["", " "], CITAS, carpeta=d))
            self.assertEqual(os.listdir(d), [])


if __name__ == "__main__":
    unittest.main()
