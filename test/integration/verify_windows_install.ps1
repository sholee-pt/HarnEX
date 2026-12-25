# Exact built Harness assets replace private release URLs; Miniforge downloads are real.
param([Parameter(Mandatory=$true)][string]$Dist, [switch]$Cold, [string]$CondaExe, [string]$Evidence, [switch]$UpgradeFromPublic)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Windows integration check only.' }
if ($Cold -and $env:GITHUB_ACTIONS -ne 'true') { throw 'The real registry/cold check requires a disposable GitHub Actions runner.' }
if ($UpgradeFromPublic -and -not $Cold) { throw 'Public migration verification requires a disposable cold runner.' }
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
$command = Join-Path $binary 'harnex.cmd'
$legacy = Join-Path $base 'public-0364'
$options = @{DataDir=$data; BinDir=$binary; AutoUpdate='off'; Existing='reuse'}
if ($Cold) { $options.CondaHome = Join-Path $base 'miniforge' }
else { $options.CondaExe = $CondaExe; $options.NoModifyPath = $true }
function Invoke-WebRequest {
    param($Uri, $OutFile, [switch]$UseBasicParsing, $TimeoutSec)
    if ($Uri -like 'https://github.com/sholee-pt/HarnEX/releases/download/v*/*') {
        $folder = if ($UpgradeFromPublic -and $Uri -like '*/v0.36.4-beta/*') { $legacy } else { $Dist }
        $asset = Join-Path $folder ([Uri]$Uri).Segments[-1]
        if (-not (Test-Path -LiteralPath $asset -PathType Leaf)) { throw 'Unexpected Harness asset request.' }
        Copy-Item -LiteralPath $asset -Destination $OutFile
    } else {
        Microsoft.PowerShell.Utility\Invoke-WebRequest -UseBasicParsing -TimeoutSec $TimeoutSec -Uri $Uri -OutFile $OutFile
    }
}
# Install the released bytes and register its actual version-specific Codex package.
function Install-PublicBaseline {
    [void][IO.Directory]::CreateDirectory($legacy)
    $assets = @{
        'install_harnex.ps1' = '4cf92adbbd34dd64a244594f95afba0647e3daa3c24abcbb12b5c15cef4d9089'
        'SHA256SUMS' = '1e060aba481782645024e73d75964a306a8a78a232c1f3608ef20e0a6a9560ec'
        'harness-codex-0.36.4-beta-windows.zip' = 'a32af15ae58f68ad7d2f74f0d2618cae99138338204eaacbfd6f5305d80f9e72'
        'harness-codex-ui-0.36.4-beta-windows-x86_64.tar.gz' = 'f4b4d56218acca56e22a8a588ed702fe1679c843bceb746e9ccc2ab80fa03b26'
    }
    foreach ($name in $assets.Keys) {
        $destination = Join-Path $legacy $name
        Microsoft.PowerShell.Utility\Invoke-WebRequest -UseBasicParsing -TimeoutSec 300 -Uri "https://github.com/sholee-pt/HarnEX/releases/download/v0.36.4-beta/$name" -OutFile $destination
        if ((Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash -ine $assets[$name]) { throw "Published Windows baseline digest changed: $name" }
    }
    & ([scriptblock]::Create([IO.File]::ReadAllText((Join-Path $legacy 'install_harnex.ps1')))) @options
    $installed = Get-Content -LiteralPath (Join-Path $data 'active.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($installed.version -cne '0.36.4-beta' -or $installed.auto_update -cne 'off') { throw 'Published Windows baseline installation failed.' }
    $source = Join-Path $data ('releases\' + $installed.releaseId)
    $native = Join-Path $legacy 'harness-codex-ui-0.36.4-beta-windows-x86_64.tar.gz'
    $prepare = "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); from harness_cli.codex_integration import install; install(Path(sys.argv[2]), Path(sys.argv[1]), archive=Path(sys.argv[3]), mode='auto')"
    & $installed.python -B -c $prepare $source $data $native
    if ($LASTEXITCODE -ne 0) { throw 'Previous Windows integration registration failed.' }
    & $command init --project $legacyProject --install-only
    if ($LASTEXITCODE -ne 0) { throw 'Previous Windows project setup failed.' }
    [IO.File]::WriteAllText($sentinel, 'preserve user bytes')
}
# Compare the entire project before and after migration, including user instructions.
function Get-BaselineState {
    return @(Get-ChildItem -LiteralPath $legacyProject -Force -Recurse -File | Sort-Object FullName | ForEach-Object {
        $_.FullName + ':' + (Get-FileHash -LiteralPath $_.FullName).Hash
    }) -join '|'
}
# Read the real persistent PATH values in a new shell without installer process overrides.
function Test-RegisteredCommand([string]$Name, [string]$Expected, [string]$Version) {
    $probe = @'
$ErrorActionPreference = 'Stop'
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
if ((Get-Command $env:HARNESS_VERIFY_COMMAND).Source -ine $env:HARNESS_VERIFY_PATH) { throw 'Unexpected command resolution.' }
& $env:HARNESS_VERIFY_COMMAND --version
exit $LASTEXITCODE
'@
    $previousCommand = $env:HARNESS_VERIFY_COMMAND
    $previousPath = $env:HARNESS_VERIFY_PATH
    try {
        $env:HARNESS_VERIFY_COMMAND = $Name
        $env:HARNESS_VERIFY_PATH = $Expected
        $child = & "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command $probe
    } finally {
        $env:HARNESS_VERIFY_COMMAND = $previousCommand
        $env:HARNESS_VERIFY_PATH = $previousPath
    }
    if ($LASTEXITCODE -ne 0 -or ($child -join [Environment]::NewLine).Trim() -cne $Version) { throw "Fresh PowerShell command failed: $Name" }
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
        if ($UpgradeFromPublic) {
            $legacyProject = Join-Path $base 'previous project'
            [void][IO.Directory]::CreateDirectory($legacyProject)
            [IO.File]::WriteAllText((Join-Path $legacyProject 'AGENTS.md'), 'Retain these project instructions.')
            $sentinel = Join-Path $options.CondaHome 'user-file-preserve.txt'
            Install-PublicBaseline
            $previousProject = Get-BaselineState
            $previousPath = (Get-Content -LiteralPath (Join-Path $data 'codex-integration.json') -Raw -Encoding UTF8 | ConvertFrom-Json).directory
            $previousReceipt = (Get-FileHash -LiteralPath (Join-Path $data 'runtime.json')).Hash
            $packageRoot = Join-Path $options.CondaHome 'envs\harness\Lib\site-packages'
            $transportPackage = Join-Path $packageRoot 'websockets'
            $transportMetadata = Join-Path $packageRoot 'websockets-15.0.1.dist-info'
            $transportMissing = -not (Test-Path -LiteralPath $transportPackage)
            $options.AutoUpdate = 'check'
        }
    }
    & ([scriptblock]::Create([IO.File]::ReadAllText($bootstrap))) @options
    foreach ($file in $externalConda.Keys) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf) -or
            (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -cne $externalConda[$file]) {
            throw 'Cold installation changed an existing Conda environment.'
        }
    }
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
        Test-RegisteredCommand 'harnex' $command $expectedVersion
        $python = Join-Path $options.CondaHome 'envs\harness\python.exe'
        $active = Get-Content -LiteralPath (Join-Path $data 'active.json') -Raw | ConvertFrom-Json
        $releaseRoot = Join-Path $data ('releases\' + $active.releaseId)
        & $python -B (Join-Path $PSScriptRoot 'verify_windows_relay.py') --data $data --output $Evidence
        if ($LASTEXITCODE -ne 0) { throw 'Official Windows Codex and Auto relay check failed.' }
        $official = Get-Content -LiteralPath $Evidence -Raw | ConvertFrom-Json
        Test-RegisteredCommand 'codex' $codexCommand ('codex-cli ' + $official.codex)
        if ($UpgradeFromPublic) {
            $integration = Get-Content -LiteralPath (Join-Path $data 'codex-integration.json') -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($transportMissing -and (-not (Test-Path -LiteralPath (Join-Path $data 'runtime-transport.json')) -or
                -not (Test-Path -LiteralPath $transportPackage) -or -not (Test-Path -LiteralPath $transportMetadata))) {
                throw 'Migration failed to record the newly installed transport.'
            }
            if ($active.auto_update -cne 'off' -or $integration.schema -ne 2 -or $integration.mode -cne 'auto' -or
                ($registered -split ';') -contains $previousPath -or (Get-BaselineState) -cne $previousProject -or
                (Get-FileHash -LiteralPath (Join-Path $data 'runtime.json')).Hash -cne $previousReceipt) { throw 'Migration changed the previous settings or project.' }
        }
        # No system/Conda Git on PATH: validate the bundled Git fallback in a real child.
        $withCommands = $env:Path
        $env:Path = "$env:SystemRoot\System32;$env:SystemRoot"
        $probe = "import sys; sys.path.insert(0, sys.argv[1]); from harness_cli.distribution import _git; print(_git(['--version'], timeout=15).stdout.decode())"
        & $python -B -c $probe $releaseRoot
        $env:Path = $withCommands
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
        $cleanupTarget = if ($UpgradeFromPublic) { $python } else { $options.CondaHome }
        $targets = @($cleanupTarget)
        if ($UpgradeFromPublic -and $transportMissing) { $targets += @($transportPackage, $transportMetadata) }
        while (@($targets | Where-Object { Test-Path -LiteralPath $_ }).Count -and [DateTime]::UtcNow -lt $cleanupDeadline) { Start-Sleep -Seconds 2 }
        if (@($targets | Where-Object { Test-Path -LiteralPath $_ }).Count) {
            Get-ChildItem -LiteralPath $options.CondaHome -Recurse -File | Select-Object -First 20 FullName | Out-Host
            Get-ChildItem -Path ([IO.Path]::GetTempPath() + 'harness-codex-cleanup-*\error.txt') -ErrorAction SilentlyContinue | Get-Content | Out-Host
            throw 'Owned Windows runtime cleanup did not complete.'
        }
        if ($UpgradeFromPublic -and ((Get-BaselineState) -cne $previousProject -or [IO.File]::ReadAllText($sentinel) -cne 'preserve user bytes')) {
            throw 'Migration uninstall modified user files.'
        }
    }
    foreach ($file in $externalConda.Keys) {
        if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -cne $externalConda[$file]) { throw 'Uninstall changed pre-existing Conda files.' }
    }
    if (@($registry.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames) -split ';' | Where-Object { $_ -ieq $binary -or $_ -ieq $codexBin }).Count) { throw 'Uninstall left a dedicated bin directory in user PATH.' }
    $summary = @{verified=$true; platform='Windows'; powershell=$PSVersionTable.PSVersion.ToString(); cold=[bool]$Cold;
      publicBaseline=$(if ($UpgradeFromPublic) { '0.36.4-beta' } else { $null }); existingReuseMigration=[bool]$UpgradeFromPublic;
      previousProjectAndSettingsPreserved=[bool]$UpgradeFromPublic; freshRegisteredShell=[bool]$Cold;
      harnessTransport='exact local release assets'; miniforgeTransport=$(if ($Cold) {'real official HTTPS download'} else {'existing Conda'});
      version=$version; repeatBytesAndMtime=$true; callerEnvironmentPreserved=$true; projectDryRun=$true;
      realUserPathTest=[bool]$Cold; installedCliUninstall=$true; uninstallTerminalDetection='adapted for noninteractive CI';
      uninstallConfirmationTransport='Python subprocess byte pipe; input() answer observed unchanged';
      uninstallKeptProjectAndReusedConda=$true; ownedRuntimeRemoved=($Cold -and -not $UpgradeFromPublic); existingCondaFilesPreserved=$externalConda.Count;
      nativeCodexExecuted=[bool]$Cold; officialAutoRelay=[bool]$Cold; modelTurn=$false}
    if ($Evidence) {
        $summary | ConvertTo-Json | Set-Content -LiteralPath ([IO.Path]::ChangeExtension($Evidence, '.install.json')) -Encoding UTF8
    }
    $summary | ConvertTo-Json
} finally {
    if ($Cold) {
        if ($null -eq $oldPath) { $registry.DeleteValue('Path', $false) } else { $registry.SetValue('Path', $oldPath, $oldKind) }
    }
    $registry.Dispose()
    $env:Path = $originalPath
    $env:CODEX_HOME = $originalCodexHome
}
