"""Pruebas de estabilizacion: aislamiento entre radicados, semaforo UI y sonido de cierre."""

import inspect
import json
import os
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import gestion_radicados
import revisar_rama
import ui_html


def _rad_ficticio(cod_desp, consec):
    """Genera un radicado sintetico de 23 digitos."""
    return f"990014003{cod_desp:03d}2026{consec:05d}00"


def _extraer_script_principal_html():
    html = (RAIZ / "gemma_ui.html").read_text(encoding="utf-8")
    bloques = [
        m.group(1)
        for m in re.finditer(r"<script(?:\s[^>]*)?>([\s\S]*?)</script>", html, flags=re.I)
        if "function kpiRender()" in m.group(1)
    ]
    assert bloques, "No se encontro el bloque script principal en gemma_ui.html"
    return bloques[0]


def test_contrato_async_tok_y_rad_esperado_en_revisar_rama():
    src = inspect.getsource(revisar_rama.consultar_todos)
    assert src.count('st["async_tok"] = int(st.get("async_tok", 0) or 0) + 1') >= 2
    assert "rad_esperado" in src
    assert 'fase_actual(st) != "corto"' in src
    assert "puente_async.terminado.emit(sid, tok_async, rad_esperado, r)" in src
    assert "class _PuenteCortoAsync(QObject):\n    terminado = Signal(int, int, str, object)" in (
        RAIZ / "revisar_rama.py"
    ).read_text(encoding="utf-8")


def test_race_condition_callback_tardio_descartado_y_radicado_b_limpio(tmp_path, monkeypatch):
    rad_a = _rad_ficticio(7, 111)
    rad_b = _rad_ficticio(9, 222)
    proc_a = {
        "radicado": rad_a,
        "nombre": "Proceso Sintetico Alfa",
        "despacho": "Juzgado 007 Civil Municipal Sintetico",
        "activo": True,
    }
    proc_b = {
        "radicado": rad_b,
        "nombre": "Proceso Sintetico Beta",
        "despacho": "Juzgado 009 Civil Municipal Sintetico",
        "activo": True,
    }

    ruta_db = tmp_path / "radicados.json"
    gestion_radicados.guardar_db({"procesos": [dict(proc_a), dict(proc_b)]}, ruta=str(ruta_db))

    # Simula un slot reutilizado A -> B con callback tardio de A
    st = {
        "slot_id": 0,
        "activo": True,
        "proc": dict(proc_a),
        "async_tok": 1,
        "fases_plan": ["corto"],
        "fase_pos": 0,
        "fases_verificadas": [],
        "confirmados": [],
        "posibles": [],
    }
    tok_viejo = st["async_tok"]
    rad_esperado_a = proc_a["radicado"]

    # Al cerrar A y cambiar a B se invalida async_tok y se actualiza proc/fase
    st["async_tok"] += 1  # cerrar_proceso
    st["async_tok"] += 1  # iniciar_radicado
    st["proc"] = dict(proc_b)

    def _callback_guard(slot_st, tok_async, rad_esp, fase_esperada="corto"):
        if not slot_st.get("activo") or slot_st.get("proc") is None:
            return False
        rad_actual = str(slot_st["proc"].get("radicado") or "").strip()
        fase_act = slot_st["fases_plan"][slot_st["fase_pos"]]
        return not (
            slot_st.get("async_tok") != tok_async
            or str(rad_esp or "").strip() != rad_actual
            or fase_act != fase_esperada
        )

    assert _callback_guard(st, tok_viejo, rad_esperado_a) is False
    assert _callback_guard(st, st["async_tok"], rad_esperado_a) is False
    st["fases_plan"] = ["largo"]
    assert _callback_guard(st, st["async_tok"], rad_b) is False
    st["fases_plan"] = ["corto"]
    assert _callback_guard(st, st["async_tok"], rad_b) is True

    # Verifica que aplicar_resultados_a_radicados tampoco persista items de despacho 007 en B (009)
    resultados = {
        rad_b: {
            "estado": "ok_con_resultados",
            "detalle": "Verificado",
            "fases_verificadas": ["corto"],
            "items": [
                {
                    "titulo": "Auto Ajeno Despacho 007",
                    "texto": "Publicacion de otro juzgado",
                    "fecha_iso": "2026-12-20",
                    "despacho": "Juzgado 007 Civil Municipal Sintetico 990014003007",
                    "radicado": rad_a,
                    "origen": "estado_despacho",
                }
            ],
            "posibles": [],
        }
    }
    monkeypatch.setattr(revisar_rama, "guardar_resultados_locales", lambda *a, **k: None, raising=False)
    revisar_rama.aplicar_resultados_a_radicados(
        resultados,
        hoy="2026-12-26",
        hora="2026-12-26 09:00:00",
        ruta=str(ruta_db),
    )
    db_final = gestion_radicados.cargar_db(ruta=str(ruta_db))
    p_b = next(p for p in db_final["procesos"] if p["radicado"] == rad_b)
    assert p_b.get("historial_portal", []) == []
    assert p_b.get("novedades", []) == []
    assert p_b.get("ultimas_publicaciones_visibles", []) == []


def test_validar_despacho_en_corto_incluso_con_es_despacho_exacto(monkeypatch):
    rad_b = _rad_ficticio(9, 222)
    proc_b = {
        "radicado": rad_b,
        "nombre": "Proceso Sintetico Beta",
        "despacho": "Juzgado 009 Civil Municipal Sintetico",
    }
    monkeypatch.setattr(
        revisar_rama,
        "resolver_filtros_inicio",
        lambda *a, **k: {
            "soportado": True,
            "cods_despacho": [rad_b[:12]],
            "id_depto": rad_b[:2],
            "id_muni": rad_b[:5],
            "id_entidad": rad_b[5:7],
            "id_esp": rad_b[7:9],
            "es_despacho_exacto": True,
        },
    )
    urls_pedidas = []
    monkeypatch.setattr(
        revisar_rama,
        "_http_get_bytes",
        lambda opener, url, *a, **k: (
            urls_pedidas.append(url)
            or b"<html><body>PublicacionesEfectosProcesalesPortletV2_INSTANCE_test</body></html>"
        ),
    )
    monkeypatch.setattr(revisar_rama, "_detectar_portlet_inicio", lambda *a, **k: "p_test")
    monkeypatch.setattr(
        revisar_rama,
        "_parsear_tarjetas_inicio",
        lambda *a, **k: [
            {
                "fecha": "2026-12-20",
                "despacho": "Juzgado 007 Civil Municipal Sintetico 990014003007",
                "detail_url": "https://portal.test/doc_ajeno",
                "titulo": "Estado 007",
            }
        ],
    )

    res = revisar_rama.consultar_corto_portal_acotado(
        proc_b, "2026-12-01", "https://portal.test/inicio", {}
    )
    assert res["ok"] is True
    assert res["publicaciones_despacho_total"] == 0
    assert res["confirmados"] == []
    assert not any("doc_ajeno" in u for u in urls_pedidas)


def test_node_kpirender_sin_object_object_y_soundfx_done():
    js_main = _extraer_script_principal_html()
    harness = r"""
const assert = require('assert');
const vm = require('vm');
const fs = require('fs');

function makeEl(tag) {
  const attrs = {};
  const classes = new Set();
  const children = [];
  let inner = '';
  let text = '';
  return {
    tagName: (tag || 'div').toUpperCase(),
    style: { cssText: '', setProperty() {} },
    dataset: {},
    parentNode: { insertBefore() {}, appendChild() {}, removeChild() {} },
    className: '',
    type: '',
    value: '',
    textContent: '',
    children,
    set innerHTML(v) { inner = String(v); },
    get innerHTML() { return inner; },
    get firstChild() { return children[0] || null; },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k]; },
    appendChild(c) { children.push(c); return c; },
    removeChild(c) { const i = children.indexOf(c); if (i >= 0) children.splice(i, 1); },
    addEventListener() {},
    closest() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
      toggle(c, on) { if (on === undefined) { if (classes.has(c)) classes.delete(c); else classes.add(c); } else if (on) classes.add(c); else classes.delete(c); }
    },
    get allText() {
      return (this.textContent || '') + ' ' + inner + ' ' + children.map(c => c.allText || '').join(' ');
    },
    get allNodes() {
      return [this].concat(...children.map(c => c.allNodes || []));
    }
  };
}

const byId = {};
function getEl(id) {
  if (!byId[id]) byId[id] = makeEl('div');
  return byId[id];
}

let oscCount = 0;
function FakeAudioContext() {
  this.state = 'running';
  this.currentTime = 0;
  this.destination = {};
  this.resume = () => {};
  this.createOscillator = () => {
    oscCount++;
    return {
      type: 'sine',
      frequency: { setValueAtTime() {}, exponentialRampToValueAtTime() {} },
      connect() {},
      start() {},
      stop() {},
    };
  };
  this.createGain = () => ({
    gain: { setValueAtTime() {}, linearRampToValueAtTime() {}, exponentialRampToValueAtTime() {} },
    connect() {},
  });
}

const storage = {};
const sandbox = {
  console,
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  JSON,
  RegExp,
  parseInt,
  setTimeout: () => 1,
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
  localStorage: {
    getItem: k => storage[k] || null,
    setItem: (k, v) => { storage[k] = String(v); },
  },
  document: {
    documentElement: makeEl('html'),
    body: makeEl('body'),
    getElementById: id => getEl(id),
    querySelector: () => makeEl('div'),
    querySelectorAll: () => [],
    createElement: tag => makeEl(tag),
    addEventListener() {},
  },
  window: null,
  tailwind: {},
  addEventListener() {},
  removeEventListener() {},
  AudioContext: FakeAudioContext,
  location: { reload() {} },
  navigator: {},
};
sandbox.window = sandbox;
vm.createContext(sandbox);

const src = fs.readFileSync(process.argv[1], 'utf8');
  const blocks = [...src.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/gi)].map(x => x[1]).filter(x => x.trim());
if (!blocks.length) throw new Error('sin bloques script');
// Ejecutar bloques previos en el mismo contexto y luego el principal exponiendo simbolos
for (let i = 0; i < blocks.length; i++) {
  const code = blocks[i];
  if (code.includes('function kpiRender()')) {
    const exposed = code.replace(
      /\}\)\(\);\s*$/,
      '\nwindow.__TEST__ = { kpiRender, kpiR, SoundFX, gemmaPy: window.gemmaPy };\n})();'
    );
    vm.runInContext(exposed, sandbox);
  } else {
    vm.runInContext(code, sandbox);
  }
}

const t = sandbox.__TEST__;
t.kpiR.alertas_terminos = [{
  radicado: '99001400300920260022200',
  proceso: 'Proceso Sintetico',
  concepto: 'Contestacion',
  fecha_vencimiento: '2026-12-25',
  semaforo_detalle: { etiqueta: 'VENCIDO', nivel: 'rojo' },
}];
t.kpiRender();
const boxTxt = getEl('actividadBox').allText;
assert(boxTxt.includes('VENCIDO'), 'Debe renderizar VENCIDO, obtenido: ' + boxTxt);
assert(!boxTxt.includes('[object Object]'), 'No debe contener [object Object]');

// SoundFX.done con snd encendido vs apagado
oscCount = 0;
t.SoundFX.set(true, 0.5);
t.SoundFX.done(false);
assert.strictEqual(oscCount, 2, 'Sin novedades debe sonar acorde de 2 notas');

oscCount = 0;
t.SoundFX.done(true);
assert.strictEqual(oscCount, 3, 'Con novedades debe sonar acorde de 3 notas');

oscCount = 0;
t.SoundFX.set(false, 0.5);
t.SoundFX.done(true);
assert.strictEqual(oscCount, 0, 'Silenciado no debe reproducir sonido');

// gemmaPy.revision_terminada conectado
oscCount = 0;
t.SoundFX.set(true, 0.5);
t.gemmaPy.revision_terminada(true);
assert.strictEqual(oscCount, 3, 'revision_terminada debe disparar SoundFX.done');

console.log('NODE_OK');
"""
    proc = subprocess.run(
        ["node", "-e", harness, str(RAIZ / "gemma_ui.html")],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    assert "NODE_OK" in proc.stdout


def test_vigilancia_fin_emite_sonido_y_no_en_cancelacion(tmp_path, monkeypatch):
    src_ui = (RAIZ / "ui_html.py").read_text(encoding="utf-8")
    assert "PlaybackRequiresUserGesture, False" in src_ui

    class _FakeProc:
        def __init__(self, stdout_str, exit_code=0):
            self._out = stdout_str.encode("utf-8")
            self._code = exit_code

        def readAllStandardOutput(self):
            return self._out

        def readAllStandardError(self):
            return b""

        def exitStatus(self):
            return ui_html.QProcess.ExitStatus.NormalExit

        def exitCode(self):
            return self._code

    def _crear_dummy(web_ok=True):
        llamadas = []
        d = types.SimpleNamespace()
        d._web_ok = web_ok
        d._vig_proc = None
        d._vig_manual = False
        d._vig_inicio_pared = None
        d._detener_watchdog_vig = lambda: None
        d._lista_procesos = lambda: []
        d._sincronizar_aviso_vigilancia = lambda info: {"mostrar": False}
        d._iniciar_reproceso_ocr = lambda **k: None
        d._notificar_escritorio_async = lambda *a, **k: None
        d._terminar_vig_proc = lambda p: None
        d._js = lambda fn, *args: llamadas.append((fn, args))
        d._notificar_sonido_revision = lambda con_nov=False: ui_html.HtmlAvatarWindow._notificar_sonido_revision(d, con_nov)
        return d, llamadas

    # Redirigir novedades_ui.json a tmp_path
    import persistencia_json
    orig_upd = persistencia_json.actualizar_json_atomico
    monkeypatch.setattr(
        persistencia_json,
        "actualizar_json_atomico",
        lambda ruta, *a, **k: orig_upd(str(tmp_path / "novedades_ui.json"), *a, **k),
    )

    # 1) Fin normal con 0 novedades
    d0, calls0 = _crear_dummy(web_ok=True)
    p0 = _FakeProc('__VIGILANCIA__' + json.dumps({"ok": True, "revisados": 2, "errores_portal": 0}))
    d0._vig_proc = p0
    ui_html.HtmlAvatarWindow._vigilancia_fin(d0, p0)
    assert ("revision_terminada", (False,)) in calls0

    # 2) Fin normal con novedades
    d1, calls1 = _crear_dummy(web_ok=True)
    p1 = _FakeProc(
        '__VIGILANCIA__' + json.dumps({"ok": True, "revisados": 2, "errores_portal": 0})
        + '\n__HALLAZGOS__' + json.dumps([{"radicado": _rad_ficticio(9, 222), "nombre": "Sintetico"}])
    )
    d1._vig_proc = p1
    ui_html.HtmlAvatarWindow._vigilancia_fin(d1, p1)
    assert ("revision_terminada", (True,)) in calls1

    # 3) Cancelacion NO emite revision_terminada
    dc, callsc = _crear_dummy(web_ok=True)
    dc._vig_proc = _FakeProc("")
    ui_html.HtmlAvatarWindow._cancelar_revision(dc)
    assert not any(fn == "revision_terminada" for fn, _ in callsc)

    # 4) Fallback beep si _web_ok es False
    beeps = []
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr(QApplication, "beep", staticmethod(lambda: beeps.append(1)))
    df, callsf = _crear_dummy(web_ok=False)
    ui_html.HtmlAvatarWindow._notificar_sonido_revision(df, False)
    assert len(beeps) == 1
    assert callsf == []
