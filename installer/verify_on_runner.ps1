# 仅用于一次性 GitHub 托管的 Windows 测试机，不在开发者或用户电脑上安装。
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:ARCHIVER_RUNNER -ne 'github-hosted') {
    throw 'Use an isolated GitHub-hosted Windows runner.'
}

$msi = (Resolve-Path -LiteralPath 'dist/desktop-file-archiver.msi').Path
$portable = (Resolve-Path -LiteralPath 'dist/desktop-file-archiver.exe').Path
$program = Join-Path $env:LOCALAPPDATA 'DesktopFileArchiver'
$installed = Join-Path $program 'desktop-file-archiver.exe'
$shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) '桌面文件智能归档管家.lnk'
$desktop = Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) '桌面文件智能归档管家.lnk'
$custom = Join-Path $env:RUNNER_TEMP '归档测试 Custom Folder'
$registry = 'HKCU:\Software\DesktopFileArchiver'
foreach ($path in @($program, $shortcut, $desktop, $custom, $registry)) {
    if (Test-Path -LiteralPath $path) { throw 'Expected a clean test machine.' }
}

function Invoke-ArchiverPackage([string]$Action, [string[]]$Properties = @()) {
    $arguments = @($Action, ('"{0}"' -f $msi), '/qn', '/norestart') + $Properties
    $process = Start-Process -FilePath 'msiexec.exe' -WindowStyle Hidden -PassThru -Wait -ArgumentList $arguments
    if ($process.ExitCode -ne 0) { throw "Windows Installer $Action failed with $($process.ExitCode)" }
}

$timer = [Diagnostics.Stopwatch]::StartNew()
Invoke-ArchiverPackage '/i'
try {
    if (Test-Path -LiteralPath $desktop) { throw 'Silent install must not create an unrequested shortcut.' }
    if ((Get-FileHash -LiteralPath $installed).Hash -ne (Get-FileHash -LiteralPath $portable).Hash) {
        throw 'MSI content does not match portable EXE.'
    }
    if (!(Test-Path -LiteralPath $shortcut)) { throw 'Start menu shortcut missing.' }
    # 用 Unicode Shell 接口解析 .lnk。相同文件的长路径与 8.3 路径可能不同。
    $shell = New-Object -ComObject Shell.Application
    $menu = $shell.NameSpace([IO.Path]::GetDirectoryName($shortcut))
    $entry = $menu.ParseName([IO.Path]::GetFileName($shortcut))
    $target = $entry.GetLink.Path
    Write-Output "Start menu target [$target] expected [$installed]"
    python -c "import os,sys; sys.exit(0 if os.path.samefile(sys.argv[1],sys.argv[2]) else 1)" $target $installed
    if ($LASTEXITCODE) { throw 'Shortcut target mismatch.' }
    Write-Output 'PASS installed executable and Start menu shortcut'
    $env:ARCHIVER_PROBE = '1'
    $env:ARCHIVER_PROBE_SAMPLES = '1'
    $env:ARCHIVER_DB = Join-Path $program 'data/archiver.db'
    $log = Join-Path $program 'data/app.log'
    $process = Start-Process -FilePath $installed -WorkingDirectory $program -WindowStyle Hidden -PassThru
    $closed = $process.WaitForExit(90000)
    $timer.Stop()
    if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 20 }
    if (!$closed -or $process.ExitCode -ne 0 -or !(Select-String -LiteralPath $log -Pattern 'PROBE_OK' -Quiet)) {
        throw 'Application verification failed.'
    }
    if (!(Select-String -LiteralPath $log -Pattern 'PROBE_TLS_OK' -Quiet)) {
        throw 'Packaged TLS context self-test failed.'
    }
    if (!(Select-String -LiteralPath $log -Pattern 'PROBE_FINDER body=ok fts=True' -Quiet)) {
        throw 'Full-text search self-test failed.'
    }
    if (!(Select-String -LiteralPath $log -Pattern 'PROBE_VERSIONS saved=3 skipped=1 diff=ok restore=ok' -Quiet)) {
        throw 'File history self-test failed.'
    }
    Write-Output "PASS install and WebView2 self-test in $($timer.Elapsed.TotalSeconds) seconds"
} finally {
    Invoke-ArchiverPackage '/x'
}
if ((Test-Path -LiteralPath $installed) -or (Test-Path -LiteralPath $shortcut)) {
    throw 'Uninstall left the program or shortcut in place.'
}
if (!(Test-Path -LiteralPath $env:ARCHIVER_DB)) { throw 'Uninstall removed the database.' }
Write-Output 'PASS uninstall and retention of local data'

# Test the two options independently of the default install and its retained database.
Invoke-ArchiverPackage '/i' -Properties @(('INSTALLFOLDER="{0}"' -f $custom), 'DESKTOPSHORTCUT=1')
try {
    $targetExe = Join-Path $custom 'desktop-file-archiver.exe'
    if ((Get-FileHash -LiteralPath $targetExe).Hash -ne (Get-FileHash -LiteralPath $portable).Hash) {
        throw 'Custom install failed.'
    }
    $saved = (Get-ItemProperty -LiteralPath $registry).InstallFolder
    python -c "import os,sys; assert os.path.samefile(sys.argv[1], sys.argv[2])" $custom $saved
    if ($LASTEXITCODE) { throw 'Install path was not saved.' }
    foreach ($link in @($desktop, $shortcut)) {
        if (!(Test-Path -LiteralPath $link)) { throw "Missing shortcut $link" }
        $folder = $shell.NameSpace([IO.Path]::GetDirectoryName($link))
        $destination = $folder.ParseName([IO.Path]::GetFileName($link)).GetLink.Path
        python -c "import os,sys; assert os.path.samefile(sys.argv[1], sys.argv[2])" $destination $targetExe
        if ($LASTEXITCODE) { throw "Wrong shortcut target for $link" }
    }
    Write-Output 'PASS custom folder, saved path and both shortcuts'
} finally {
    Invoke-ArchiverPackage '/x'
}
foreach ($path in @($desktop, $shortcut, $targetExe)) {
    if (Test-Path -LiteralPath $path) { throw "Uninstall left $path" }
}
if (!(Test-Path -LiteralPath $env:ARCHIVER_DB)) { throw 'Original database missing.' }
Write-Output 'PASS custom uninstall and cleanup'
Get-FileHash -LiteralPath $portable, $msi | Format-List Hash,Path
