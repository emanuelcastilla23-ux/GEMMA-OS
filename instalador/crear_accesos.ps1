# Unica fuente de verdad para crear/reparar accesos directos (Escritorio y Menu Inicio).
# Apunta directamente a pythonw.exe con ruta absoluta entrecomillada.
$ErrorActionPreference = 'Stop'
try {
    $Raiz = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
    $Lanzador = Join-Path $Raiz 'lanzar.pyw'
    $Icono = Join-Path $Raiz 'assets\gemma_os.ico'

    $Pythonw = $null
    foreach ($cand in @(
        (Join-Path $Raiz '.venv\Scripts\pythonw.exe'),
        (Join-Path $Raiz 'venv\Scripts\pythonw.exe')
    )) {
        if (Test-Path -LiteralPath $cand) {
            $Pythonw = (Resolve-Path -LiteralPath $cand).Path
            break
        }
    }
    if (-not $Pythonw) {
        throw "No se encontro pythonw.exe en .venv o venv dentro de $Raiz"
    }
    if (-not (Test-Path -LiteralPath $Lanzador)) {
        throw "No se encontro lanzar.pyw en $Raiz"
    }

    $sh = New-Object -ComObject WScript.Shell
    $destinos = @(
        [Environment]::GetFolderPath('Desktop'),
        [Environment]::GetFolderPath('Programs')
    )
    foreach ($d in $destinos) {
        if (-not $d -or -not (Test-Path -LiteralPath $d)) { continue }
        $lnkPath = Join-Path $d 'GEMMA OS.lnk'
        if (Test-Path -LiteralPath $lnkPath) {
            Remove-Item -LiteralPath $lnkPath -Force -ErrorAction Stop
        }
        $s = $sh.CreateShortcut($lnkPath)
        $s.TargetPath = $Pythonw
        $s.Arguments = '-X utf8 "' + $Lanzador + '"'
        $s.WorkingDirectory = $Raiz
        if (Test-Path -LiteralPath $Icono) {
            $s.IconLocation = $Icono
        }
        $s.Description = 'GEMMA OS'
        $s.Save()
    }
    exit 0
} catch {
    Write-Output "ERROR: $_"
    exit 1
}
