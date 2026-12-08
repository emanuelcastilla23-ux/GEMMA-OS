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

    # ---------- 3. Acceso directo (con el icono propio)
    Say '[4/4] Acceso directo en el escritorio...'
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop') + '\GEMMA OS.lnk')
    $s.TargetPath = Join-Path $Raiz '.venv\Scripts\pythonw.exe'
    $s.Arguments = '-X utf8 lanzar.pyw'
    $s.WorkingDirectory = $Raiz
    $s.IconLocation = Join-Path $Raiz 'assets\gemma_os.ico'
    $s.Save()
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
