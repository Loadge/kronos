# Fases 64 y 65 - Proyectos y tareas freelance

Kronos estima el dinero freelance como horas por tarifa. Desde el 2026-12-02 un cliente paga por tarea, así que esa estimación ya no dice nada. Esta especificación añade proyectos y tareas debajo de cada fuente de ingresos, y bloques de dinero al lado de los bloques de tiempo. El payout no cambia de papel: es lo que la fuente pagó de verdad, y manda sobre cualquier estimación.

La entrevista completa está en `02-interview-responses.md`, y la petición en `01-request.md`.

# El modelo

Tres niveles: fuente, proyecto y tarea.

- **Fuente.** Quien paga. Conserva la moneda, la cadena de cuentas y los payouts. Su tarifa por hora queda para los bloques sin proyecto.
- **Proyecto.** Hijo de una fuente. Dice cómo se paga: por horas, con su tarifa, o por bloques, con sus atajos de dinero ("Terminada $100", "Aceptada $400", "Bonus $1.000"). Puede fijar un mínimo y un objetivo de horas por tarea (4 h y 6 h), los dos opcionales.
- **Tarea.** Hija de un proyecto (`atlas-api` en el mockup). Está abierta, o cerrada con un veredicto: aceptada, rechazada o abandonada. Una tarea cerrada sale de los selectores y conserva sus bloques.

Proyecto y tarea son opcionales: un bloque cuelga de la fuente, de un proyecto o de una tarea. Los bloques anteriores a esta fase siguen colgando de su fuente, y ninguna migración los toca.

# Los bloques

Un bloque lleva fecha y es de tiempo o de dinero.

- Un bloque de tiempo en un proyecto por horas estima horas por tarifa, como hoy.
- Un bloque de tiempo en un proyecto por bloques da horas y cero dinero.
- Un bloque de dinero estima su importe, en la moneda de la fuente, con el cambio de su fecha. En un proyecto por horas suma encima de las horas (un bonus).
- Los solapes no se detectan. Cada bloque suma tal cual en su tarea, y en los totales del día, la semana y el año. Las horas de las tareas pueden superar las de reloj.

Como hoy, un bloque guarda una foto de lo que valía al guardarse (tarifa o importe, moneda y cambio), y cambiar el proyecto después no reescribe lo pasado.

# Cómo se cuenta el dinero

La estimación de una semana es la suma de sus bloques: horas por tarifa más bloques de dinero. No hay un campo "cantidad semanal".

El payout sigue siendo uno por fuente y semana ISO, la semana que paga. Sustituye a la estimación de toda la fuente en esa semana, y se reparte entre sus bloques por su estimación en euros (por minutos cuando la suma es cero), que es la regla de hoy en `money_lines()`. No se enlaza a tareas ni a proyectos.

El payout gana un dato opcional, el día que llegó. Solo fija el cambio: el del BCE de ese día en vez del domingo de la semana. El trimestre, el 130 y el año siguen por la fecha de trabajo. Vacío se comporta como hoy.

Una semana "espera payout" solo si ya pasó, tiene dinero estimado mayor que cero y no tiene payout.

# Proyección y calculadora

- La proyección del año no cambia de fórmula: horas planificadas por el euro por hora realizado, con todo el dinero dentro.
- Antes del primer bloque del año usa el euro por hora realizado del año anterior. Si no lo hay, la tarifa de la fuente por defecto, como hoy.
- La calculadora no se toca. Projects enseña el euro por hora efectivo (dinero entre horas) de cada proyecto y tarea.

# Pantallas

Lo decidido:

- **Projects.** Una página nueva junto a Dashboard, Plan, Weeks y Year, con un botón del color de Freelance. Lista proyectos y tareas, con sus horas, su dinero, su progreso hacia el mínimo y el objetivo, y su euro por hora efectivo. Ahí se crean, se cierran con veredicto y se les apuntan bloques. También lleva la acción "asignar a esta tarea los bloques cuya nota contenga X".
- **Days y Log.** Apuntar horas o dinero a un proyecto o tarea también se hace desde el día: "hoy le he dedicado X horas a esta tarea" o "hoy he ganado $100 con esta tarea".
- **Options.** Los proyectos de cada fuente, con su forma de pago, sus atajos y sus umbrales.

Lo que Miguel eligió sobre el mockup (`docs\mockups\projects.html`, 2026-12-02):

| # | Pantalla | Elección | Recomendada |
| --- | --- | --- | --- |
| M1 | Projects | Libro: una línea por tarea, que se abre para ver sus bloques | Sí |
| M2 | Projects | Los atajos de dinero están en la línea de la tarea | Sí |
| M3 | Projects | El veredicto al cerrar es opcional (también "sin veredicto") | Sí |
| M4 | Days | Un solo selector "For", con fuente, proyecto y tarea en una lista agrupada | Sí |
| M5 | Days | Los atajos de dinero siempre a la vista: un clic apunta el dinero | **No** |
| M6 | Weeks | Una columna "Task" con la tarea, o el proyecto si no hay tarea | Sí |
| M7 | Weeks | El día de llegada es un chip bajo la última cuenta del payout | Sí |
| M8 | Options | Los proyectos cuelgan de su fuente, en la misma tarjeta | Sí |
| M9 | Dashboard | La tarjeta Freelance gana una fila de tareas abiertas con su avance | Sí |

Lo que sale de M5: en Days el formulario sigue teniendo dos modos, "Hours" y "Start - end", y el dinero no pasa por él. Los atajos del proyecto elegido en "For" se ven debajo, y "Other amount" está siempre, también en un proyecto por horas o en un bloque sin proyecto, porque es la única puerta para apuntar un importe libre.

El gráfico del año y el resumen del año fiscal no cambian de forma: sus cifras ya incluyen los bloques de dinero.

# Backup y CSV

- El backup pasa a la versión 7, con proyectos, tareas, bloques de dinero y el día de llegada. Las versiones 1 a 6 siguen restaurando.
- El CSV de freelance gana las columnas proyecto, tarea y tipo.
- El CSV de payouts gana el día de llegada.

# Orden de trabajo

1. **Mockups** en `docs\mockups\`, con el aspecto de la app (`UI_GUIDE.md` y `DESIGN.md`) y opciones para elegir. Hecho cuando Miguel ha elegido una opción por pantalla.
2. **Fase 64, datos.** Las tablas de proyectos y tareas, el bloque de dinero y el día de llegada, en migraciones numeradas que solo añaden. Hecho cuando las bases de `tests\fixtures\eras` contestan lo mismo antes y después.
3. **Fase 64, la regla del dinero.** `money_lines()` con bloques de dinero, "espera payout" y la tarifa de enero. Hecho cuando un año sin proyectos da las mismas cifras al céntimo, y un test con una semana mixta falla al plantarle un error.
4. **Fase 64, Options, Days y Log.** Proyectos en Options, y apuntar tiempo y dinero desde el día. Hecho cuando se ha mirado a 1280 y a 375 px y la auditoría de geometría está verde.
5. **Fase 64, el resto de pantallas, backup y CSV.** Dashboard, Weeks, Year y año fiscal según los mockups, backup 7 y las columnas nuevas. Hecho cuando un backup de cada versión anterior restaura igual que antes.
6. **Fase 64 a INT** por el pipeline, con `pleno` antes de aterrizar. PROD la pulsa Miguel.
7. **Fase 65, la página Projects**, con la asignación por alias. Mismo cierre: capturas, auditoría, `pleno`, INT.

Cada fase se hace con `advisor`, en su rama `phase-N`, y aterriza como un solo commit.

# Criterios de aceptación

- Un Kronos sin proyectos se ve y suma igual que hoy, al céntimo.
- Las semanas por horas anteriores al 2026-12-02 conservan sus números.
- Una tarea de un proyecto por bloques con 6 h y los atajos "Terminada" y "Aceptada" estima $500, repartidos en las fechas de cada apunte.
- Un payout de una semana con tareas aceptadas, rechazadas y otro proyecto de la misma fuente cuadra la semana entera, y la suma de sus líneas es el payout al céntimo.
- Un payout con día de llegada usa el cambio de ese día, y no mueve ningún euro de trimestre.
- La tarea enseña cuánto le falta para el mínimo y para el objetivo.
- Un backup de la versión 6 restaura a lo que daría migrar esa base.

# Restricciones

- El repo tiene un mirror público: ni nombres de tareas reales, ni importes de Miguel, ni rutas de su PC en el código, los tests o los datos de ejemplo.
- Las migraciones solo añaden, y no escriben ninguna cifra de un bloque o un payout existente.
- `tests\fixtures\eras` no se regenera con código nuevo.
- Antes de pulsar PROD, Miguel descarga un backup.
- Otra sesión trabaja en un worktree propio de este repo: ni tocar su rama ni `git worktree prune`.
- Los textos de la interfaz son acciones primero, una línea corta cada uno.

# Riesgos aceptados

- Dos fechas en el payout: un dato más que rellenar, opcional.
- Veredictos con vocabulario del cliente en una app genérica. Mitigado por M3: el veredicto es opcional.
- Atajos siempre a la vista en Days (M5): un clic escribe dinero sin pasar por "+ Add block". Mitigación: el bloque nuevo ofrece Undo, como al quitar uno.
- La asignación por alias no existe hasta la Fase 65.

# Sin resolver

- Si habrá más trabajo por tarea después del 2026-12-04: sin contestar, no bloquea.
