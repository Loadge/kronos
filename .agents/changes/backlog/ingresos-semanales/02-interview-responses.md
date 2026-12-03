# Entrevista

Fecha: 2026-12-02. Cuatro rondas con `grill-me`, en español. Antes de preguntar se leyeron las Fases 34-35, 37, 52, 57 y 58 del archivo, los modelos (`IncomeSource`, `FreelanceBlock`, `FreelancePayout`), `money_lines()`, `year_summary()` y `calculate()` en `services\freelance.py`, y las notas de pagos de Miguel.

# Lo que se sabía antes de preguntar

- Kronos solo sabe de horas. Una fuente tiene una tarifa, y un bloque es minutos por tarifa, con una foto de la tarifa, la moneda y el cambio del día.
- El payout es uno por fuente y semana ISO. Sustituye a la estimación de esa semana y se reparte entre sus bloques por su estimación en euros (`money_lines()`).
- Las tareas del cliente que paga por tarea no existen en Kronos. Van como alias en la nota del bloque, y Miguel las cuadra a mano en sus notas. En una semana de noviembre llegó poco más de la mitad de lo estimado.
- La proyección del año factura las horas planificadas al euro por hora realizado hasta hoy, o a la tarifa de la fuente por defecto antes del primer bloque.
- La calculadora es pura: hora, día y neto anual, sin datos de Miguel.

# Resuelto antes de la primera ronda

Miguel dijo al empezar que no importa que la fase no esté en PROD antes del viernes 2026-12-04, porque el trabajo avanza mientras él sigue con sus tareas. La pregunta "¿compensa?" queda contestada.

# Preguntas y respuestas

| # | Pregunta | Respuesta de Miguel | Recomendada |
| --- | --- | --- | --- |
| Q1 | ¿Hay una cantidad semanal propia, o sale de los proyectos? | Solo proyectos: la estimación de la semana es la suma de los bloques de dinero fechados en ella, más horas por tarifa | Sí |
| Q2 | ¿Qué es un proyecto respecto a una fuente? | Hijo de una fuente. Reabierta por Q4 y cerrada en Q5 | Sí |
| Q3 | ¿Cómo se apunta el dinero de una tarea de precio fijo? | Bloques de dinero fechados a mano, con atajos | Sí |
| Q4 | ¿A qué se cuadra el payout? | Respuesta libre, ver abajo | Su redacción |
| Q5 | ¿Los tres niveles son obligatorios? | Proyecto y tarea opcionales: un bloque cuelga de la fuente, de un proyecto o de una tarea | Sí |
| Q6 | ¿Dónde vive la forma de pago? | En el proyecto: tarifa por hora o atajos de dinero. La tarifa de la fuente queda para los bloques sin proyecto | Sí |
| Q7 | ¿En qué semana se apunta un payout que llega una semana después? | El payout guarda las dos fechas: la semana que paga y el día que llegó | **No** |
| Q8 | ¿Cómo cuenta el tiempo que se solapa entre tareas? | Todo bloque suma tal cual, en su tarea y en los totales | Sí |
| Q9 | ¿La tarea enseña un mínimo y un objetivo de horas? | Sí, opcionales y definidos en el proyecto | Sí |
| Q10 | ¿Paro la entrevista? | No | |
| Q11 | ¿Qué gobierna el día de llegada? | Solo el cambio (BCE de ese día). El trimestre, el 130 y el año siguen por la semana que paga. Vacío se comporta como hoy | Sí |
| Q12 | ¿Qué estados tiene una tarea? | Abierta, o cerrada con veredicto: aceptada, rechazada o abandonada | **No** |
| Q13 | ¿Qué pasa con los bloques viejos? | La migración no los toca. Una acción manual en Projects asigna a una tarea los bloques cuya nota contenga un texto | **No** |
| Q14 | ¿Backup versión 7 y columnas nuevas en los CSV? | Sí | Sí |
| Q15 | ¿Una fase o dos? | Dos: 64 y 65, con mockups de todo antes de la 64 | Sí |
| Q16 | ¿Paro la entrevista? | No, una ronda más sobre la calculadora y la proyección | |
| Q17 | ¿Cómo proyecta el año con dinero por tarea? | Como hoy: horas planificadas por el euro por hora realizado, con todo el dinero dentro | Sí |
| Q18 | ¿Qué tarifa usa la proyección antes del primer bloque del año? | El euro por hora realizado del año anterior. Si no lo hay, la fuente por defecto | Sí |
| Q19 | ¿Cambia la calculadora? | No. Projects enseña el euro por hora efectivo de cada proyecto y tarea | Sí |
| Q20 | ¿Cuándo una semana "espera payout"? | Solo las semanas pasadas con dinero estimado mayor que cero y sin payout | Sí |
| Q21 | ¿Paro la entrevista? | Sí | |
| Q22 | ¿Qué hacemos con la entrevista? | Opción C: guardar y seguir en la misma conversación, empezando por los mockups | |

# La respuesta de Miguel a Q4, con sus palabras

El nombre del cliente va entre corchetes, porque el repo tiene un mirror público.

"Estoy un poco confuso, déjame explicarte: Yo trabajo en tareas de [el cliente], y algunas llegan a aprobarse pero otras pueden acabar rechazadas. El pago final no lo recibiré hasta pasada una semana. Y ese pago aglutinará tareas aprobadas, rechazadas, tareas de otros proyectos de [el cliente]... creo que tenemos que hacer esto más genérico. Tenemos que hacer que cada proyecto tenga tareas y cada tarea pueda tener bloques de tiempo y/o dinero. El tiempo será útil para cuando yo tenga que reportarlo en alguna parte como [el cliente], y el dinero sólamente será útil como estimación de lo que he generado durante una semana, y sólo un payout confirmará si mi estimación estaba acertada o no, pero al final del día lo que importan son los payouts."

Lo que se sacó de ahí: tres niveles (fuente, proyecto y tarea), el dinero apuntado es solo una estimación, y el payout sigue siendo de la fuente y mezcla tareas y proyectos sin enlazarse a ninguno.

# Consecuencias dadas por incluidas

Salen de Q3 y Q6, y Miguel las vio en el resumen sin objetarlas:

- En un proyecto por bloques, un bloque de tiempo da horas y cero dinero.
- En un proyecto por horas, un bloque de dinero suma encima de las horas (un bonus).

# Riesgos aceptados

- **Q7, dos fechas en el payout.** Cuesta un dato más por payout. Mitigación (Q11): el día de llegada es opcional, y vacío se comporta como hoy.
- **Q12, veredicto al cerrar.** Mete el vocabulario del cliente (aceptada, rechazada, abandonada) en una app genérica. Miguel no pidió mitigación. Propuesta para los mockups: que el veredicto sea opcional al cerrar.
- **Q13, asignar por alias.** La acción vive en Projects, que llega con la Fase 65. En la 64 un bloque viejo se asigna editándolo, uno a uno.

# Elecciones sobre el mockup

Miguel las pegó el mismo 2026-12-02, desde el botón "Copiar mis elecciones" de `docs\mockups\projects.html`:

- Projects: M1=A (Libro), M2=A (En la línea), M3=A (Veredicto opcional)
- Days: M4=A (Un selector), M5=B (Atajos a la vista)
- Weeks: M6=A (Columna Task), M7=A (Bajo la última cuenta)
- Options: M8=A (Bajo su fuente)
- Dashboard: M9=B (Con tareas abiertas)

Solo M5 se aparta de la recomendada. La tabla con lo que significa cada una está en `03-specification.md`.

# Sin resolver

- Si habrá más trabajo por tarea o por bloques después del 2026-12-04. Miguel no lo contestó. No bloquea, porque el diseño es genérico.
