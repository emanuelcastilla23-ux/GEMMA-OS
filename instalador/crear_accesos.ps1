# Crea accesos directos (Escritorio y Menu Inicio) que abren GEMMA OS sin ventana de consola.
$ErrorActionPreference = 'Stop'
try {
    $Raiz = Split-Path -Parent $PSScriptRoot
    $Vbs = Join-Path $Raiz 'instalador\lanzar_gemma.vbs'
    $Icono = Join-Path $Raiz 'assets\gemma_os.ico'
    $sh = New-Object -ComObject WScript.Shell
    $destinos = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))
    foreach ($d in $destinos) {
        $s = $sh.CreateShortcut((Join-Path $d 'GEMMA OS.lnk'))
        $s.TargetPath = Join-Path $env:WINDIR 'System32\wscript.exe'
        $s.Arguments = '"' + $Vbs + '"'
        $s.WorkingDirectory = $Raiz
        if (Test-Path $Icono) { $s.IconLocation = $Icono }
        $s.Description = 'GEMMA OS'
        $s.Save()
    }
    exit 0
} catch {
    Write-Output "ERROR: $_"
    exit 1
}
