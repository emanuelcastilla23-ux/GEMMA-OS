# OAuth Correo Refuerzo 4C Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a secure OAuth account survey and synchronized account status for Gmail and Outlook in `~/GEMMA-OS` and `~/avatar`.

**Architecture:** Keep `AlmacenCuentas` as the account source of truth, expose only a sanitized status summary, and run a stdlib loopback OAuth survey as a separate process. Add provider-aware UI actions and mirror source/tests byte-for-byte between repositories.

**Tech Stack:** Python 3, PySide6 `QProcess`, stdlib `http.server`/`urllib`, pytest, existing Gmail and Outlook dispatchers.

**Spec:** `docs/superpowers/specs/2026-12-15-oauth-correo-design.md`

## Global Constraints

- Never read, modify, or write live user data, real logs, real case files, or the real `~/.config/gemma-os/correo_cuentas.json` in tests.
- All new tests use pytest `tmp_path`, mocks, and synthetic fixtures.
- Never reduce current AI-engine permissions.
- The private legal `.docx` template belongs only to `~/avatar`; never copy, reference, import, or modify it in `~/GEMMA-OS`.
- Never print, log, or expose `client_secret`, `refresh_token`, `access_token`, or Apps Script token in console, UI, errors, or logs.
- Create account JSON atomically with file mode `0600`; set its parent directory to `0700`; keep `correo_cuentas.json` ignored by Git.
- Use `/home/emanuel23/GEMMA-OS/venv/bin/python` for every validation in both repositories.
- Keep corresponding source and test files byte-identical across repositories.
- Preserve unrelated existing worktree changes; do not stage or commit unrelated files.

## Review Focus

- OAuth denial, invalid state, or absent code must fail with safe, readable output; test `test_callback_rechaza_access_denied`, `test_callback_rechaza_state_invalido`, and `test_callback_rechaza_code_ausente` in Task 2.
- Gmail without Apps Script must still send immediately and must reject scheduled sends before any HTTP call; test `test_gmail_inmediato_sin_apps_script` and `test_gmail_programado_sin_apps_script` in Task 3.
- Existing account records using `tenant_id` or missing optional email fields must remain readable; test `test_outlook_acepta_tenant_id_y_common` and `test_resumen_sin_email_muestra_fallback` in Task 1.
- An occupied loopback port must produce a clear message without traceback or secret leakage; test `test_puerto_ocupado_mensaje_claro` in Task 2.
- UI refresh and callback errors must never expose tokens or secrets; test `test_resumen_no_expone_secretos` and `test_errores_oauth_no_exponen_secretos` in Tasks 1 and 2.

---

## File Structure

Implement first in `~/GEMMA-OS`, then mirror exact changes to `~/avatar`.

- `correo_credenciales.py`: atomic secure persistence, legacy tenant alias, sanitized provider summary.
- `correo_gmail.py`: explicit scheduled-send configuration error; retain immediate-send behavior.
- `vincular_correo.py`: standalone local survey, OAuth URL/callback handling, token exchange, account save, port-conflict message.
- `ui_correo.py`: non-blocking `QProcess` launch, safe status refresh, and schedule guard.
- `correo_asistido.html`: provider status and refresh/link actions, Gmail schedule warning and immediate-send action.
- `tests/test_correo_oauth_r4c.py`: isolated persistence, OAuth, connector, UI-contract, redaction, and ignore tests.
- `tests/test_paridad_r4b.py`: include new source, test, and test-dependency files in cross-repo parity checks.
- `requirements-test.txt`: pytest test-runner dependency; do not add it to runtime `requirements.txt`.

### Task 1: Secure account-store contract

**Files:**
- Modify: `~/GEMMA-OS/correo_credenciales.py`
- Modify: `~/GEMMA-OS/correo_gmail.py`
- Create: `~/GEMMA-OS/requirements-test.txt`
- Create: `~/GEMMA-OS/tests/test_correo_oauth_r4c.py`

**Interfaces:**
- Produce `AlmacenCuentas.resumen_cuentas() -> dict[str, dict[str, str | bool]]` with only `conectada`, `email`, and `apps_script_configurado`; never include token or client-secret fields.
- Treat a provider as connected only when its `client_id` and `refresh_token` exist. Use a safe “correo no disponible” display fallback for existing linked records without `email`.
- Resolve Outlook tenant as `tenant`, then legacy `tenant_id`, then `"common"`.
- Require both `apps_script_url` and `apps_script_token` for scheduling; do not require either for immediate Gmail sends.

- [ ] **Step 1: Add focused pytest cases and test dependency**

Add `pytest>=8,<10` to `requirements-test.txt`. Add tests using `tmp_path` for atomic replacement, file `0600`, parent `0700`, account-summary reload without secrets, legacy `tenant_id`, missing-email fallback, and `.gitignore` coverage for `correo_cuentas.json`.

- [ ] **Step 2: Install the test dependency in the required venv**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python -m pip install -r /home/emanuel23/GEMMA-OS/requirements-test.txt`
Expected: pytest is installed in the GEMMA-OS venv; no runtime dependencies change.

- [ ] **Step 3: Run the focused tests and verify expected failures**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python -m pytest /home/emanuel23/GEMMA-OS/tests/test_correo_oauth_r4c.py -q`
Expected: new contract tests fail because secure summary and atomic directory handling are not implemented.

- [ ] **Step 4: Implement atomic, private account persistence**

In `correo_credenciales.py`, create a unique temporary file in the account directory, set mode `0600`, write JSON, atomically replace the target, and clean up the temporary file on failure. Create and set the parent directory to `0700`. Add `resumen_cuentas()` and legacy tenant resolution.

- [ ] **Step 5: Make Gmail scheduling failure explicit**

In `correo_gmail.py`, preserve immediate sending without Apps Script. Keep the existing preflight check for scheduled sends and return a clear safe error that names both required Apps Script fields without including their values.

- [ ] **Step 6: Run store and connector contract tests**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python -m pytest /home/emanuel23/GEMMA-OS/tests/test_correo_oauth_r4c.py /home/emanuel23/GEMMA-OS/tests/test_correo_credenciales_r4b.py -q`
Expected: new persistence and summary tests pass; existing credential tests remain green.

### Task 2: Local OAuth survey and callbacks

**Files:**
- Create: `~/GEMMA-OS/vincular_correo.py`
- Modify: `~/GEMMA-OS/tests/test_correo_oauth_r4c.py`

**Interfaces:**
- Implement `crear_url_autorizacion(proveedor, configuracion, state, code_verifier=None) -> str`.
- Implement `procesar_callback(proveedor, parametros, state_esperado, configuracion, almacen, transporte) -> dict[str, str | bool]`.
- Use `correo_credenciales.Transporte` for mocked token and userinfo HTTP calls. Retrieve the email from the authenticated provider userinfo endpoint, not from an unverified ID-token claim.
- Outlook authorization accepts `"common"` or a tenant GUID, uses PKCE, and never sends `client_secret`.
- Gmail accepts desktop or web client credentials and stores `client_id`, `client_secret`, `email`, `refresh_token`, token expiry, and optional Apps Script URL/token.
- Bind only to `127.0.0.1:8765`; a bind conflict returns a fixed user-readable message without traceback.

- [ ] **Step 1: Add mocked callback and authorization tests**

Add `tmp_path`/mock tests named `test_callback_exitoso_guarda_email_y_tokens`, `test_callback_rechaza_access_denied`, `test_callback_rechaza_state_invalido`, `test_callback_rechaza_code_ausente`, `test_gmail_acepta_clientes_escritorio_y_web`, `test_outlook_acepta_common_y_guid_sin_secret`, `test_puerto_ocupado_mensaje_claro`, and `test_errores_oauth_no_exponen_secretos`.

- [ ] **Step 2: Run the new OAuth tests and verify expected failures**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python -m pytest /home/emanuel23/GEMMA-OS/tests/test_correo_oauth_r4c.py -q`
Expected: callback helpers and server error handling are missing.

- [ ] **Step 3: Implement OAuth URL generation and callback validation**

Add the stdlib-only survey in `vincular_correo.py`. Generate random state, use PKCE for Outlook, support Gmail desktop/web credentials, reject OAuth errors, mismatched state, and missing code, and exchange valid codes through the injected transport.

- [ ] **Step 4: Fetch provider email and persist the account**

Use the authenticated userinfo endpoint with OIDC email scope. Store only the canonical account fields through `AlmacenCuentas.guardar_cuenta`; never include secrets in messages or logs.

- [ ] **Step 5: Handle local server startup errors**

Open the survey URL only after successful bind. Convert port `8765` bind failure into the fixed readable error; do not emit a traceback or attempt the real port in tests.

- [ ] **Step 6: Run OAuth and account tests**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python -m pytest /home/emanuel23/GEMMA-OS/tests/test_correo_oauth_r4c.py -q`
Expected: callback success/failure, tenant, port, permission, and redaction cases pass.

### Task 3: UI account refresh and Gmail scheduling guard

**Files:**
- Modify: `~/GEMMA-OS/ui_correo.py`
- Modify: `~/GEMMA-OS/correo_asistido.html`
- Modify: `~/GEMMA-OS/tests/test_correo_oauth_r4c.py`

**Interfaces:**
- Add `DialogoCorreo._actualizar_estado_cuentas()`; send only `AlmacenCuentas.resumen_cuentas()` to JavaScript.
- Add `DialogoCorreo._lanzar_vinculador()`; launch the repository-local `vincular_correo.py` with `QProcess`, never a shell command, and surface startup errors without process output containing credentials.
- Add JavaScript `gemmaCorreo.setAccountStatus(status)` and bridge actions `correo_actualizar_cuentas`, `correo_vincular`, and `correo_confirmar`.
- Display `Conectado (<correo>)` or `Sin vincular` on Gmail and Outlook cards. Add refresh and “Vincular cuenta” actions.
- Before queueing scheduled Gmail, recheck `apps_script_configurado`; if false, offer immediate send or launch the linking survey.

- [ ] **Step 1: Add UI contract tests**

Add `tmp_path`/mock tests `test_resumen_refleja_recarga_y_no_secretos`, `test_gmail_inmediato_sin_apps_script`, `test_gmail_programado_sin_apps_script`, and `test_ui_expone_acciones_y_aviso_programacion`.

- [ ] **Step 2: Run UI and Gmail tests and verify expected failures**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python -m pytest /home/emanuel23/GEMMA-OS/tests/test_correo_oauth_r4c.py -q`
Expected: missing UI actions, status rendering, and schedule guard cause failures.

- [ ] **Step 3: Add account controls and sanitized status bridge**

Update the HTML provider cards and Python event handler. Refresh status from `AlmacenCuentas` at dialog startup and on user request. Never pass account dictionaries with secrets to JavaScript.

- [ ] **Step 4: Add safe subprocess launch**

Use `QProcess` with `sys.executable`, an absolute script path, and argument-list invocation. Keep the UI responsive and report only sanitized startup errors.

- [ ] **Step 5: Block Gmail scheduling when Apps Script is incomplete**

Show a clear warning with actions to switch to immediate sending or open the account survey. Repeat the check in the Python bridge before dispatch so stale or forged UI state cannot queue a scheduled Gmail send.

- [ ] **Step 6: Run UI and connector tests**

Run: `/home/emanuel23/GEMMA-OS/venv/bin/python -m pytest /home/emanuel23/GEMMA-OS/tests/test_correo_oauth_r4c.py /home/emanuel23/GEMMA-OS/tests/test_correo_gmail_r4b.py -q`
Expected: immediate Gmail works without Apps Script; scheduled Gmail is blocked with a clear message; UI tests reveal no secret.

### Task 4: Mirror, parity, and final verification

**Files:**
- Create/modify in `~/avatar`: exact copies of `correo_credenciales.py`, `correo_gmail.py`, `vincular_correo.py`, `ui_correo.py`, `correo_asistido.html`, `requirements-test.txt`, `tests/test_correo_oauth_r4c.py`.
- Modify in both repos: `tests/test_paridad_r4b.py` to include new files in its parity lists.

**Interfaces:**
- Both repositories use identical implementations, test dependency, and R4C tests. Do not copy or reference any `.docx` file.

- [ ] **Step 1: Mirror the tested GEMMA-OS files to avatar**

Apply the exact source, test, and test-requirement contents to matching `~/avatar` paths. Preserve all unrelated dirty files and the existing `.gitignore` entries.

- [ ] **Step 2: Extend parity checks in both repositories**

Add `vincular_correo.py`, `requirements-test.txt`, and `tests/test_correo_oauth_r4c.py` to the existing parity lists in `tests/test_paridad_r4b.py`.

- [ ] **Step 3: Run focused email and queue suites in both repositories**

Run from each repository using the GEMMA-OS venv:

```bash
/home/emanuel23/GEMMA-OS/venv/bin/python -m pytest tests/test_correo_oauth_r4c.py tests/test_correo_intencion_r4a.py tests/test_correo_asistente_r4a.py tests/test_correo_cola_r4a.py tests/test_email_schema_r4a.py tests/test_correo_credenciales_r4b.py tests/test_correo_gmail_r4b.py tests/test_correo_outlook_r4b.py tests/test_correo_cola_r4b.py tests/test_paridad_r4b.py -q
```

Expected: all selected tests pass in `~/GEMMA-OS` and `~/avatar`; parity test reports no mismatches.

- [ ] **Step 4: Compile all touched Python files in both repositories**

Run from each repository:

```bash
/home/emanuel23/GEMMA-OS/venv/bin/python -m py_compile correo_credenciales.py correo_gmail.py vincular_correo.py ui_correo.py tests/test_correo_oauth_r4c.py tests/test_paridad_r4b.py
```

Expected: exit code `0` in both repositories.

- [ ] **Step 5: Confirm invariants and final worktree scope**

Verify tests never use the live account path, all new source/tests match byte-for-byte, both `.gitignore` files still ignore `correo_cuentas.json`, and no AI permissions or private legal template changed. Report modified files per repository and exact test/compile outcomes. Do not stage or commit unrelated pre-existing changes.
