# Descarga Python 3.12 (completo, con venv y pip) y Node.js 22 a runtime\ . Uso interno de instalar_windows.bat.
# Salida detallada al log; el codigo de salida != 0 indica fallo.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Raiz = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Raiz 'runtime'
$Tmp = Join-Path $Runtime '_tmp'
$PyVer = '3.12.10'
New-Item -ItemType Directory -Force -Path $Runtime, $Tmp | Out-Null

try {
    $PyDir = Join-Path $Runtime 'python312'
    if (-not (Test-Path (Join-Path $PyDir 'python.exe'))) {
        Write-Output "Descargando Python $PyVer (paquete NuGet oficial)"
        $zip = Join-Path $Tmp 'python.zip'
        Invoke-WebRequest -UseBasicParsing -Uri "https://www.nuget.org/api/v2/package/python/$PyVer" -OutFile $zip
        $x = Join-Path $Tmp 'py'
        if (Test-Path $x) { Remove-Item -Recurse -Force $x }
        Expand-Archive -LiteralPath $zip -DestinationPath $x -Force
        if (Test-Path $PyDir) { Remove-Item -Recurse -Force $PyDir }
        Move-Item -LiteralPath (Join-Path $x 'tools') -Destination $PyDir
    }
    $NodeDir = Join-Path $Runtime 'node22'
    if (-not (Test-Path (Join-Path $NodeDir 'node.exe'))) {
        Write-Output 'Buscando la ultima version de Node.js 22'
        $sums = (Invoke-WebRequest -UseBasicParsing -Uri 'https://nodejs.org/dist/latest-v22.x/SHASUMS256.txt').Content
        $m = [regex]::Match($sums, '(node-v22\.[0-9.]+-win-x64)\.zip')
        if (-not $m.Success) { throw 'No se encontro el zip de Node.js 22' }
        $nombre = $m.Groups[1].Value
        Write-Output "Descargando $nombre"
        $zip = Join-Path $Tmp 'node.zip'
        Invoke-WebRequest -UseBasicParsing -Uri "https://nodejs.org/dist/latest-v22.x/$nombre.zip" -OutFile $zip
        $x = Join-Path $Tmp 'node'
        if (Test-Path $x) { Remove-Item -Recurse -Force $x }
        Expand-Archive -LiteralPath $zip -DestinationPath $x -Force
        if (Test-Path $NodeDir) { Remove-Item -Recurse -Force $NodeDir }
        Move-Item -LiteralPath (Join-Path $x $nombre) -Destination $NodeDir
    }
    Remove-Item -Recurse -Force $Tmp -ErrorAction SilentlyContinue
    exit 0
} catch {
    Write-Output "ERROR: $_"
    exit 1
}
