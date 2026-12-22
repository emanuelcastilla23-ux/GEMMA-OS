# Protocolo obligatorio de Jefe Auditor

## Regla de cierre
- Ningún bloque de trabajo se considera terminado ni listo para `git push` hasta pasar la auditoría de un modelo independiente (Claude Sonnet 5.5) en modo solo lectura.

## Entrega obligatoria del autor
Todo autor (modelo que implementa) debe cerrar su respuesta entregando:
- Rango de commits (`BASE..HEAD`).
- Archivos tocados.
- Pruebas corridas.
- Si requiere verificación fuera del sandbox (por ejemplo `systemd --user` o prueba en vivo de UI).

## Lista de revisión del Jefe Auditor
El Jefe Auditor debe revisar:
1. Diff completo del código (no solo búsquedas por texto).
2. Riesgos de bucles infinitos, fugas de RAM, errores silenciados o caché corrupto.
3. Privacidad: cero nombres de partes o datos sensibles en logs o JSON.
4. Paridad binaria SHA-256 en módulos core entre `~/GEMMA-OS` y `~/avatar`.
5. Ejecución de `pytest` con timeout y límite de memoria.
6. Verificación del comportamiento real en ejecución.

## Veredicto obligatorio (2 estados)
- `APROBADO`: listo para uso/push.
- `CAMBIOS`: listando archivo, función/línea exacta y fallo concreto; sin aprobar a medias si algo crítico no se pudo comprobar.
