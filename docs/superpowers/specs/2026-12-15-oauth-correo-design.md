# Diseño: vinculación OAuth de correo (Refuerzo 4C)

## Intención

Dar al usuario una encuesta visual para vincular Gmail y Outlook sin editar JSON. La ventana de correo mostrará el estado guardado y permitirá completar la configuración de Gmail necesaria para programar envíos.

## Objetivos

- Implementar el mismo `vincular_correo.py`, `AlmacenCuentas` y cambios de `ui_correo.py`/interfaz en `~/GEMMA-OS` y `~/avatar`.
- Compatibilizar el esquema de las cuentas con `OutlookGraphDispatcher` y `GmailAppsScriptDispatcher`.
- Admitir Outlook con `tenant=common` o GUID y OAuth PKCE sin `client_secret`.
- Admitir clientes OAuth Gmail de escritorio y web, `client_id` y `client_secret`; Apps Script será opcional para envío inmediato y obligatorio para programar.
- Guardar con reemplazo atómico, archivo `0600` y directorio padre `0700`.
- Mostrar solo proveedor, correo y estado de Apps Script; nunca credenciales ni tokens.
- Probar callbacks, persistencia, estado, permisos, programación y puerto ocupado con datos sintéticos.

## No objetivos

- Cambiar los permisos del motor de IA, la cola o los permisos OAuth existentes de forma no requerida.
- Leer o alterar datos vivos, bitácoras, radicados o el JSON real de cuentas durante pruebas.
- Copiar, importar o modificar la plantilla DOCX privada de `~/avatar`.
- Exponer valores secretos en consola, logs, errores, UI o bitácora.

## Enfoques

1. **Subproceso loopback aislado (elegido):** UI lanza `vincular_correo.py` sin bloquear, usando `QProcess`; el script escucha solo en `127.0.0.1:8765` y abre la encuesta tras enlazar el puerto. Aísla el servidor HTTP y su ciclo de vida de Qt.
2. **Servidor en hilo Qt:** mantiene proceso único, pero acopla callback OAuth y estado del servidor al ciclo de vida de la ventana.
3. **Edición manual de JSON:** descartada porque contradice el objetivo y aumenta errores de esquema y exposición de secretos.

## Diseño

- La encuesta usa authorization code con state aleatorio. Outlook usa PKCE y tenant configurable. Gmail acepta tipo de cliente, ID y secreto; URL y token de Apps Script son campos opcionales, pero ambos requeridos para programar.
- Callback valida `state`, `code` y errores OAuth. Respuestas fallidas son legibles y no incluyen parámetros sensibles. Puerto ocupado produce mensaje claro sin traceback.
- Se guarda `email`, `client_id`, `client_secret` cuando aplica, `tenant`, `refresh_token`, `access_token`, vencimiento, `apps_script_url` y `apps_script_token` cuando aplica. Se acepta `tenant_id` al leer cuentas existentes.
- `AlmacenCuentas` ofrece un resumen explícitamente saneado, derivado de credenciales almacenadas y sin validar remotamente tokens. En UI, cada tarjeta muestra `Conectado (<correo>)` o `Sin vincular`; un control recarga el estado desde el almacén.
- El envío Gmail inmediato sigue disponible sin Apps Script. Al programar Gmail sin URL/token, UI explica el requisito y ofrece cambiar a inmediato o abrir la encuesta; el conector conserva validación previa al envío.
- Escritura usa archivo temporal único en el mismo directorio, modo `0600`, `os.replace` y limpieza ante error. El directorio se crea y fija en `0700`.
- La implementación funcional y pruebas se mantienen en paridad entre repos. Los archivos existentes se integran sin reemplazar otros cambios locales. Los `.gitignore` ya excluyen `correo_cuentas.json`; se preserva esa protección.

## Restricciones y validación

- Tests usan `tmp_path`, mocks y fixtures sintéticos. Ningún test consulta el archivo real ni escribe fuera de su directorio temporal. La prueba de puerto ocupado simula el fallo de bind, sin ocupar el puerto real.
- No se cambia la plantilla legal de `~/avatar` ni se lee para esta tarea.
- Usar el venv de `~/GEMMA-OS` para compilar y ejecutar tests de ambos repos.
- Validar callback exitoso, `access_denied`, state inválido y code faltante; tenant GUID y `common`; Gmail sin Apps Script; redacción de secretos; permisos y estado recargado.
- Ejecutar `python -m py_compile` para cada archivo tocado y tests de correo/cola más los nuevos en ambos repos.

## Decisiones para quien implemente

- Mantener los módulos de correo idénticos entre repos y no tocar otros archivos con cambios locales.
- Los permisos de IA permanecen intactos.
- No guardar el tipo de cliente Gmail si no es necesario para renovación; el almacén conserva solo los campos consumidos por el flujo.
