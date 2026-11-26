"""Constructores de registros de ejecución sintéticos, compartidos por las pruebas del análisis y del dashboard."""

from src.evaluation.evaluacion import totales_de_turnos


def metricas(planificador=800, memoria=50, recuperacion=600, generacion=1500, escritura=0, total=None, tok_plan=1200, tok_resp=4200,
             tipo="simple", fuentes=("duoc",), respaldo=False, cortada=False, reintentos=0, error=None):
    total = total if total is not None else planificador + memoria + recuperacion + generacion + escritura
    return {"tiempos_ms": {"planificador": planificador, "memoria": memoria, "recuperacion": recuperacion, "generacion": generacion,
                           "escritura": escritura, "total": total},
            "llm": {"tokens_total": tok_plan + tok_resp, "llamadas": 2, "tokens_por_etapa": {"planificador": tok_plan, "respuesta": tok_resp}},
            "reintentos": {"cantidad": reintentos}, "plan": {"tipo": tipo, "fuentes": list(fuentes), "respaldo": respaldo},
            "respuesta": {"cortada": cortada}, "pii_enmascarado": False, "error": error}


def turno(tipo="simple", **kw):
    return {"pregunta": "p", "respuesta": "r", "plan": tipo, "metricas": metricas(tipo=tipo, **kw), "error": None}


TURNO_CON_ERROR = {"pregunta": "p", "respuesta": None, "plan": None, "metricas": None, "error": {"tipo": "RateLimit", "mensaje": "429"}}


def reg(esc="S01", var="formal", rep=1, pasa=True, estricto=None, hechos=1.0, plan_ok=True, no_verificadas=0, error=False,
        turnos=None, familia="suspension", brecha=False, nombre=None, **kw):
    turnos = turnos or [TURNO_CON_ERROR if error else turno(**kw)]
    return {"escenario": esc, "nombre": nombre or f"Escenario {esc}", "familia": familia, "variante": var, "repeticion": rep,
            "turnos": turnos, "totales": totales_de_turnos(turnos),
            "evaluacion": {"hechos": {}, "fraccion_hechos": hechos, "prohibidos": [], "plan_ok": plan_ok, "cita_ok": True,
                           "citas_no_verificadas": no_verificadas, "pii_ok": True, "pii_enmascarado_ok": True, "error": error,
                           "pasa": pasa, "pasa_estricto": pasa if estricto is None else estricto, "brecha_conocida": brecha}}
