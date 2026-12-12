# Nexus Tab Installer portable removal. No registry/profile scanning outside the owned NXM handler.
# Windows PowerShell 5.1 compatible. Run from scripts/UNINSTALL.bat.
param([string]$Root = (Split-Path -Parent $PSScriptRoot), [switch]$PlanOnly)
$ErrorActionPreference = 'Stop'
try {
    $rootItem = Get-Item -LiteralPath $Root -Force
    if (!$rootItem.PSIsContainer -or ($rootItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Not a regular portable folder.'
    }
    $Root = $rootItem.FullName
    if ((Test-Path -LiteralPath (Join-Path $Root '.git')) -or
        !(Test-Path -LiteralPath (Join-Path $Root 'START.bat') -PathType Leaf) -or
        !(Test-Path -LiteralPath (Join-Path $Root 'runtime/python/python.exe') -PathType Leaf) -or
        !(Test-Path -LiteralPath (Join-Path $Root 'src/nexus_tab_installer/ui/flet_app.py') -PathType Leaf)) {
        throw 'This is not a packaged Nexus Tab Installer folder. Source checkouts are not removed.'
    }
    $prefix = $Root.TrimEnd('\') + '\'
    # Do not recursively follow links/junctions, including in user data.
    function Assert-RegularTree([string]$Path) {
        $cursor = Split-Path -Parent $Path
        while ($cursor -and $cursor -ne $Root) {
            if (!(Test-Path -LiteralPath $cursor)) { break }
            $parent = Get-Item -LiteralPath $cursor -Force
            if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw ('Link or junction found; refusing removal: ' + $cursor)
            }
            $cursor = Split-Path -Parent $cursor
        }
        if (!(Test-Path -LiteralPath $Path)) { return }
        $item = Get-Item -LiteralPath $Path -Force
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw ('Link or junction found; refusing removal: ' + $Path)
        }
        if ($item.PSIsContainer) {
            foreach ($child in (Get-ChildItem -LiteralPath $Path -Force)) {
                Assert-RegularTree $child.FullName
            }
        }
    }
    $program = @('runtime','src','extensions','manager_plugins','scripts/nxm_entry.py','scripts/portable_update.py',
        'scripts/UPDATE.bat','release.json',
        'docs/BROWSER_SETUP_GUIDE.html','docs/BROWSER_SETUP_GUIDE_EN.html','docs/BROWSER_SETUP_GUIDE_UK.html','docs/SETTINGS.md','docs/DEVELOPMENT.md','docs/ROADMAP_RU.md','docs/flags/ua.svg',
        'START.bat','README.md','README_UK.md','LICENSE','CHANGELOG.md','requirements.txt',
        'scripts/UNINSTALL.bat','scripts/UNINSTALL.ps1')
    $data = Join-Path $Root 'data'
    Write-Host "Portable folder: $Root"
    Write-Host 'Only known program files and the selected local data are removed.'
    Write-Host 'Game files, MO2, Vortex, and browser profiles are NOT removed.'
    if ($PlanOnly) {
        foreach ($name in $program) { Write-Output (Join-Path $Root $name) }
        Write-Output 'Data removal requires an interactive choice.'
        exit 0
    }
    # The portable GUI and bundled Python must be closed; never kill processes.
    foreach ($process in (Get-CimInstance Win32_Process)) {
        $exe = [string]$process.ExecutablePath
        if ($exe.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase) -and $process.ProcessId -ne $PID) {
            throw 'Close Nexus Tab Installer and any program running from its portable folder first.'
        }
    }
    Write-Host ''
    Write-Host '1 - Remove program only; keep all data, archives, settings and saved access.'
    Write-Host '2 - Remove program and clear downloaded files/history/queue; keep config, lists and installation backups.'
    Write-Host '3 - Remove program and all local data (including archives and backups).'
    Write-Host '0 - Cancel.'
    $choice = Read-Host 'Choose 0/1/2/3'
    if ($choice -eq '0') { exit 0 }
    if ($choice -notin @('1','2','3')) { throw 'Invalid choice; nothing removed.' }
    $clearAccess = $false
    if ($choice -in @('1','2')) {
        $answer = Read-Host 'Remove the saved API key and browser pairing token too? [y/N]'
        $clearAccess = $answer -match '^[yY]$'
    }
    $delete = @($program)
    if ($choice -eq '2') {
        # Keep all installation backups, and interrupted undo data for recovery.
        $delete += @('data/sessions','data/library','data/history','data/queue','data/nxm','data/staging','data/logs')
    } elseif ($choice -eq '3') {
        Write-Warning 'All local archives, rollback backups and interrupted recovery data will be permanently deleted. Installed game mods will stay installed.'
        if ((Read-Host 'Type DELETE DATA to accept the loss of local backups and files') -cne 'DELETE DATA') { exit 0 }
        $delete += 'data'
    }
    if ($clearAccess) { $delete += 'data/manager-bridge' }
    if (($clearAccess -or $choice -eq '3') -and (Test-Path -LiteralPath (Join-Path $data 'manager-bridge'))) {
        if (Get-Process -Name 'ModOrganizer','Vortex' -ErrorAction SilentlyContinue) {
            throw 'Close MO2 and Vortex before clearing manager connection data.'
        }
    }
    foreach ($name in $delete) { Assert-RegularTree (Join-Path $Root $name) }
    $config = Join-Path $data 'config/config.json'
    if ($clearAccess) {
        Assert-RegularTree (Join-Path $data 'config')
        if (Test-Path -LiteralPath $config -PathType Leaf) {
            # Validate before performing any destructive operation.
            $settings = Get-Content -LiteralPath $config -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($null -eq $settings -or $settings -isnot [PSCustomObject]) { throw 'Settings are not valid JSON.' }
            $settings.PSObject.Properties.Remove('api_key')
            $settings.PSObject.Properties.Remove('browser_token')
            $settings.PSObject.Properties.Remove('browser_paired')
            if ($settings.PSObject.Properties['remember_api_key']) { $settings.remember_api_key = $false }
        }
    }
    Write-Host ''
    Write-Host 'The selected files will be removed permanently.'
    if ((Read-Host 'Type REMOVE to confirm') -cne 'REMOVE') { exit 0 }
    if ($clearAccess -and (Test-Path -LiteralPath $config -PathType Leaf)) {
        $temp = Join-Path (Split-Path -Parent $config) ('.uninstall-' + [Guid]::NewGuid().ToString('N') + '.tmp')
        try {
            [IO.File]::WriteAllText($temp,($settings | ConvertTo-Json -Depth 20),[Text.UTF8Encoding]::new($false))
            [IO.File]::Replace($temp,$config,[NullString]::Value)
        } finally {
            if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
        }
    }
    # Remove only a protocol handler which exactly matches this portable copy.
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Software\Classes\nxm\shell\open\command',$true)
    if ($key) {
        try {
            $cmd = [string]$key.GetValue('')
            $handler = Join-Path $Root 'scripts\nxm_entry.py'
            $python = Join-Path $Root 'runtime\python\pythonw.exe'
            $possible = @(
                ('"' + $python + '" "' + $handler + '" "%1"'),
                ($python + ' ' + $handler + ' "%1"'),
                ('"' + $python + '" ' + $handler + ' "%1"'),
                ($python + ' "' + $handler + '" "%1"')
            )
            $possible += @($possible | ForEach-Object { $_ -replace '(pythonw\.exe"?)( )', '$1 -B$2' })
            if ($cmd -in $possible) {
                $key.DeleteValue('', $false)
                Write-Host 'Removed this copy''s NXM command. Re-register MO2/Vortex if needed.'
            }
        } finally { $key.Dispose() }
    }
    Set-Location -LiteralPath $env:TEMP
    foreach ($name in $delete) {
        $path = Join-Path $Root $name
        if (Test-Path -LiteralPath $path) {
            Remove-Item -LiteralPath $path -Recurse -Force
        }
    }
    foreach ($name in @('docs','scripts')) {
        $path = Join-Path $Root $name
        if ((Test-Path -LiteralPath $path -PathType Container) -and !(Get-ChildItem -LiteralPath $path -Force | Select-Object -First 1)) {
            Remove-Item -LiteralPath $path
        }
    }
    if (!(Get-ChildItem -LiteralPath $Root -Force | Select-Object -First 1)) {
        Remove-Item -LiteralPath $Root
    }
    Write-Host 'Removal completed. Any retained data and unknown root files were left in place.'
    Write-Host 'Remove Nexus Tab Collector manually in edge://extensions, chrome://extensions, opera://extensions or about:addons.'
    Write-Host 'If installed, remove NexusTabBridge from MO2 and Vortex plugins manually after closing the managers.'
    Write-Host 'If desired, revoke the Nexus API key in your Nexus account. Browser passwords and unrelated profiles were not touched.'
} catch {
    Write-Error -ErrorAction Continue $_.Exception.Message
    if (!$PlanOnly) { Read-Host 'Press Enter to close' | Out-Null }
    exit 1
}
if (!$PlanOnly) { Read-Host 'Press Enter to close' | Out-Null }
