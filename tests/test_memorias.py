"""Pruebas de la memoria de corto plazo (sesión) y de largo plazo (recuperación semántica)."""

import unittest

try:
    import _entorno
except ImportError:
    from tests import _entorno

from src.memory.corto_plazo import MAX_CHARS_ASISTENTE, MemoriaCortoPlazo, formatear_historial
from src.memory.largo_plazo import MAX_CHARS_RESPUESTA, MemoriaLargoPlazo, formatear_recuperados, similitud_coseno

VOCABULARIO = ["suspend", "semestre", "gratuidad", "cambi", "carrera", "fuas", "ingreso", "arancel", "exceso"]


class TestMemoriaDeCortoPlazo(unittest.TestCase):
    def test_devuelve_los_ultimos_mensajes_en_orden_cronologico(self):
        memoria = MemoriaCortoPlazo("s1", coleccion=_entorno.ColeccionFalsa(), max_mensajes=6)
        for i in range(8):
            memoria.guardar("user" if i % 2 == 0 else "assistant", f"msg{i}")
        self.assertEqual([m["contenido"] for m in memoria.obtener()], [f"msg{i}" for i in range(2, 8)])

    def test_las_sesiones_estan_aisladas(self):
        coleccion = _entorno.ColeccionFalsa()
        a, b = MemoriaCortoPlazo("a", coleccion=coleccion), MemoriaCortoPlazo("b", coleccion=coleccion)
        a.guardar("user", "de a")
        b.guardar("user", "de b")
        self.assertEqual([m["contenido"] for m in a.obtener()], ["de a"])
        self.assertEqual([m["contenido"] for m in b.obtener()], ["de b"])

    def test_cada_mensaje_guarda_sesion_rol_contenido_y_hora(self):
        coleccion = _entorno.ColeccionFalsa()
        MemoriaCortoPlazo("s1", coleccion=coleccion).guardar("user", "hola")
        doc = coleccion.docs[0]
        self.assertEqual((doc["session_id"], doc["rol"], doc["contenido"]), ("s1", "user", "hola"))
        self.assertIn("ts", doc)

    def test_formato_del_historial(self):
        texto = formatear_historial([{"rol": "user", "contenido": "hola"}, {"rol": "assistant", "contenido": "buenas"}])
        self.assertEqual(texto, "Estudiante: hola\nAsistente: buenas")

    def test_se_recortan_las_respuestas_largas_del_asistente_pero_no_las_del_estudiante(self):
        largo = "x" * 900
        lineas = formatear_historial([{"rol": "user", "contenido": largo}, {"rol": "assistant", "contenido": largo}]).split("\n")
        self.assertEqual(lineas[0], "Estudiante: " + largo)
        self.assertTrue(lineas[1].endswith("[...]"))
        self.assertLess(len(lineas[1]), MAX_CHARS_ASISTENTE + 30)

    def test_sin_historial_el_texto_es_vacio(self):
        self.assertEqual(MemoriaCortoPlazo("nueva", coleccion=_entorno.ColeccionFalsa()).texto(), "")


class Embedder:
    """Embedding simulado: cuenta cuántas veces aparece cada raíz del vocabulario."""

    def __init__(self):
        self.recibidos = []

    def __call__(self, texto):
        self.recibidos.append(texto)
        return [float(texto.lower().count(raiz)) for raiz in VOCABULARIO]


class TestSimilitud(unittest.TestCase):
    def test_casos_del_coseno(self):
        self.assertAlmostEqual(similitud_coseno([1, 2, 3], [1, 2, 3]), 1)
        self.assertEqual(similitud_coseno([1, 0], [0, 1]), 0)
        self.assertEqual(similitud_coseno([0, 0], [1, 1]), 0.0)
        self.assertEqual(similitud_coseno([1, 1], [0, 0]), 0.0)
        self.assertAlmostEqual(similitud_coseno([1, 2], [10, 20]), 1)


class TestMemoriaDeLargoPlazo(unittest.TestCase):
    def setUp(self):
        self.embedder = Embedder()
        self.coleccion = _entorno.ColeccionFalsa()
        self.memoria = MemoriaLargoPlazo("ana", self.embedder, coleccion=self.coleccion)

    def guardar_historia(self):
        self.memoria.guardar_turno("s1", "Suspendí un semestre, ¿afecta mi gratuidad?", "respuesta 1")
        self.memoria.guardar_turno("s1", "¿Cuánto me cobran por exceso de duración? arancel", "respuesta 2")
        self.memoria.guardar_turno("s2", "¿Cómo se calcula el ingreso en el FUAS?", "respuesta 3")
        MemoriaLargoPlazo("beto", self.embedder, coleccion=self.coleccion).guardar_turno("s9", "Suspendí un semestre y gratuidad", "de otra persona")

    def test_guardar_enmascara_recorta_y_calcula_el_embedding_sobre_el_texto_limpio(self):
        self.memoria.guardar_turno("s1", "Suspendí un semestre, ¿afecta mi gratuidad? Mi RUT es 12.345.678-9", "R" * 900 + " ana@correo.cl")
        doc = self.coleccion.docs[0]
        self.assertEqual((doc["usuario"], doc["session_id"]), ("ana", "s1"))
        self.assertNotIn("12.345.678-9", doc["pregunta"])
        self.assertIn("[RUT]", doc["pregunta"])
        self.assertEqual(len(doc["resumen"]), MAX_CHARS_RESPUESTA)
        self.assertTrue(all("12.345.678-9" not in t for t in self.embedder.recibidos))
        self.assertEqual(len(doc["embedding"]), len(VOCABULARIO))

    def test_recupera_la_conversacion_parecida_de_otra_sesion(self):
        self.guardar_historia()
        r = self.memoria.recuperar("¿Qué pasaba con la gratuidad si suspendo un semestre?", excluir_sesion="s3")
        self.assertGreaterEqual(len(r), 1)
        self.assertIn("Suspendí un semestre", r[0]["pregunta"])
        self.assertTrue(all(r[i]["score"] >= r[i + 1]["score"] for i in range(len(r) - 1)))
        self.assertTrue(all(x["score"] == round(x["score"], 3) for x in r))

    def test_no_mezcla_conversaciones_de_otro_usuario(self):
        self.guardar_historia()
        r = self.memoria.recuperar("¿Qué pasaba con la gratuidad si suspendo un semestre?", excluir_sesion="s3")
        self.assertTrue(all("de otra persona" not in x["resumen"] for x in r))

    def test_excluye_la_sesion_actual(self):
        self.guardar_historia()
        r = self.memoria.recuperar("¿Qué pasaba con la gratuidad si suspendo un semestre?", excluir_sesion="s1")
        self.assertTrue(all("Suspendí un semestre" not in x["pregunta"] for x in r))

    def test_recupera_por_otro_tema(self):
        self.guardar_historia()
        r = self.memoria.recuperar("¿Qué pasa con el arancel por exceso?", excluir_sesion="s2")
        self.assertIn("exceso", r[0]["pregunta"].lower())

    def test_sin_nada_parecido_no_devuelve_nada(self):
        self.guardar_historia()
        self.assertEqual(self.memoria.recuperar("hola buenos días"), [])

    def test_un_usuario_sin_historial_no_recupera_nada(self):
        self.guardar_historia()
        self.assertEqual(MemoriaLargoPlazo("nuevo", self.embedder, coleccion=self.coleccion).recuperar("suspendí un semestre"), [])

    def test_limites_de_resultados_documentos_y_umbral(self):
        coleccion = _entorno.ColeccionFalsa()
        base = MemoriaLargoPlazo("ana", self.embedder, coleccion=coleccion, max_recuperados=2)
        for i in range(5):
            base.guardar_turno(f"s{i}", f"suspendí un semestre gratuidad {i}", "x")
        self.assertEqual(len(base.recuperar("suspendí un semestre gratuidad", excluir_sesion="otra")), 2)
        recientes = MemoriaLargoPlazo("ana", self.embedder, coleccion=coleccion, max_documentos=2)
        self.assertLessEqual(len(recientes.recuperar("suspendí un semestre gratuidad", excluir_sesion="otra")), 2)
        imposible = MemoriaLargoPlazo("ana", self.embedder, coleccion=coleccion, umbral=1.1)
        self.assertEqual(imposible.recuperar("suspendí un semestre gratuidad"), [])

    def test_la_consulta_tambien_se_enmascara_antes_de_calcular_su_embedding(self):
        self.embedder.recibidos.clear()
        self.memoria.recuperar("Mi correo es ana@correo.cl y suspendí un semestre")
        self.assertTrue(all("ana@correo.cl" not in t for t in self.embedder.recibidos))
        self.assertTrue(any("[CORREO]" in t for t in self.embedder.recibidos))


class TestMejorSimilitudParaCalibrar(unittest.TestCase):
    def setUp(self):
        self.embedder = Embedder()
        self.memoria = MemoriaLargoPlazo("ana", self.embedder, coleccion=_entorno.ColeccionFalsa(), umbral=0.99)
        self.memoria.guardar_turno("s1", "suspendí un semestre gratuidad", "x")
        self.memoria.guardar_turno("s2", "arancel por exceso de duración", "y")

    def test_empieza_en_cero_y_el_umbral_es_publico(self):
        self.assertEqual(MemoriaLargoPlazo("z", self.embedder, coleccion=_entorno.ColeccionFalsa()).mejor_puntaje, 0.0)
        self.assertEqual(self.memoria.umbral, 0.99)

    def test_guarda_la_mejor_similitud_aunque_no_llegue_al_umbral(self):
        self.assertEqual(self.memoria.recuperar("suspendí un semestre y la gratuidad y el fuas"), [])
        self.assertTrue(0.5 < self.memoria.mejor_puntaje < 0.99)

    def test_se_reinicia_en_cada_busqueda(self):
        self.memoria.recuperar("suspendí un semestre y la gratuidad y el fuas")
        self.memoria.recuperar("hola buenos días")
        self.assertEqual(self.memoria.mejor_puntaje, 0.0)

    def test_excluir_la_sesion_actual_tambien_excluye_su_puntaje(self):
        self.memoria.recuperar("suspendí un semestre gratuidad", excluir_sesion="s1")
        self.assertLess(self.memoria.mejor_puntaje, 0.5)


class TestFormatoDeRecuperados(unittest.TestCase):
    def test_sin_recuperados_el_texto_es_vacio(self):
        self.assertEqual(formatear_recuperados([]), "")

    def test_el_bloque_aclara_que_no_es_fuente_de_normas(self):
        bloque = formatear_recuperados([{"pregunta": "¿Suspendo?", "resumen": "Sí puedes", "score": 0.8}])
        self.assertIn("no son fuente de normas", bloque)
        self.assertIn("otras sesiones", bloque)
        self.assertIn("Pregunta anterior: ¿Suspendo?", bloque)
        self.assertIn("Respuesta resumida: Sí puedes", bloque)

    def test_no_usa_el_prefijo_del_historial(self):
        self.assertNotIn("Estudiante:", formatear_recuperados([{"pregunta": "p", "resumen": "r", "score": 0.8}]))


if __name__ == "__main__":
    unittest.main()
