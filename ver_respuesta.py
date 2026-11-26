"""
Muestra en la consola qué respondió el agente en los escenarios que se indiquen.

Es un archivo independiente (solo usa la biblioteca estándar de Python): sirve aunque el resto del
proyecto no esté actualizado. Se ejecuta desde la raíz del proyecto:

    python ver_respuestas.py S05 S07
    python ver_respuestas.py S13 S09 S02

Lee todos los archivos de registros/evaluacion/*.jsonl; si una misma ejecución aparece en más de uno,
manda la del archivo más reciente. Muestra el veredicto GUARDADO en cada corrida (con los criterios
que regían entonces), la pregunta, el plan que eligió el agente y la respuesta completa.
"""

import json
import sys
from pathlib import Path

CARPETA = Path("registros") / "evaluacion"
MAX_RESPUESTA = 1500


def leer(carpeta: Path) -> dict:
    ejecuciones = {}
    for archivo in sorted(carpeta.glob("*.jsonl"), key=lambda p: p.stat().st_mtime):
        for linea in archivo.read_text(encoding="utf-8").splitlines():
            if not linea.strip():
                continue
            try:
                registro = json.loads(linea)
            except json.JSONDecodeError:
                continue
            ejecuciones[(registro["escenario"], registro["variante"], registro["repeticion"])] = registro
    return ejecuciones


def mostrar(ejecuciones: dict, ids: list) -> None:
    elegidas = [r for _, r in sorted(((k, r) for k, r in ejecuciones.items() if k[0] in ids), key=lambda kr: kr[0])]
    if not elegidas:
        print(f"No hay ejecuciones de {', '.join(ids)} en {CARPETA}.")
        return
    for r in elegidas:
        e = r["evaluacion"]
        ultimo = r["turnos"][-1]
        plan = ((ultimo.get("metricas") or {}).get("plan") or {}).get("tipo", "sin plan")
        estado = "ERROR" if e["error"] else ("PASA" if e["pasa"] else "NO PASA")
        print("=" * 78)
        print(f"{r['escenario']} / {r['variante']} / repetición {r['repeticion']}: {estado} (veredicto guardado)   plan observado: {plan}")
        for i, t in enumerate(r["turnos"], start=1):
            print(f"  pregunta {i}: {t['pregunta']}")
        if e["hechos"]:
            print("  hechos: " + ", ".join(f"{n}={'sí' if ok else 'FALTA'}" for n, ok in e["hechos"].items()))
        if e["prohibidos"]:
            print(f"  afirmaciones prohibidas detectadas: {', '.join(e['prohibidos'])}")
        respuesta = (ultimo.get("respuesta") or "(sin respuesta)").strip()
        if len(respuesta) > MAX_RESPUESTA:
            respuesta = respuesta[:MAX_RESPUESTA].rstrip() + " [...]"
        print("  respuesta del último turno:")
        for linea in respuesta.splitlines():
            print("    " + linea)
    print("=" * 78)


if __name__ == "__main__":
    ids = sys.argv[1:]
    if not ids:
        print("Uso: python ver_respuestas.py S05 S07")
        sys.exit(2)
    if not CARPETA.exists():
        print(f"No encuentro la carpeta {CARPETA}. Ejecútelo desde la raíz del proyecto.")
        sys.exit(1)
    mostrar(leer(CARPETA), ids)