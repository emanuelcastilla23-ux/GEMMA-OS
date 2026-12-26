# Política de parches de estabilización

Reglas obligatorias para todos los agentes:
1. NO cambiar `VERSION`, `docs/version.json`, `docs/index.html`, `docs/app.js`, ni crear tags o releases salvo instrucción explícita del usuario.
2. Todo fix o refuerzo entra como parche de estabilización (`fix(estabilizacion): ...`) con test unitario obligatorio y auditoría QA antes de commit.
3. Parches aprobados inamovibles (prohibido modificarlos o relajarlos sin orden explícita del usuario):
   - Caché OCR SHA-256.
   - Validación estricta `%PDF-` y protección de PDF previo.
   - Alerta de atraso de vigilancia con cooldown 6h.
   - UI `OFICIAL` en `~/avatar`.
   - 4 modos de búsqueda: persistencia simétrica 23d/SPOA/corto/Altas Cortes, preservación en timeout, deduplicación por enlace normalizado y `_token_en_texto` (`tests/test_estabilizacion_modos_busqueda.py`).
   - Términos: respaldo anti-corrupción `terminos.json`, alertas vencidos+próximos con cooldown coordinado en fondo/UI y fecha local sin sesgo UTC (`tests/test_estabilizacion_terminos.py`).
   - Persistencia JSON (core + secundaria): `persistencia_json.py` en radicados, vigilancia, cache_ocr, novedades, agenda/casos, reglas, memoria, historial, config_ui, perfil y modos (`tests/test_estabilizacion_persistencia_core.py`, `tests/test_estabilizacion_persistencia_secundaria.py`).
4. Antes de aprobar cualquier cambio futuro, ejecutar la batería de tests de estabilización acumulada para garantizar cero regresiones.

## Doble Filtro QA obligatorio
Todo cambio no trivial requiere pasar ambos filtros antes de cualquier commit/push:
- **Filtro 1 — Pruebas de código:** sintaxis (`py_compile`, `json.tool`, `node --check`) + `pytest` con mocks/`tmp_path`.
- **Filtro 2 — Prueba práctica real en vivo:** entorno aislado (`mktemp -d` borrado al salir, con `timeout`), 0 escrituras en JSON reales ni `Casos/`.
