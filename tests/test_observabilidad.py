"""Pruebas del módulo de observabilidad: cronómetro, uso del modelo, registro y resumen."""

import contextlib
import io
import json
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    import _entorno  # noqa: F401
except ImportError:
    from tests import _entorno  # noqa: F401

from src import observabilidad as O


def respuesta_con(**atributos):
    return types.SimpleNamespace(**atributos)


class TestTraza(unittest.TestCase):
    def test_mide_una_etapa(self):
        traza = O.Traza()
        with traza.etapa("planificador"):
            time.sleep(0.02)
        self.assertGreaterEqual(traza.tiempos_ms["planificador"], 15)

    def test_suma_los_tiempos_de_una_etapa_medida_varias_veces(self):
        traza = O.Traza()
        for _ in range(2):
            with traza.etapa("memoria"):
                time.sleep(0.01)
        self.assertGreaterEqual(traza.tiempos_ms["memoria"], 15)

    def test_registra_el_tiempo_aunque_la_etapa_falle(self):
        traza = O.Traza()
        with self.assertRaises(ValueError):
            with traza.etapa("generacion"):
                raise ValueError("falla")
        self.assertIn("generacion", traza.tiempos_ms)

    def test_el_total_incluye_a_las_etapas_y_la_cpu_es_un_numero(self):
        traza = O.Traza()
        with traza.etapa("recuperacion"):
            time.sleep(0.01)
        self.assertGreaterEqual(traza.total_ms(), traza.tiempos_ms["recuperacion"])
        self.assertGreaterEqual(traza.cpu_ms(), 0)


class TestUsoDelModelo(unittest.TestCase):
    def test_lee_usage_metadata_de_langchain(self):
        r = respuesta_con(usage_metadata={"input_tokens": 100, "output_tokens": 40, "total_tokens": 140})
        self.assertEqual(O.extraer_uso(r), {"entrada": 100, "salida": 40})

    def test_lee_token_usage_del_proveedor(self):
        r = respuesta_con(response_metadata={"token_usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}})
        self.assertEqual(O.extraer_uso(r), {"entrada": 7, "salida": 3})

    def test_prefiere_usage_metadata_si_vienen_ambos(self):
        r = respuesta_con(usage_metadata={"input_tokens": 1, "output_tokens": 2, "total_tokens": 3},
                          response_metadata={"token_usage": {"prompt_tokens": 9, "completion_tokens": 9, "total_tokens": 18}})
        self.assertEqual(O.extraer_uso(r), {"entrada": 1, "salida": 2})

    def test_sin_informacion_devuelve_none(self):
        casos = [respuesta_con(), respuesta_con(response_metadata=None), respuesta_con(response_metadata={"finish_reason": "stop"}),
                 respuesta_con(usage_metadata={"input_tokens": 1}), respuesta_con(usage_metadata="no es un dict"),
                 respuesta_con(response_metadata="texto"), respuesta_con(response_metadata={"token_usage": {"prompt_tokens": 1}})]
        for r in casos:
            with self.subTest(r=r):
                self.assertIsNone(O.extraer_uso(r))

    def test_diferencia_entre_dos_instantaneas(self):
        antes = {"llamadas": 2, "tokens_entrada": 10, "tokens_salida": 5, "llamadas_sin_uso": 0, "reintentos": 1, "espera_s": 1.0}
        despues = {"llamadas": 4, "tokens_entrada": 50, "tokens_salida": 25, "llamadas_sin_uso": 1, "reintentos": 3, "espera_s": 4.5}
        self.assertEqual(O.diferencia_uso(antes, despues),
                         {"llamadas": 2, "tokens_entrada": 40, "tokens_salida": 20, "llamadas_sin_uso": 1, "reintentos": 2, "espera_s": 3.5})

    def test_memoria_del_proceso_sin_psutil_es_none(self):
        with mock.patch.dict(sys.modules, {"psutil": None}):
            self.assertIsNone(O.memoria_rss_mb())

    def test_memoria_del_proceso_con_psutil(self):
        falso = types.ModuleType("psutil")
        falso.Process = lambda: types.SimpleNamespace(memory_info=lambda: types.SimpleNamespace(rss=157_286_400))
        with mock.patch.dict(sys.modules, {"psutil": falso}):
            self.assertEqual(O.memoria_rss_mb(), 150.0)


class TestConstruirRegistro(unittest.TestCase):
    def registro(self, **kw):
        traza = kw.pop("traza", None) or O.Traza()
        return O.construir_registro(traza, **kw)

    def test_estructura_basica(self):
        r = self.registro(session_id="s1", usuario="ana", pregunta="¿qué pasa?", etiquetas={"escenario": "e1", "repeticion": 2})
        for clave in ("version", "ts", "etiquetas", "session_id", "usuario", "pregunta", "pii_enmascarado", "plan",
                      "tiempos_ms", "llm", "reintentos", "recuperacion", "respuesta", "recursos", "error"):
            self.assertIn(clave, r)
        self.assertEqual((r["version"], r["session_id"], r["usuario"]), (O.VERSION_REGISTRO, "s1", "ana"))
        self.assertEqual(r["etiquetas"], {"escenario": "e1", "repeticion": 2})
        self.assertIsNone(r["error"])

    def test_todas_las_etapas_estan_presentes_aunque_no_se_hayan_medido(self):
        t = self.registro()["tiempos_ms"]
        for etapa in O.ETAPAS:
            self.assertEqual(t[etapa], 0.0)
        self.assertGreaterEqual(t["total"], 0)
        self.assertEqual(t["pasos"], [])

    def test_los_tiempos_medidos_aparecen_redondeados(self):
        traza = O.Traza()
        with traza.etapa("planificador"):
            time.sleep(0.01)
        t = self.registro(traza=traza)["tiempos_ms"]
        self.assertGreaterEqual(t["planificador"], 8)
        self.assertEqual(t["planificador"], round(t["planificador"], 1))

    def test_suma_los_tokens_de_las_dos_etapas(self):
        plan = {"llamadas": 1, "tokens_entrada": 100, "tokens_salida": 20, "llamadas_sin_uso": 0, "reintentos": 0, "espera_s": 0}
        resp = {"llamadas": 1, "tokens_entrada": 300, "tokens_salida": 80, "llamadas_sin_uso": 1, "reintentos": 2, "espera_s": 4.25}
        r = self.registro(uso_planificador=plan, uso_respuesta=resp)
        self.assertEqual(r["llm"], {"llamadas": 2, "tokens_entrada": 400, "tokens_salida": 100, "tokens_total": 500,
                                    "llamadas_sin_uso": 1, "tokens_por_etapa": {"planificador": 120, "respuesta": 380}})
        self.assertEqual(r["reintentos"], {"cantidad": 2, "espera_s": 4.25})

    def test_sin_uso_informado_todo_queda_en_cero(self):
        r = self.registro()
        self.assertEqual((r["llm"]["llamadas"], r["llm"]["tokens_total"]), (0, 0))
        self.assertEqual(r["reintentos"], {"cantidad": 0, "espera_s": 0})

    def test_enmascara_la_pregunta(self):
        r = self.registro(pregunta="Mi RUT es 12.345.678-9 y mi correo ana@correo.cl", pii=True)
        self.assertNotIn("12.345.678-9", r["pregunta"])
        self.assertNotIn("ana@correo.cl", r["pregunta"])
        self.assertTrue(r["pii_enmascarado"])

    def test_el_error_se_registra_enmascarado_y_acotado(self):
        error = RuntimeError("falló con el RUT 12.345.678-9 " + "x" * 500)
        r = self.registro(error=error)
        self.assertEqual(r["error"]["tipo"], "RuntimeError")
        self.assertNotIn("12.345.678-9", r["error"]["mensaje"])
        self.assertLessEqual(len(r["error"]["mensaje"]), O.MAX_MENSAJE_ERROR)

    def test_conserva_los_datos_que_deja_el_agente_en_la_traza(self):
        traza = O.Traza()
        traza.datos.update({"plan": {"tipo": "mixta", "n_pasos": 2, "fuentes": ["duoc", "mineduc"], "respaldo": False},
                            "pasos_ms": [{"orden": 1, "fuente": "duoc", "ms": 12.5}],
                            "recuperacion": {"fragmentos": 20, "por_fuente": {"duoc": 10, "mineduc": 10}, "largo_plazo_recuperados": 1, "largo_plazo_mejor_similitud": 0.61},
                            "respuesta": {"caracteres": 800, "cortada": False, "citas_unicas": 3, "citas_no_verificadas": 0}})
        r = self.registro(traza=traza)
        self.assertEqual(r["plan"]["tipo"], "mixta")
        self.assertEqual(r["tiempos_ms"]["pasos"], [{"orden": 1, "fuente": "duoc", "ms": 12.5}])
        self.assertEqual(r["recuperacion"]["fragmentos"], 20)
        self.assertEqual(r["respuesta"]["citas_unicas"], 3)

    def test_el_registro_se_puede_serializar_a_json(self):
        r = self.registro(pregunta="¿y si fueran dos?", etiquetas={"corrida": "c1"})
        self.assertEqual(json.loads(json.dumps(r, ensure_ascii=False))["pregunta"], "¿y si fueran dos?")


class TestEscrituraYLectura(unittest.TestCase):
    def test_ida_y_vuelta_con_tildes_y_signos(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = O.escribir_registro(Path(d) / "sub", {"pregunta": "¿qué pasa con la matrícula?", "n": 1})
            O.escribir_registro(Path(d) / "sub", {"pregunta": "otra", "n": 2})
            registros, invalidas = O.leer_registros(ruta)
        self.assertEqual(ruta.name, O.ARCHIVO_METRICAS)
        self.assertEqual([r["n"] for r in registros], [1, 2])
        self.assertEqual((registros[0]["pregunta"], invalidas), ("¿qué pasa con la matrícula?", 0))

    def test_cada_registro_es_una_linea(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = O.escribir_registro(d, {"a": 1})
            O.escribir_registro(d, {"a": 2})
            self.assertEqual(len(ruta.read_text(encoding="utf-8").splitlines()), 2)

    def test_las_lineas_rotas_y_las_que_no_son_objetos_se_cuentan_y_se_ignoran(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "m.jsonl"
            ruta.write_text('{"n": 1}\n\nesto no es json\n[1, 2]\n{"n": 2}\n', encoding="utf-8")
            registros, invalidas = O.leer_registros(ruta)
        self.assertEqual(([r["n"] for r in registros], invalidas), ([1, 2], 2))

    def test_un_archivo_inexistente_devuelve_vacio(self):
        self.assertEqual(O.leer_registros("/no/existe/metricas.jsonl"), ([], 0))

    def test_valores_no_serializables_se_convierten_a_texto(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = O.escribir_registro(d, {"ruta": Path("a/b")})
            self.assertEqual(O.leer_registros(ruta)[0][0]["ruta"], str(Path("a/b")))


class TestPercentil(unittest.TestCase):
    def test_casos_basicos(self):
        self.assertIsNone(O.percentil([], 50))
        self.assertEqual(O.percentil([7], 95), 7.0)
        self.assertEqual(O.percentil([10, 20, 30, 40], 50), 25.0)
        self.assertEqual(O.percentil([10, 20, 30, 40], 0), 10)
        self.assertEqual(O.percentil([10, 20, 30, 40], 100), 40.0)

    def test_interpola_y_no_depende_del_orden(self):
        self.assertAlmostEqual(O.percentil([40, 10, 30, 20], 95), 38.5)
        self.assertAlmostEqual(O.percentil(list(range(1, 101)), 95), 95.05)


def registro_tipico(total=1000.0, tokens=500, error=None, tipo="simple", respaldo=False, reintentos=0, cortada=False,
                    no_verificadas=0, pii=False, con_respuesta=True):
    return {
        "tiempos_ms": {"total": total}, "llm": {"tokens_total": tokens}, "reintentos": {"cantidad": reintentos},
        "plan": {"tipo": tipo, "respaldo": respaldo}, "error": error, "pii_enmascarado": pii,
        "respuesta": {"cortada": cortada, "citas_no_verificadas": no_verificadas} if con_respuesta else None,
    }


class TestResumen(unittest.TestCase):
    def test_sin_registros(self):
        self.assertEqual(O.resumen_basico([]), {"turnos": 0})

    def test_cifras_generales(self):
        registros = [
            registro_tipico(total=1000, tokens=400),
            registro_tipico(total=2000, tokens=600, tipo="mixta", reintentos=2, no_verificadas=3),
            registro_tipico(total=3000, tokens=800, tipo="mixta", respaldo=True, cortada=True, pii=True, no_verificadas=1),
            registro_tipico(total=9999, tokens=0, error={"tipo": "Exception"}, con_respuesta=False),
        ]
        r = O.resumen_basico(registros)
        self.assertEqual((r["turnos"], r["errores"], r["tasa_error"]), (4, 1, 0.25))
        self.assertEqual(r["por_tipo_de_plan"], {"simple": 2, "mixta": 2})
        self.assertEqual(r["latencia_ms"], {"media": 2000.0, "p50": 2000.0, "p95": 2900.0, "maxima": 3000})
        self.assertEqual(r["tokens_medios_por_turno"], 600.0)
        self.assertEqual((r["reintentos_totales"], r["turnos_con_reintento"]), (2, 1))
        self.assertEqual((r["planes_de_respaldo"], r["respuestas_cortadas"]), (1, 1))
        self.assertEqual((r["citas_no_verificadas"], r["turnos_con_citas_no_verificadas"]), (4, 2))
        self.assertEqual(r["turnos_con_datos_personales"], 1)

    def test_los_errores_no_cuentan_en_la_latencia(self):
        r = O.resumen_basico([registro_tipico(total=100), registro_tipico(total=99999, error={"tipo": "E"}, con_respuesta=False)])
        self.assertEqual(r["latencia_ms"]["maxima"], 100)

    def test_un_turno_sin_plan_se_cuenta_como_sin_plan(self):
        registro = registro_tipico(error={"tipo": "E"}, con_respuesta=False)
        registro["plan"] = None
        self.assertEqual(O.resumen_basico([registro])["por_tipo_de_plan"], {"sin_plan": 1})

    def test_solo_errores_no_rompe(self):
        r = O.resumen_basico([registro_tipico(error={"tipo": "E"}, con_respuesta=False)])
        self.assertEqual((r["errores"], r["latencia_ms"]["media"], r["tokens_medios_por_turno"]), (1, None, None))


class TestLineaDeComandos(unittest.TestCase):
    def ejecutar(self, argv):
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            O.main(argv)
        return salida.getvalue()

    def test_sin_registros_indica_que_hay_que_conversar_primero(self):
        with tempfile.TemporaryDirectory() as d:
            texto = self.ejecutar([str(Path(d) / "no_existe.jsonl")])
        self.assertIn("No hay registros", texto)

    def test_imprime_el_resumen(self):
        with tempfile.TemporaryDirectory() as d:
            for total in (1000, 3000):
                O.escribir_registro(d, registro_tipico(total=total))
            texto = self.ejecutar([str(Path(d) / O.ARCHIVO_METRICAS)])
        self.assertIn("Turnos: 2", texto)
        self.assertIn("Errores: 0 (0.0%)", texto)
        self.assertIn("p50 2000.0", texto)
        self.assertIn("Citas no verificadas: 0", texto)

    def test_avisa_de_las_lineas_invalidas(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = O.escribir_registro(d, registro_tipico())
            with open(ruta, "a", encoding="utf-8") as f:
                f.write("basura\n")
            texto = self.ejecutar([str(ruta)])
        self.assertIn("1 líneas inválidas ignoradas", texto)


if __name__ == "__main__":
    unittest.main()
