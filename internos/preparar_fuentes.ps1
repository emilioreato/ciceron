function Test-CiceronRuntime([string]$Runtime) {
    return (Test-Path -LiteralPath (Join-Path $Runtime 'base_library.zip') -PathType Leaf) -or
        ((Test-Path -LiteralPath (Join-Path $Runtime 'src\ciceron.pyw') -PathType Leaf) -and
         (Test-Path -LiteralPath (Join-Path $Runtime 'entorno.txt') -PathType Leaf) -and
         (Test-Path -LiteralPath (Join-Path $Runtime 'requirements-runtime.txt') -PathType Leaf))
}

. (Join-Path $PSScriptRoot 'python_runtime.ps1')

function Move-CiceronEnvironmentAside([string]$Environment) {
    if (!(Test-Path -LiteralPath $Environment)) { return }
    $item = Get-Item -LiteralPath $Environment -Force
    $resolved = (Resolve-Path -LiteralPath $Environment).Path
    if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $resolved -ne [IO.Path]::GetFullPath($Environment)) { throw "Ruta de entorno inesperada; se conserva: $resolved" }
    $retired = $Environment + '.anterior-' + [guid]::NewGuid().ToString('N')
    Move-Item -LiteralPath $resolved -Destination $retired
}

function New-CiceronEnvironmentWithPython([string]$Environment, [string]$Requirements, [string]$Seed, $Candidate, [string]$Verify) {
    $python = Join-Path $Environment 'Scripts\python.exe'
    $seedPython = if ($Seed) { Join-Path $Seed 'Scripts\python.exe' }
    $useSeed = $false
    if ($seedPython -and (Test-Path -LiteralPath $seedPython -PathType Leaf)) {
        & $seedPython -B -c $Verify $Requirements ([string]$Candidate.Minor)
        $useSeed = $LASTEXITCODE -eq 0
    }

    New-Item -ItemType Directory -Path (Split-Path -Parent $Environment) -Force | Out-Null
    if ($useSeed) {
        & $Candidate.Path -B -m venv --without-pip $Environment
    } else {
        & $Candidate.Path -B -m venv $Environment
    }
    if ($LASTEXITCODE -ne 0) { throw "No se pudo crear un entorno con Python $($Candidate.Version)." }

    if ($useSeed) {
        Copy-Item -LiteralPath (Join-Path $Seed 'Lib\site-packages') -Destination (Join-Path $Environment 'Lib') -Recurse -Force
    } else {
        & $python -m pip install --disable-pip-version-check -r $Requirements
        if ($LASTEXITCODE -ne 0) { throw "Falló la instalación de dependencias con Python $($Candidate.Version)." }
    }

    & $python -B -c $Verify $Requirements ([string]$Candidate.Minor)
    if ($LASTEXITCODE -ne 0) { throw "El entorno no pasó la verificación con Python $($Candidate.Version)." }
    [IO.File]::WriteAllText((Join-Path $Environment 'ubicacion.txt'), $Environment)
}

function Initialize-CiceronEnvironment([string]$Root, [string]$Runtime, [string]$Seed) {
    $reference = Join-Path $Runtime 'entorno.txt'
    if (!(Test-Path -LiteralPath $reference -PathType Leaf)) { return }
    $requirements = Join-Path $Runtime 'requirements-runtime.txt'
    $key = (Get-FileHash -LiteralPath $requirements -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($key -cne ([string](Get-Content -LiteralPath $reference -Raw)).Trim()) { throw 'La referencia al entorno no coincide con las dependencias.' }
    $parent = Join-Path $Root '.entornos'
    $environment = Join-Path $parent $key
    $python = Join-Path $environment 'Scripts\python.exe'
    $marker = Join-Path $environment 'ubicacion.txt'
    $verify = @"
import importlib.metadata as metadata
import importlib.util
from pathlib import Path
import sys

import OpenGL
import PySide6.QtWidgets

expected_minor = int(sys.argv[2])
assert sys.version_info[:2] == (3, expected_minor)
assert 12 <= expected_minor <= 14
assert importlib.util.find_spec('dxcam') is not None
for line in Path(sys.argv[1]).read_text().splitlines():
    if line.strip():
        name, version = line.strip().split('==')
        assert metadata.version(name) == version
"@

    $candidates = @(Get-CiceronPythonCandidates $Root)
    if ((Test-Path -LiteralPath $python -PathType Leaf) -and
        (Test-Path -LiteralPath (Join-Path $environment 'Scripts\pythonw.exe') -PathType Leaf)) {
        $installedPython = Get-CiceronPythonInfo $python
        if (Test-CiceronPythonSupported $installedPython) {
            & $python -B -c $verify $requirements ([string]$installedPython.Minor)
            if ($LASTEXITCODE -eq 0) {
                if ((Test-Path -LiteralPath $marker -PathType Leaf) -and
                    ([string](Get-Content -LiteralPath $marker -Raw -Encoding UTF8)).Trim() -eq $environment) { return }
                $rebase = @($candidates | Where-Object { $_.Minor -eq $installedPython.Minor } | Select-Object -First 1)
                $rebasePath = if ($rebase.Count -gt 0) { $rebase[0].Path } else { $python }
                & $rebasePath -B -m venv --without-pip $environment
                if ($LASTEXITCODE -eq 0) {
                    [IO.File]::WriteAllText($marker, $environment)
                    & $python -B -c $verify $requirements ([string]$installedPython.Minor)
                    if ($LASTEXITCODE -eq 0) { return }
                }
            }
        }
        Move-CiceronEnvironmentAside $environment
    } elseif (Test-Path -LiteralPath $environment) {
        Move-CiceronEnvironmentAside $environment
    }

    $failures = New-Object System.Collections.ArrayList
    $localAttempted = $false
    foreach ($candidate in $candidates) {
        if ($candidate.Origin -eq 'Local') { $localAttempted = $true }
        try {
            New-CiceronEnvironmentWithPython $environment $requirements $Seed $candidate $verify
            return
        } catch {
            [void]$failures.Add("Python $($candidate.Version): $($_.Exception.Message)")
            Move-CiceronEnvironmentAside $environment
        }
    }

    if (!$localAttempted) {
        try {
            $local = Install-CiceronLocalPython $Root
            New-CiceronEnvironmentWithPython $environment $requirements $Seed $local $verify
            return
        } catch {
            [void]$failures.Add("Python local: $($_.Exception.Message)")
            Move-CiceronEnvironmentAside $environment
        }
    }
    if ($failures.Count -gt 0) { throw ('No se pudo preparar un Python compatible para Cicerón. ' + ($failures -join ' ')) }
    throw 'No hay un Python estable compatible disponible y no se pudo preparar el intérprete local.'
}
function New-CiceronSourceBundle([string]$Repository, [string]$Output, [string]$Root, [string]$Seed) {
    $runtime = Join-Path $Output '_internal'
    $src = Join-Path $Repository 'src'
    $assets = Join-Path $Repository 'assets'
    $extension = Join-Path $Repository 'navegador\extension'
    $before = @(Get-TreeHashes $src -Source; Get-TreeHashes $assets; Get-TreeHashes $extension -Extension)
    New-Item -ItemType Directory -Path $runtime -Force | Out-Null
    Copy-SafeTree -From $src -To (Join-Path $runtime 'src') -SkipTransient
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'ejecutar_fuentes.py') -Destination $runtime
    Copy-SafeTree -From $assets -To (Join-Path $runtime 'assets')
    $birthday = Join-Path $Repository 'paquetes\happy-birthday'
    if (Test-Path -LiteralPath $birthday -PathType Container) {
        $panels = Join-Path $runtime 'paquetes\happy-birthday'
        New-Item -ItemType Directory -Path $panels -Force | Out-Null
        $files = @('ciceron.json','LEEME.txt','icono.ico','icono.png','qt_agenda.py','birthdays.py',
            'startup.py','windows_tray.py','happy_birthday.pyw','startup_bootstrap.pyw','annual.py',
            'ui_common.py','glass.py')
        foreach ($file in $files) {
            Copy-Item -LiteralPath (Join-Path $birthday $file) -Destination $panels
        }
    }
    Copy-SafeTree -From $extension -To (Join-Path $Output '00 EXTENSION') -SkipTransient -AtRoot
    $requirements = Join-Path $runtime 'requirements-runtime.txt'
    Copy-Item -LiteralPath (Join-Path $Repository 'requirements-runtime.txt') -Destination $requirements
    Set-Content -LiteralPath (Join-Path $runtime 'entorno.txt') -Value ((Get-FileHash -LiteralPath $requirements).Hash.ToLowerInvariant()) -Encoding Ascii
    $after = @(Get-TreeHashes $src -Source; Get-TreeHashes $assets; Get-TreeHashes $extension -Extension)
    $copied = @(Get-TreeHashes (Join-Path $runtime 'src') -Source; Get-TreeHashes (Join-Path $runtime 'assets'); Get-TreeHashes (Join-Path $Output '00 EXTENSION') -Extension)
    if (($before -join "`n") -cne ($after -join "`n") -or ($before -join "`n") -cne ($copied -join "`n")) {
        throw 'La revisión cambió durante la copia. Vuelve a ejecutar Instalar.bat cuando termine la edición o usa una copia aislada.'
    }
    Initialize-CiceronEnvironment $Root $runtime $Seed
    $launcher = Join-Path $PSScriptRoot 'lanzador.cs'
    $icon = Join-Path $runtime 'assets\ciceron.ico'
    $hash = (Get-FileHash -LiteralPath $launcher).Hash + (Get-FileHash -LiteralPath $icon).Hash
    $cache = Join-Path (Join-Path $Root '.entornos') ('lanzador-' + $hash.Substring(0,16) + $hash.Substring(64,16))
    if (!(Test-Path -LiteralPath (Join-Path $cache 'Ciceron.exe') -PathType Leaf) -or
        !(Test-Path -LiteralPath (Join-Path $cache 'CiceronHost.exe') -PathType Leaf)) {
        $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
        if (!(Test-Path -LiteralPath $compiler)) { $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
        if (!(Test-Path -LiteralPath $compiler)) { throw 'No se encontró el compilador de .NET Framework para preparar los lanzadores.' }
        New-Item -ItemType Directory -Path $cache -Force | Out-Null
        foreach ($mode in @('winexe','exe')) {
            $name = if ($mode -eq 'winexe') { 'Ciceron.exe' } else { 'CiceronHost.exe' }
            $exe = Join-Path $cache $name
            & $compiler /nologo /codepage:65001 "/target:$mode" /optimize+ /reference:System.Windows.Forms.dll "/win32icon:$icon" "/out:$exe" $launcher
            if ($LASTEXITCODE -ne 0) { throw 'No se pudo preparar el lanzador de Windows.' }
        }
    }
    foreach ($name in @('Ciceron.exe','CiceronHost.exe')) {
        Copy-Item -LiteralPath (Join-Path $cache $name) -Destination $Output
    }
}
