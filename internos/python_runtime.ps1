$script:CiceronPythonMinimumMinor = 12
$script:CiceronPythonMaximumMinor = 14
$script:CiceronLocalPythonVersion = '3.14.10'
$script:CiceronLocalPythonUrl = 'https://www.python.org/ftp/python/3.14.10/python-3.14.10-amd64.exe'
$script:CiceronLocalPythonSha256 = '92480239264744fe0386a1bd8275786fefa126e3129e56a68e22b52c73329965'

function Test-CiceronPythonSupported($Info) {
    return ($Info -and $Info.Major -eq 3 -and
        $Info.Minor -ge $script:CiceronPythonMinimumMinor -and
        $Info.Minor -le $script:CiceronPythonMaximumMinor -and
        $Info.ReleaseLevel -eq 'final' -and !$Info.FreeThreaded -and
        $Info.Machine -in @('amd64','x86_64') -and $Info.Bits -eq 64)
}

function Get-CiceronPythonInfo([string]$Path) {
    if (!$Path -or !(Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    try { $fullPath = [IO.Path]::GetFullPath($Path) } catch { return $null }
    $windowsApps = Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps'
    if ($fullPath.StartsWith([IO.Path]::GetFullPath($windowsApps) + '\',[StringComparison]::OrdinalIgnoreCase)) { return $null }
    $probe = 'import platform, sys; print(sys.executable); print(sys.version_info); print(platform.machine()); print(sys.maxsize)'
    try {
        $output = @(& $fullPath -I -B -c $probe 2>$null)
        if ($LASTEXITCODE -ne 0 -or $output.Count -lt 4) { return $null }
        $versionLine = [string]$output[1]
        if ($versionLine -notmatch 'major=(\d+),\s*minor=(\d+),\s*micro=(\d+),\s*releaselevel=''([^'']+)''') { return $null }
        $major = [int]$Matches[1]
        $minor = [int]$Matches[2]
        $version = "$major.$minor.$([int]$Matches[3])"
        $releaseLevel = [string]$Matches[4]
        $machine = ([string]$output[2]).Trim().ToLowerInvariant()
        $bits = if ([long]$output[3] -gt 4294967295) { 64 } else { 32 }
        return [pscustomobject]@{
            Path = [IO.Path]::GetFullPath(([string]$output[0]).Trim())
            Major = $major
            Minor = $minor
            Version = $version
            ReleaseLevel = $releaseLevel
            FreeThreaded = $false
            Machine = $machine
            Bits = $bits
        }
    } catch { return $null }
}

function Get-CiceronPythonCandidates([string]$Root) {
    $candidates = New-Object System.Collections.ArrayList
    $seen = @{}
    $addCandidate = {
        param([string]$CandidatePath, [string]$Origin)
        if (!$CandidatePath) { return }
        $CandidatePath = $CandidatePath.Trim().Trim('"')
        try { $inputKey = [IO.Path]::GetFullPath($CandidatePath).ToLowerInvariant() } catch { return }
        if ($seen.ContainsKey($inputKey)) { return }
        $info = Get-CiceronPythonInfo $CandidatePath
        if (!(Test-CiceronPythonSupported $info)) { return }
        $key = $info.Path.ToLowerInvariant()
        if ($seen.ContainsKey($key)) { return }
        $seen[$inputKey] = $true
        $seen[$key] = $true
        [void]$candidates.Add([pscustomobject]@{
            Path = $info.Path
            Major = $info.Major
            Minor = $info.Minor
            Version = $info.Version
            Origin = $Origin
        })
    }

    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($launcher) {
        foreach ($line in @(& $launcher.Source -0p 2>$null)) {
            if ($line -match '^\s*-\s*(?:V:)?(?<tag>3\.\d+)(?<free>t)?(?:-32|-64|-arm64)?\s+\*?\s+(?<path>.+?)\s*$') {
                if ($Matches.free) { continue }
                $candidatePath = $Matches.path
                & $addCandidate $candidatePath 'Global'
            }
        }
    }

    foreach ($name in @('python.exe','python3.exe','python3.14.exe','python3.13.exe','python3.12.exe')) {
        $command = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($command -and $command.Source) { & $addCandidate $command.Source 'Global' }
    }

    if ($Root) {
        $localPython = Join-Path $Root ('.runtime\python-' + $script:CiceronLocalPythonVersion + '\python.exe')
        if (Test-Path -LiteralPath $localPython -PathType Leaf) { & $addCandidate $localPython 'Local' }
    }

    return @($candidates | Sort-Object `
        @{ Expression = { if ($_.Origin -eq 'Global') { 0 } else { 1 } } }, `
        @{ Expression = { [Version]$_.Version }; Descending = $true })
}

function Install-CiceronLocalPython([string]$Root) {
    if (!$Root) { throw 'Falta la carpeta donde instalar Python para Cicerón.' }
    $rootPath = [IO.Path]::GetFullPath($Root)
    $runtimeRoot = Join-Path $rootPath '.runtime'
    $pythonRoot = Join-Path $runtimeRoot ('python-' + $script:CiceronLocalPythonVersion)
    $python = Join-Path $pythonRoot 'python.exe'
    $existing = Get-CiceronPythonInfo $python
    if (Test-CiceronPythonSupported $existing) { return [pscustomobject]@{ Path=$existing.Path; Major=$existing.Major; Minor=$existing.Minor; Version=$existing.Version; Origin='Local' } }
    if (Test-Path -LiteralPath $pythonRoot) { throw "La carpeta del Python local ya existe pero no es utilizable; se conserva: $pythonRoot" }

    New-Item -ItemType Directory -Path $runtimeRoot -Force | Out-Null
    $download = Join-Path $runtimeRoot ('.python-' + $script:CiceronLocalPythonVersion + '-' + [guid]::NewGuid().ToString('N') + '.exe')
    $oldProtocols = [Net.ServicePointManager]::SecurityProtocol
    try {
        [Net.ServicePointManager]::SecurityProtocol = $oldProtocols -bor [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $script:CiceronLocalPythonUrl -OutFile $download -UseBasicParsing
        $downloadHash = (Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($downloadHash -cne $script:CiceronLocalPythonSha256) { throw 'La huella del instalador Python no coincide; no se ejecutó.' }
        $arguments = @(
            '/quiet', 'InstallAllUsers=0', ('TargetDir="' + $pythonRoot + '"'),
            'Include_launcher=0', 'Include_pip=1', 'Include_exe=1', 'Include_lib=1',
            'Include_dev=1', 'Include_tools=1', 'Include_tcltk=0', 'Include_doc=0',
            'Include_test=0', 'PrependPath=0', 'AppendPath=0', 'AssociateFiles=0', 'Shortcuts=0'
        )
        $process = Start-Process -FilePath $download -ArgumentList $arguments -Wait -PassThru -WindowStyle Hidden
        if ($process.ExitCode -ne 0) { throw "El instalador local de Python terminó con código $($process.ExitCode)." }
        $installed = Get-CiceronPythonInfo $python
        if (!(Test-CiceronPythonSupported $installed) -or $installed.Version -notlike '3.14.*') {
            throw 'El intérprete local instalado no pasó la verificación de versión y arquitectura.'
        }
        return [pscustomobject]@{ Path=$installed.Path; Major=$installed.Major; Minor=$installed.Minor; Version=$installed.Version; Origin='Local' }
    } finally {
        [Net.ServicePointManager]::SecurityProtocol = $oldProtocols
        if (Test-Path -LiteralPath $download -PathType Leaf) { Remove-Item -LiteralPath $download -Force -ErrorAction SilentlyContinue }
    }
}
