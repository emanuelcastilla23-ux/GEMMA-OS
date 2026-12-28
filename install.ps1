# Instalador de GEMMA OS para Windows. Se puede repetir sin romper nada.
#   powershell -ExecutionPolicy Bypass -File install.ps1                 avatar + agentes de terminal (opcional)
#   powershell -ExecutionPolicy Bypass -File install.ps1 -SinAgentes     solo el avatar
#   powershell -ExecutionPolicy Bypass -File install.ps1 -SoloAgentes    solo los agentes
# No requiere administrador, no pide ni guarda credenciales. Detalle en instalacion.log.
param([switch]$SinAgentes, [switch]$SoloAgentes)
$ErrorActionPreference = 'Continue'
$Raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Raiz
$Log = Join-Path $Raiz 'instalacion.log'
"inicio $(Get-Date)" | Out-File $Log -Encoding utf8

function Say($t) { Write-Host $t }
function Tiene($c) { [bool](Get-Command $c -ErrorAction SilentlyContinue) }
function Refrescar-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
    foreach ($d in @("$env:USERPROFILE\.local\bin", "$env:APPDATA\npm")) {
        if ((Test-Path $d) -and ($env:Path -notlike "*$d*")) { $env:Path += ";$d" }
    }
}
function Salir($cod) { if ($Host.Name -eq 'ConsoleHost' -and -not $env:GEMMA_SIN_PAUSA) { Read-Host 'Enter para cerrar' | Out-Null }; exit $cod }

Say '== GEMMA OS: instalación =='

if (-not $SoloAgentes) {
    # ---------- 1. Python 3.11-3.13
    $Py = $null
    if (Tiene 'py') {
        foreach ($v in '3.12','3.13','3.11') {
            & py "-$v" --version *> $null
            if ($LASTEXITCODE -eq 0) { $Py = @('py', "-$v"); break }
        }
    }
    if (-not $Py) {
        Say '[1/4] Instalando Python 3.12 (winget)...'
        winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements *>> $Log
        $ruta = "$env:LocalAppData\Programs\Python\Python312\python.exe"
        if (Test-Path $ruta) { $Py = @($ruta) }
    }
    if (-not $Py) {
        Say 'No pude instalar Python. Instálalo desde https://www.python.org/downloads/ (marca "Add python.exe to PATH") y repite.'
        Salir 1
    }

    # ---------- 2. Entorno y dependencias
    Say '[2/4] Entorno Python...'
    $VenvPy = Join-Path $Raiz '.venv\Scripts\python.exe'
    if (-not (Test-Path $VenvPy)) {
        $exe = $Py[0]; $arg = @($Py | Select-Object -Skip 1) + @('-m','venv','.venv')
        & $exe @arg *>> $Log
    }
    if (-not (Test-Path $VenvPy)) { Say "Algo falló. Detalle en: $Log"; Salir 1 }
    Say '[3/4] Dependencias (la primera vez tarda)...'
    & $VenvPy -m pip install --disable-pip-version-check -q --upgrade pip *>> $Log
    & $VenvPy -m pip install --disable-pip-version-check -q -r requirements.txt *>> $Log
    if ($LASTEXITCODE -ne 0) { Say "Algo falló. Detalle en: $Log"; Salir 1 }

    # ---------- 2b. Tesseract OCR + spa.traineddata (opcional, idempotente; nunca aborta)
    function Buscar-Tesseract {
        $cmd = Get-Command tesseract -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source -and (Test-Path $cmd.Source)) { return $cmd.Source }
        foreach ($r in @(
            'C:\Program Files\Tesseract-OCR\tesseract.exe',
            'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe',
            "$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe"
        )) {
            if ($r -and (Test-Path $r)) { return $r }
        }
        return $null
    }
    Say '[3b/4] Verificando Tesseract OCR (español)...'
    try {
        $Tess = Buscar-Tesseract
        if (-not $Tess) {
            if (Tiene 'winget') {
                Say '    Tesseract no detectado: intentando instalar UB-Mannheim.TesseractOCR (winget)...'
                winget install -e --id UB-Mannheim.TesseractOCR --silent --accept-package-agreements --accept-source-agreements *>> $Log
                Refrescar-Path
                $Tess = Buscar-Tesseract
            } else {
                Say '    Aviso: winget no disponible; omitiendo instalación automática de Tesseract OCR.'
            }
        }
        if ($Tess) {
            $TessDirSys = Join-Path (Split-Path -Parent $Tess) 'tessdata'
            $TessDirUsr = Join-Path $env:LOCALAPPDATA 'Tesseract-OCR\tessdata'
            $TieneSpa = (Test-Path (Join-Path $TessDirSys 'spa.traineddata')) -or (Test-Path (Join-Path $TessDirUsr 'spa.traineddata'))
            if (-not $TieneSpa) {
                $DestinoSpa = $TessDirUsr
                try {
                    New-Item -ItemType Directory -Force -Path $TessDirSys | Out-Null
                    $prueba = Join-Path $TessDirSys '.gemma_write_test'
                    '' | Out-File -FilePath $prueba -Encoding ascii
                    Remove-Item $prueba -Force -ErrorAction SilentlyContinue
                    $DestinoSpa = $TessDirSys
                } catch {
                    New-Item -ItemType Directory -Force -Path $TessDirUsr | Out-Null
                    $DestinoSpa = $TessDirUsr
                }
                Say "    Descargando spa.traineddata en: $DestinoSpa"
                try {
                    Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/tesseract-ocr/tessdata_fast/raw/main/spa.traineddata' -OutFile (Join-Path $DestinoSpa 'spa.traineddata')
                    Say '    spa.traineddata listo.'
                } catch {
                    "aviso spa.traineddata: $_" | Out-File $Log -Append -Encoding utf8
                    Say '    Aviso: no se pudo descargar spa.traineddata (OCR en español opcional).'
                }
            } else {
                Say '    Tesseract OCR con idioma español listo.'
            }
        } else {
            Say '    Aviso: Tesseract OCR no quedó instalado (sin permisos admin o sin red). El resto sigue normal.'
        }
    } catch {
        "aviso tesseract: $_" | Out-File $Log -Append -Encoding utf8
        Say '    Aviso: fallo no crítico al verificar Tesseract OCR (ver instalacion.log).'
    }

    # ---------- 3. Acceso directo (fuente única: instalador/crear_accesos.ps1)
    Say '[4/4] Acceso directo en el escritorio y menú inicio...'
    $ScriptAccesos = Join-Path $Raiz 'instalador\crear_accesos.ps1'
    if (Test-Path -LiteralPath $ScriptAccesos) {
        & powershell -NoProfile -ExecutionPolicy Bypass -File $ScriptAccesos *>> $Log
        if ($LASTEXITCODE -ne 0) {
            "aviso accesos: crear_accesos.ps1 devolvio codigo $LASTEXITCODE" | Out-File $Log -Append -Encoding utf8
            Say '    Aviso: no se pudo crear/reparar el acceso directo (ver instalacion.log).'
        }
    } else {
        "aviso accesos: no se encontro $ScriptAccesos" | Out-File $Log -Append -Encoding utf8
        Say '    Aviso: no se encontro instalador\crear_accesos.ps1 (ver instalacion.log).'
    }

    # ---------- 3b. Semilla de versión de parche (.gemma_commit en UTF-8 sin BOM; no bloqueante)
    try {
        $CommitUrl = 'https://api.github.com/repos/emanuelcastilla23-ux/GEMMA-OS/commits/main'
        $RespCommit = Invoke-RestMethod -UseBasicParsing -TimeoutSec 10 -Headers @{ 'User-Agent' = 'GEMMA-OS-Installer' } -Uri $CommitUrl
        $ShaCommit = ([string]$RespCommit.sha).Trim().ToLower()
        if ($ShaCommit -match '^[0-9a-f]{7,40}$') {
            $RutaCommit = Join-Path $Raiz '.gemma_commit'
            $Utf8SinBom = [System.Text.UTF8Encoding]::new($false)
            [System.IO.File]::WriteAllText($RutaCommit, "$ShaCommit`n", $Utf8SinBom)
        }
    } catch {
        "aviso .gemma_commit: $_" | Out-File $Log -Append -Encoding utf8
    }
}

# ---------- 4. Agentes de terminal (opcional; un fallo no detiene nada)
$Instalados = @(); $Ya = @(); $Fallaron = @(); $Manual = @()
if (-not $SinAgentes) {
    Say ''
    Say '== Agentes de terminal (opcional) =='
    Refrescar-Path
    $nodeOk = $false
    if ((Tiene 'node') -and (Tiene 'npm')) {
        $mayor = [int](& node -p 'process.versions.node.split(".")[0]' 2>$null)
        $nodeOk = ($mayor -ge 22)
    }
    if (-not $nodeOk) { Say '    Node.js 22+ no encontrado: Codex y Copilot se omiten. Instálalo desde https://nodejs.org y repite.' }
    if (-not (Tiene 'git')) { Say '    Aviso: Claude Code en Windows necesita Git for Windows (https://git-scm.com/download/win).' }

    function Agente($nombre, $cmd, $tipo, $origen) {
        if (Tiene $cmd) { $script:Ya += $nombre; Say "    ${nombre}: ya estaba"; return }
        try {
            if ($tipo -eq 'npm') {
                if (-not $nodeOk) { $script:Fallaron += "$nombre (falta Node.js 22+)"; return }
                Say "    ${nombre}: instalando..."
                & npm install -g --fetch-retries=1 --fetch-timeout=60000 $origen *>> $Log
            } else {
                Say "    ${nombre}: instalando..."
                $tmp = [IO.Path]::GetTempFileName() + '.ps1'
                Invoke-WebRequest -UseBasicParsing -Uri $origen -OutFile $tmp
                & powershell -NoProfile -ExecutionPolicy Bypass -File $tmp *>> $Log
                Remove-Item $tmp -ErrorAction SilentlyContinue
            }
        } catch { "error ${nombre}: $_" | Out-File $Log -Append -Encoding utf8 }
        Refrescar-Path
        if (Tiene $cmd) { $script:Instalados += $nombre } else { $script:Fallaron += "$nombre (ver instalacion.log)" }
    }

    Agente 'Antigravity CLI' 'agy'     'script' 'https://antigravity.google/cli/install.ps1'
    Agente 'Codex CLI'       'codex'   'npm'    '@openai/codex'
    Agente 'Claude Code'     'claude'  'script' 'https://claude.ai/install.ps1'
    Agente 'Copilot CLI'     'copilot' 'npm'    '@github/copilot'
    if (Tiene 'opencode') { $Ya += 'opencode'; Say '    opencode: ya estaba' } else { $Manual += 'opencode' }
}

# ---------- Resumen
Say ''
Say '== Resumen =='
if (-not $SoloAgentes) { Say 'Avatar: listo. Ábrelo con "GEMMA OS" en el escritorio.' }
if (-not $SinAgentes) {
    if ($Instalados.Count) { Say ('Agentes instalados: ' + ($Instalados -join ', ')) }
    if ($Ya.Count)         { Say ('Ya estaban:         ' + ($Ya -join ', ')) }
    if ($Fallaron.Count)   { Say ('Fallaron:           ' + ($Fallaron -join ', ')) }
    if ($Manual.Count)     { Say 'Instalar a mano:    opencode -> https://opencode.ai/docs' }
    Say ''
    Say 'Inicio de sesión (manual, una vez; abre una terminal nueva):'
    Say '  agy      -> ejecuta: agy            (abre el navegador)'
    Say '  Codex    -> ejecuta: codex login'
    Say '  Claude   -> ejecuta: claude         (y sigue el inicio de sesión)'
    Say '  Copilot  -> ejecuta: copilot        (luego /login)'
    Say '  opencode -> ejecuta: opencode auth login'
}
Salir 0
