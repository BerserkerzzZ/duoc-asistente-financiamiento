"""
Streamlit simulado y ESTRICTO para probar el dashboard sin instalar Streamlit.

Atrapa los errores propios del código del dashboard: una función de Streamlit que no existe, una columna que
no está en los datos de un gráfico, una clave de widget repetida o un valor por defecto que no está entre las
opciones. No puede mostrar cómo se ve el dashboard ni garantizar que la API real de Streamlit se comporte igual.
"""

import json

# Solo las funciones de Streamlit que usa el dashboard. Cualquier otra se rechaza (ayuda a detectar errores de escritura).
NOMBRES_VALIDOS = {
    "set_page_config", "title", "caption", "header", "subheader", "markdown", "info", "warning", "success", "error",
    "metric", "bar_chart", "line_chart", "dataframe", "code",
}
ARGUMENTOS_DE_GRAFICO = {"x", "y", "color", "stack", "horizontal", "sort", "x_label", "y_label", "width", "height"}


class _Contexto:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _validar_filas(nombre, datos):
    if not isinstance(datos, list) or not datos or not all(isinstance(f, dict) for f in datos):
        raise AssertionError(f"st.{nombre}: se esperaba una lista no vacía de diccionarios, llegó {type(datos).__name__}"
                             + (" vacía" if isinstance(datos, list) and not datos else ""))
    for fila in datos:
        for valor in fila.values():
            if valor is not None and not isinstance(valor, (str, int, float, bool)):
                raise AssertionError(f"st.{nombre}: valor no soportado {valor!r} ({type(valor).__name__})")
    json.dumps(datos)    # debe poder convertirse a tabla


class StreamlitFalso:
    def __init__(self, valores=None):
        self.valores = dict(valores or {})    # key del widget -> lo que "elige" el usuario
        self.llamadas = []                    # (nombre, args, kwargs) de todo lo que se dibujó
        self._claves = set()
        self.sidebar = self

    # ---------------------------------------------------------------- utilidades para las pruebas
    def de(self, nombre):
        return [(a, k) for n, a, k in self.llamadas if n == nombre]

    def textos(self):
        """Todo el texto que se mostró (títulos, notas, avisos, etiquetas de métricas)."""
        salida = []
        for n, a, k in self.llamadas:
            if n in ("title", "caption", "header", "subheader", "markdown", "info", "warning", "success", "error", "code") and a:
                salida.append(str(a[0]))
            if n == "metric":
                salida.append(f"{a[0]}: {a[1]}")
        return "\n".join(salida)

    # ---------------------------------------------------------------- estructura
    def tabs(self, etiquetas):
        self.llamadas.append(("tabs", (list(etiquetas),), {}))
        return [_Contexto() for _ in etiquetas]

    def columns(self, spec):
        n = spec if isinstance(spec, int) else len(spec)
        self.llamadas.append(("columns", (spec,), {}))
        return [_Contexto() for _ in range(n)]

    def expander(self, etiqueta, expanded=False):
        self.llamadas.append(("expander", (etiqueta,), {}))
        return _Contexto()

    # ---------------------------------------------------------------- widgets (exigen clave única, como Streamlit)
    def _clave(self, nombre, key):
        if not isinstance(key, str) or not key:
            raise AssertionError(f"st.{nombre}: falta la clave (key) del widget")
        if key in self._claves:
            raise AssertionError(f"st.{nombre}: clave de widget repetida '{key}' (Streamlit lanzaría DuplicateWidgetID)")
        self._claves.add(key)

    def multiselect(self, etiqueta, opciones, default=None, key=None):
        self._clave("multiselect", key)
        default = list(default or [])
        faltan = [d for d in default if d not in opciones]
        if faltan:
            raise AssertionError(f"st.multiselect '{etiqueta}': valores por defecto fuera de las opciones: {faltan}")
        elegido = self.valores.get(key, default)
        if any(e not in opciones for e in elegido):
            raise AssertionError(f"st.multiselect '{etiqueta}': el usuario eligió algo que no está en las opciones")
        self.llamadas.append(("multiselect", (etiqueta, list(opciones)), {"key": key, "default": default}))
        return list(elegido)

    def checkbox(self, etiqueta, value=False, key=None):
        self._clave("checkbox", key)
        self.llamadas.append(("checkbox", (etiqueta,), {"key": key}))
        return self.valores.get(key, value)

    def selectbox(self, etiqueta, opciones, index=0, key=None):
        self._clave("selectbox", key)
        opciones = list(opciones)
        elegido = self.valores.get(key, opciones[index] if opciones else None)
        if opciones and elegido not in opciones:
            raise AssertionError(f"st.selectbox '{etiqueta}': valor fuera de las opciones")
        self.llamadas.append(("selectbox", (etiqueta, opciones), {"key": key}))
        return elegido

    def number_input(self, etiqueta, min_value=None, max_value=None, value=0, step=None, key=None):
        self._clave("number_input", key)
        self.llamadas.append(("number_input", (etiqueta,), {"key": key}))
        return self.valores.get(key, value)

    def text_area(self, etiqueta, value="", height=None, key=None, disabled=False):
        self._clave("text_area", key)
        self.llamadas.append(("text_area", (etiqueta, value), {"key": key}))
        return value

    # ---------------------------------------------------------------- elementos con datos
    def metric(self, etiqueta, value, delta=None):
        if not isinstance(value, (str, int, float)):
            raise AssertionError(f"st.metric '{etiqueta}': valor no soportado {value!r}")
        self.llamadas.append(("metric", (etiqueta, value), {"delta": delta}))

    def _grafico(self, nombre, data, x=None, y=None, color=None, **otros):
        desconocidos = set(otros) - ARGUMENTOS_DE_GRAFICO
        if desconocidos:
            raise AssertionError(f"st.{nombre}: argumentos desconocidos {sorted(desconocidos)}")
        _validar_filas(nombre, data)
        for argumento, columna in (("x", x), ("y", y), ("color", color)):
            if columna is not None:
                if not isinstance(columna, str):
                    raise AssertionError(f"st.{nombre}: '{argumento}' debe ser el nombre de una columna")
                for fila in data:
                    if columna not in fila:
                        raise AssertionError(f"st.{nombre}: la columna {argumento}='{columna}' no existe en los datos {sorted(fila)}")
        if y is None:
            raise AssertionError(f"st.{nombre}: falta y")
        self.llamadas.append((nombre, (data,), {"x": x, "y": y, "color": color, **otros}))

    def bar_chart(self, data=None, *, x=None, y=None, color=None, **otros):
        self._grafico("bar_chart", data, x, y, color, **otros)

    def line_chart(self, data=None, *, x=None, y=None, color=None, **otros):
        self._grafico("line_chart", data, x, y, color, **otros)

    def dataframe(self, data=None, *, hide_index=None, height=None):
        _validar_filas("dataframe", data)
        self.llamadas.append(("dataframe", (data,), {"hide_index": hide_index}))

    # ---------------------------------------------------------------- cualquier otra función válida solo se registra
    def __getattr__(self, nombre):
        if nombre.startswith("_") or nombre not in NOMBRES_VALIDOS:
            raise AttributeError(f"st.{nombre} no existe en Streamlit o no está permitido en el simulador")

        def registrar(*args, **kwargs):
            self.llamadas.append((nombre, args, kwargs))
        return registrar
