"""
Entorno común de las pruebas: ruta del proyecto y módulos externos simulados.

Las pruebas no usan red, claves ni bases de datos: Groq, las búsquedas en MongoDB y el
modelo de embeddings se reemplazan por versiones simuladas que se controlan desde aquí.

Ejecutar desde la raíz del proyecto:
    python -m unittest discover -s tests -v
"""

import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))


# ---------------------------------------------------------------- LLM simulado
class EstadoLLM:
    """Lo que devolverá el modelo simulado; cada prueba lo configura con reiniciar() y atributos."""

    def __init__(self):
        self.reiniciar()

    def reiniciar(self):
        self.plan = None                    # dict (se convierte a JSON) o texto crudo
        self.planes = []                    # planes que se devuelven en orden, uno por llamada, antes de usar `plan`
        self.respuesta = "RESPUESTA SIMULADA"
        self.finish_reason = None
        self.uso = None                     # {"input_tokens": n, "output_tokens": m} o None
        self.fallas = {"planificador": [], "respuesta": []}   # mensajes de error por rol, en orden
        self.capturas = {"planificador": [], "respuesta": []}  # mensajes recibidos por rol

    def responder(self, rol, mensajes):
        self.capturas[rol].append(mensajes)
        if self.fallas[rol]:
            raise Exception(self.fallas[rol].pop(0))
        if rol == "planificador":
            plan = self.planes.pop(0) if self.planes else self.plan
            contenido = plan if isinstance(plan, str) else json.dumps(plan)
        else:
            contenido = self.respuesta
        respuesta = SimpleNamespace(content=contenido, response_metadata={"finish_reason": self.finish_reason})
        if self.uso is not None:
            respuesta.usage_metadata = {
                "input_tokens": self.uso["input_tokens"],
                "output_tokens": self.uso["output_tokens"],
                "total_tokens": self.uso["input_tokens"] + self.uso["output_tokens"],
            }
        return respuesta


LLM = EstadoLLM()


class ChatGroqFalso:
    def __init__(self, model=None, temperature=0, max_tokens=None, **kwargs):
        self.temperature = temperature
        self.max_tokens = max_tokens

    def invoke(self, mensajes):
        rol = "planificador" if self.temperature == 0 else "respuesta"
        return LLM.responder(rol, mensajes)


# ----------------------------------------------------------- búsquedas simuladas
DOCUMENTOS = {"duoc": ("Reglamento Duoc", 19), "mineduc": ("Requisitos Mineduc", 12)}
BUSQUEDAS: list = []        # (fuente, consulta, k) de cada búsqueda realizada


def _buscador(fuente):
    def buscar(consulta, k=6):
        BUSQUEDAS.append((fuente, consulta, k))
        documento, pagina = DOCUMENTOS[fuente]
        return [{"texto": f"texto de {fuente}", "fuente": documento, "pagina": pagina, "score": 0.5}]
    return buscar


# ---------------------------------------------------------- colección Mongo falsa
class _CursorFalso:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, campo, orden):
        self.docs = sorted(self.docs, key=lambda d: d[campo], reverse=(orden == -1))
        return self

    def limit(self, n):
        self.docs = self.docs[:n]
        return self

    def __iter__(self):
        return iter(self.docs)


class ColeccionFalsa:
    """Implementa lo mínimo de pymongo que usan las memorias: insert_one y find().sort().limit()."""

    def __init__(self):
        self.docs = []
        self._n = 0

    def insert_one(self, doc):
        self._n += 1
        copia = dict(doc)
        copia["_id"] = self._n
        self.docs.append(copia)

    def find(self, filtro):
        return _CursorFalso([d for d in self.docs if all(d.get(k) == v for k, v in filtro.items())])


# ------------------------------------------------------------- instalación
def _modulo(nombre, **atributos):
    m = types.ModuleType(nombre)
    m.__dict__.update(atributos)
    sys.modules[nombre] = m
    return m


def instalar_stubs():
    """Reemplaza los módulos externos por versiones simuladas. Es idempotente."""
    _modulo("dotenv", load_dotenv=lambda *a, **k: None)
    _modulo("langchain_groq", ChatGroq=ChatGroqFalso)
    _modulo("src.tools.consulta_duoc", buscar_duoc=_buscador("duoc"))
    _modulo("src.tools.consulta_mineduc", buscar_mineduc=_buscador("mineduc"))
    try:
        import pymongo  # noqa: F401
    except ImportError:
        _modulo("pymongo", MongoClient=object)
    try:
        import src.agent.prompts  # noqa: F401
    except ImportError:   # el archivo real existe en el repositorio; esto solo cubre otros entornos
        _modulo("src.agent.prompts", SYSTEM_PROMPT="SISTEMA", build_user_prompt=lambda p, f: p)


instalar_stubs()


def reiniciar_todo():
    LLM.reiniciar()
    BUSQUEDAS.clear()
