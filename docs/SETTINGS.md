# Settings

Settings are stored locally in `data/config/config.json`.

| Setting | Behavior |
|---|---|
| Language | English, Ukrainian or Russian. A saved preference takes precedence over the Windows display language. |
| API key | Optional for permitted personal testing. Saving it is opt-in and not encrypted. |
| Browser pairing | Approve the connection in the desktop app. Local pairing information is not encrypted. |
| Automated browser downloads | Disabled by default; enable only with permission from Nexus Mods. |
| Download slots | Integer from 1 to 128, default 3. Reducing the limit does not cancel active transfers. |
| Download pace | Careful, moderate or custom. These are scheduling presets, not service-rate entitlements. |
| Destination | Library only, MO2, Vortex or supported direct game installation. Review the game, profile and destination. |
| Notifications | Optional Windows notifications. |
| Requirements | Informational suggestions, not compatibility guarantees. |
| Update checks | Mod file checks. Program updates use the separate portable updater and a validated archive. |

Browser pairing uses local TCP port 38471. Only approve a connection you initiated. Browser download paths, NXM associations and manager folders may be external to the portable folder.

Do not share the data directory, personal settings or raw diagnostics. Back up the data directory before removing or moving an installation.

## Налаштування

Налаштування зберігаються локально у файлі `data/config/config.json`.

| Параметр | Поведінка |
|---|---|
| Мова | Англійська, українська або російська. Збережений вибір має пріоритет над мовою Windows. |
| Ключ API | Необов'язковий для дозволеного особистого тестування. Збереження добровільне, без шифрування. |
| Підключення браузера | Підтверджується в настільній програмі. Локальні дані підключення не шифруються. |
| Автоматизація завантажень | Вимкнена за замовчуванням; вмикайте лише з дозволу Nexus Mods. |
| Одночасні завантаження | Ціле число від 1 до 128, типово 3. Зменшення ліміту не скасовує активні завантаження. |
| Темп | Обережний, помірний або власний. Це налаштування планувальника, не дозволені ліміти сервісу. |
| Призначення | Бібліотека, MO2, Vortex або підтримуване встановлення в гру. Перевірте гру, профіль і шлях. |
| Сповіщення | Необов'язкові сповіщення Windows. |
| Вимоги | Інформаційні підказки, не гарантія сумісності. |
| Перевірка оновлень | Перевірка файлів модів. Для оновлення програми використовується окремий засіб і перевірений архів. |

Підключення браузера використовує локальний TCP-порт 38471. Підтверджуйте лише ініційоване вами підключення. Папки завантажень браузера, асоціації NXM та папки менеджерів можуть розташовуватися поза портативною програмою.

Не передавайте папку даних, особисті налаштування та необроблені діагностичні звіти. Перед видаленням або перенесенням програми зробіть резервну копію папки даних.
