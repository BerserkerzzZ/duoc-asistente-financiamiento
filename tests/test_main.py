"""Pruebas de la interfaz de consola: opciones, avisos, líneas de traza y una conversación completa simulada."""

import contextlib
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    import _entorno
except ImportError:
    from tests import _entorno

import src.main as M
from src import observabilidad as O
from src.memory.corto_plazo import MemoriaCortoPlazo
from src.memory.largo_plazo import MemoriaLargoPlazo

LLM = _entorno.LLM
RUT = "12.345.678-9"


class TestUsuarioYOpciones(unittest.TestCase):
    def test_usuario_valido_es_un_apodo(self):
        self.assertTrue(M.usuario_valido("ana"))
        self.assertTrue(M.usuario_valido("ana_22"))

    def test_rut_correo_telefono_y_vacio_no_son_validos(self):
        for malo in ("12.345.678-9", "12345678-K", "ana@correo.cl", "+56 9 1234 5678", "", "   "):
            with self.subTest(usuario=malo):
                self.assertFalse(M.usuario_valido(malo))

    def test_valores_por_defecto(self):
        a = M.construir_parser().parse_args([])
        self.assertEqual((a.usuario, a.umbral, a.sesion), (None, None, None))
        self.assertFalse(any([a.traza, a.fragmentos, a.sin_registro, a.sin_metricas]))
        self.assertEqual(a.marcar, [])

    def test_todas_las_opciones(self):
        a = M.construir_parser().parse_args(["--usuario", "ana", "--umbral", "0.35", "--sin-registro", "--sin-metricas",
                                             "--traza", "--fragmentos", "--marcar", "a", "--marcar", "b", "--sesion", "abc"])
        self.assertEqual((a.usuario, a.umbral, a.sesion, a.marcar), ("ana", 0.35, "abc", ["a", "b"]))
        self.assertTrue(all([a.traza, a.fragmentos, a.sin_registro, a.sin_metricas]))


class TestLineasDeTraza(unittest.TestCase):
    def test_aviso_de_datos_personales(self):
        self.assertEqual(M.aviso_datos_personales({"pii_enmascarado": True}), M.AVISO_DATOS_PERSONALES)
        self.assertEqual(M.aviso_datos_personales({"pii_enmascarado": False}), "")
        self.assertEqual(M.aviso_datos_personales({}), "")

    METRICAS = {
        "tiempos_ms": {"total": 1234.4, "planificador": 400.2, "memoria": 10.0, "recuperacion": 50.6, "generacion": 700.1},
        "llm": {"llamadas": 2, "tokens_total": 900, "llamadas_sin_uso": 0},
        "reintentos": {"cantidad": 1},
    }

    def test_linea_de_metricas(self):
        linea = M.linea_de_metricas(self.METRICAS)
        for texto in ("total 1234 ms", "planificador 400", "recuperación 51", "generación 700", "2 llamada(s)", "900 tokens", "1 reintento(s)"):
            self.assertIn(texto, linea)
        self.assertNotIn("incompleto", linea)

    def test_linea_de_metricas_avisa_si_los_tokens_estan_incompletos(self):
        metricas = dict(self.METRICAS, llm={"llamadas": 2, "tokens_total": 0, "llamadas_sin_uso": 2})
        self.assertIn("incompleto", M.linea_de_metricas(metricas))

    def test_lineas_de_memoria(self):
        self.assertEqual(M.lineas_de_memoria(None, []), [])
        sin_nada = M.lineas_de_memoria(types.SimpleNamespace(mejor_puntaje=0.4271, umbral=0.5), [])
        self.assertEqual(len(sin_nada), 1)
        self.assertIn("mejor similitud 0.43", sin_nada[0])
        self.assertIn("umbral 0.50", sin_nada[0])
        self.assertIn("0 recuperada(s)", sin_nada[0])
        con = M.lineas_de_memoria(types.SimpleNamespace(mejor_puntaje=0.71, umbral=0.5), [{"pregunta": "¿Suspendo un semestre?", "score": 0.71}])
        self.assertEqual(len(con), 2)
        self.assertIn("(0.71) ¿Suspendo un semestre?", con[1])

    def test_mostrar_fragmentos(self):
        resultados = [{"orden": 1, "fuente": "mineduc", "consulta": "q", "fragmentos": [
            {"id": "F1", "fuente": "Manual FUAS", "pagina": 19, "texto": "Ingresos del\ngrupo familiar"},
            {"id": "F2", "fuente": "Manual FUAS", "pagina": 20, "texto": "brutos menos los DESCUENTOS\nLEGALES de cada mes"},
            {"id": "F3", "fuente": "Cálculo según el Artículo 29", "pagina": None, "texto": "Tope máximo"}]}]
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            M.mostrar_fragmentos(resultados, ["descuentos legales"])
        lineas = salida.getvalue().splitlines()
        self.assertEqual(lineas[0], "  Paso 1 [mineduc] — 3 fragmentos:")
        self.assertIn("<-- contiene: descuentos legales", lineas[2])
        self.assertNotIn("<--", lineas[1])
        self.assertNotIn("p.None", lineas[3])
        self.assertIn("Cálculo según el Artículo 29 | tope máximo", lineas[3])


class TestConversacionCompleta(unittest.TestCase):
    """Ejecuta main() de punta a punta con el modelo y las búsquedas simulados."""

    def setUp(self):
        _entorno.reiniciar_todo()
        LLM.plan = {"tipo": "mixta", "motivo": "m", "pasos": [
            {"orden": 1, "fuente": "duoc", "consulta": "suspensión"}, {"orden": 2, "fuente": "mineduc", "consulta": "efecto en gratuidad"}]}
        self.carpeta = tempfile.TemporaryDirectory()
        self.metricas = str(Path(self.carpeta.name) / "registros")
        self.evidencia = str(Path(self.carpeta.name) / "sesiones")
        self.addCleanup(self.carpeta.cleanup)

    def ejecutar(self, argumentos, entradas):
        salida = io.StringIO()
        fabrica = lambda sesion: MemoriaCortoPlazo(sesion, coleccion=_entorno.ColeccionFalsa())
        with mock.patch.object(sys, "argv", ["main"] + argumentos), \
                mock.patch("builtins.input", side_effect=entradas), \
                mock.patch.object(M, "CARPETA_METRICAS", self.metricas), \
                mock.patch.object(M, "CARPETA_EVIDENCIA", self.evidencia), \
                mock.patch.object(M, "MemoriaCortoPlazo", fabrica), \
                contextlib.redirect_stdout(salida):
            M.main()
        return salida.getvalue()

    def registros(self):
        return O.leer_registros(Path(self.metricas) / O.ARCHIVO_METRICAS)[0]

    def archivos_de_evidencia(self):
        return list(Path(self.evidencia).glob("*.md")) if Path(self.evidencia).exists() else []

    def test_una_pregunta_normal_responde_y_deja_registros(self):
        texto = self.ejecutar([], ["¿Qué pasa si suspendo un semestre?", "salir"])
        self.assertIn("Asistente: RESPUESTA SIMULADA", texto)
        self.assertNotIn(M.AVISO_DATOS_PERSONALES, texto)
        self.assertEqual(len(self.registros()), 1)
        self.assertEqual(len(self.archivos_de_evidencia()), 1)

    def test_con_datos_personales_avisa_y_no_los_deja_en_ningun_archivo(self):
        texto = self.ejecutar([], [f"Soy {RUT}, ¿puedo suspender un semestre?", "salir"])
        self.assertIn(M.AVISO_DATOS_PERSONALES, texto)
        self.assertTrue(self.registros()[0]["pii_enmascarado"])
        for archivo in [Path(self.metricas) / O.ARCHIVO_METRICAS] + self.archivos_de_evidencia():
            with self.subTest(archivo=archivo.name):
                self.assertNotIn(RUT, archivo.read_text(encoding="utf-8"))
        self.assertNotIn(RUT, str(LLM.capturas))

    def test_sin_metricas_no_escribe_el_registro_de_metricas(self):
        self.ejecutar(["--sin-metricas"], ["¿Qué pasa si suspendo?", "salir"])
        self.assertFalse((Path(self.metricas) / O.ARCHIVO_METRICAS).exists())
        self.assertEqual(len(self.archivos_de_evidencia()), 1)

    def test_sin_registro_no_escribe_la_evidencia_pero_si_las_metricas(self):
        self.ejecutar(["--sin-registro"], ["¿Qué pasa si suspendo?", "salir"])
        self.assertEqual(self.archivos_de_evidencia(), [])
        self.assertEqual(len(self.registros()), 1)

    def test_traza_muestra_el_plan_y_las_metricas(self):
        texto = self.ejecutar(["--traza"], ["¿Qué pasa si suspendo?", "salir"])
        self.assertIn("[Plan: mixta", texto)
        self.assertIn("[Métricas: total", texto)

    def test_un_error_del_modelo_no_cierra_el_programa_y_queda_registrado(self):
        LLM.fallas["planificador"] = ["Error code: 401 invalid api key"]
        texto = self.ejecutar([], ["¿Qué pasa si suspendo?", "salir"])
        self.assertIn("Ocurrió un error al generar la respuesta", texto)
        self.assertIn("Gracias por usar el asistente", texto)
        registros = self.registros()
        self.assertEqual(len(registros), 1)
        self.assertIsNotNone(registros[0]["error"])

    def test_cada_turno_agrega_un_registro(self):
        self.ejecutar([], ["¿Qué pasa si suspendo?", "¿y si fueran dos?", "salir"])
        self.assertEqual(len(self.registros()), 2)

    def test_las_entradas_vacias_se_ignoran(self):
        self.ejecutar([], ["", "   ", "¿Qué pasa si suspendo?", "salir"])
        self.assertEqual(len(self.registros()), 1)

    def test_usuario_invalido_se_rechaza_antes_de_conversar(self):
        with mock.patch("builtins.input", side_effect=AssertionError("no debía pedir entrada")):
            texto = self.ejecutar_sin_entrada(["--usuario", RUT])
        self.assertIn("debe ser un apodo", texto)

    def test_umbral_fuera_de_rango_se_rechaza(self):
        for malo in ("1.5", "-0.1"):
            with self.subTest(umbral=malo):
                texto = self.ejecutar_sin_entrada(["--umbral=" + malo])
                self.assertIn("entre 0 y 1", texto)

    def ejecutar_sin_entrada(self, argumentos):
        salida = io.StringIO()
        with mock.patch.object(sys, "argv", ["main"] + argumentos), contextlib.redirect_stdout(salida):
            M.main()
        return salida.getvalue()

    def test_con_usuario_activa_la_memoria_de_largo_plazo_y_la_muestra_en_la_traza(self):
        retriever = types.ModuleType("src.retrieval.retriever")
        retriever._embeddings = types.SimpleNamespace(embed_query=lambda texto: [1.0, 0.0])
        coleccion = _entorno.ColeccionFalsa()
        fabrica = lambda usuario, embedder, **opciones: MemoriaLargoPlazo(usuario, embedder, coleccion=coleccion, **opciones)
        with mock.patch.dict(sys.modules, {"src.retrieval.retriever": retriever}), mock.patch.object(M, "MemoriaLargoPlazo", fabrica):
            texto = self.ejecutar(["--usuario", "ana", "--traza", "--umbral", "0.3"], ["¿Qué pasa si suspendo?", "salir"])
        self.assertIn("Usuario: ana (memoria de largo plazo activa)", texto)
        self.assertIn("Memoria de largo plazo: mejor similitud", texto)
        self.assertIn("umbral 0.30", texto)
        self.assertEqual(len(coleccion.docs), 1)   # la consulta normativa quedó guardada
        self.assertEqual(self.registros()[0]["usuario"], "ana")


if __name__ == "__main__":
    unittest.main()
