# Evaluación con variabilidad de datos — corrida s12_corregido

2 ejecuciones. Medida de precisión: presencia de hechos clave y ausencia de afirmaciones prohibidas (ver `src/evaluation/evaluacion.py`). No evalúa la redacción.

## Resumen global

| Grupo | Ejecuciones | Pasa | Pasa estricto | Hechos presentes | Errores | Citas no verif. | Plan de respaldo | Con reintentos | Latencia p50 (ms) | p95 (ms) | Tokens medios | Consistencia (resultado / plan / texto) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Todas | 2 | 100% | 100% | 100% | 0% | 0% | 0% | 0% | 4.782 | 5.025 | 7202.5 | 1.00 / 1.00 / 0.98 |
| Sin brechas conocidas | 2 | 100% | 100% | 100% | 0% | 0% | 0% | 0% | 4.782 | 5.025 | 7202.5 | 1.00 / 1.00 / 0.98 |

## Por escenario

| Grupo | Ejecuciones | Pasa | Pasa estricto | Hechos presentes | Errores | Citas no verif. | Plan de respaldo | Con reintentos | Latencia p50 (ms) | p95 (ms) | Tokens medios | Consistencia (resultado / plan / texto) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S12 Redactar una solicitud para la oficina | 2 | 100% | 100% | 100% | 0% | 0% | 0% | 0% | 4.782 | 5.025 | 7202.5 | 1.00 / 1.00 / 0.98 |

## Por tipo de variante (efecto de la formulación)

| Grupo | Ejecuciones | Pasa | Pasa estricto | Hechos presentes | Errores | Citas no verif. | Plan de respaldo | Con reintentos | Latencia p50 (ms) | p95 (ms) | Tokens medios | Consistencia (resultado / plan / texto) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| formal | 2 | 100% | 100% | 100% | 0% | 0% | 0% | 0% | 4.782 | 5.025 | 7202.5 | - |

## Por familia

| Grupo | Ejecuciones | Pasa | Pasa estricto | Hechos presentes | Errores | Citas no verif. | Plan de respaldo | Con reintentos | Latencia p50 (ms) | p95 (ms) | Tokens medios | Consistencia (resultado / plan / texto) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| escritura | 2 | 100% | 100% | 100% | 0% | 0% | 0% | 0% | 4.782 | 5.025 | 7202.5 | - |

## Hechos y afirmaciones que más fallan

Ninguno.

## Ejecuciones que no pasaron

Todas las ejecuciones pasaron.

## Muestra para revisión manual

La evaluación automática puede dar falsos positivos (una respuesta que pasa sin ser realmente correcta). Lean estas respuestas a mano, marquen si son correctas y anoten cuántas lo son: esa es la confiabilidad de la medida.

- **S12 / formal / repetición 1** — plan: redactar
  - respuesta: «Generé un borrador de solicitud para la oficina de financiamiento y lo guardé en: registros\evaluacion\s12_corregido_borradores\derivacion_20261118_193911.txt SOLICITUD DE ORIENTACIÓN Departamento de Admisión y Financiamiento, Duoc UC Fecha: 18-11-2026 Nombre completo: [COMPLETAR] RUT: [COMPLETAR] Sede: [COMPLETAR] Carrera: [COMPLETAR] Correo de contacto: [COMPLETAR] Asunto: Suspendí un semestre, ¿eso afecta mi gratuidad? Estimados/as: Junto con saludar, solicito orientación sobre la siguiente situación. Consultas que realicé al asistente de orientación: 1. Suspendí un semestre, ¿eso afecta mi»
  - revisión manual: [ ] correcta  [ ] incorrecta  — observación:

## Notas de método

- Cada ejecución repite una variante; la consistencia compara repeticiones de la misma variante.
- Los escenarios marcados como brecha conocida se informan aparte para medir mejoras.
- `pasa_estricto` exige además cita verificada y ninguna cita no verificada.

## Análisis del equipo

_(Escribir aquí los hallazgos, sin apoyo de IA.)_
