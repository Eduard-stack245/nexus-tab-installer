# Nexus Tab Installer

**1.0.0 Test** · Windows 10/11 x64 · [MIT](LICENSE)

[Українська](README_UK.md)

Nexus Tab Installer is a portable desktop application for organizing Nexus Mods links, downloaded archives and game profiles. It supports Mod Organizer 2 (MO2), Vortex and an independent managed installer.

## Features

- Import mod links, open browser tabs, selected bookmarks and saved lists.
- Search, filter, sort and organize mods into game profiles and collections.
- Manage local ZIP, 7z and RAR archives, verify integrity and check installation conflicts.
- Configure 1–128 concurrent downloads (default: 3), pacing, retries and recovery.
- Install, enable, disable and remove supported groups of mods through native MO2 and Vortex connectors.
- Review dependencies, file conflicts, mod priorities and Vortex Before/After rules; apply supported Undo/Redo operations.
- Install supported archives independently with FOMOD previews, backups, rollback and recovery.
- Manage disk usage, settings backups, action history and shortcuts.

## Requirements

- Windows 10 or 11, 64-bit.
- A writable application folder and sufficient space for archives and backups.
- MO2 or Vortex only if using its integration.
- Microsoft Edge, Google Chrome, Opera GX or Firefox only if importing browser tabs or bookmarks.
- Python 3.14 x64 when running from source. A portable build includes its runtime.

## Installation

### Portable build

Use a verified portable archive obtained from a trusted source. Check its SHA-256 against the supplied checksum, extract the archive to a new writable directory and run `START.bat`. Do not launch it from inside the ZIP.

This repository contains source code, not a published portable executable. To run it directly:

```powershell
git clone --branch main --single-branch https://github.com/Eduard-stack245/nexus-tab-installer.git
cd nexus-tab-installer
.\scripts\setup_windows.bat
.\START.bat
```

Install [Python 3.14 x64](https://www.python.org/downloads/) and Git first. The launcher checks the installation before opening the program.

## Installation check

The launcher verifies the shipped file list, SHA-256 contents, build identity and required dependency versions. A missing, changed or incompatible component stops startup with the corresponding filename or dependency name. The same read-only check can be run manually after setup:

    .\.venv\Scripts\python.exe -I -B scripts\portable_update.py check

For a portable package, use its bundled Python instead. The check is offline and does not change settings, profiles or game files. It detects inconsistent installation files, not every possible software defect or malicious replacement of the manifest. Restore the complete matching distribution when it fails. Build 82 changes the portable bootstrap; install it in a fresh folder rather than applying an in-place update from Build 81.

## Usage

### 1. Configure a game

Open **Settings** and select the game, download folder and intended installation destination. Set up a separate profile or select an existing one. Check the game path and actual active manager profile before making changes. For the test version, use a disposable profile and backups of saves, mods and manager settings.

### 2. Add mods

In **My mods**, import Nexus Mods links or a saved list. To collect open tabs, connect the browser using [the browser setup guide](docs/BROWSER_SETUP_GUIDE_EN.html). The extension can also import selected bookmarks. Approve only a connection you initiated.

Select mods using the filters and list controls. **Download selected** acts on the full selected workspace, including selected rows hidden by a filter. Download manually on Nexus Mods when an authorized online route is unavailable.

### 3. Import and verify archives

In **Downloads**, open the archive library and choose **Add local archives**. Select ZIP, 7z or RAR files and their game. The files are copied into the library; the originals are not modified. Verify the archive before installation.

### 4. Install mods

Choose one installation mode:

| Mode | Operation |
|---|---|
| Download only | Keep verified archives in the library for later use. |
| MO2 | Use the native connector and its installation dialogs for the intended profile. |
| Vortex | Install into staging through the native connector, activate selected mods, then review Deploy. |
| Independent | Select the game destination, review supported archive/FOMOD choices and file conflicts, and confirm managed installation. |

For a native connector, choose the manager and its plugin folder in the integration panel. Close the manager, confirm **Install / update plugin**, restart it and activate **Nexus Tab Installer** from MO2's Tools menu or Vortex's Help menu. Alternatively, use the prepared NexusTabBridge folder with the manager's supported plugin installation procedure. Refresh the installed-mod list and verify the active game/profile.

Select verified archives in the installation queue. Review the manager's consent and native installer dialogs, including an optional exact-group consent. Installation and activation are separate operations. In Vortex, review pending deployment and confirm Deploy separately; its own Auto Deploy settings may also apply. Disable Auto Deploy before editing Vortex rules.

### 5. Manage or recover installations

Use the installed-mod list for supported activation, priority and removal operations. Review dependencies, affected profiles and file observations before applying a change.

If an operation is interrupted, stop further changes. Open the recovery tools, read the journal and compare the actual inventory or files with the recorded plan. Do not retry an uncertain native command automatically. Independent managed installation supports completing or restoring a saved plan when the required files are available. Native manager deletion is not necessarily reversible.

## Settings and maintenance

See [Settings](docs/SETTINGS.md) for download slots, connection options and storage. Local settings and pairing information are not encrypted; do not share a used application directory or raw diagnostics.

A packaged installation supports verified offline updates through `scripts/UPDATE.bat`. Keep a backup before updating. For removal, close the application and use `scripts/UNINSTALL.bat`, then review whether to keep or remove local data. External game files, manager profiles and browser profiles are not removed by that script. Source checkouts can be removed separately after backing up their data.

## Test version and limitations

- The verified baseline is Beta 31 / Build 81 with MO2 Bridge 0.1.17 and Vortex Bridge 0.1.21. See [test status](docs/DEVELOPMENT.md#test-status).
- MO2 has a known native index warning during removal. Optional acknowledgement is limited to that warning.
- Protected Vortex batch removal requires protocol revision 2 (Bridge 0.1.19 or later); use the current bundled connector.
- Independent installation is managed file deployment, not a virtual filesystem. Not all game layouts, archives or FOMOD conditions are supported.
- Archive verification does not detect malware. Keep backups. Builds are unsigned.
- Automated website access is disabled by default. Nexus Mods application registration and permission for website automation have not been confirmed. Use local files and manual downloads; use API or automated routes only with the applicable authorization and limits. See the [Terms of Service](https://help.nexusmods.com/article/18-terms-of-service) and [API Acceptable Use Policy](https://help.nexusmods.com/article/114-api-acceptable-use-policy).

## License

[MIT License](LICENSE). Nexus Tab Installer is an independent project and is not affiliated with Nexus Mods, Mod Organizer 2 or Vortex.

[Changelog](CHANGELOG.md) · [Development](docs/DEVELOPMENT.md) · [Security](https://github.com/Eduard-stack245/nexus-tab-installer/blob/main/SECURITY.md)
