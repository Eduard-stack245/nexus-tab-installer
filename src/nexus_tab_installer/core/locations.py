"""Read-only catalogue of application and configured external locations."""
from pathlib import Path
import os

def catalogue(root, data, configured=(), history=()):
    root=Path(root).resolve()
    data=Path(data).resolve()
    candidates=[
        ('Папка приложения',root),
        ('Данные приложения',data),
        ('Скачанные архивы',data/'sessions'),
        ('Ручной импорт',data/'library/manual_imports'),
        ('Сохранённые настройки',data/'config'),
        ('Списки модов',data/'packs'),
        ('История загрузок',data/'history'),
        ('Очередь и незавершённые файлы',data/'queue'),
        ('Журнал и отчёты',data/'logs'),
        ('Резервные копии установок',data/'managed-installs'),
        ('Временные действия сессии',data/'session-undo'),
        ('Временная распаковка',data/'staging'),
        ('Расширения браузеров',root/'extensions'),
        ('Плагины менеджеров модов',data/'manager-bridge'),
    ]
    candidates.extend(configured)
    candidates.extend(('Предыдущее место скачивания',p) for p in history)
    rows=[]
    seen=set()
    for label, value in candidates:
        if not value:
            continue
        try:
            path=Path(value).expanduser()
            if not path.is_absolute():
                continue
            path=path.resolve()
            key=(label,os.path.normcase(str(path)))
            if key in seen:
                continue
            seen.add(key)
            rows.append((label,path,path.exists()))
        except (OSError,ValueError,TypeError):
            continue
    return rows

# The catalogue is local user data, never included in diagnostic exports.
from threading import RLock
import json
from .session_undo import atomic_json

_history_lock=RLock()
HISTORY_LIMIT=100

def used_locations(file):
    with _history_lock:
        try:
            values=json.loads(Path(file).read_text(encoding='utf-8'))
            if not isinstance(values,list):
                return []
            return [value for value in values[-HISTORY_LIMIT:] if isinstance(value,str) and Path(value).is_absolute()]
        except (OSError,ValueError,TypeError):
            return []

def remember_location(file,path):
    if not path:
        return
    path=Path(path).expanduser().resolve()
    if not path.is_dir():
        return
    file=Path(file)
    with _history_lock:
        values=[p for p in used_locations(file) if os.path.normcase(p)!=os.path.normcase(str(path))]
        file.parent.mkdir(parents=True,exist_ok=True)
        atomic_json(file,[*values,str(path)][-HISTORY_LIMIT:])
