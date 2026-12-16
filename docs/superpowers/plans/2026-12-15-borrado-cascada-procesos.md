# Borrado definitivo de procesos Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Delete a process and its associated persistent data, cache, alerts, agenda entries, and local files in both repositories without leaving dashboard ghosts.

**Architecture:** Keep current JSON and SQLite storage. `gestion_radicados.eliminar_proceso_definitivo` coordinates atomic JSON rewrites, one CPNU SQLite transaction, and validated deletion of each distinct configured process folder after commit. Readers filter by active radicados; a reconciliation function prunes orphaned SQLite rows without deleting folders.

**Tech Stack:** Python 3, stdlib `json`, `sqlite3`, `pathlib`, `shutil`, existing unittest fixtures, GEMMA-OS virtual environment.

**Spec:** `docs/superpowers/specs/2026-12-15-borrado-cascada-procesos-design.md`

## Global Constraints

- Never read, modify, or delete live user data, real radicados, real process folders, or `~/.config/gemma-os/correo_cuentas.json` during development or tests.
- All tests use only `tmp_path` or temporary directories and synthetic fixtures.
- Do not reduce the AI engine's current permissions.
- Never print, log, or version `client_secret`, `refresh_token`, `access_token`, or `correo_cuentas.json`.
- Preserve existing local edits in both repositories.
- Keep behavior and regression tests in parity across `~/GEMMA-OS` and `~/avatar`.
- Use `/home/emanuel23/GEMMA-OS/venv/bin/python` for every validation in both repositories.
- JSON writes use a temporary file and `os.replace`; SQLite deletions use one transaction; folder deletion happens only after commit.
- Reject non-digit radicados after allowing spaces and hyphens for normalization; reject path separators, dot segments, and symlinks.
- Reconciliation never deletes orphaned folders.

## Review Focus

- Radicado normalization must not turn `/`, `\\`, or `..` into a valid folder key; test in `test_eliminar_proceso_rechaza_entradas_invalidas_y_symlinks`.
- A symlinked process folder must not cause deletion outside the process root; test in `test_eliminar_proceso_rechaza_entradas_invalidas_y_symlinks`.
- Zero active processes must yield no alerts or agenda items, not expose every orphan; test in `test_alertas_y_agenda_filtran_huerfanos_con_cero_activos`.
- A JSON or SQLite failure must stop later stages and return an explicit partial result; test in `test_eliminacion_parcial_se_reporta_y_no_borra_carpeta`.
- A formatted radicado must delete only its matching process and leave another process intact; test in `test_eliminar_proceso_definitivo_borra_capas_y_preserva_otros`.

---

### Task 1: Add synthetic cascade and reader regressions in GEMMA-OS

**Files:**
- Create: `GEMMA-OS/tests/test_borrado_definitivo.py`
- Modify: `GEMMA-OS/tests/test_estabilidad_oficial.py`
- Create: `GEMMA-OS/tests/test_paridad_borrado_definitivo.py`

**Interfaces:**
- Consumes: Current source constants patched to temporary files/directories.
- Produces: Failing synthetic regression cases for the cascade API and orphan filtering.

- [ ] **Step 1: Write focused failing tests**

Add these `unittest.TestCase` methods. Use `TemporaryDirectory`, synthetic radicados, a synthetic PDF, temporary JSON paths, and a temporary SQLite database:

`test_eliminar_proceso_definitivo_borra_capas_y_preserva_otros` asserts removal from `radicados.json`, `terminos.json`, `casos_meta.json`, `tareas.json`, `eventos.json`, `novedades_ui.json`, relevant portal snapshot rows, all three CPNU tables, and the target folder; it asserts the second synthetic process and its rows/files remain.

`test_eliminar_proceso_definitivo_es_idempotente_y_normaliza` deletes once using spaces/hyphens and again using digits; both calls succeed without touching another process.

`test_eliminar_proceso_rechaza_entradas_invalidas_y_symlinks` rejects slash, backslash, dot segments, and non-digits; a target-folder symlink is rejected and its outside target remains.

`test_eliminacion_parcial_se_reporta_y_no_borra_carpeta` injects JSON, SQLite, and folder failures separately; the returned result identifies completed and failed layers, and a folder failure occurs only after the SQLite commit.

`test_alertas_y_agenda_filtran_huerfanos_con_cero_activos` creates orphaned terms, events, and tasks with no active process and asserts `evaluar_alertas`, `alertas_terminos_radicado`, `casos._terminos`, and `casos.agenda` return no orphan entries.

`test_reconciliacion_no_borra_carpetas_huerfanas` creates orphaned CPNU rows and an orphan folder; reconciliation removes only orphan rows and leaves the folder and PDF intact.

`test_paridad_servicio_y_reconciliacion_entre_repos` compares the AST of `radicados_activos`, `eliminar_proceso_definitivo`, `reconciliar_procesos_activos`, `cpnu_cache.eliminar_radicado`, `terminos_rama.alertas_terminos_radicado`, `casos._terminos`, and `casos.agenda` across both source trees. `test_paridad_confirmacion_ui_entre_repos` checks both HTML front ends use the same permanent-deletion warning and synthetic regression suite.

- [ ] **Step 2: Isolate the existing official-JSON schema test**

Change `test_json_oficial_tiene_estructura_y_registros_validos` in `test_estabilidad_oficial.py` to validate an equivalent synthetic JSON fixture under `TemporaryDirectory`, never `ROOT / "radicados.json"`. Keep its schema and radicado assertions. Update `test_seis_comandos_locales_y_busqueda_por_nombre` to confirm chat deletion explicitly and patch terms, cases, vigilance, and CPNU paths to the same temporary directory before the service runs.

- [ ] **Step 3: Run the new tests and confirm they fail**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python -m unittest discover -s /home/emanuel23/GEMMA-OS/tests -p test_borrado_definitivo.py`

Expected: FAIL because the cascade and strict empty-active filtering do not exist yet; no test accesses paths outside its temporary directory.

### Task 2: Implement JSON and SQLite cascade, path checks, and reconciliation

**Files:**
- Modify: `GEMMA-OS/gestion_radicados.py`
- Modify: `GEMMA-OS/casos.py`
- Modify: `GEMMA-OS/terminos_rama.py`
- Modify: `GEMMA-OS/cpnu_cache.py`
- Modify: `GEMMA-OS/vigilancia_rama.py`
- Test: `GEMMA-OS/tests/test_borrado_definitivo.py`
- Test: `GEMMA-OS/tests/test_paridad_borrado_definitivo.py`

**Interfaces:**
- Consumes: Task 1 synthetic tests.
- Produces: `radicados_activos() -> set[str]` of normalized radicado digits; `eliminar_proceso_definitivo(radicado: str) -> dict` with exact keys `ok: bool`, `parcial: bool`, `radicado: str`, `json_ok: bool`, `sqlite_ok: bool`, `carpeta_ok: bool`, and `errores: list[str]`; invalid radicados return `ok=False`, `parcial=False`, and no side effects. A missing process is an idempotent no-op and never authorizes folder deletion. `reconciliar_procesos_activos() -> dict` returns deletion counts keyed by `procesos_cpnu`, `actuaciones_cpnu`, and `adjuntos_cpnu`.
- `cpnu_cache.eliminar_radicado(radicado: str, ruta_db: str | None = None) -> int` removes matching rows from `procesos_cpnu`, `actuaciones_cpnu`, and `adjuntos_cpnu` in one SQLite transaction.
- `casos.eliminar_datos_proceso(radicado: str) -> None` atomically removes the matching case metadata, tasks, events, and regenerates the shared ICS from remaining agenda entries.
- `terminos_rama.eliminar_terminos_radicado(radicado: str) -> None` atomically removes matching terms and refreshes the terms export.

- [ ] **Step 1: Implement the CPNU deletion helper**

In `cpnu_cache.py`, normalize the radicado, begin one transaction after schema setup, delete matching rows from all three CPNU tables, commit once, and roll back on failure. Add an optional `ruta_db` parameter for isolated use.

- [ ] **Step 2: Implement atomic associated-JSON cleanup**

In `casos.py`, remove matching metadata, tasks, and events using existing atomic-write conventions; regenerate `Agenda_Casos.ics` from remaining entries. In `terminos_rama.py`, remove the radicado's terms using a temporary file and `os.replace`, then refresh the existing terms export.

- [ ] **Step 3: Implement process-keyed JSON cleanup**

In `gestion_radicados.py`, atomically update `radicados.json` and remove matching keys/entries from `novedades_ui.json` and `estado_vigilancia.json`. Preserve unrelated keys and processes. Treat JSON write errors as explicit stage failures.

- [ ] **Step 4: Implement `eliminar_proceso_definitivo`**

Normalize only digits while accepting spaces/hyphens; reject slashes, backslashes, dot segments, and other characters. Complete all JSON writes first, then call the SQLite helper, then resolve and validate target folders under both `casos.CARPETA_CASOS` and the configured `carpeta_probatoria` root; deduplicate identical roots, reject symlinks, and call `shutil.rmtree` only after containment checks and successful SQLite commit. Stop after a failed stage, return the exact result keys above, and make repeated deletion idempotent. Do not delete `correos_cola` rows: its source schema has no process/radicado association.

- [ ] **Step 5: Implement orphan reconciliation**

Implement `reconciliar_procesos_activos()` from active process IDs in `radicados.json`. Prune CPNU database rows not associated with an active radicado. Do not remove any folder. Invoke reconciliation from the existing dashboard/agenda refresh path.

- [ ] **Step 6: Run the cascade regressions**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python -m unittest discover -s /home/emanuel23/GEMMA-OS/tests -p test_borrado_definitivo.py`

Expected: PASS with all synthetic layers removed, other process data preserved, unsafe paths rejected, partial results reported, and orphan folders retained.

### Task 3: Enforce active-process filtering in alert and agenda readers

**Files:**
- Modify: `GEMMA-OS/terminos_rama.py`
- Modify: `GEMMA-OS/casos.py`
- Test: `GEMMA-OS/tests/test_borrado_definitivo.py`

**Interfaces:**
- Consumes: `gestion_radicados.cargar_db()` and Task 2 reconciliation.
- Produces: Alert and agenda readers whose output is always restricted to `gestion_radicados.radicados_activos()`, including when that set is empty.

- [ ] **Step 1: Make term-alert readers filter by active radicado IDs**

Filter `evaluar_alertas`, `alertas_terminos_radicado`, and consolidated process alert output. An empty active set returns no process alerts.

- [ ] **Step 2: Make `casos._terminos` and `casos.agenda` filter all process-linked rows**

Apply the active-radicado set to terms, events, and tasks. Remove the current fail-open behavior when loading the set fails or it is empty; surface read errors through existing error handling rather than treating every row as active.

- [ ] **Step 3: Run orphan-view regressions**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python /home/emanuel23/GEMMA-OS/tests/test_borrado_definitivo.py`

Expected: PASS; zero active processes exposes no orphan alerts or agenda entries, and reconciliation leaves orphan folders untouched.

### Task 4: Require confirmation and refresh GEMMA-OS UI

**Files:**
- Modify: `GEMMA-OS/gestion_radicados.py`
- Modify: `GEMMA-OS/ui_html.py`
- Modify: `GEMMA-OS/gemma_ui.html`
- Modify: `GEMMA-OS/selector_procesos.py`
- Test: `GEMMA-OS/tests/test_borrado_definitivo.py`

**Interfaces:**
- Consumes: `eliminar_proceso_definitivo(radicado)`.
- Produces: Explicit chat confirmation for definitive deletion; UI confirmation naming terms, agenda, and local folder; successful deletion refreshes processes, count, summary, alerts, and agenda immediately.

- [ ] **Step 1: Add chat confirmation state and tests**

Require a clear second user confirmation tied to the pending normalized radicado before invoking the service. Add `test_chat_eliminacion_exige_confirmacion_definitiva`; assert a request alone performs no deletion, cancellation clears pending state, and explicit confirmation calls the service once.

- [ ] **Step 2: Wire the dashboard action to the service result**

Update `_eliminar_proceso` to call the cascade service, show success or partial-failure status, and refresh `procesos`, `resumen`, and `agenda` without restart. Do not report success before the service result.

Add `test_ui_eliminacion_refresca_procesos_resumen_y_agenda` with a fake window/service result; assert those three callbacks run only after successful JSON/SQLite completion, and failure status is shown on partial deletion.

- [ ] **Step 3: Update web confirmation behavior**

Update `gemma_ui.html` confirmation copy to state that deletion is permanent and includes alerts, agenda, and the local folder. Remove optimistic success; let the backend's refreshed process/summary/agenda callbacks determine the displayed state.

- [ ] **Step 4: Update the desktop selector confirmation path**

Update the selector confirmation copy to state the permanent scope. After confirmation, call the definitive service directly rather than resubmitting an unconfirmed chat command; display service status and refresh the selector count.

- [ ] **Step 5: Run the focused UI and confirmation tests**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python /home/emanuel23/GEMMA-OS/tests/test_borrado_definitivo.py`

Expected: PASS; request-only chat never deletes, confirmed UI/chat uses the cascade service, and counts/panels refresh from backend state.

### Task 5: Port identical behavior and regressions to avatar

**Files:**
- Modify: `avatar/gestion_radicados.py`
- Modify: `avatar/casos.py`
- Modify: `avatar/terminos_rama.py`
- Modify: `avatar/cpnu_cache.py`
- Modify: `avatar/vigilancia_rama.py`
- Modify: `avatar/ui_html.py`
- Modify: `avatar/gemma_ui.html`
- Modify: `avatar/selector_radicados.py`
- Create: `avatar/tests/test_borrado_definitivo.py`
- Modify: `avatar/tests/test_estabilidad_oficial.py`
- Create: `avatar/tests/test_paridad_borrado_definitivo.py`

**Interfaces:**
- Consumes: Task 2–4 contracts and test cases.
- Produces: The same cascade, confirmation, filtering, reconciliation, and test behavior without copying any implementation-specific files or assets between repositories.

- [ ] **Step 1: Copy the synthetic regression suite and fixtures**

Create the same named test methods from Task 1 and Task 4, with all paths isolated in temporary directories, including `test_ui_eliminacion_refresca_procesos_resumen_y_agenda`. Add `test_paridad_servicio_y_reconciliacion_entre_repos` and `test_paridad_confirmacion_ui_entre_repos` with the same AST and UI-warning assertions.

Convert avatar's `test_json_oficial_tiene_estructura_y_registros_validos` to use the same synthetic `TemporaryDirectory` fixture as GEMMA-OS.

- [ ] **Step 2: Port the service and storage helpers**

Implement the Task 2 signatures and ordered failure behavior in avatar's corresponding modules. Keep `RUTA_CPNU_DB` and all JSON locations patched to temporary paths in tests.

- [ ] **Step 3: Port active-only readers and UI confirmation/refresh**

Implement the Task 3–4 contracts in avatar's corresponding modules and `gemma_ui.html`.

- [ ] **Step 4: Run avatar regressions with the GEMMA-OS interpreter**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python -m unittest discover -s /home/emanuel23/avatar/tests -p test_borrado_definitivo.py`

Expected: PASS with the same assertions as GEMMA-OS; no avatar-specific interpreter or live path is used.

### Task 6: Verify both repositories and parity

**Files:**
- Test: `GEMMA-OS/tests/test_borrado_definitivo.py`
- Test: `avatar/tests/test_borrado_definitivo.py`
- Test: `test_paridad_borrado_definitivo.py` in both repositories
- Validate: All changed Python files in both repositories.

**Interfaces:**
- Consumes: Completed Tasks 1–5.
- Produces: Passing targeted judicial/UI regressions, matching cascade test behavior, and successful compilation.

- [ ] **Step 1: Run targeted existing judicial and UI regression modules in GEMMA-OS**

Run with the GEMMA-OS venv: `test_borrado_definitivo.py`, `test_paridad_borrado_definitivo.py`, `test_estabilidad_oficial.py`, `test_integracion_alertas_y_carpeta.py`, `test_semaforo_urgencia.py`, `test_calendario_judicial.py`, `test_actualizacion_y_agenda_ics.py`, `test_registro_radicado.py`, `test_concurrencia_radicados.py`, `test_carpeta_probatoria.py`, `test_vigilancia_estados_paginacion.py`, and `test_interceptor_revision_rama.py`.

Expected: All pass; every test uses temporary files or synthetic fixtures, including the converted official-JSON schema test.

- [ ] **Step 2: Run the same targeted regression modules in avatar**

Use `/home/emanuel23/GEMMA-OS/venv/bin/python` and avatar's test directory; never use avatar's venv. Run the same listed modules, including avatar's converted `test_estabilidad_oficial.py`.

Expected: All pass with matching behavior.

- [ ] **Step 3: Compile every modified Python file in both repositories**

Run `/home/emanuel23/GEMMA-OS/venv/bin/python -m py_compile` on `gestion_radicados.py`, `casos.py`, `terminos_rama.py`, `cpnu_cache.py`, `vigilancia_rama.py`, `ui_html.py`, the applicable selector file, `tests/test_borrado_definitivo.py`, `tests/test_estabilidad_oficial.py`, and `tests/test_paridad_borrado_definitivo.py` under each repository root.

Expected: Exit code 0 for both sets.

- [ ] **Step 4: Compare implementation/test contracts**

Compare the public service signatures, result fields, reconciliation semantics, and named regression cases across both repositories.

Expected: No behavioral or test coverage divergence.
