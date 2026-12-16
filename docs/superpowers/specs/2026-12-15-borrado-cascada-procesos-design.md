# Diseño: borrado en cascada de procesos judiciales

## Intención

Al eliminar un radicado en GEMMA-OS o avatar, retirar su proceso, información asociada y archivos locales para que no reaparezca en el dashboard, las alertas ni la agenda. Evitar tocar datos reales durante desarrollo y pruebas.

## Objetivos

- Centralizar la eliminación definitiva en `gestion_radicados.eliminar_proceso_definitivo`.
- Eliminar el registro principal, términos, eventos, tareas, metadatos, novedades e historial asociados, y filas CPNU relacionadas.
- Normalizar dígitos con espacios o guiones; rechazar entradas con separadores de ruta, `..` y caracteres no permitidos.
- Actualizar JSON con archivo temporal y `os.replace`; después borrar todas las tablas SQLite relacionadas dentro de una transacción; borrar la carpeta local solo tras el commit.
- Informar borrado parcial ante fallos de JSON, SQLite o carpeta. Un segundo borrado no debe afectar otros procesos.
- Filtrar alertas y agenda únicamente por radicados activos; un conjunto activo vacío produce vistas vacías.
- Reconciliar huérfanos persistidos sin borrar carpetas huérfanas.
- Exigir confirmación explícita desde chat y UI; actualizar procesos, contador, alertas y agenda sin reiniciar.
- Mantener paridad funcional y de pruebas entre ambos repositorios.

## No objetivos y límites

- No cambiar permisos del motor de IA.
- No migrar el almacenamiento actual ni cambiar formatos JSON/SQLite.
- No leer ni modificar datos vivos, archivos de cuentas, carpetas reales o registros de usuario para desarrollo, pruebas o validación.
- No eliminar carpetas que no correspondan a una eliminación confirmada de proceso.
- No cambiar fuentes no vinculadas al ciclo de vida del proceso.

## Enfoques considerados

1. **Conservar JSON y SQLite actuales (elegido).** Escribe cada JSON afectado de forma atómica y agrupa el borrado de las tablas SQLite en una transacción. Mantiene compatibilidad y sigue la secuencia solicitada. No ofrece transacción global entre JSON y SQLite; errores entre pasos se notifican como borrado parcial y las vistas se blindan contra huérfanos.
2. **Migrar todas las fuentes del proceso a SQLite.** Permitiría una transacción única sobre datos migrados, pero ampliaría el alcance, requeriría migración y compatibilidad en todos los lectores. Se descarta porque el usuario eligió conservar el almacenamiento actual.

## Diseño aprobado por el usuario

- Orden obligatorio: escritura atómica de JSON; transacción SQLite única; eliminación validada de carpeta después del commit.
- Incluir `terminos.json` en la eliminación.
- En alertas, `casos._terminos` y agenda, filtrar contra procesos activos incluso cuando no haya ninguno.
- Añadir regresiones sintéticas, incluida la vista vacía con cero procesos activos.
- Mantener los cambios locales preexistentes y trabajar sobre el estado actual de ambos repositorios.

## Decisiones para implementación

- Replicar el mismo servicio y contrato en `GEMMA-OS` y `avatar`, sin acoplar los repositorios.
- Obtener rutas mediante constantes de los módulos existentes; parametrizarlas o parchearlas a `tmp_path` en pruebas.
- Restringir la ruta de carpeta al directorio base de procesos, resolverla y rechazar enlaces simbólicos antes de cualquier borrado recursivo.
- Eliminar datos asociados por radicado normalizado, sin tocar otros radicados.
- Mantener la reconciliación acotada a filas persistidas con asociación inequívoca; nunca recorrer ni borrar carpetas huérfanas.
- Ejecutar compilación y suites pertinentes de ambos repos con el intérprete de `GEMMA-OS/venv`.

## Validación

Pruebas con fixtures y `tmp_path` cubrirán borrado completo, aislamiento de otro proceso, normalización, entradas inválidas, symlinks, idempotencia, fallo parcial, alertas/agenda huérfanas y conjunto activo vacío. No se ejecutarán pruebas que abran archivos o carpetas reales.
