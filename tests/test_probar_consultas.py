"""Pruebas del script de diagnóstico que compara redacciones de una consulta."""

import contextlib
import io
import sys
import types
import unittest
from unittest import mock

try:
    import _entorno  # noqa: F401
except ImportError:
    from tests import _entorno  # noqa: F401

# El script importa el retriever real (modelo de embeddings y MongoDB); aquí se usa uno simulado.
_retriever = types.ModuleType("src.retrieval.retriever")
_retriever.retrieve = lambda *a, **k: []
_retriever.FUENTES_DUOC = ["Reglamento Duoc"]
_retriever.FUENTES_MINEDUC = ["Requisitos Mineduc", "Manual FUAS"]
with mock.patch.dict(sys.modules, {"src.retrieval.retriever": _retriever}):
    sys.modules.pop("src.evaluation.probar_consultas", None)
    import src.evaluation.probar_consultas as P


class TestPuesto(unittest.TestCase):
    FRAGMENTOS = [{"texto": "nada"}, {"texto": "podrán cambiarse por una\nsola vez de carrera"}, {"texto": "Se REINTEGRE al alumno"}]

    def test_encuentra_una_frase_partida_en_dos_lineas(self):
        self.assertEqual(P.puesto(self.FRAGMENTOS, "una sola vez"), 2)

    def test_ignora_mayusculas(self):
        self.assertEqual(P.puesto(self.FRAGMENTOS, "reintegre"), 3)

    def test_una_frase_ausente_devuelve_none(self):
        self.assertIsNone(P.puesto(self.FRAGMENTOS, "inexistente"))


class TestSalida(unittest.TestCase):
    def ejecutar(self, argumentos, retrieve):
        salida = io.StringIO()
        with mock.patch.object(P, "retrieve", retrieve), contextlib.redirect_stdout(salida):
            P.main(argumentos)
        return salida.getvalue().splitlines()

    def test_imprime_encabezado_y_una_fila_por_consulta(self):
        datos = {"q1": TestPuesto.FRAGMENTOS, "q2": [{"texto": "una sola vez"}]}
        lineas = self.ejecutar(["--fuente", "mineduc", "--k", "5", "--frase", "una sola vez", "--frase", "reintegre",
                                "--consulta", "q1", "--consulta", "q2"], lambda consulta, k=12, fuentes=None: datos[consulta][:k])
        self.assertEqual(len(lineas), 4)
        self.assertEqual(lineas[2].split()[-2:], ["2", "3"])
        self.assertEqual(lineas[3].split()[-2:], ["1", ">5"])

    def test_cada_opcion_de_fuente_filtra_los_documentos_correctos(self):
        recibido = {}

        def retrieve(consulta, k=12, fuentes=None):
            recibido["fuentes"] = fuentes
            return [{"texto": "descuentos legales"}]
        esperado = {"fuas": ["Manual FUAS"], "decreto": ["Requisitos Mineduc"], "mineduc": ["Requisitos Mineduc", "Manual FUAS"],
                    "duoc": ["Reglamento Duoc"], "todas": None}
        for opcion, fuentes in esperado.items():
            with self.subTest(fuente=opcion):
                self.ejecutar(["--fuente", opcion, "--frase", "descuentos legales", "--consulta", "q"], retrieve)
                self.assertEqual(recibido["fuentes"], fuentes)


if __name__ == "__main__":
    unittest.main()
