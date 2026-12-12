# Development

Nexus Tab Installer uses Python 3.14 and Flet for its desktop application, JavaScript for browser extensions and native connectors for MO2 and Vortex.

## Run from source

Requirements: Windows x64, Python 3.14 x64 and Git.

    .\scripts\setup_windows.bat
    .\START.bat

The application stores its local state under data/. Source files, browser assets and manager connectors are listed in source-integrity.json. On startup the launcher checks the complete published inventory and the pinned runtime dependencies. The source manifest accepts normal LF/CRLF checkout differences. Portable packages use their existing release.json byte-level inventory.

## Source layout

| Directory | Contents |
|---|---|
| src/nexus_tab_installer/ui | Desktop interface and localization |
| src/nexus_tab_installer/core | Profiles, configuration, library and plans |
| src/nexus_tab_installer/browser | Browser connection and tab import |
| src/nexus_tab_installer/downloads | Transfers and archive integrity |
| src/nexus_tab_installer/integrations | Manager connectors, managed installation and recovery |
| extensions/chromium, extensions/firefox | Browser extensions |
| manager_plugins | MO2 and Vortex plugins |
| scripts | Startup, setup, integrity check and portable maintenance |

## Installation integrity

The source check runs with Python and the runtime requirements installed:

    .\.venv\Scripts\python.exe -I -B scripts\portable_update.py check

The check is read-only and offline. It verifies the published components, exact expected content (allowing checkout line endings), build number and direct dependency versions. Each published source revision has a matching manifest. Modified sources require a reviewed new manifest; the launcher never regenerates it automatically. This check is not a full functional regression or a digital signature.

The public repository contains the program and installation check. Internal regression fixtures, test tools and packaging verification remain separate. The previously verified baseline below describes historical full tests, not the public installation check. Build 82 introduces the startup verification; previous portable bootstrap versions require a fresh installation.

## Test status

Verified baseline: **1.0.0 Beta 31 / Build 81**, MO2 Bridge 0.1.17 and Vortex Bridge 0.1.21.

| Check | Result |
|---|---|
| Default regression | 3,143 tests and 26 subtests passed; 32 skipped |
| Portable archive | Manifest, runtime, update and rollback verified |
| Desktop smoke test | 1,000 synthetic mod records, search, filters, navigation and window resizing |
| Native Vortex 2.0.2 | Group installation, activation, removal, profile guards, rules, Deploy, Purge and interrupted-operation reconciliation |
| Native MO2 2.5.2 | Installation, activation, removal, priorities and profile guards in earlier compatible revisions; known removal warning |
| Managed installation | Synthetic Skyrim SE, Cyberpunk 2077 and Stardew Valley layouts; ZIP/7z/RAR FOMOD and interrupted rollback |
| Browser and downloads | Local fixture testing; live account acceptance is incomplete |

The tests use disposable profiles and synthetic game files. Native manager, physical interface and real-game coverage is incomplete. Not every archive or game layout is supported. Changes after this baseline require their own verification. Builds are unsigned.

## Запуск та перевірка

Для запуску з вихідного коду потрібні Windows x64 і Python 3.14 x64. Виконайте scripts/setup_windows.bat і START.bat. Перед відкриттям програми перевіряються файли опублікованого комплекту, їхні SHA-256, номер збірки та версії залежностей. Для вихідного коду використовується source-integrity.json, для портативної збірки — release.json. Зміни вихідного коду потребують нового перевіреного маніфесту. Перевірка не змінює локальні дані та не звертається до мережі.

Публічний репозиторій містить програму та перевірку встановлення. Внутрішні тести й засоби збирання зберігаються окремо. Базова перевірена збірка Build 81: 3 143 тести й 26 підтестів пройдено, 32 пропущено. Повна перевірка реальних ігор, інтерфейсу та онлайн-сценаріїв ще не завершена. Build 82 додає перевірку під час запуску. Для переходу з попередньої портативної збірки потрібна нова папка встановлення.
