---
name: GEMMA OS
description: Estación de trabajo jurídica local en modo obsidiana HUD con acentos cian y esmeralda, tipografía editorial y monoespaciada de precisión.
colors:
  obsidian-canvas: "#0A0E17"
  hud-surface: "#111827"
  recessed-well: "#0D1422"
  elevated-surface: "#162033"
  hairline-border: "#1E293B"
  strong-border: "#334155"
  primary: "#38BDF8"
  primary-hover: "#67D0FB"
  primary-ink: "#06101D"
  primary-text: "#7DD3FC"
  emerald: "#10B981"
  emerald-text: "#34D399"
  copilot-blue: "#60A5FA"
  opencode-amber: "#F59E0B"
  gemini-teal: "#2DD4BF"
  deepseek-cyan: "#06B6D4"
  text-primary: "#F1F5F9"
  text-secondary: "#94A3B8"
  text-muted: "#CBD5E1"
  code-ink: "#E2E8F0"
typography:
  display:
    fontFamily: "Sora, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "clamp(2.15rem, 4.2vw, 3.6rem)"
    fontWeight: 800
    lineHeight: 1.08
    letterSpacing: "-0.035em"
  display-mobile:
    fontFamily: "Sora, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "1.9rem"
    fontWeight: 800
    lineHeight: 1.08
  headline:
    fontFamily: "Sora, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "clamp(1.7rem, 3.1vw, 2.45rem)"
    fontWeight: 700
    lineHeight: 1.16
    letterSpacing: "-0.03em"
  title:
    fontFamily: "Sora, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "1.34rem"
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: "-0.02em"
  subtitle:
    fontFamily: "Sora, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "1.14rem"
    fontWeight: 700
    lineHeight: 1.3
  lead:
    fontFamily: "Public Sans, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "1.05rem"
    fontWeight: 400
    lineHeight: 1.6
  body:
    fontFamily: "Public Sans, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.6
    letterSpacing: "normal"
  body-sm:
    fontFamily: "Public Sans, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "0.94rem"
    fontWeight: 500
    lineHeight: 1.55
  ui:
    fontFamily: "Public Sans, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "0.89rem"
    fontWeight: 500
    lineHeight: 1.5
  caption:
    fontFamily: "Public Sans, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "0.84rem"
    fontWeight: 400
    lineHeight: 1.5
  mono:
    fontFamily: "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "0.79rem"
    fontWeight: 500
    lineHeight: 1.55
  label:
    fontFamily: "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "0.74rem"
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: "0.04em"
  micro:
    fontFamily: "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "0.69rem"
    fontWeight: 600
    lineHeight: 1.35
rounded:
  xs: "5px"
  sm: "6px"
  ctrl: "8px"
  btn: "10px"
  md: "12px"
  lg: "16px"
  pill: "999px"
spacing:
  xs: "6px"
  sm: "12px"
  md: "20px"
  lg: "32px"
  xl: "64px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.primary-ink}"
    rounded: "{rounded.btn}"
    padding: "11px 19px"
  button-secondary:
    backgroundColor: "{colors.hud-surface}"
    textColor: "{colors.text-primary}"
    rounded: "{rounded.btn}"
    padding: "11px 19px"
  official-pill:
    backgroundColor: "rgba(16, 185, 129, 0.14)"
    textColor: "{colors.emerald-text}"
    rounded: "{rounded.pill}"
    padding: "4px 11.5px"
  hud-panel:
    backgroundColor: "{colors.hud-surface}"
    textColor: "{colors.text-primary}"
    rounded: "{rounded.lg}"
    padding: "18.4px"
---

# Design System: GEMMA OS

## Overview

**Creative North Star: "The Obsidian Legal Instrument"**

GEMMA OS traduce la interfaz de escritorio Qt (`ui_editorial/temas_ui.py`, `editorial_hud.py`, `command_deck.py`) a una superficie web estática pensada para abogados litigantes, despachos y consultorios jurídicos. El sistema prioriza la legibilidad continua en salas de estudio y escritorios nocturnos mediante capas tonales en azul obsidiana profundo, divisores de `1px` y controles interactivos que demuestran comportamiento real sin adornos SaaS ni gradientes morados.

**Key Characteristics:**
- Superficie obsidiana mate con separación por planos (`#0A0E17` → `#111827` → `#0D1422`).
- Divisores hairline de `1px` heredados de `FichaHairlineHUD` en lugar de tarjetas anidadas.
- Tipografía editorial geométrica para títulos y voz de despacho, combinada con monoespaciada estrictamente técnica para comandos, rutas de módulos Python y radicados de 23 dígitos.

## Colors

Paleta oscura de alta legibilidad construida sobre obsidiana neutra-fría con un acento operativo cian para acciones primarias y un indicador esmeralda reservado a estados verificados y aislamiento local.

### Primary
- **Electric Sky Cyan** (`#38BDF8`): Acción principal de descarga, foco de teclado, nodos seleccionados en el pipeline y estado activo del carrusel.
- **Ice Cyan Legible** (`#7DD3FC`): Texto técnico en código inline, rutas de módulos Python y enlaces secundarios sobre fondos oscuros (`>= 4.5:1`).

### Secondary
- **Verified Emerald** (`#10B981`): Píldora oficial (`v1.0 · OFICIAL`), punto de estado verificado, finalización de fases del stepper y archivos aislados en `.gitignore`.

### Neutral
- **Obsidian Canvas** (`#0A0E17`): Lienzo principal de página y pie de página.
- **HUD Card Surface** (`#111827`): Paneles contenedores de primer nivel (ventana HUD, dossier de arquitectura, pantalla de consola, paneles de despliegue).
- **Recessed Well** (`#0D1422`): Pozos internos para código, pasos de instalación, tabla de aislamiento y bandeja del carrusel.
- **Elevated Interactive** (`#162033`): Estado activo o hover de pestañas, botones secundarios y selector de motor.
- **Hairline Border** (`#1E293B`) y **Strong Border** (`#334155`): Trazos estructurales de `1px`.
- **Slate Ink** (`#F1F5F9`), **Muted Slate** (`#CBD5E1`) y **Secondary Slate** (`#94A3B8`): Jerarquía tipográfica de lectura y metadatos.

### Named Rules
**The Zero-Purple Rule.** Quedan prohibidos los degradados morados o violetas, el texto en degradado y los brillos de neón sin desplazamiento; la identidad cromática vive exclusivamente entre obsidiana, cian y esmeralda (con puntos puntuales de estado por motor).

**The Single Official Signal Rule.** La píldora esmeralda `v1.0 · OFICIAL` aparece una sola vez en el primer viewport para preservar su peso semántico.

## Typography

**Display Font:** `Sora` (con respaldo del sistema `-apple-system, BlinkMacSystemFont, Segoe UI, sans-serif`)
**Body Font:** `Public Sans` (con respaldo del sistema)
**Label/Mono Font:** `JetBrains Mono` (con respaldo `ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`)

**Character:** La combinación une la precisión geométrica limpia de `Sora` en titulares de alto impacto con la legibilidad editorial de `Public Sans` en párrafos jurídicos y la alineación tabular de `JetBrains Mono` en comandos y radicados de 23 dígitos.

### Hierarchy
- **Display** (800, `clamp(2.15rem, 4.2vw, 3.6rem)`, line-height `1.08`, tracking `-0.035em`): Titular principal del Hero HUD con `text-wrap: balance`.
- **Headline** (700, `clamp(1.7rem, 3.1vw, 2.45rem)`, line-height `1.16`, tracking `-0.03em`): Títulos de sección (`h2`).
- **Title** (700, `1.34rem`, line-height `1.25`): Encabezados de dossier y paneles (`h3`).
- **Body** (400, `1rem`, line-height `1.6`): Prosa descriptiva limitada a `58ch–65ch`.
- **Label / Mono** (600, `0.74rem–0.85rem`): Comandos CLI, nombres de archivo (`.py`, `.json`), trazas del enrutador y radicados.

### Named Rules
**The Functional Monospace Rule.** La fuente monoespaciada se reserva para comandos (`/razonamiento`), nombres de archivo (`radicados.json`), rutas y radicados numéricos; nunca se usa como disfraz decorativo sobre párrafos narrativos.

## Layout

Contenedor centrado con ancho máximo de `1220px` y márgenes laterales fluidos (`calc(100% - 2.5rem)` en escritorio, `calc(100% - 1.5rem)` en móvil). El ritmo vertical alterna densidad entre bandas de `clamp(4rem, 7vw, 6rem)` separadas por divisores horizontales `1px solid #1E293B`:

1. **Hero HUD:** Split asimétrico `1.06fr / 0.94fr` entre propuesta de valor y ventana HUD interactiva.
2. **Pipeline de Arquitectura:** Barra horizontal de 4 nodos sobre un dossier ancho de 2 columnas (`1.08fr / 0.92fr`).
3. **Consola en Vivo:** Banco dividido `0.92fr / 1.08fr` entre disparadores reales y salida de enrutamiento.
4. **Despliegue y Privacidad:** Rejilla `1fr / 1fr` que colapsa limpiamente a 1 columna por debajo de `1060px`.

## Elevation & Depth

El sistema combina **capas tonales** (`#0A0E17` → `#111827` → `#0D1422`) con **sombras estructurales desplazadas** únicamente en los contenedores principales de primer orden.

### Shadow Vocabulary
- **HUD Window & Workbench Elevation** (`box-shadow: 0 22px 50px -14px rgba(2, 6, 23, 0.85), 0 8px 20px -8px rgba(2, 6, 23, 0.65)`): Aplicada a `.hud-window`, `.arch-dossier` y `.console-screen`.

### Named Rules
**The No-Nested-Cards Rule.** Dentro de un contenedor elevado (`#111827`), los sub-bloques usan pozos planos (`#0D1422`) o separadores hairline de `1px`, nunca tarjetas apiladas con sombras múltiples.

## Shapes

Geometría sobria de radios contenidos: `8px` para controles pequeños e inputs, `10px` para botones y píldoras de motor, `12px` para pozos internos y pestañas del pipeline, `16px` para ventanas/paneles principales y `999px` únicamente en insignias de estado (`official-pill`, `mono-chip`).

## Components

### Buttons
- **Shape:** Rectángulo suavizado (`10px` de radio, altura mínima táctil `45px`).
- **Primary:** Relleno `#38BDF8` con texto oscuro `#06101D` (`700`) para máximo contraste (`> 9:1`).
- **Secondary:** Fondo `#111827` con borde `1px solid #334155`; pasa a `#162033` y borde `#38BDF8` en hover.

### Chips & Official Badge
- **Official Pill:** Fondo translúcido esmeralda (`rgba(16, 185, 129, 0.14)`), borde `rgba(16, 185, 129, 0.44)`, punto sólido `#10B981` y texto `#34D399`.

### Interactive Engine Carousel
- Tres ranuras en escritorio (motor previo, activo central con borde del color del motor y siguiente) más barra de índices y soporte de teclado `ArrowLeft` / `ArrowRight`. En móvil (`<= 720px`) muestra únicamente la ranura activa flanqueada por flechas.

### Navigation
- Barra superior sticky (`rgba(10, 14, 23, 0.92)` con `backdrop-filter: blur(12px)`). En móvil (`<= 720px`) reacomoda los enlaces de sección en una segunda fila compacta con acceso permanente a GitHub.

## Do's and Don'ts

### Do:
- **Do** mantener contraste `>= 4.5:1` usando `#F1F5F9` o `#94A3B8` sobre superficies obsidiana y `#06101D` sobre botones `#38BDF8`.
- **Do** usar `1px solid #1E293B` para dividir filas técnicas (`FichaHairlineHUD`, `.dossier-row`, `.vault-row`).
- **Do** etiquetar datos ilustrativos en demos interactivas (`[DEMO]`) y conservar nombres reales de archivos del repositorio.

### Don't:
- **Don't** introducir gradientes morados, texto con gradiente o bordes laterales gruesos (`> 1px`) en alertas o tarjetas.
- **Don't** repetir el patrón visual de ventanas de macOS con tres puntos de colores en consolas; usar el indicador propio del HUD GEMMA OS.
- **Don't** añadir prefijos tipo kicker/eyebrow sobre encabezados `h1` o `h2`.
