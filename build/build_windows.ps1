<#
.SYNOPSIS
    Compila Firma Masiva PDF para Windows 10/11.

.DESCRIPTION
    Genera el icono, ejecuta PyInstaller y deja el resultado en build\out.
    El usuario final no necesita tener Python instalado.

    Por defecto se crea una carpeta con el .exe dentro (arranque rápido) y un
    .zip listo para distribuir. Con -OneFile se genera un único .exe, mas
    comodo de repartir pero con unos segundos de espera en cada arranque
    porque tiene que descomprimirse.

    Si la compilación anterior está abierta, Windows mantiene bloqueados su
    .exe y sus DLL y no se puede sobrescribir. El script lo detecta, pide a la
    aplicación que se cierre y, con -Force, la termina sin preguntar.

.EXAMPLE
    .\build\build_windows.ps1
    .\build\build_windows.ps1 -OneFile
    .\build\build_windows.ps1 -SkipTests
    .\build\build_windows.ps1 -Force        # cierra la app abierta si hace falta
#>
[CmdletBinding()]
param(
    [switch]$OneFile,
    [switch]$SkipTests,
    [switch]$KeepWork,
    [switch]$Force
)

Set-StrictMode -Version Latest

$root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$buildDir = Join-Path $root "build"
$workDir = Join-Path $buildDir "work\windows"
$outDir = Join-Path $buildDir "out"
$exeName = "FirmaMasivaPDF"
$appName = "Firma Masiva PDF"
$version = "1.6.0"

function Write-Step([string]$text) {
    Write-Host ""
    Write-Host "== $text" -ForegroundColor Cyan
}

function Invoke-Native {
    <#
        Ejecuta un programa externo y devuelve su código de salida.

        Hace falta este envoltorio porque PowerShell convierte en error
        cualquier línea que un programa escriba en stderr cuando
        ErrorActionPreference es Stop. PyInstaller y pytest escriben ahí su
        registro normal, así que sin esto una compilación correcta se
        interpretaria como fallo. Lo único fiable es el código de salida.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [string]$FailureMessage,
        [switch]$AllowFailure
    )
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Executable @Arguments
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($code -ne 0 -and -not $AllowFailure) {
        # Sin operador ternario: este script tiene que funcionar también con
        # Windows PowerShell 5.1, que es el que viene instalado de serie.
        if ($FailureMessage) { throw $FailureMessage }
        throw "'$Executable' ha terminado con el código $code"
    }
    return $code
}

function Get-ProcessesUsing {
    <#
        Procesos cuyo ejecutable vive dentro de la carpeta indicada.

        Es la causa habitual de que no se pueda recompilar: el ejecutable de la
        compilación anterior sigue abierto y Windows mantiene bloqueados su .exe
        y todas sus DLL.
    #>
    param([Parameter(Mandatory = $true)][string]$Folder)
    $full = [System.IO.Path]::GetFullPath($Folder)
    Get-Process -ErrorAction SilentlyContinue | Where-Object {
        $path = $null
        try { $path = $_.Path } catch { $path = $null }
        $path -and $path.StartsWith($full, [StringComparison]::OrdinalIgnoreCase)
    }
}

function Close-ProcessesUsing {
    <#
        Cierra la aplicación que está bloqueando la carpeta de salida.

        Primero se le pide cerrar de forma normal. Solo se termina a la fuerza si
        se ha pasado -Force, porque matar un proceso sin avisar no es algo que
        deba hacer un script de compilación por su cuenta.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Folder,
        [switch]$Force
    )
    $running = @(Get-ProcessesUsing -Folder $Folder)
    if ($running.Count -eq 0) { return $true }

    Write-Host "   Hay una instancia abierta de la compilación anterior:" `
        -ForegroundColor Yellow
    foreach ($proc in $running) {
        Write-Host ("     PID " + $proc.Id + "  " + $proc.ProcessName) `
            -ForegroundColor Yellow
    }

    Write-Host "   Pidiendole que se cierre..." -ForegroundColor DarkGray
    foreach ($proc in $running) {
        try { $null = $proc.CloseMainWindow() } catch { }
    }
    for ($wait = 0; $wait -lt 10; $wait++) {
        Start-Sleep -Milliseconds 500
        if (@(Get-ProcessesUsing -Folder $Folder).Count -eq 0) {
            Write-Host "   Cerrada." -ForegroundColor DarkGray
            return $true
        }
    }

    if ($Force) {
        Write-Host "   No responde; se termina (-Force)." -ForegroundColor Yellow
        Get-ProcessesUsing -Folder $Folder | Stop-Process -Force `
            -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 1
        return (@(Get-ProcessesUsing -Folder $Folder).Count -eq 0)
    }
    return $false
}

function Remove-Tree {
    <#
        Borra una carpeta reintentando. Devuelve si ha quedado eliminada.

        Se usa .NET en lugar de Remove-Item porque el proveedor de sistema de
        archivos de PowerShell **no resuelve los nombres cortos 8.3** de
        Windows: en una ruta como C:\Users\ALMACN~1\... falla con "No existe
        ningún objeto en la ruta de acceso especificada" incluso con
        -LiteralPath, aunque la carpeta exista. System.IO va directo a la API
        de Windows y no tiene ese problema, ni interpreta comodines.

        Se reintenta porque el antivirus suele estar analizando los archivos
        recien escritos y los mantiene bloqueados unos segundos.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [int]$Attempts = 5
    )
    $full = [System.IO.Path]::GetFullPath($Path)
    $script:lastRemoveError = $null

    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        if (-not [System.IO.Directory]::Exists($full)) { return $true }
        try {
            [System.IO.Directory]::Delete($full, $true)
            if (-not [System.IO.Directory]::Exists($full)) { return $true }
        } catch {
            $script:lastRemoveError = $_.Exception.Message
        }
        if ($attempt -lt $Attempts) {
            $reason = "reintentando"
            if ($script:lastRemoveError) {
                $reason = "reintentando (" + $script:lastRemoveError + ")"
            }
            Write-Host ("   No se ha podido borrar todo; $reason " +
                "[$attempt/" + ($Attempts - 1) + "]") -ForegroundColor DarkGray
            Start-Sleep -Seconds $attempt
        }
    }
    return (-not [System.IO.Directory]::Exists($full))
}

try {
    # --- intérprete -------------------------------------------------------
    Write-Step "Buscando el intérprete de Python"
    $python = $null
    foreach ($candidate in @(
            (Join-Path $root ".venv\Scripts\python.exe"),
            (Join-Path $root "venv\Scripts\python.exe"))) {
        if (Test-Path -LiteralPath $candidate) { $python = $candidate; break }
    }
    if (-not $python) {
        $command = Get-Command python -ErrorAction SilentlyContinue
        if ($command) { $python = $command.Source }
    }
    if (-not $python) {
        throw "No se encuentra Python. Crea un entorno con: python -m venv .venv"
    }
    Write-Host "   $python"
    $null = Invoke-Native $python @("--version")

    # --- dependencias -----------------------------------------------------
    Write-Step "Comprobando las dependencias"
    $missing = Invoke-Native $python @("-c", "import PySide6, pymupdf, PIL, certifi, segno, nacl.secret, PyInstaller") -AllowFailure
    if ($missing -ne 0) {
        Write-Host "   Instalando lo que falta..." -ForegroundColor Yellow
        $null = Invoke-Native $python @("-m", "pip", "install", "-r",
            (Join-Path $root "requirements-dev.txt")) `
            -FailureMessage "No se han podido instalar las dependencias"
    }

    # --- tests ------------------------------------------------------------
    if (-not $SkipTests) {
        Write-Step "Ejecutando los tests"
        Push-Location $root
        try {
            $null = Invoke-Native $python @("-m", "pytest", "tests", "-q") `
                -FailureMessage ("Los tests han fallado. " +
                    "Usa -SkipTests para compilar de todos modos.")
        } finally { Pop-Location }
    }

    # --- icono ------------------------------------------------------------
    Write-Step "Generando el icono"
    $null = Invoke-Native $python @((Join-Path $buildDir "make_icon.py")) `
        -FailureMessage "No se ha podido generar el icono"

    # --- metadatos del ejecutable ----------------------------------------
    Write-Step "Preparando los datos de version del ejecutable"
    $parts = [System.Collections.ArrayList]::new()
    foreach ($piece in $version.Split(".")) { $null = $parts.Add($piece) }
    while ($parts.Count -lt 4) { $null = $parts.Add("0") }
    $tuple = ($parts[0..3] -join ", ")
    $versionInfo = @"
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=($tuple), prodvers=($tuple),
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0,
    date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040a04b0', [
        StringStruct('CompanyName', '$appName'),
        StringStruct('FileDescription', 'Sellar y firmar PDFs en lote'),
        StringStruct('FileVersion', '$version'),
        StringStruct('InternalName', '$exeName'),
        StringStruct('OriginalFilename', '$exeName.exe'),
        StringStruct('ProductName', '$appName'),
        StringStruct('ProductVersion', '$version'),
        StringStruct('LegalCopyright', 'Los PDFs se procesan siempre en local.')])]),
    VarFileInfo([VarStruct('Translation', [1034, 1200])])
  ]
)
"@
    Set-Content -LiteralPath (Join-Path $buildDir "version_info.txt") `
        -Value $versionInfo -Encoding utf8

    # --- dejar libre la carpeta de salida ---------------------------------
    Write-Step "Preparando la carpeta de salida"
    $previous = Join-Path $outDir $exeName
    if ($OneFile) { $previous += ".exe" }
    if (-not (Close-ProcessesUsing -Folder $previous -Force:$Force)) {
        throw ("La compilación anterior sigue abierta y bloquea sus archivos. " +
               "Cierra la ventana de $appName y vuelve a ejecutar el script, " +
               "o usa -Force para que lo haga por ti.")
    }
    $script:lastRemoveError = $null
    if ((Test-Path -LiteralPath $previous -PathType Container) -and
        -not (Remove-Tree -Path $previous)) {
        $detail = ""
        if ($script:lastRemoveError) { $detail = " Detalle: $script:lastRemoveError" }
        throw ("No se ha podido vaciar '$outDir'.$detail`n" +
               "   Suele deberse a: la aplicación abierta, una ventana del " +
               "explorador dentro de esa carpeta, o el antivirus analizandola. " +
               "Cierra lo que la use y reintenta.")
    }
    if (-not (Remove-Tree -Path $workDir)) {
        throw "No se ha podido vaciar la carpeta de trabajo '$workDir'."
    }
    Write-Host "   Carpeta libre." -ForegroundColor DarkGray

    Write-Step "Compilando con PyInstaller (tarda unos minutos)"

    $env:STAMPER_ONEFILE = $(if ($OneFile) { "1" } else { "0" })
    Push-Location $root
    try {
        $null = Invoke-Native $python @(
            "-m", "PyInstaller", "--noconfirm", "--clean",
            "--log-level", "WARN",
            "--distpath", $outDir,
            "--workpath", $workDir,
            (Join-Path $buildDir "stamper.spec")
        ) -FailureMessage "PyInstaller ha fallado"
    } finally {
        Pop-Location
        Remove-Item Env:\STAMPER_ONEFILE -ErrorAction SilentlyContinue
    }

    # --- comprobación -----------------------------------------------------
    Write-Step "Comprobando el resultado"
    if ($OneFile) {
        $exePath = Join-Path $outDir "$exeName.exe"
    } else {
        $exePath = Join-Path $outDir "$exeName\$exeName.exe"
    }
    if (-not (Test-Path -LiteralPath $exePath)) {
        throw "No se ha generado $exePath"
    }

    $sizeMb = [math]::Round((Get-Item -LiteralPath $exePath).Length / 1MB, 1)
    Write-Host "   Ejecutable: $exePath ($sizeMb MB)"

    if (-not $OneFile) {
        $folder = Join-Path $outDir $exeName
        $totalMb = [math]::Round(((Get-ChildItem -LiteralPath $folder -Recurse -File |
            Measure-Object -Property Length -Sum).Sum / 1MB), 1)
        Write-Host "   Carpeta completa: $totalMb MB"

        Write-Step "Empaquetando en un .zip para distribuir"
        $arch = (& $python -c "import platform; print(platform.machine().lower().replace('amd64', 'x86_64'))")
        Set-Content -LiteralPath (Join-Path $folder "_internal/$exeName.version") -Value $version -Encoding ascii
        $zipPath = Join-Path $outDir "$exeName-$version-windows-$arch.zip"
        # Justo después de compilar, el antivirus suele estar analizando los
        # archivos recien escritos y los mantiene bloqueados un momento. Se
        # reintenta, y si no hay manera se avisa sin dar la compilación por
        # fallida: el ejecutable ya está hecho y funciona.
        $zipped = $false
        foreach ($attempt in 1..4) {
            try {
                Compress-Archive -LiteralPath $folder -DestinationPath $zipPath -Force `
                    -ErrorAction Stop
                $zipped = $true
                break
            } catch {
                if ($attempt -lt 4) {
                    Write-Host "   Archivos en uso; reintentando ($attempt/3)..." `
                        -ForegroundColor DarkGray
                    Start-Sleep -Seconds 3
                }
            }
        }
        if ($zipped) {
            $zipMb = [math]::Round((Get-Item -LiteralPath $zipPath).Length / 1MB, 1)
            $hash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
            "$hash  $(Split-Path -Leaf $zipPath)" | Set-Content -LiteralPath "$zipPath.sha256" -Encoding ascii
            Write-Host "   $zipPath ($zipMb MB)"
        } else {
            Write-Host "   No se ha podido crear el .zip (archivos en uso)." `
                -ForegroundColor Yellow
            Write-Host "   El ejecutable está listo; comprime la carpeta a mano." `
                -ForegroundColor Yellow
        }
    }

    if (-not $KeepWork -and (Test-Path -LiteralPath $workDir)) {
        $null = Remove-Tree -Path $workDir
    }

    Write-Host ""
    Write-Host "Listo. Ejecuta:" -ForegroundColor Green
    Write-Host "   $exePath"
    Write-Host ""
    Write-Host "Nota: Windows SmartScreen puede avisar la primera vez porque el" -ForegroundColor DarkGray
    Write-Host "ejecutable no está firmado. Para evitarlo hace falta un" -ForegroundColor DarkGray
    Write-Host "certificado de firma de código y usar signtool.exe." -ForegroundColor DarkGray
    exit 0

} catch {
    Write-Host ""
    Write-Host "La compilación ha fallado:" -ForegroundColor Red
    Write-Host "   $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
