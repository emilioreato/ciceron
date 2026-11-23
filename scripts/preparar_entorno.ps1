param([switch]$Comprobar)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Push-Location $root
try {
    . (Join-Path $root 'internos\python_runtime.ps1')
    $environment = Join-Path $root '.venv'
    $python = Join-Path $environment 'Scripts\python.exe'
    $marker = Join-Path $environment '.ciceron-root'
    $verify = @'
import importlib.metadata as metadata
import importlib.util
from pathlib import Path
import sys

import OpenGL
import PySide6.QtWidgets

expected_minor = int(sys.argv[3])
assert sys.version_info[:2] == (3, expected_minor)
assert 12 <= expected_minor <= 14
assert importlib.util.find_spec('dxcam') is not None
for requirement_file in sys.argv[1:3]:
    for line in Path(requirement_file).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('-r '):
            continue
        name, version = line.split('==')
        assert metadata.version(name) == version
assert Path('.venv/.ciceron-root').read_text(encoding='utf-8').strip() == sys.prefix
'@

    $candidates = @(Get-CiceronPythonCandidates $root)
    if ($Comprobar) {
        if ($candidates.Count -eq 0 -or !(Test-Path -LiteralPath $python -PathType Leaf) -or
            !(Test-Path -LiteralPath $marker -PathType Leaf)) {
            Write-Error 'No se encontró un entorno de Cicerón verificable con un Python compatible.'
            exit 1
        }
        $installedPython = Get-CiceronPythonInfo $python
        if (!(Test-CiceronPythonSupported $installedPython) -or $installedPython.Minor -ne $candidates[0].Minor) {
            Write-Error "El entorno no usa la versión compatible más reciente detectada (Python $($candidates[0].Version))."
            exit 1
        }
        & $python -B -c $verify (Join-Path $root 'requirements-runtime.txt') (Join-Path $root 'requirements.txt') ([string]$installedPython.Minor)
        if ($LASTEXITCODE -ne 0) {
            Write-Error 'Falta una dependencia o su versión no coincide con los requisitos de Cicerón.'
            exit 1
        }
        $prefix = & $python -I -B -c 'import sys; print(sys.prefix)'
        if ($LASTEXITCODE -ne 0 -or ([string](Get-Content -LiteralPath $marker -Raw)).Trim() -ne ([string]$prefix).Trim()) {
            Write-Error 'La ubicación registrada del entorno de Cicerón no coincide con su carpeta.'
            exit 1
        }
        Write-Host "Entorno verificado con Python $($installedPython.Version)."
        exit 0
    }

    function Move-DevEnvironmentAside([string]$Environment) {
        if (!(Test-Path -LiteralPath $Environment)) { return }
        $item = Get-Item -LiteralPath $Environment -Force
        $resolved = (Resolve-Path -LiteralPath $Environment).Path
        if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            $resolved -ne [IO.Path]::GetFullPath($Environment)) { throw "Ruta de entorno de desarrollo inesperada; se conserva: $resolved" }
        Move-Item -LiteralPath $resolved -Destination ($Environment + '.anterior-' + [guid]::NewGuid().ToString('N'))
    }

    function New-DevEnvironmentWithPython([string]$Environment, [string]$Verify, $Candidate) {
        & $Candidate.Path -B -m venv $Environment
        if ($LASTEXITCODE -ne 0) { throw "No se pudo crear el entorno con Python $($Candidate.Version)." }
        $python = Join-Path $Environment 'Scripts\python.exe'
        & $python -m pip install --disable-pip-version-check -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw "Falló la instalación de dependencias con Python $($Candidate.Version)." }
        $prefix = & $python -I -B -c 'import sys; print(sys.prefix)'
        if ($LASTEXITCODE -ne 0) { throw 'No se pudo leer la ruta del entorno de desarrollo.' }
        [IO.File]::WriteAllText((Join-Path $Environment '.ciceron-root'), ([string]$prefix).Trim())
        & $python -B -c $Verify (Join-Path $root 'requirements-runtime.txt') (Join-Path $root 'requirements.txt') ([string]$Candidate.Minor)
        if ($LASTEXITCODE -ne 0) { throw "El entorno no pasó la verificación con Python $($Candidate.Version)." }
    }

    $failures = New-Object System.Collections.ArrayList
    $localAttempted = $false
    foreach ($candidate in $candidates) {
        if ($candidate.Origin -eq 'Local') { $localAttempted = $true }
        if ((Test-Path -LiteralPath $python -PathType Leaf) -and (Test-Path -LiteralPath $marker -PathType Leaf)) {
            $installedPython = Get-CiceronPythonInfo $python
            if ((Test-CiceronPythonSupported $installedPython) -and $installedPython.Minor -eq $candidate.Minor) {
                & $python -B -c $verify (Join-Path $root 'requirements-runtime.txt') (Join-Path $root 'requirements.txt') ([string]$candidate.Minor)
                $prefix = & $python -I -B -c 'import sys; print(sys.prefix)'
                if ($LASTEXITCODE -eq 0 -and ([string](Get-Content -LiteralPath $marker -Raw)).Trim() -eq ([string]$prefix).Trim()) { return }
            }
            Move-DevEnvironmentAside $environment
        } elseif (Test-Path -LiteralPath $environment) {
            Move-DevEnvironmentAside $environment
        }
        try {
            New-DevEnvironmentWithPython $environment $verify $candidate
            Write-Host "Entorno preparado con Python $($candidate.Version)."
            return
        } catch {
            [void]$failures.Add("Python $($candidate.Version): $($_.Exception.Message)")
            Move-DevEnvironmentAside $environment
        }
    }

    if (!$localAttempted) {
        try {
            $local = Install-CiceronLocalPython $root
            New-DevEnvironmentWithPython $environment $verify $local
            Write-Host "Entorno preparado con Python local $($local.Version)."
            return
        } catch {
            [void]$failures.Add("Python local: $($_.Exception.Message)")
            Move-DevEnvironmentAside $environment
        }
    }
    throw ('No se pudo preparar el entorno de desarrollo. ' + ($failures -join ' '))
} finally {
    Pop-Location
}
