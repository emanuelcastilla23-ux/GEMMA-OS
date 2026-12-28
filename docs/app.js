(() => {
  "use strict";

  const REPO_SLUG = "emanuelcastilla23-ux/GEMMA-OS";
  const DEFAULT_VERSION = "1.3.4";
  // Notas v1.3.4: compatibilidad reforzada en Windows (OCR con detección automática de Tesseract y respaldo PyMuPDF sin Poppler, guardado atómico tolerante a bloqueos, avisos claros cuando falta OCR en lugar de error del portal y detección automática de parches dentro de 1.3.4). Rama Judicial: consulta integrada de últimas actuaciones en CPNU, cobertura retrospectiva en vacancia judicial y actualización en vivo desde el botón Consultar.
  const GITHUB_API_HEADERS = {
    Accept: "application/vnd.github+json"
  };

  const ENGINES = [
    {
      name: "Auto",
      color: "#38BDF8",
      profile: "Enrutamiento inteligente según complejidad",
      channel: "Codex → fallback OpenCode",
      note: "Selecciona Codex como motor principal y cambia automáticamente a OpenCode si detecta límite de cuota o sesión pausada."
    },
    {
      name: "Codex",
      color: "#10B981",
      profile: "Ejecución directa CLI con lectura por stdin",
      channel: "codex exec - · sandbox configurable",
      note: "Recibe el texto extraído de documentos y el contexto procesal por entrada estándar (stdin) sin exponer rutas fuera de la sesión."
    },
    {
      name: "GitHub Copilot",
      color: "#60A5FA",
      profile: "Asistente integrado por terminal con control de herramientas",
      channel: "copilot --prompt · --deny-tool rm/sudo",
      note: "Opera con lista blanca de herramientas y bloqueo explícito de comandos destructivos en el directorio del despacho."
    },
    {
      name: "Antigravity",
      color: "#38BDF8",
      profile: "Agente multi-archivo con control --effort",
      channel: "agy -p · --effort configurable",
      note: "Admite habilidades especializadas, navegación web controlada y ajuste dinámico de esfuerzo mediante /razonamiento."
    },
    {
      name: "OpenCode",
      color: "#F59E0B",
      profile: "Respaldo autónomo y modelos abiertos en terminal",
      channel: "opencode serve · modelo configurable",
      note: "Actúa como motor dedicado o respaldo inmediato cuando otros proveedores alcanzan su límite diario."
    },
    {
      name: "Gemini",
      color: "#2DD4BF",
      profile: "Síntesis documental extensa y lectura multimodal",
      channel: "google/gemini · contexto ampliado",
      note: "Orientado a análisis comparativo de expedientes extensos, actas de audiencia y PDFs escaneados."
    },
    {
      name: "DeepSeek",
      color: "#06B6D4",
      profile: "Análisis lógico, estructuración y verificación técnica",
      channel: "opencode/deepseek · razonamiento estructurado",
      note: "Útil para contrastar fundamentos normativos, verificar coherencia interna y revisar términos procesales."
    },
    {
      name: "Claude",
      color: "#D97757",
      profile: "Motor por API (Sonnet, Opus, Haiku) con respaldo local",
      channel: "api.anthropic.com · ANTHROPIC_API_KEY en .env",
      note: "Redacción jurídica y análisis documental mediante API de Anthropic; usa Codex y OpenCode como respaldo automático."
    },
    {
      name: "Themis",
      color: "#E2C285",
      profile: "Motor oficial del asistente · Derecho colombiano",
      channel: "themis.py + themis_calculos.py · base jurídica local",
      note: "Motor oficial de GEMMA OS para derecho colombiano: consulta leyes y sentencias locales, calcula liquidaciones verificadas y cita únicamente fuentes comprobadas."
    }
  ];

  const REASONING_LEVELS = ["low", "medium", "high"];

  const ARCH_TOPICS = {
    enrutador: {
      title: "Enrutador local determinista",
      subtitle: "Clasificación previa libre de E/S que evita que un módulo secuestre el turno de otro.",
      module: "enrutador_intenciones.py",
      tag: "0 ms · sin red · 0 tokens",
      rows: [
        {
          key: "Función central",
          html: "<code>clasificar_intencion(texto)</code> → <code>interceptar_chat(texto, interceptores)</code>"
        },
        {
          key: "Mecanismo",
          html: "Normaliza tildes con Unicode NFD y evalúa jerarquía explícita: reglas y <code>/grill-me</code> antes de trámites (<code>generar_memorial</code>, <code>conciliacion</code>, <code>terminos_rama</code>, <code>vigilancia_rama</code>)."
        },
        {
          key: "Guardas reales",
          html: "<code>generar_memorial</code> exige objeto + verbo de acción (<code>_RE_ACCION</code>), y <code>_RE_EXPLICACION</code> protege preguntas informativas de conciliación para cederlas al motor general."
        }
      ],
      code: `# Pipeline en enrutador_intenciones.py
t = _normalizar(original)  # NFD + sin diacríticos
if _RE_REGLA_NUEVA.search(original): return "reglas_permanentes"
if _RE_GRILL.match(original):        return "modo_interrogatorio"
if tiene_objeto_memorial and _RE_ACCION.search(t):
    return "generar_memorial"
if tiene_clave_conciliacion and not _RE_EXPLICACION.match(t):
    return "conciliacion"`
    },
    razonamiento: {
      title: "Control dinámico de razonamiento",
      subtitle: "Ajusta la profundidad analítica por motor sin editar archivos ni reiniciar el HUD.",
      module: "motor.py · /razonamiento",
      tag: "escritura atómica · JSON local",
      rows: [
        {
          key: "Comando directo",
          html: "<code>/razonamiento low</code> · <code>/razonamiento medium</code> · <code>/razonamiento high</code>"
        },
        {
          key: "Persistencia",
          html: "<code>establecer_razonamiento(modo_motor, nivel)</code> escribe en <code>razonamiento_motores.json</code> con <code>tempfile.mkstemp</code> y reemplazo atómico."
        },
        {
          key: "Criterio jurídico",
          html: "Usa <code>low</code> para consultas rápidas de estado, <code>medium</code> para gestión diaria y <code>high</code> para recursos, subsanaciones o análisis probatorio."
        }
      ],
      code: `# Persistencia segura en motor.py
def establecer_razonamiento(modo_motor, nivel):
    sel = _modo_razonamiento(modo_motor)
    perfiles = _cargar_razonamientos()
    perfiles[sel] = nivel  # "low" | "medium" | "high"
    # Escritura atómica en razonamiento_motores.json`
    },
    stdin: {
      title: "Lectura segura de adjuntos vía stdin",
      subtitle: "Los documentos del cliente se procesan en local y pasan al motor por entrada estándar.",
      module: "adjuntos.py + motor.py",
      tag: "pipe local · sin subida pública",
      rows: [
        {
          key: "Formatos admitidos",
          html: "PDF (texto o páginas renderizadas con <code>PyMuPDF</code>), <code>.docx</code>, texto plano, imágenes y audios transcritos localmente con <code>faster-whisper</code>."
        },
        {
          key: "Flujo de seguridad",
          html: "<code>adjuntos.construir_partes()</code> extrae el contenido en memoria y <code>motor.py</code> lo entrega mediante <code>subprocess.run(cmd, input=..., text=True)</code> con <code>cmd.append(\"-\")</code>."
        },
        {
          key: "Modo solo lectura",
          html: "Cuando aplica <code>solo_lectura=True</code>, los motores ejecutan en directorio efímero con herramientas de escritura deshabilitadas."
        }
      ],
      code: `# Entrega por stdin en motor.py (_con_codex)
cmd = [_codex_bin(), "exec", "--sandbox", "read-only", "-C", carpeta, "-"]
subprocess.run(
    cmd,
    input=contexto_previo + texto_extraido_adjunto,
    capture_output=True, text=True, timeout=TIEMPO_MAX
)`
    },
    rama: {
      title: "Vigilancia y descarga en Rama Judicial",
      subtitle: "Decodifica radicados colombianos de 23 dígitos, filtra días hábiles y descarga autos PDF.",
      module: "vigilancia_rama.py + descargar_rama.py",
      tag: "23 dígitos · días hábiles CO",
      rows: [
        {
          key: "Anatomía del radicado",
          html: "<code>derivar_filtros()</code> extrae departamento (<code>rad[:2]</code>), municipio (<code>rad[:5]</code>), entidad/especialidad (<code>rad[5:9]</code>), año (<code>rad[12:16]</code>) y consecutivo."
        },
        {
          key: "Calendario judicial",
          html: "<code>terminos_rama.es_dia_habil()</code> omite fines de semana, festivos en Colombia y vacancia judicial antes de lanzar el daemon."
        },
        {
          key: "Entregables locales",
          html: "Descarga autos en <code>Descargas_Rama/</code> y exporta el consolidado <code>Publicaciones_Procesales.xlsx</code> desde <code>radicados.json</code>."
        }
      ],
      code: `# Decodificación en descargar_rama.py
rad = re.sub(r"\\D", "", str(proc.get("radicado", "")))
return {
    "depto": DEPTOS.get(rad[:2], "BOLÍVAR"),
    "cod_despacho": rad[:12], "anio": rad[12:16],
    "consecutivo": rad[16:21],
}`
    }
  };

  const INSTALL_BY_OS = {
    linux: {
      step2Title: "2. Crear entorno virtual e instalar dependencias Python",
      cmd2: "python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt",
      step3Title: "3. Iniciar el HUD dentro del entorno virtual",
      cmd3: "source venv/bin/activate && ./abrir.sh"
    },
    macos: {
      step2Title: "2. Ejecutar el instalador automático de macOS",
      cmd2: "./instalar_mac.command",
      step3Title: "3. Abrir la app creada en Aplicaciones",
      cmd3: "open \"$HOME/Applications/GEMMA OS.app\""
    },
    windows: {
      directDownload: true,
      href: "Instalar_GEMMA_OS.bat",
      label: "Descargar instalador para Windows"
    }
  };

  let state = {
    engineIndex: 0,
    reasoningIndex: 1, // medium
    lastCommand: "descarga el último auto",
    stepperTimers: []
  };

  // DOM refs
  const hudWindow = document.querySelector(".hud-window");
  const hudAura = document.getElementById("hud-aura");
  const hudStateTag = document.getElementById("hud-state-tag");
  const reasoningBtn = document.getElementById("hud-reasoning-btn");
  const reasoningVal = document.getElementById("hud-reasoning-value");
  const simulateBtn = document.getElementById("hud-simulate-btn");
  const engineCounter = document.getElementById("engine-counter");
  const slotPrev = document.getElementById("slot-prev");
  const slotActiveName = document.getElementById("slot-active-name");
  const slotNext = document.getElementById("slot-next");
  const engineBars = document.getElementById("engine-bars");
  const enginePrevBtn = document.getElementById("engine-prev");
  const engineNextBtn = document.getElementById("engine-next");
  const fichaMotor = document.getElementById("ficha-motor");
  const fichaPerfil = document.getElementById("ficha-perfil");
  const fichaCanal = document.getElementById("ficha-canal");
  const hudMsgMode = document.getElementById("hud-msg-mode");
  const hudMsgBody = document.getElementById("hud-msg-body");
  const stepperNodes = Array.from(document.querySelectorAll("#hud-stepper .stepper-node"));

  function clearStepperTimers() {
    state.stepperTimers.forEach((id) => window.clearTimeout(id));
    state.stepperTimers = [];
  }

  function runStepperSequence(onDone) {
    clearStepperTimers();
    if (hudAura) hudAura.classList.add("is-pulsing");
    if (hudStateTag) {
      hudStateTag.textContent = "PROCESANDO";
      hudStateTag.classList.remove("is-ready");
      hudStateTag.classList.add("is-busy");
    }
    stepperNodes.forEach((n) => n.classList.remove("is-active", "is-done"));
    if (stepperNodes[0]) stepperNodes[0].classList.add("is-active");

    state.stepperTimers.push(
      window.setTimeout(() => {
        if (stepperNodes[0]) {
          stepperNodes[0].classList.remove("is-active");
          stepperNodes[0].classList.add("is-done");
        }
        if (stepperNodes[1]) stepperNodes[1].classList.add("is-active");
      }, 280)
    );

    state.stepperTimers.push(
      window.setTimeout(() => {
        if (stepperNodes[1]) {
          stepperNodes[1].classList.remove("is-active");
          stepperNodes[1].classList.add("is-done");
        }
        if (stepperNodes[2]) stepperNodes[2].classList.add("is-active");
      }, 620)
    );

    state.stepperTimers.push(
      window.setTimeout(() => {
        if (stepperNodes[2]) {
          stepperNodes[2].classList.remove("is-active");
          stepperNodes[2].classList.add("is-done");
        }
        if (hudAura) hudAura.classList.remove("is-pulsing");
        if (hudStateTag) {
          hudStateTag.textContent = "COMPLETADO";
          hudStateTag.classList.remove("is-busy");
          hudStateTag.classList.add("is-ready");
        }
        if (typeof onDone === "function") onDone();
      }, 940)
    );
  }

  function renderEngineBars() {
    if (!engineBars) return;
    engineBars.innerHTML = "";
    ENGINES.forEach((eng, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "engine-bar-btn" + (idx === state.engineIndex ? " is-active" : "");
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-selected", String(idx === state.engineIndex));
      btn.setAttribute("aria-label", `Seleccionar motor ${eng.name}`);
      btn.addEventListener("click", () => selectEngine(idx));
      engineBars.appendChild(btn);
    });
  }

  function updateHudView() {
    const n = ENGINES.length;
    const active = ENGINES[state.engineIndex];
    const prev = ENGINES[(state.engineIndex - 1 + n) % n];
    const next = ENGINES[(state.engineIndex + 1) % n];
    const effort = REASONING_LEVELS[state.reasoningIndex];

    if (hudWindow) {
      hudWindow.style.setProperty("--engine-color", active.color);
    }
    if (engineCounter) {
      engineCounter.textContent = `${String(state.engineIndex + 1).padStart(2, "0")} / ${String(n).padStart(2, "0")}`;
    }
    if (slotPrev) slotPrev.textContent = prev.name;
    if (slotActiveName) slotActiveName.textContent = active.name;
    if (slotNext) slotNext.textContent = next.name;
    if (fichaMotor) fichaMotor.textContent = active.name;
    if (fichaPerfil) fichaPerfil.textContent = active.profile;
    if (fichaCanal) fichaCanal.textContent = `${effort} · ${active.channel}`;
    if (reasoningVal) reasoningVal.textContent = effort;
    if (hudMsgMode) hudMsgMode.textContent = `motor: ${active.name.toLowerCase()} · esfuerzo ${effort}`;
    if (hudMsgBody) hudMsgBody.textContent = active.note;

    renderEngineBars();
  }

  function selectEngine(idx) {
    const n = ENGINES.length;
    state.engineIndex = ((idx % n) + n) % n;
    updateHudView();
    executeConsole(state.lastCommand);
  }

  function cycleReasoning(explicitLevel, skipConsoleSync) {
    if (explicitLevel && REASONING_LEVELS.includes(explicitLevel)) {
      state.reasoningIndex = REASONING_LEVELS.indexOf(explicitLevel);
    } else {
      state.reasoningIndex = (state.reasoningIndex + 1) % REASONING_LEVELS.length;
    }
    updateHudView();
    if (!skipConsoleSync) {
      executeConsole(state.lastCommand);
    }
  }

  if (enginePrevBtn) {
    enginePrevBtn.addEventListener("click", () => selectEngine(state.engineIndex - 1));
  }
  if (engineNextBtn) {
    engineNextBtn.addEventListener("click", () => selectEngine(state.engineIndex + 1));
  }
  if (slotPrev) {
    slotPrev.addEventListener("click", () => selectEngine(state.engineIndex - 1));
  }
  if (slotNext) {
    slotNext.addEventListener("click", () => selectEngine(state.engineIndex + 1));
  }
  if (reasoningBtn) {
    reasoningBtn.addEventListener("click", () => cycleReasoning());
  }
  if (simulateBtn) {
    simulateBtn.addEventListener("click", () => {
      const active = ENGINES[state.engineIndex];
      const effort = REASONING_LEVELS[state.reasoningIndex];
      if (hudMsgBody) {
        hudMsgBody.textContent = `Ejecutando turno de prueba en ${active.name} (esfuerzo ${effort})...`;
      }
      runStepperSequence(() => {
        if (hudMsgBody) {
          hudMsgBody.textContent = `Turno completado en ${active.name} [${effort}]: contexto judicial verificado localmente y respuesta lista sin exponer claves.`;
        }
      });
    });
  }

  const carouselEl = document.querySelector(".engine-carousel");
  if (carouselEl) {
    carouselEl.addEventListener("keydown", (event) => {
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        selectEngine(state.engineIndex - 1);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        selectEngine(state.engineIndex + 1);
      }
    });
  }

  // Architecture tabs
  const archTabs = Array.from(document.querySelectorAll(".pipeline-node"));
  const dossierTitle = document.getElementById("dossier-title");
  const dossierSubtitle = document.getElementById("dossier-subtitle");
  const dossierModule = document.getElementById("dossier-module");
  const dossierSpecs = document.getElementById("dossier-specs");
  const dossierTag = document.getElementById("dossier-tag");
  const dossierCode = document.getElementById("dossier-code");

  function renderArchTopic(key) {
    const topic = ARCH_TOPICS[key];
    if (!topic) return;

    archTabs.forEach((tab) => {
      const active = tab.dataset.arch === key;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", String(active));
    });

    if (dossierTitle) dossierTitle.textContent = topic.title;
    if (dossierSubtitle) dossierSubtitle.textContent = topic.subtitle;
    if (dossierModule) dossierModule.textContent = topic.module;
    if (dossierTag) dossierTag.textContent = topic.tag;
    if (dossierSpecs) {
      dossierSpecs.innerHTML = topic.rows
        .map(
          (row) =>
            `<div class="dossier-row"><span class="dossier-key">${row.key}</span><span class="dossier-val">${row.html}</span></div>`
        )
        .join("");
    }
    if (dossierCode) {
      const codeEl = document.createElement("code");
      codeEl.textContent = topic.code;
      dossierCode.innerHTML = "";
      dossierCode.appendChild(codeEl);
    }
  }

  archTabs.forEach((tab) => {
    tab.addEventListener("click", () => renderArchTopic(tab.dataset.arch));
  });

  // Live Console: faithful JS port of enrutador_intenciones.py + slash commands
  const presetBtns = Array.from(document.querySelectorAll("#preset-commands .prompt-chip"));
  const consoleForm = document.getElementById("console-form");
  const consoleInput = document.getElementById("console-custom-input");
  const traceClassifier = document.getElementById("trace-classifier");
  const traceModule = document.getElementById("trace-module");
  const traceEngine = document.getElementById("trace-engine");
  const traceStorage = document.getElementById("trace-storage");
  const consoleEcho = document.getElementById("console-echo");
  const consoleOutput = document.getElementById("console-output");
  const consoleLatency = document.getElementById("console-latency");

  function normalizeText(text) {
    return (text || "")
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function routeCommand(rawText) {
    const original = (rawText || "").trim();
    const norm = normalizeText(original);
    const activeEngine = ENGINES[state.engineIndex].name;

    if (!norm) {
      return {
        classifier: "entrada_vacia",
        module: "ui_editorial/ventana.py",
        storage: "sin cambios locales",
        latency: "0 ms",
        output: "Escribe un comando o selecciona uno de los ejemplos de la izquierda para inspeccionar el enrutamiento."
      };
    }

    // 1. Slash command /razonamiento
    if (norm === "/razonamiento" || norm.startsWith("/razonamiento ")) {
      const args = original.split(/\s+/);
      if (args.length > 2 || (args.length === 2 && !REASONING_LEVELS.includes(args[1].toLowerCase()))) {
        return {
          classifier: "control_slash (/razonamiento)",
          module: "ui_editorial/ventana.py → motor.py",
          storage: "razonamiento_motores.json (sin cambios)",
          latency: "1 ms · local",
          output: `Uso: /razonamiento [low|medium|high]\nNivel no reconocido: "${args[1] || ""}".`
        };
      }
      if (args.length === 1) {
        const currentEffort = REASONING_LEVELS[state.reasoningIndex];
        return {
          classifier: "control_slash (/razonamiento)",
          module: "motor.obtener_razonamiento()",
          storage: "razonamiento_motores.json (lectura)",
          latency: "1 ms · local",
          output: `${activeEngine}: nivel actual "${currentEffort}".\nUso: /razonamiento [low|medium|high]`
        };
      }
      const nextLevel = args[1].toLowerCase();
      cycleReasoning(nextLevel, true);
      return {
        classifier: "control_slash (/razonamiento)",
        module: "motor.establecer_razonamiento()",
        storage: "razonamiento_motores.json (escritura atómica)",
        latency: "2 ms · local",
        output: `[DEMO] Razonamiento "${nextLevel}" guardado para ${activeEngine}.\nSincronizado con el HUD superior → esfuerzo activo: ${nextLevel}.`
      };
    }

    // 2. Download last auto
    if (/(descarga|descargame|bajame|bajar).*(auto|providencia|ultimo)/.test(norm)) {
      return {
        classifier: "interceptor_descarga_rama",
        module: "descargar_rama.py",
        storage: "radicados.json → Descargas_Rama/",
        latency: "enrutado · sin LLM",
        output:
          `[DEMO] Consulta derivada desde radicado de 23 dígitos en radicados.json:\n` +
          `• Portal: publicacionesprocesales.ramajudicial.gov.co\n` +
          `• Filtros: depto=BOLÍVAR · muni=CARTAGENA · desp=130013110007\n` +
          `• Acción: descarga automática del último auto en PDF hacia ~/Documentos/Asistente/Descargas_Rama/`
      };
    }

    // 3. Register radicado (gestion_radicados.py)
    const digitsOnly = original.replace(/[\s-]+/g, "");
    const radMatch = digitsOnly.match(/(\d{23})/);
    if (/\b(agrega|registra|anade|guarda)\b/.test(norm) && (norm.includes("radicado") || radMatch)) {
      if (!radMatch) {
        return {
          classifier: "gestion_radicados",
          module: "gestion_radicados.py",
          storage: "radicados.json (validación)",
          latency: "1 ms · sin LLM",
          output:
            "Para registrar el expediente necesito el número de radicado completo de 23 dígitos.\n" +
            "Ejemplo: «agrega el radicado 11001310300120260000100 de Ejemplo Demandante en el Juzgado 007 de Familia de Cartagena»."
        };
      }
      const rad = radMatch[1];
      const anio = rad.slice(12, 16);
      const consec = rad.slice(16, 21);
      return {
        classifier: "gestion_radicados",
        module: "gestion_radicados.registrar_proceso()",
        storage: "radicados.json (solo local, .gitignore)",
        latency: "2 ms · sin LLM",
        output:
          `[DEMO] Expediente extraído y listo para guardar en radicados.json:\n` +
          `• Radicado (23 dígitos): ${rad}\n` +
          `• Código despacho:       ${rad.slice(0, 12)} · Año ${anio} · Consecutivo ${consec}\n` +
          `• Estado en Git:         Ignorado localmente (nunca se sube al repositorio)`
      };
    }

    // 4. enrutador_intenciones.py exact categories
    if (/\b(?:regla permanente|guarda esta regla|nueva regla|recuerda como regla)\s*[:：]/.test(norm) ||
        /\b(?:mis reglas|ver reglas|listar reglas|que reglas tienes|(?:eliminar|borrar|desactivar) regla \d+)\b/.test(norm)) {
      return {
        classifier: "enrutador_intenciones → reglas_permanentes",
        module: "reglas_permanentes.py",
        storage: "reglas_permanentes.json (solo local)",
        latency: "1 ms · determinista",
        output:
          "[DEMO] Comando de reglas permanentes interceptado.\n" +
          "Las reglas del despacho se inyectan desde reglas_permanentes.json (archivo excluido en .gitignore)."
      };
    }

    if (/^\s*(?:\/grill-me\b|grill\s*:|interrogame\s*:)/.test(norm)) {
      return {
        classifier: "enrutador_intenciones → modo_interrogatorio",
        module: "modo_interrogatorio.py",
        storage: "sesión activa (sin modificar radicados)",
        latency: "1 ms · determinista",
        output:
          "[DEMO] Modo Grill-Me activado.\n" +
          "GEMMA OS iniciará una entrevista estructurada paso a paso para despejar hechos, pretensiones y riesgos antes de redactar."
      };
    }

    const memorialObjects = ["memorial", "impulso procesal", "pronto despacho", "demanda", "recurso", "contestacion", "sustitucion de poder"];
    const actionRegex = /\b(redact\w*|elabor\w*|gener\w*|cre\w*|prepar\w*|haz\w*|escrib\w*|present\w*|formul\w*|solicit\w*|necesit\w*|quier\w*|radic\w*)\b/;
    const explanationRegex = /^(?:¿?\s*)?(?:que es|que significa|como funciona|explicame|dime que es|por que)\b/;

    if (memorialObjects.some((obj) => norm.includes(obj)) && actionRegex.test(norm)) {
      return {
        classifier: "enrutador_intenciones → generar_memorial",
        module: "generar_memorial.py",
        storage: "plantilla_usb.docx → ~/Documentos/Asistente/Memoriales/",
        latency: "2 ms · determinista",
        output:
          `[DEMO] Intención clasificada como "generar_memorial".\n` +
          `• Toma datos del expediente en radicados.json${radMatch ? ` (${radMatch[1]})` : ""}\n` +
          `• Aplica plantilla institucional (plantilla_usb.docx)\n` +
          `• Genera documento .docx local listo para firma.`
      };
    }

    const conciliacionKeys = [
      "acta de conciliacion", "acta conciliacion", "audiencia de conciliacion",
      "audiencia conciliacion", "conciliacion extrajudicial", "convocante", "convocado"
    ];
    if (conciliacionKeys.some((k) => norm.includes(k)) && !/\b(?:memorial|impulso procesal)\b/.test(norm)) {
      if ((actionRegex.test(norm) || norm.includes("convocante") || norm.includes("convocado")) && !explanationRegex.test(norm)) {
        return {
          classifier: "enrutador_intenciones → conciliacion",
          module: "conciliacion.py",
          storage: "documentos locales (sin LLM general)",
          latency: "2 ms · determinista",
          output:
            "[DEMO] Intención clasificada como \"conciliacion\".\n" +
            "• Procesa acta o constancia con convocante y convocado\n" +
            "• Guarda el borrador en la carpeta local del consultorio."
        };
      }
    }

    const termKeys = ["termino procesal", "terminos procesales", "computo de termino", "calculo de termino", "control de terminos", "vencimiento", "dias habiles", "terminos"];
    if (termKeys.some((k) => norm.includes(k))) {
      return {
        classifier: "enrutador_intenciones → terminos_rama",
        module: "terminos_rama.py",
        storage: "terminos.json + calendario festivos CO",
        latency: "2 ms · determinista",
        output:
          "[DEMO] Cómputo de términos procesales (Colombia):\n" +
          "• Descuenta sábados, domingos, festivos nacionales y vacancia judicial\n" +
          "• Registra alertas de vencimiento en terminos.json (local, ignorado por Git)."
      };
    }

    const watchKeys = ["estado de los procesos", "estado de mis procesos", "mis procesos", "novedades", "publicaciones procesales", "rama judicial"];
    if (watchKeys.some((k) => norm.includes(k))) {
      return {
        classifier: "enrutador_intenciones → vigilancia_rama",
        module: "vigilancia_rama.py",
        storage: "radicados.json → Publicaciones_Procesales.xlsx",
        latency: "2 ms · determinista",
        output:
          "[DEMO] Verificación de publicaciones procesales activada.\n" +
          "• Consulta los procesos registrados en radicados.json\n" +
          "• Exporta reporte actualizado a Publicaciones_Procesales.xlsx."
      };
    }

    if (/(adjunto|pdf|docx|archivo|imagen)/.test(norm)) {
      return {
        classifier: `pipeline_adjuntos → ${activeEngine}`,
        module: "adjuntos.py + motor.py (stdin)",
        storage: "flujo stdin efímero (sin persistencia remota)",
        latency: `motor ${activeEngine} · ${REASONING_LEVELS[state.reasoningIndex]}`,
        output:
          `[DEMO] Flujo seguro de adjuntos activado:\n` +
          `1. adjuntos.construir_partes() extrae texto/páginas localmente con PyMuPDF.\n` +
          `2. motor.py envía el contenido vía stdin a ${activeEngine} (esfuerzo ${REASONING_LEVELS[state.reasoningIndex]}).\n` +
          `3. Sin almacenar archivos del cliente en repositorios ni chats web.`
      };
    }

    return {
      classifier: `motor_general (clasificar_intencion → None)`,
      module: `motor.ejecutar() → ${activeEngine}`,
      storage: "historial_chat.json (local, .gitignore)",
      latency: `motor ${activeEngine} · ${REASONING_LEVELS[state.reasoningIndex]}`,
      output:
        `[DEMO] Ningún interceptor determinista reclamó el turno.\n` +
        `La consulta se despacha al motor activo (${activeEngine}, esfuerzo ${REASONING_LEVELS[state.reasoningIndex]}) con contexto de reglas_permanentes.json y memoria local.`
    };
  }

  function executeConsole(cmdText, animateStepper = false) {
    state.lastCommand = cmdText;
    const result = routeCommand(cmdText);
    const activeEngine = ENGINES[state.engineIndex].name;
    const effort = REASONING_LEVELS[state.reasoningIndex];

    if (consoleEcho) consoleEcho.textContent = (cmdText || "").trim() || "(vacío)";
    if (traceClassifier) traceClassifier.textContent = result.classifier;
    if (traceModule) traceModule.textContent = result.module;
    if (traceEngine) traceEngine.textContent = `${activeEngine} · ${effort}`;
    if (traceStorage) traceStorage.textContent = result.storage;
    if (consoleLatency) consoleLatency.textContent = result.latency;
    if (consoleOutput) consoleOutput.textContent = result.output;

    presetBtns.forEach((btn) => {
      btn.classList.toggle("is-selected", btn.dataset.cmd === cmdText);
    });

    if (animateStepper) {
      runStepperSequence();
    }
  }

  presetBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const cmd = btn.dataset.cmd || "";
      if (consoleInput) consoleInput.value = cmd;
      executeConsole(cmd, true);
    });
  });

  if (consoleForm) {
    consoleForm.addEventListener("submit", (event) => {
      event.preventDefault();
      executeConsole(consoleInput ? consoleInput.value : "", true);
    });
  }

  // OS Install Tabs
  const osTabs = Array.from(document.querySelectorAll(".os-tab"));
  const installStep2Title = document.getElementById("install-step-2-title");
  const installCmd2 = document.getElementById("install-cmd-2");
  const installCopy2 = document.getElementById("install-copy-2");
  const installStep3Title = document.getElementById("install-step-3-title");
  const installCmd3 = document.getElementById("install-cmd-3");
  const installCopy3 = document.getElementById("install-copy-3");

  const installSteps = document.getElementById("install-steps");
  const installWindowsDirect = document.getElementById("install-windows-direct");

  function selectOS(osKey) {
    const data = INSTALL_BY_OS[osKey];
    if (!data) return;

    osTabs.forEach((tab) => {
      const active = tab.dataset.os === osKey;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", String(active));
    });

    if (data.directDownload) {
      if (installSteps) installSteps.hidden = true;
      if (installWindowsDirect) installWindowsDirect.hidden = false;
      return;
    }

    if (installSteps) installSteps.hidden = false;
    if (installWindowsDirect) installWindowsDirect.hidden = true;

    if (installStep2Title) installStep2Title.textContent = data.step2Title;
    if (installCmd2) installCmd2.textContent = data.cmd2;
    if (installCopy2) installCopy2.dataset.copy = data.cmd2;
    if (installStep3Title) installStep3Title.textContent = data.step3Title;
    if (installCmd3) installCmd3.textContent = data.cmd3;
    if (installCopy3) installCopy3.dataset.copy = data.cmd3;
  }

  osTabs.forEach((tab) => {
    tab.addEventListener("click", () => selectOS(tab.dataset.os));
  });

  // Copy buttons
  document.querySelectorAll(".copy-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const text = btn.dataset.copy || "";
      if (!text) return;
      try {
        await navigator.clipboard.writeText(text);
        const orig = btn.textContent;
        btn.textContent = "Copiado";
        btn.classList.add("is-copied");
        window.setTimeout(() => {
          btn.textContent = orig;
          btn.classList.remove("is-copied");
        }, 1600);
      } catch (_err) {
        btn.textContent = "Selecciona el texto";
        window.setTimeout(() => {
          btn.textContent = "Copiar";
        }, 1600);
      }
    });
  });

  // Dynamic Version & Release Resolution
  const officialPill = document.getElementById("official-pill");
  const officialVersionText = document.getElementById("official-version-text");
  const releaseLink = document.getElementById("release-link");
  const heroDownloadBtn = document.getElementById("hero-download-btn");
  const footerBrandVersion = document.getElementById("footer-brand-version");

  function cleanVersion(raw) {
    if (typeof raw !== "string") return "";
    const trimmed = raw.trim().replace(/^v+/i, "");
    return /^\d+\.\d+(?:\.\d+)?(?:[-+][\w.-]+)?$/.test(trimmed) ? trimmed : "";
  }

  function compareVersions(a, b) {
    const ca = cleanVersion(a);
    const cb = cleanVersion(b);
    if (!ca && !cb) return 0;
    if (!ca) return -1;
    if (!cb) return 1;
    const [coreA, preA] = ca.split(/[-+]/, 2);
    const [coreB, preB] = cb.split(/[-+]/, 2);
    const partsA = coreA.split(".").map((n) => parseInt(n, 10) || 0);
    const partsB = coreB.split(".").map((n) => parseInt(n, 10) || 0);
    const len = Math.max(partsA.length, partsB.length);
    for (let i = 0; i < len; i += 1) {
      const diff = (partsA[i] || 0) - (partsB[i] || 0);
      if (diff !== 0) return diff > 0 ? 1 : -1;
    }
    if (!preA && preB) return 1;
    if (preA && !preB) return -1;
    return ca.localeCompare(cb);
  }

  function applyVersion(version) {
    const clean = cleanVersion(version) || DEFAULT_VERSION;
    const pillLabel = `v${clean} · OFICIAL`;
    const footerLabel = `GEMMA OS · v${clean}`;
    const pageTitle = `GEMMA OS v${clean} · Asistente Jurídico Local Multi-Motor`;

    if (officialVersionText && officialVersionText.textContent !== pillLabel) {
      officialVersionText.textContent = pillLabel;
    }
    if (officialPill) {
      officialPill.setAttribute("aria-label", `Versión oficial ${clean}`);
    }
    if (footerBrandVersion && footerBrandVersion.textContent !== footerLabel) {
      footerBrandVersion.textContent = footerLabel;
    }
    if (document.title !== pageTitle) {
      document.title = pageTitle;
    }
  }

  function applyReleaseMetadata(release, cleanVer) {
    if (!release || typeof release !== "object") return;
    const assets = Array.isArray(release.assets) ? release.assets : [];
    const zipAsset = assets.find(
      (asset) =>
        asset &&
        typeof asset.name === "string" &&
        asset.name.toLowerCase().endsWith(".zip") &&
        typeof asset.browser_download_url === "string"
    );
    const hasNotes = typeof release.body === "string" && release.body.trim().length > 0;
    const releaseUrl = typeof release.html_url === "string" ? release.html_url : "";

    if (zipAsset && heroDownloadBtn) {
      heroDownloadBtn.href = zipAsset.browser_download_url;
    }

    if (!releaseLink) return;
    if (zipAsset && releaseUrl && hasNotes) {
      releaseLink.href = releaseUrl;
      releaseLink.textContent = `Notas v${cleanVer} ↗`;
      releaseLink.title = `Ver notas del release v${cleanVer}`;
      releaseLink.removeAttribute("download");
      releaseLink.hidden = false;
    } else if (zipAsset) {
      releaseLink.href = zipAsset.browser_download_url;
      releaseLink.textContent = `Release .zip · v${cleanVer}`;
      releaseLink.title = `Descargar paquete oficial v${cleanVer} (.zip)`;
      releaseLink.setAttribute("download", "");
      releaseLink.hidden = false;
    } else if (releaseUrl) {
      releaseLink.href = releaseUrl;
      releaseLink.textContent = hasNotes ? `Notas v${cleanVer} ↗` : `Release v${cleanVer} ↗`;
      releaseLink.title = `Ver release v${cleanVer} en GitHub`;
      releaseLink.removeAttribute("download");
      releaseLink.hidden = false;
    }
  }

  async function fetchWithTimeout(url, options = {}, timeoutMs = 5000) {
    if (typeof AbortController !== "function") {
      return fetch(url, options);
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(url, { ...options, signal: controller.signal });
    } finally {
      window.clearTimeout(timer);
    }
  }

  async function syncDynamicVersion() {
    let bestVer = DEFAULT_VERSION;

    try {
      const localRes = await fetchWithTimeout(
        `./version.json?v=${Date.now()}`,
        { cache: "no-store" },
        3000
      );
      if (localRes.ok) {
        const localData = await localRes.json();
        const localVer = cleanVersion(localData && localData.version);
        if (localVer && compareVersions(localVer, bestVer) >= 0) {
          bestVer = localVer;
          applyVersion(bestVer);
        }
      }
    } catch (_err) {
      // Usa DEFAULT_VERSION si falla la lectura local.
    }

    try {
      const releaseRes = await fetchWithTimeout(
        `https://api.github.com/repos/${REPO_SLUG}/releases/latest`,
        { headers: GITHUB_API_HEADERS, cache: "no-store" }
      );

      if (releaseRes.ok) {
        const release = await releaseRes.json();
        const relVer = cleanVersion(release && release.tag_name);
        if (relVer && compareVersions(relVer, bestVer) >= 0) {
          bestVer = relVer;
          applyVersion(bestVer);
          applyReleaseMetadata(release, bestVer);
        }
        return;
      }

      if (releaseRes.status === 404) {
        const tagsRes = await fetchWithTimeout(
          `https://api.github.com/repos/${REPO_SLUG}/tags`,
          { headers: GITHUB_API_HEADERS, cache: "no-store" }
        );
        if (tagsRes.ok) {
          const tags = await tagsRes.json();
          if (Array.isArray(tags)) {
            for (const t of tags) {
              const tagVer = cleanVersion(t && t.name);
              if (tagVer && compareVersions(tagVer, bestVer) > 0) {
                bestVer = tagVer;
              }
            }
            applyVersion(bestVer);
          }
        }
      }
    } catch (_err) {
      // Silencio ante límite de API o entorno sin red; conserva bestVer.
    }
  }

  // Initialize UI
  updateHudView();
  renderArchTopic("enrutador");
  executeConsole(state.lastCommand);
  syncDynamicVersion();
})();
