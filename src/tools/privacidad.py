"""
Enmascarado de datos personales (restricción de privacidad del caso).

Se aplica antes de guardar una pregunta en la memoria de largo plazo, antes de escribirla
en un borrador y antes de registrarla como evidencia o como métrica. Desde la entrada del
agente, el mensaje se enmascara antes de que lo vea cualquier componente.

Qué cubre:
- RUT, correos y teléfonos chilenos.
- El nombre cuando el estudiante se presenta con "me llamo ..." o "mi nombre es ...".

Qué NO cubre (no hay una regla simple y confiable para detectarlo):
- Nombres en cualquier otra posición ("soy Ana", "mi hermano Pedro", "hola, Ana").
- Direcciones, números de matrícula, fechas de nacimiento u otros identificadores.
- Datos socioeconómicos como montos de ingresos.
No reemplaza una revisión humana ni la decisión de no pedir datos personales.
"""

import re

_RUT = re.compile(r"(?<![\w.])\d{1,2}\.?\d{3}\.?\d{3}\s?-\s?[\dkK](?!\w)")
_CORREO = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TELEFONO = re.compile(r"(?<![\d.])(?:\+?56[\s-]?)?9[\s-]?\d{4}[\s-]?\d{4}(?!\d)")

_PRESENTACION = re.compile(r"\b(?:me llamo|mi nombre es|me presento como)\s+", re.IGNORECASE)
_PALABRA = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ][A-Za-zÁÉÍÓÚÜÑáéíóúüñ'’-]*")
MAX_PALABRAS_NOMBRE = 6
# Palabras que indican que el nombre terminó ("me llamo Ana y quiero saber...").
_FIN_DE_NOMBRE = {
    "y", "e", "o", "u", "mi", "mis", "tu", "su", "quiero", "quisiera", "queria", "quería", "necesito", "tengo",
    "estoy", "soy", "vivo", "que", "para", "por", "en", "con", "pero", "porque", "cuando", "si", "no", "vengo",
    "estudio", "trabajo", "hola", "gracias",
}
# Partículas que pueden ir dentro de un nombre ("María de los Ángeles"), pero no al inicio ni al final.
_CONECTORES = {"de", "del", "la", "las", "los"}


def _enmascarar_nombres(texto: str) -> str:
    """Reemplaza por [NOMBRE] las palabras que siguen a una presentación ("me llamo ...")."""
    partes, cursor = [], 0
    for presentacion in _PRESENTACION.finditer(texto):
        if presentacion.start() < cursor:
            continue
        inicio = presentacion.end()
        posicion, palabras, fin_nombre = inicio, 0, None
        while palabras < MAX_PALABRAS_NOMBRE:
            palabra = _PALABRA.match(texto, posicion)
            if palabra is None:
                break
            minuscula = palabra.group().lower()
            if minuscula in _FIN_DE_NOMBRE:
                break
            if minuscula in _CONECTORES and fin_nombre is None:
                break   # un nombre no empieza con una partícula
            if minuscula not in _CONECTORES:
                fin_nombre = palabra.end()   # el nombre solo termina en una palabra "real"
            palabras += 1
            posicion = palabra.end()
            while posicion < len(texto) and texto[posicion] in " \t":
                posicion += 1
        if fin_nombre is not None:
            partes.append(texto[cursor:inicio])
            partes.append("[NOMBRE]")
            cursor = fin_nombre
    partes.append(texto[cursor:])
    return "".join(partes)


def enmascarar_datos_personales(texto: str) -> str:
    """Reemplaza RUT, correos, teléfonos chilenos y el nombre de una presentación por marcas."""
    texto = _enmascarar_nombres(texto)
    texto = _RUT.sub("[RUT]", texto)
    texto = _CORREO.sub("[CORREO]", texto)
    texto = _TELEFONO.sub("[TELÉFONO]", texto)
    return texto