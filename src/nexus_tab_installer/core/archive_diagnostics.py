"""Stable, allowlisted archive failure reasons. No user paths or backend text."""
MESSAGES = {
    'archive_bcj2': 'Метод сжатия BCJ2 не поддерживается встроенным распаковщиком. Архив не признан повреждённым.',
    'archive_method': 'Метод сжатия архива не поддерживается.',
    'archive_crc': 'Контрольная сумма файла в архиве не совпадает.',
    'archive_password': 'Архив защищён паролем.',
    'archive_invalid': 'Не удалось прочитать структуру архива.',
    'archive_unsafe': 'Архив содержит небезопасные пути, ссылки или конфликтующие имена.',
    'archive_limit': 'Превышен безопасный лимит обработки архива.',
    'archive_changed': 'Архив изменился после проверки. Передача заблокирована.',
    'archive_unavailable': 'Архив или журнал проверки недоступен.',
    'archive_unknown': 'Причина отказа проверки архива не установлена.',
}
REASONS = frozenset(MESSAGES)


def archive_message(reason):
    return MESSAGES.get(reason,MESSAGES['archive_unknown'])


def archive_advice(reason):
    if reason in ('archive_bcj2','archive_method'):
        return 'Сохраните исходный архив. Требуется совместимый распаковщик; проверка и установка пока заблокированы.'
    if reason=='archive_crc':
        return 'Не устанавливайте этот архив. Проверьте источник и скачайте файл заново.'
    if reason=='archive_password':
        return 'Получите незашифрованный архив из доверенного источника.'
    if reason=='archive_changed':
        return 'Проверьте исходную версию файла. Не заменяйте контрольную сумму автоматически.'
    if reason=='archive_unsafe':
        return 'Не распаковывайте архив в папку игры. Проверьте источник.'
    return 'Сохраните архив и проверьте доступность файла, его формат и журнал.'
