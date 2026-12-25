# Exact built Harness assets replace private release URLs; Miniforge downloads are real.
param([Parameter(Mandatory=$true)][string]$Dist, [switch]$Cold, [string]$CondaExe, [string]$Evidence)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Windows integration check only.' }
if ($Cold -and $env:GITHUB_ACTIONS -ne 'true') { throw 'The real registry/cold check requires a disposable GitHub Actions runner.' }
$Dist = [IO.Path]::GetFullPath($Dist)
$buildInfo = Get-Content -LiteralPath (Join-Path $Dist 'build.json') -Raw | ConvertFrom-Json
if ([string]$buildInfo.version -notmatch '^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-beta)?\z') { throw 'Build version metadata is invalid.' }
$expectedVersion = 'HarnEX ' + $buildInfo.version
$base = Join-Path ([IO.Path]::GetTempPath()) ('harness-windows-check-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($base)
$binary = Join-Path $base 'command bin'
$data = Join-Path $base 'tool data'
$codexBin = Join-Path $data 'codex-bin'
$codexCommand = Join-Path $codexBin 'codex.cmd'
$originalPath = $env:Path
$originalCodexHome = $env:CODEX_HOME
$originalLabels = @($env:CONDA_PREFIX, $env:CONDA_DEFAULT_ENV, $env:CONDA_ENVS_PATH)
# Preserve the pre-existing environment that a name-based cold create could
# otherwise select. Check both metadata and the interpreter before and after.
$externalConda = @{}
foreach ($prefix in @($env:CONDA_PREFIX, (Join-Path $env:USERPROFILE '.conda\envs\harness'))) {
    if (-not $prefix) { continue }
    foreach ($relative in @('conda-meta\history', 'python.exe')) {
        $file = Join-Path $prefix $relative
        if (Test-Path -LiteralPath $file -PathType Leaf) {
            $externalConda[$file] = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
        }
    }
}
$registry = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', [bool]$Cold)
$oldPath = $registry.GetValue('Path', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
$oldKind = if ($null -ne $oldPath) { $registry.GetValueKind('Path') } else { $null }
$machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
$bootstrap = Join-Path $Dist 'install_harnex.ps1'
$options = @{DataDir=$data; BinDir=$binary; AutoUpdate='off'; Existing='reuse'}
if ($Cold) { $options.CondaHome = Join-Path $base 'miniforge' }
else { $options.CondaExe = $CondaExe; $options.NoModifyPath = $true }
function Invoke-WebRequest {
    param($Uri, $OutFile, [switch]$UseBasicParsing, $TimeoutSec)
    if ($Uri -like 'https://github.com/sholee-pt/HarnEX/releases/download/v*/*') {
        $asset = Join-Path $Dist ([Uri]$Uri).Segments[-1]
        if (-not (Test-Path -LiteralPath $asset -PathType Leaf)) { throw 'Unexpected Harness asset request.' }
        Copy-Item -LiteralPath $asset -Destination $OutFile
    } else {
        Microsoft.PowerShell.Utility\Invoke-WebRequest -UseBasicParsing -TimeoutSec $TimeoutSec -Uri $Uri -OutFile $OutFile
    }
}
function Get-ToolState {
    $result = @{}
    foreach ($folder in @($data, $binary)) {
        Get-ChildItem -LiteralPath $folder -Recurse -File | ForEach-Object {
            $result[$_.FullName] = ((Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash + ':' + $_.LastWriteTimeUtc.Ticks)
        }
    }
    return $result
}
try {
    if ($Cold) {
        $env:CODEX_HOME = Join-Path $base 'codex home'
        [void][IO.Directory]::CreateDirectory($env:CODEX_HOME)
        if (-not $Evidence) { $Evidence = Join-Path $base 'windows-official-relay.json' }
    }
    & ([scriptblock]::Create([IO.File]::ReadAllText($bootstrap))) @options
    foreach ($file in $externalConda.Keys) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf) -or
            (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -cne $externalConda[$file]) {
            throw 'Cold installation changed an existing Conda environment.'
        }
    }
    $command = Join-Path $binary 'harnex.cmd'
    $version = & $command --version
    if ($LASTEXITCODE -ne 0 -or ($version -join [Environment]::NewLine).Trim() -cne $expectedVersion) { throw 'Installed Windows command version failed.' }
    & $command --help
    if ($LASTEXITCODE -ne 0) { throw 'Installed Windows command help failed.' }
    $recoveryHelp = & $command recover-pointer --help
    if ($LASTEXITCODE -ne 0 -or ($recoveryHelp -join ' ') -notmatch '--confirm DIGEST') { throw 'Installed recovery command help failed.' }
    if (($originalLabels -join '|') -cne (@($env:CONDA_PREFIX, $env:CONDA_DEFAULT_ENV, $env:CONDA_ENVS_PATH) -join '|')) {
        throw 'Installer modified caller Conda environment.'
    }
    $registered = $registry.GetValue('Path', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
    if ($Cold) {
        if (@($registered -split ';' | Where-Object { $_ -ieq $binary }).Count -ne 1) { throw 'User PATH entry missing or duplicated.' }
        if ((Get-Command harnex).Source -ine $command) { throw 'Current PowerShell command discovery failed.' }
        if (@($registered -split ';' | Where-Object { $_ -ieq $codexBin }).Count -ne 1) { throw 'Codex PATH entry missing or duplicated.' }
        if ((Get-Command codex).Source -ine $codexCommand) { throw 'Current PowerShell official Codex discovery failed.' }
        $env:Path = "$codexBin;$binary;$env:SystemRoot\System32;$env:SystemRoot"
        $child = & "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command 'harnex --version'
        if ($LASTEXITCODE -ne 0 -or ($child -join [Environment]::NewLine).Trim() -cne $expectedVersion) { throw 'Fresh PowerShell command failed.' }
        $python = Join-Path $options.CondaHome 'envs\harness\python.exe'
        $active = Get-Content -LiteralPath (Join-Path $data 'active.json') -Raw | ConvertFrom-Json
        $releaseRoot = Join-Path $data ('releases\' + $active.releaseId)
        & $python -B (Join-Path $PSScriptRoot 'verify_windows_relay.py') --data $data --output $Evidence
        if ($LASTEXITCODE -ne 0) { throw 'Official Windows Codex and Auto relay check failed.' }
        $official = Get-Content -LiteralPath $Evidence -Raw | ConvertFrom-Json
        $childCodex = & "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command 'codex --version'
        if ($LASTEXITCODE -ne 0 -or ($childCodex -join '').Trim() -cne ('codex-cli ' + $official.codex)) { throw 'Fresh PowerShell Codex command failed.' }
        # No system/Conda Git on PATH: validate the bundled Git fallback in a real child.
        $probe = "import sys; sys.path.insert(0, sys.argv[1]); from harness_cli.distribution import _git; print(_git(['--version'], timeout=15).stdout.decode())"
        & $python -B -c $probe $releaseRoot
        if ($LASTEXITCODE -ne 0) { throw 'Bundled Git fallback failed.' }
    } elseif ($registered -cne $oldPath -or (Test-Path -LiteralPath $codexCommand)) { throw '-NoModifyPath changed PATH or registered Codex.' }
    $before = Get-ToolState
    & ([scriptblock]::Create([IO.File]::ReadAllText($bootstrap))) @options
    $after = Get-ToolState
    if ($before.Count -ne $after.Count) { throw 'Repeat installation changed file count.' }
    foreach ($key in $before.Keys) { if ($after[$key] -cne $before[$key]) { throw "Repeat installation changed bytes or mtime: $key" } }
    if ($registry.GetValue('Path', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames) -cne $registered) { throw 'Repeat installation changed PATH.' }
    $project = Join-Path $base 'project'
    [void][IO.Directory]::CreateDirectory($project)
    & $command init --project $project --dry-run
    if ($LASTEXITCODE -ne 0 -or @(Get-ChildItem -LiteralPath $project -Force).Count) { throw 'Init dry-run wrote project data.' }
    if ($Cold) {
        # Simulate losing only the tool registration. Preserve the independent Codex entry for uninstall.
        $withoutTool = @($registered -split ';' | Where-Object { $_ -ine $binary }) -join ';'
        $registry.SetValue('Path', $withoutTool, $registry.GetValueKind('Path'))
        & $command init --project $project --install-only
        if ($LASTEXITCODE -ne 0) { throw 'Installed init failed.' }
        $restored = $registry.GetValue('Path', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        if (@($restored -split ';' | Where-Object { $_ -ieq $binary }).Count -ne 1) { throw 'Init failed to restore PATH registration.' }
    }
    if ([Environment]::GetEnvironmentVariable('Path', 'Machine') -cne $machinePath) { throw 'Machine PATH changed.' }
    $uninstallBefore = Get-ToolState
    & $command uninstall --dry-run
    if ($LASTEXITCODE -ne 0) { throw 'Installed uninstall preview failed.' }
    $previousErrorPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'  # Expected native stderr on PowerShell 5.1.
        'yes' | & $command uninstall 2>&1 | Out-Host
    } finally { $ErrorActionPreference = $previousErrorPreference }
    if ($LASTEXITCODE -eq 0) { throw 'Piped yes bypassed interactive uninstall confirmation.' }
    $uninstallAfter = Get-ToolState
    if ($uninstallBefore.Count -ne $uninstallAfter.Count) { throw 'Uninstall preview/refusal changed file count.' }
    foreach ($key in $uninstallBefore.Keys) { if ($uninstallAfter[$key] -cne $uninstallBefore[$key]) { throw 'Uninstall preview/refusal changed files.' } }
    $active = Get-Content -LiteralPath (Join-Path $data 'active.json') -Raw | ConvertFrom-Json
    $projectBefore = @(Get-ChildItem -LiteralPath $project -Recurse -File | ForEach-Object { $_.FullName + ':' + (Get-FileHash -LiteralPath $_.FullName).Hash }) -join '|'
    # Adapt terminal detection only; run the actual installed Python launcher and
    # interactive input branch. CI itself has no interactive Windows console.
    $confirmationProbe = Join-Path $base 'confirm-uninstall.py'
    # Use an explicit byte pipe rather than PowerShell's host-dependent text
    # pipeline. Observe the real input() result without replacing its answer.
    [IO.File]::WriteAllText($confirmationProbe, @'
import subprocess, sys
adapter = """
import builtins, runpy, sys
raw = sys.stdin.buffer.peek(16)
print('Fixture confirmation bytes: ' + raw.hex(), flush=True)
assert raw == b'yes\\n', 'Unexpected confirmation transport'
original_input = builtins.input
def observed_input(prompt):
    try:
        answer = original_input(prompt)
    except EOFError:
        print('Fixture confirmation: EOF', flush=True)
        raise
    print('Fixture confirmation code points: ' + repr([ord(c) for c in answer]), flush=True)
    return answer
builtins.input = observed_input
sys.stdin.isatty = lambda: True
sys.stdout.isatty = lambda: True
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
result = subprocess.run([sys.executable, '-B', '-c', adapter, *sys.argv[1:]], input=b'yes\n')
raise SystemExit(result.returncode)
'@)
    & $active.python -B $confirmationProbe (Join-Path $data 'launcher.py') uninstall
    $confirmationExit = $LASTEXITCODE
    if ($confirmationExit -ne 0 -or (Test-Path -LiteralPath $data) -or (Test-Path -LiteralPath $command)) { throw 'Confirmed installed CLI removal failed.' }
    $projectAfter = @(Get-ChildItem -LiteralPath $project -Recurse -File | ForEach-Object { $_.FullName + ':' + (Get-FileHash -LiteralPath $_.FullName).Hash }) -join '|'
    if ($projectAfter -cne $projectBefore) { throw 'Uninstall changed the project.' }
    if ($Cold) {
        $cleanupDeadline = [DateTime]::UtcNow.AddMinutes(5)
        while ((Test-Path -LiteralPath $options.CondaHome) -and [DateTime]::UtcNow -lt $cleanupDeadline) { Start-Sleep -Seconds 2 }
        if (Test-Path -LiteralPath $options.CondaHome) {
            Get-ChildItem -LiteralPath $options.CondaHome -Recurse -File | Select-Object -First 20 FullName | Out-Host
            Get-ChildItem -Path ([IO.Path]::GetTempPath() + 'harness-codex-cleanup-*\error.txt') -ErrorAction SilentlyContinue | Get-Content | Out-Host
            throw 'Owned Windows runtime cleanup did not complete.'
        }
    }
    foreach ($file in $externalConda.Keys) {
        if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -cne $externalConda[$file]) { throw 'Uninstall changed pre-existing Conda files.' }
    }
    if (@($registry.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames) -split ';' | Where-Object { $_ -ieq $binary -or $_ -ieq $codexBin }).Count) { throw 'Uninstall left a dedicated bin directory in user PATH.' }
    @{verified=$true; platform='Windows'; powershell=$PSVersionTable.PSVersion.ToString(); cold=[bool]$Cold;
      harnessTransport='exact local release assets'; miniforgeTransport=$(if ($Cold) {'real official HTTPS download'} else {'existing Conda'});
      version=$version; repeatBytesAndMtime=$true; callerEnvironmentPreserved=$true; projectDryRun=$true;
      realUserPathTest=[bool]$Cold; installedCliUninstall=$true; uninstallTerminalDetection='adapted for noninteractive CI';
      uninstallConfirmationTransport='Python subprocess byte pipe; input() answer observed unchanged';
      uninstallKeptProjectAndReusedConda=$true; ownedRuntimeRemoved=[bool]$Cold; existingCondaFilesPreserved=$externalConda.Count;
      nativeCodexExecuted=[bool]$Cold; officialAutoRelay=[bool]$Cold; modelTurn=$false; evidenceDirectory=$base} | ConvertTo-Json
} finally {
    if ($Cold) {
        if ($null -eq $oldPath) { $registry.DeleteValue('Path', $false) } else { $registry.SetValue('Path', $oldPath, $oldKind) }
    }
    $registry.Dispose()
    $env:Path = $originalPath
    $env:CODEX_HOME = $originalCodexHome
}
