# Changelog

## 1.0.0 Test

### Build 82

- Startup installation check for source and portable layouts: file integrity, build identity and pinned dependency versions.
- Public source distribution excludes internal regression tests and build tools.
- New portable bootstrap requires a fresh installation from older builds.

### Build 81 baseline

- Browser tab, bookmark and list import; game profiles and collections.
- Configurable download concurrency and archive integrity checking.
- MO2 and Vortex integration for supported installation, activation, removal and priority operations.
- Managed installation with FOMOD preview, backups, rollback and recovery.
- Vortex Bridge 0.1.21: native reference-cache compatibility, file audit and protected batch removal.
- MO2 Bridge 0.1.17: scoped handling of the known native removal warning.
- Portable update, settings backup, storage tools and operation history.
- English and Ukrainian user documentation.

Verified baseline: Beta 31 / Build 81. 3,143 tests and 26 subtests passed; 32 skipped. See [test status](docs/DEVELOPMENT.md#test-status) for scope and limitations.

## Українська

Build 82: перевірка цілісності файлів, номера збірки та версій залежностей перед запуском. Внутрішні тести й засоби збирання не входять до публічного комплекту. Для переходу з попередньої портативної збірки потрібна нова папка встановлення.

- Імпорт вкладок, закладок і списків; ігрові профілі та добірки.
- Налаштування одночасних завантажень і перевірка цілісності архівів.
- Інтеграція MO2 та Vortex для підтримуваних операцій встановлення, активації, видалення й пріоритетів.
- Кероване встановлення з попереднім переглядом FOMOD, резервуванням, відкатом і відновленням.
- Vortex Bridge 0.1.21: сумісність із кешем посилань менеджера, аудит файлів і захищене групове видалення.
- MO2 Bridge 0.1.17: обмежена обробка відомого попередження під час видалення.
- Портативне оновлення, резервування налаштувань, керування сховищем та історія операцій.
- Англійська й українська документація.

Перевірена базова збірка — Beta 31 / Build 81. Пройдено 3 143 тести й 26 підтестів, 32 пропущено. Це тестова версія.
