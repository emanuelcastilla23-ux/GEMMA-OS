# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Abogados litigantes, despachos y consultorios jurídicos en Colombia que operan procesos ante la Rama Judicial y buscan automatizar vigilancia procesal, cómputo de términos, análisis seguro de expedientes y redacción asistida mediante un HUD de escritorio local multi-motor.

## Product Purpose

Presentar la página oficial de GEMMA OS en GitHub Pages (`docs/`) para que los profesionales del derecho comprendan en segundos cómo funciona su arquitectura híbrida (enrutamiento determinista local + orquestación de 7 motores de IA), prueben sus comandos reales en una consola interactiva y descarguen o clonen el proyecto de forma segura.

## Positioning

A diferencia de chats web genéricos en la nube, GEMMA OS ejecuta clasificación determinista sin LLM (`enrutador_intenciones.py`), vigila y descarga autos desde Publicaciones Procesales de la Rama Judicial, lee documentos adjuntos vía `stdin` sin persistir secretos en el repositorio y permite alternar en caliente entre 7 motores (`Auto`, `Codex`, `GitHub Copilot`, `Antigravity`, `OpenCode`, `Gemini`, `DeepSeek`) con control granular de `/razonamiento low|medium|high`.

## Operating Context

- Aplicación de escritorio Python (`PySide6`, `PyMuPDF`, `python-docx`, `faster-whisper`) con ventana HUD obsidiana (`#0A0E17` / `#0B101B`), tarjetas `#111827` / `#111927`, bordes `#1E293B` / `#334155` y acentos cian `#38BDF8` y esmeralda `#10B981`.
- Datos sensibles y procesales del despacho (`radicados.json`, `.env`, `historial_chat.json`, `perfil_abogado.json`, `reglas_permanentes.json`) aislados localmente mediante `.gitignore`.
- Repositorio oficial en GitHub: `emanuelcastilla23-ux/GEMMA-OS` (versión `1.0.6`, etiquetada en la landing como `v1.0.6 · OFICIAL` con detección automática de releases y tags).

## Capabilities and Constraints

- **Estática y lista para GitHub Pages:** HTML5, CSS3 y JavaScript moderno sin frameworks pesados ni build steps obligatorios; alojada en `/docs`.
- **Identidad visual obligatoria:** Fondo obsidiana `#0A0E17`, tarjetas `#111827`, bordes `#1E293B` / `#334155`, acentos cian `#38BDF8` y esmeralda `#10B981` (`● OFICIAL`), tipografía editorial sans-serif combinada con monoespaciada para comandos y radicados de 23 dígitos. Sin degradados morados genéricos ni plantillas SaaS estándar.
- **Cuatro secciones obligatorias:** (1) Hero HUD con badge `v1.0.6 · OFICIAL`, enlaces a GitHub y descarga ZIP (`archive/refs/heads/main.zip`) + `#instalacion`, y vista previa interactiva del panel HUD con carrusel de 7 motores; (2) Arquitectura y Capacidades (`enrutador_intenciones.py`, `/razonamiento`, `stdin` para adjuntos, vigilancia/descarga Rama Judicial); (3) Consola de Comandos en Vivo interactiva con ejemplos reales (`descarga el último auto`, `/razonamiento high`, `agrega el radicado...`); (4) Instalación rápida, requisitos Python (3.11–3.13) y aislamiento de datos locales (`radicados.json`, `.env`).
- **Fidelidad de producto:** No inventar clientes, testimonios, métricas de rendimiento falsas ni capacidades ausentes en el repositorio.

## Brand Commitments

- Nombre oficial: **GEMMA OS**
- Badge de estado: `v1.0.6 · OFICIAL` (actualizado automáticamente con `VERSION`, `docs/version.json`, tags y releases de GitHub) con píldora esmeralda `● OFICIAL` (`#10B981`).
- Marca geométrica: órbita abierta y estrella de ocho puntas derivada de `assets/gemma_os.svg`.
- Tono: preciso, sobrio, técnico-jurídico, directo (español de Colombia).

## Evidence on Hand

- Código fuente real en `/home/emanuel23/GEMMA-OS/`: `enrutador_intenciones.py`, `motor.py`, `adjuntos.py`, `descargar_rama.py`, `vigilancia_rama.py`, `gestion_radicados.py`, `ui_editorial/temas_ui.py`, `ui_editorial/editorial_hud.py`, `ui_editorial/command_deck.py`, `ui_editorial/ventana.py`, `requirements.txt`, `.gitignore`, `instalar_windows.bat`, `instalar_mac.command`, `abrir.sh`.
- Datos de demostración en consola y vistas previas: los ejemplos de radicados y autos serán sintéticos pero con estructura real de 23 dígitos de la Rama Judicial colombiana, claramente marcados como demostración interactiva.
