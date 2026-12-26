import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODULOS_SECUNDARIOS = [
    ROOT / "autoconocimiento.py",
    ROOT / "temperatura.py",
    ROOT / "ui_dialogos.py",
    ROOT / "avatar.py",
    ROOT / "copiloto_audiencia.py",
    ROOT / "debate_documento.py",
    ROOT / "conciliacion.py",
    ROOT / "companero_pantalla.py",
    ROOT / "ui_editorial" / "ventana.py",
    ROOT / "generar_memorial.py",
]


def _extraer_bloque(texto: str, inicio: str, fin: str) -> str:
    idx = texto.find(inicio)
    assert idx != -1, f"No se encontró marcador inicial: {inicio}"
    idx_fin = texto.find(fin, idx)
    assert idx_fin != -1, f"No se encontró marcador final: {fin}"
    return texto[idx:idx_fin]


def test_gemma_ui_processlist_escapa_y_delega_sin_onclick_inline():
    html = (ROOT / "gemma_ui.html").read_text(encoding="utf-8")
    bloque = _extraer_bloque(
        html,
        "processList.innerHTML = filtrados.map(",
        "window.consultarExpedienteEnAsistente = function",
    )

    assert "onclick=" not in bloque
    assert "${p.radicado}" not in bloque

    for campo in (
        "esc(formatRadicado(p.radicado))",
        "esc(p.clase",
        "esc(p.despacho",
        "esc(p.partes",
        "esc(p.actuacion",
        "esc(alTxt)",
        "esc(rutaCarpeta)",
        'data-rad="${radEsc}"',
        "data-action=",
        "processList.addEventListener('click'",
        "processList.dataset.delegatedActions",
    ):
        assert campo in bloque, f"Falta protección/delegación esperada en processList: {campo}"


def test_gemma_ui_append_message_escapa_entradas():
    html = (ROOT / "gemma_ui.html").read_text(encoding="utf-8")
    bloque = _extraer_bloque(
        html,
        "function appendMessage(role, htmlText",
        "function sendUserCommand(",
    )

    assert "esc(htmlText" in bloque
    assert "esc(meta" in bloque
    assert "${htmlText}" not in bloque
    assert "${meta}" not in bloque


def test_gemma_ui_scripts_sintaxis_node_check():
    node = shutil.which("node")
    if not node:
        pytest.skip("node no disponible en el entorno")

    html = (ROOT / "gemma_ui.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, flags=re.S | re.I)
    assert scripts, "No se encontraron bloques <script> en gemma_ui.html"

    inline_scripts = [s for s in scripts if s.strip()]
    assert inline_scripts

    with tempfile.TemporaryDirectory() as tmpdir:
        for i, codigo in enumerate(inline_scripts):
            ruta = Path(tmpdir) / f"script_{i}.js"
            ruta.write_text(codigo, encoding="utf-8")
            proc = subprocess.run([node, "--check", str(ruta)], capture_output=True, text=True, timeout=20)
            assert proc.returncode == 0, f"Error JS en script_{i}: {proc.stderr or proc.stdout}"


def test_aprendizaje_autonomo_corrupto_genera_bak_y_usa_persistencia(tmp_path, monkeypatch):
    import aprendizaje_autonomo as aa
    import persistencia_json

    corrupto = tmp_path / "memoria_aprendizaje.json"
    corrupto.write_text("{corrupto", encoding="utf-8")

    datos = aa._cargar_json(str(corrupto), {"rutas_rapidas": {}})
    assert datos == {"rutas_rapidas": {}}

    baks = list(tmp_path.glob("memoria_aprendizaje.json.corrupt.*.bak"))
    assert len(baks) == 1
    assert baks[0].read_text(encoding="utf-8") == "{corrupto"

    llamadas = []
    real_write = persistencia_json.escribir_json_atomico

    def spy_write(ruta, data, **kwargs):
        llamadas.append((str(ruta), kwargs.get("usar_lock")))
        return real_write(ruta, data, **kwargs)

    monkeypatch.setattr(persistencia_json, "escribir_json_atomico", spy_write)
    aa._guardar_json(str(corrupto), {"rutas_rapidas": {"ok": True}})
    assert llamadas == [(str(corrupto), True)]
    assert json.loads(corrupto.read_text(encoding="utf-8")) == {"rutas_rapidas": {"ok": True}}


def test_telemetria_motores_corrupto_genera_bak_y_usa_persistencia(tmp_path, monkeypatch):
    import persistencia_json
    import telemetria_motores as tm

    ruta_tmp = tmp_path / "estado_motores.json"
    ruta_tmp.write_text("{corrupto", encoding="utf-8")
    monkeypatch.setattr(tm, "RUTA", str(ruta_tmp))

    llamadas = []
    real_write = persistencia_json.escribir_json_atomico

    def spy_write(ruta, data, **kwargs):
        llamadas.append((str(ruta), kwargs.get("usar_lock")))
        return real_write(ruta, data, **kwargs)

    monkeypatch.setattr(persistencia_json, "escribir_json_atomico", spy_write)

    estado = tm._cargar()
    assert isinstance(estado, dict)
    assert "Auto" in estado

    baks = list(tmp_path.glob("estado_motores.json.corrupt.*.bak"))
    assert len(baks) == 1
    assert baks[0].read_text(encoding="utf-8") == "{corrupto"

    parsed = json.loads(ruta_tmp.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    assert llamadas == [(str(ruta_tmp), True)]
    assert not list(tmp_path.glob("*.tmp"))


def test_modulos_secundarios_sin_open_sin_cierre_y_con_persistencia():
    for ruta in MODULOS_SECUNDARIOS:
        codigo = ruta.read_text(encoding="utf-8")
        assert "json.load(open(" not in codigo, f"{ruta.name} conserva json.load(open("
        assert "json.dump(" not in codigo, f"{ruta.name} conserva json.dump( manual"
        assert "persistencia_json.escribir_json_atomico(" in codigo, f"{ruta.name} no usa escribir_json_atomico"


def test_aprendizaje_autonomo_sin_open_sin_cierre():
    codigo = (ROOT / "aprendizaje_autonomo.py").read_text(encoding="utf-8")
    assert "json.load(open(" not in codigo
    assert "persistencia_json" in codigo


def test_gemma_ui_ejecucion_real_esc_render_y_append():
    node = shutil.which("node")
    if not node:
        pytest.skip("node no disponible en el entorno")

    html = (ROOT / "gemma_ui.html").read_text(encoding="utf-8")
    scripts = [s for s in re.findall(r"<script\b[^>]*>(.*?)</script>", html, flags=re.S | re.I) if s.strip()]
    assert len(scripts) >= 3, "Se esperaban los 3 bloques <script> inline (config + app 1 + app 2)"

    # El 1er script de app (scripts[1]) define esc() en ámbito global con escape de & < > " ' `
    assert "function esc(s)" in scripts[1]
    assert "&#96;" in scripts[1]
    # El 2do script de app (scripts[2]) no debe redefinir/sombrear esc()
    assert "function esc(" not in scripts[2]

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const els = new Map();
function makeEl(id) {
  if (els.has(id)) return els.get(id);
  const el = {
    id,
    tagName: 'DIV',
    value: '',
    textContent: '',
    innerHTML: '',
    className: '',
    dataset: {},
    style: { setProperty() {}, removeProperty() {} },
    children: [],
    scrollTop: 0,
    scrollHeight: 0,
    disabled: false,
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    addEventListener() {},
    removeEventListener() {},
    setAttribute() {},
    getAttribute() { return ''; },
    appendChild(c) { this.children.push(c); return c; },
    remove() {},
    focus() {},
    reset() {},
    contains() { return true; },
    querySelector() { return makeEl(id + '_q'); },
    querySelectorAll() { return []; },
    closest() { return null; },
  };
  els.set(id, el);
  return el;
}
const document = {
  documentElement: makeEl('html'),
  activeElement: makeEl('body'),
  getElementById: makeEl,
  querySelector: makeEl,
  querySelectorAll: () => [],
  createElement: (tag) => { const e = makeEl('el_' + Math.random()); e.tagName = String(tag).toUpperCase(); return e; },
  addEventListener() {},
};
const sandbox = {
  console,
  document,
  localStorage: { getItem() { return null; }, setItem() {} },
  setTimeout: () => 0,
  clearTimeout: () => {},
  setInterval: () => 0,
  clearInterval: () => {},
  Date,
  Math,
  JSON,
  Array,
  Object,
  String,
  RegExp,
  tailwind: {},
};
sandbox.window = sandbox;
sandbox.addEventListener = () => {};
sandbox.matchMedia = () => ({ matches: false, addEventListener() {} });
const ctx = vm.createContext(sandbox);
for (const p of process.argv.slice(2)) {
  vm.runInContext(fs.readFileSync(p, 'utf8'), ctx, { filename: p });
}
const xss1 = '<img src=x onerror=alert(1)>';
const xss2 = "');alert(1);//`x`";
const escaped1 = ctx.esc(xss1);
const escaped2 = ctx.esc(xss2);
if (escaped1.includes('<') || escaped1.includes('>')) throw new Error('esc() no escapó < o >');
if (!escaped2.includes('&#39;') || !escaped2.includes('&#96;')) throw new Error('esc() no escapó comilla simple o backtick');
vm.runInContext('procesos = [{ radicado: ' + JSON.stringify(xss1) + ', despacho: ' + JSON.stringify(xss2) + ', clase: "Civil", partes: ' + JSON.stringify(xss1) + ', actuacion: ' + JSON.stringify(xss2) + ', activo: true }]; renderProcesos();', ctx);
const listHtml = makeEl('processList').innerHTML;
if (listHtml.includes('<img src=x') || listHtml.includes("');alert(1);//")) throw new Error('XSS sin escapar en renderProcesos');
vm.runInContext('appendMessage("user", ' + JSON.stringify(xss1) + ', ' + JSON.stringify(xss2) + ');', ctx);
const chatChildren = makeEl('chatFeed').children;
const msgHtml = chatChildren[chatChildren.length - 1].innerHTML;
if (msgHtml.includes('<img src=x') || msgHtml.includes("');alert(1);//")) throw new Error('XSS sin escapar en appendMessage');
console.log('OK_UI_XSS');
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        rutas = []
        for i, codigo in enumerate(scripts):
            ruta = Path(tmpdir) / f"script_{i}.js"
            ruta.write_text(codigo, encoding="utf-8")
            rutas.append(str(ruta))
        harness_path = Path(tmpdir) / "harness.js"
        harness_path.write_text(harness, encoding="utf-8")
        proc = subprocess.run([node, str(harness_path), *rutas], capture_output=True, text=True, timeout=20)
        assert proc.returncode == 0, f"Fallo en ejecución real JS: {proc.stderr or proc.stdout}"
        assert "OK_UI_XSS" in proc.stdout


def test_persistencia_sin_open_sin_cierre_ni_tmp_fijos():
    debate_src = (ROOT / "debate_documento.py").read_text(encoding="utf-8")
    assert "json.loads(open(" not in debate_src

    companero_src = (ROOT / "companero_pantalla.py").read_text(encoding="utf-8")
    assert 'RUTA_COLA_GLOBO + ".tmp"' not in companero_src
    assert "tempfile.mkstemp(" in companero_src
    assert "os.fsync(" in companero_src

    copiloto_src = (ROOT / "copiloto_audiencia.py").read_text(encoding="utf-8")
    assert '".consulta_externa.tmp"' not in copiloto_src
    assert "tempfile.mkstemp(" in copiloto_src
    assert "os.fsync(" in copiloto_src


def test_cuatro_modulos_crean_bak_ante_json_truncado(tmp_path, monkeypatch):
    import copiloto_audiencia as ca
    import debate_documento as dd
    import temperatura as temp_mod
    import ui_dialogos as ud

    # 1. debate_documento.cargar()
    f_deb = tmp_path / "ultimo_debate.json"
    f_deb.write_text('{"tema": "incompleto', encoding="utf-8")
    monkeypatch.setattr(dd, "RUTA_MEMORIA", str(f_deb))
    res_deb = dd.cargar()
    assert isinstance(res_deb, dict) and res_deb["rondas"] == []
    assert len(list(tmp_path.glob("ultimo_debate.json.corrupt.*.bak"))) == 1

    # 2. copiloto_audiencia._cargar_estado()
    f_cop = tmp_path / "estado_copiloto.json"
    f_cop.write_text('{"activo":', encoding="utf-8")
    monkeypatch.setattr(ca, "RUTA_ESTADO", str(f_cop))
    res_cop = ca._cargar_estado()
    assert res_cop == {"activo": False, "especialidad": "juridico", "intervenciones": []}
    assert len(list(tmp_path.glob("estado_copiloto.json.corrupt.*.bak"))) == 1

    # 3. ui_dialogos.py: método _load_history de class ModernAvatarWindow (antes del alias L1452)
    import ast
    f_hist = tmp_path / "historial_chat.json"
    f_hist.write_text('[{"role": "user"', encoding="utf-8")
    tree_ud = ast.parse((ROOT / "ui_dialogos.py").read_text(encoding="utf-8"))
    load_hist_fn = None
    for node in tree_ud.body:
        if isinstance(node, ast.ClassDef) and node.name == "ModernAvatarWindow":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "_load_history":
                    mod = ast.Module(body=[item], type_ignores=[])
                    ns = {"persistencia_json": ud.persistencia_json}
                    exec(compile(mod, str(ROOT / "ui_dialogos.py"), "exec"), ns)
                    load_hist_fn = ns["_load_history"]
                    break
    assert load_hist_fn is not None, "No se encontró _load_history en class ModernAvatarWindow"
    dummy_win = type("DummyWin", (), {"history_path": str(f_hist)})()
    res_hist = load_hist_fn(dummy_win)
    assert res_hist == []
    assert len(list(tmp_path.glob("historial_chat.json.corrupt.*.bak"))) == 1

    # 4. temperatura._valores()
    f_temp = tmp_path / "config_temperatura.json"
    f_temp.write_text('{"rigurosa":', encoding="utf-8")
    f_ui = tmp_path / "config_ui_editorial.json"
    f_ui.write_text('{"temperatura":', encoding="utf-8")
    monkeypatch.setattr(temp_mod, "BASE", str(tmp_path))
    monkeypatch.setattr(temp_mod, "RUTA", str(f_temp))
    res_temp = temp_mod._valores()
    assert res_temp == dict(temp_mod.POR_DEFECTO)
    assert len(list(tmp_path.glob("config_temperatura.json.corrupt.*.bak"))) == 1
    assert len(list(tmp_path.glob("config_ui_editorial.json.corrupt.*.bak"))) == 1
    assert not list(tmp_path.glob("*.tmp"))
