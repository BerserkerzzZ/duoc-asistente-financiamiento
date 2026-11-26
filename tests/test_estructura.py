"""
Comprueba que el proyecto tiene todos los archivos de la entrega.

Sirve para detectar una copia incompleta (un archivo que no se copió o que quedó vacío) con un
mensaje claro, en vez de errores de importación sueltos. Si agregan archivos propios no hace falta
tocar esta lista: solo revisa los que vienen en ep2_codigo_completo.zip.

Los __init__.py vacíos NO se exigen: Python importa las carpetas igual sin ellos, y exigirlos
haría fallar la prueba por algo que no afecta al funcionamiento.
"""

import unittest
from pathlib import Path

try:
    import _entorno  # noqa: F401
except ImportError:
    from tests import _entorno  # noqa: F401

RAIZ = Path(__file__).resolve().parents[1]

ARCHIVOS = (
    "src/agent/agente.py",
    "src/agent/agente_planificado.py",
    "src/agent/planner.py",
    "src/evaluation/correr_escenarios.py",
    "src/evaluation/escenarios.py",
    "src/evaluation/evaluacion.py",
    "src/evaluation/probar_consultas.py",
    "src/evidencia.py",
    "src/main.py",
    "src/memory/corto_plazo.py",
    "src/memory/largo_plazo.py",
    "src/observabilidad.py",
    "src/retrieval/retriever.py",
    "src/tools/calculo_cobro.py",
    "src/tools/consulta_duoc.py",
    "src/tools/consulta_mineduc.py",
    "src/tools/privacidad.py",
    "src/tools/redactar_derivacion.py",
    "tests/_entorno.py",
    "tests/test_agente.py",
    "tests/test_calculo_cobro.py",
    "tests/test_correr_escenarios.py",
    "tests/test_escenarios.py",
    "tests/test_evaluacion.py",
    "tests/test_evidencia.py",
    "tests/test_instrumentacion.py",
    "tests/test_main.py",
    "tests/test_memorias.py",
    "tests/test_observabilidad.py",
    "tests/test_planner.py",
    "tests/test_privacidad.py",
    "tests/test_probar_consultas.py",
    "tests/test_redactar_derivacion.py",
    "tests/test_estructura.py",
)

AYUDA = (
    "Descomprima ep2_codigo_completo.zip en la raíz del proyecto y vuelva a ejecutar las pruebas:\n"
    '    Expand-Archive -Path "$env:USERPROFILE\\Downloads\\ep2_codigo_completo.zip" -DestinationPath . -Force\n'
    "Para ver qué se borró o se movió: git status"
)


class TestEstructuraDelProyecto(unittest.TestCase):
    def test_estan_todos_los_archivos_de_la_entrega(self):
        faltan = [a for a in ARCHIVOS if not (RAIZ / a).is_file()]
        if faltan:
            self.fail(f"Faltan {len(faltan)} archivo(s) del proyecto:\n  " + "\n  ".join(faltan) + "\n" + AYUDA)

    def test_ningun_archivo_de_codigo_esta_vacio(self):
        vacios = [a for a in ARCHIVOS if (RAIZ / a).is_file() and not a.endswith("__init__.py") and (RAIZ / a).stat().st_size == 0]
        if vacios:
            self.fail("Archivos vacíos (copia truncada):\n  " + "\n  ".join(vacios) + "\n" + AYUDA)


if __name__ == "__main__":
    unittest.main()