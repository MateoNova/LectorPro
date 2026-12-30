#requires -Version 5.1
<#
    LectorPro - lanzador local
    --------------------------
    Arranca la API FastAPI (app.main:app) con uvicorn en primer plano y abre
    el navegador en la URL local. Todo se ejecuta en 127.0.0.1: nada sale de
    tu equipo.

    Uso:
        powershell -ExecutionPolicy Bypass -File run.ps1
        powershell -ExecutionPolicy Bypass -File run.ps1 -Port 8771
        powershell -ExecutionPolicy Bypass -File run.ps1 -NoBrowser

    Por defecto usa 127.0.0.1:8770. Si el puerto esta ocupado prueba el
    siguiente libre (8770..8780) e imprime la URL real.
    Pulsa Ctrl+C para detener el servidor.
#>
[CmdletBinding()]
param(
    [int]$Port = 8770,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'

# Trabajar siempre desde la carpeta del script, se invoque desde donde se invoque.
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $scriptDir

function Write-Info([string]$Text) { Write-Host $Text -ForegroundColor Cyan }
function Write-Ok([string]$Text) { Write-Host $Text -ForegroundColor Green }
function Write-Warn2([string]$Text) { Write-Host $Text -ForegroundColor Yellow }
function Write-Err2([string]$Text) { Write-Host $Text -ForegroundColor Red }

function Get-PythonCommand {
    # 1) Entorno virtual local del proyecto, si existe.
    $venv = Join-Path $scriptDir '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venv) { return @($venv) }

    # 2) python del PATH.
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { return @($cmd.Source) }

    # 3) Lanzador py -3 de Windows.
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) { return @($py.Source, '-3') }

    return $null
}

function Test-PortBusy([int]$PortNumber) {
    try {
        $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $PortNumber)
        $listener.Start()
        $listener.Stop()
        return $false
    }
    catch {
        return $true
    }
}

function Find-FreePort([int]$StartPort, [int]$Attempts = 20) {
    for ($p = $StartPort; $p -lt ($StartPort + $Attempts); $p++) {
        if (-not (Test-PortBusy $p)) { return $p }
    }
    return $null
}

# --------------------------- Comprobaciones previas ---------------------------

$mainFile = Join-Path $scriptDir 'app\main.py'
$indexFile = Join-Path $scriptDir 'web\index.html'
if (-not (Test-Path -LiteralPath $mainFile)) {
    Write-Err2 "No se encuentra app\main.py en $scriptDir."
    Write-Err2 'Ejecuta este script desde la carpeta raiz del proyecto LectorPro.'
    exit 1
}
if (-not (Test-Path -LiteralPath $indexFile)) {
    Write-Err2 "No se encuentra web\index.html. La interfaz web no esta completa."
    exit 1
}

$pythonCmd = Get-PythonCommand
if (-not $pythonCmd) {
    Write-Err2 'No se ha encontrado Python. Instala Python 3.10 o superior y anade python al PATH.'
    exit 1
}
$pythonExe = $pythonCmd[0]
$pythonPrefix = @()
if ($pythonCmd.Count -gt 1) { $pythonPrefix = @($pythonCmd[1..($pythonCmd.Count - 1)]) }

# Comprobar dependencias importandolas de una sola vez.
$depCheck = & $pythonExe @pythonPrefix -c "import fastapi, uvicorn, pymupdf, docx, multipart" 2>&1
$depsOk = ($LASTEXITCODE -eq 0)
if (-not $depsOk) {
    Write-Warn2 'Faltan dependencias de Python o no se pueden importar:'
    Write-Warn2 ("  " + ($depCheck -join ' '))
    Write-Warn2 'Instalalas con:'
    Write-Host  "    $pythonExe -m pip install -r requirements.txt" -ForegroundColor White
    Write-Host ''
    $answer = Read-Host 'Intentar instalar las dependencias ahora? (s/N)'
    if ($answer -match '^[sSyY]') {
        & $pythonExe @pythonPrefix -m pip install -r (Join-Path $scriptDir 'requirements.txt')
        if ($LASTEXITCODE -ne 0) {
            Write-Err2 'No se pudieron instalar las dependencias. Revisa el error anterior.'
            exit 1
        }
    }
    else {
        Write-Err2 'No se puede arrancar LectorPro sin las dependencias.'
        exit 1
    }
}

# ------------------------------- Puerto libre --------------------------------

$requestedPort = $Port
if ($Port -lt 1 -or $Port -gt 65535) {
    Write-Err2 "Puerto no valido: $Port. Usa un numero entre 1 y 65535."
    exit 1
}
if (Test-PortBusy $Port) {
    $free = Find-FreePort $Port 11
    if (-not $free) {
        Write-Err2 "El puerto $Port esta ocupado y no se ha encontrado otro libre entre $Port y $($Port + 10)."
        Write-Err2 'Prueba con otro puerto:  powershell -ExecutionPolicy Bypass -File run.ps1 -Port 9000'
        exit 1
    }
    Write-Warn2 "El puerto $Port ya esta ocupado por otro programa."
    Write-Warn2 "Se usara el puerto libre $free. (Tambien puedes cerrar ese programa o pasar -Port)."
    $Port = $free
}

$url = "http://127.0.0.1:$Port"
$healthUrl = "$url/api/health"

# ------------------------------- Presentacion --------------------------------

Write-Host ''
Write-Host '  ==========================================================' -ForegroundColor DarkCyan
Write-Host '   LectorPro - lo que ves no es lo que se copia' -ForegroundColor Cyan
Write-Host '  ==========================================================' -ForegroundColor DarkCyan
Write-Host ''
Write-Info "  Carpeta:   $scriptDir"
Write-Info "  Python:    $pythonExe $($pythonPrefix -join ' ')"
Write-Info "  Interfaz:  $url"
Write-Info "  API:       $healthUrl"
Write-Host ''
Write-Host '  Como probar:' -ForegroundColor White
Write-Host '    1. Arrastra un PDF/DOCX/TXT a la zona de carga, o pega texto.'
Write-Host '    2. Pulsa uno de los ejemplos de "Probar con un ejemplo".'
Write-Host '    3. Revisa el veredicto, los hallazgos y la vista previa.'
Write-Host ''
Write-Host '  Privacidad: todo se procesa en tu equipo (127.0.0.1), sin subidas.' -ForegroundColor DarkGray
Write-Host '  Para detener el servidor pulsa Ctrl+C.' -ForegroundColor DarkGray
Write-Host ''

# ------------------------------ Abrir navegador ------------------------------

$browserJob = $null
if (-not $NoBrowser) {
    # Un trabajo en segundo plano espera a que la API responda y abre el navegador.
    # Asi el navegador no muestra "conexion rechazada" mientras uvicorn arranca.
    $jobScript = {
        param([string]$HealthUrl, [string]$Url, [int]$TimeoutSeconds)
        $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
        while ((Get-Date) -lt $deadline) {
            try {
                $resp = Invoke-WebRequest -Uri $HealthUrl -UseBasicParsing -TimeoutSec 2
                if ($resp.StatusCode -eq 200) {
                    Start-Process $Url
                    return
                }
            }
            catch {
                Start-Sleep -Milliseconds 400
            }
        }
        # Si tardo demasiado, abrir igualmente (el servidor puede estar terminando de arrancar).
        Start-Process $Url
    }
    try {
        $browserJob = Start-Job -ScriptBlock $jobScript -ArgumentList $healthUrl, $url, 25
    }
    catch {
        Write-Warn2 "No se pudo preparar la apertura automatica del navegador: $($_.Exception.Message)"
        Write-Warn2 "Abre manualmente $url cuando el servidor este listo."
    }
}

# ------------------------------ Arrancar uvicorn -----------------------------

$exitCode = 0
try {
    Write-Ok "  Arrancando servidor en $url ... (Ctrl+C para detenerlo)"
    Write-Host ''
    & $pythonExe @pythonPrefix -m uvicorn app.main:app --host 127.0.0.1 --port $Port
    $exitCode = $LASTEXITCODE
}
catch {
    Write-Err2 "No se pudo arrancar el servidor: $($_.Exception.Message)"
    $exitCode = 1
}
finally {
    if ($browserJob) {
        try {
            Stop-Job -Job $browserJob -ErrorAction SilentlyContinue
            Remove-Job -Job $browserJob -Force -ErrorAction SilentlyContinue
        }
        catch { }
    }
    Write-Host ''
    Write-Host '  Servidor detenido.' -ForegroundColor DarkGray
}

if ($exitCode -and $exitCode -ne 0) {
    Write-Err2 ''
    Write-Err2 "El servidor termino con codigo $exitCode."
    Write-Err2 'Revisa el mensaje anterior. Si el puerto se ha ocupado entre medias, vuelve a ejecutar run.ps1.'
}
exit $exitCode
