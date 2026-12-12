"""Application-local shortcuts, strict portable schema and safe dispatch.

No global hooks, arbitrary commands, shell execution or destructive shortcuts.
Only Ctrl+letter and Ctrl+Shift+letter are assignable; native editing and
browser/OS conventions are reserved. Empty string disables a binding.
"""
import re
from pathlib import Path
import threading
import time
from .settings_transfer import read_json, write_new
from .settings import write_config
from .recovery_center import safe_info

FORMAT='nexus-tab-hotkeys-v1'
LIMIT=16384
# Two redo bindings preserve the existing shortcuts.
DEFAULTS={'undo':'Ctrl+Z','redo':'Ctrl+Y','redo_alt':'Ctrl+Shift+Z',
          'mods':'Ctrl+Shift+M','downloads':'Ctrl+Shift+D','settings':'Ctrl+Shift+S',
          'logs':'Ctrl+Shift+L','history':'Ctrl+Shift+H',
          'select_all':'Ctrl+Shift+A','clear_selection':'Ctrl+Shift+N',
          'refresh_library':'Ctrl+Shift+R'}
# Plain Ctrl editing, browser and OS conventions, including Ctrl+Shift+editing.
RESERVED=frozenset({
    'Ctrl+A','Ctrl+C','Ctrl+V','Ctrl+X','Ctrl+S','Ctrl+O','Ctrl+P','Ctrl+F',
    'Ctrl+N','Ctrl+W','Ctrl+T','Ctrl+R','Ctrl+L','Ctrl+H','Ctrl+D','Ctrl+U',
    'Ctrl+B','Ctrl+I','Ctrl+K','Ctrl+E','Ctrl+J','Ctrl+G','Ctrl+Q',
    'Ctrl+Shift+C','Ctrl+Shift+V','Ctrl+Shift+X','Ctrl+Shift+T',
    'Ctrl+Shift+W','Ctrl+Shift+O','Ctrl+Shift+P','Ctrl+Shift+I',
    'Ctrl+Shift+J','Ctrl+Shift+K','Ctrl+Shift+U','Ctrl+Shift+Q',
})
_PATTERN=re.compile(r'ctrl\+(shift\+)?([a-z])\Z',re.I|re.ASCII)
_LOCK=threading.RLock()


def canonical(value):
    if not isinstance(value,str) or len(value)>40:raise ValueError('invalid')
    if not value.strip():return ''
    match=_PATTERN.fullmatch(value.strip().replace(' ',''))
    if not match:raise ValueError('invalid')
    result='Ctrl+'+('Shift+' if match[1] else '')+match[2].upper()
    if result in RESERVED:raise ValueError('reserved')
    return result


def review(bindings):
    """Return canonical bindings and per-action error codes, without mutation."""
    if not isinstance(bindings,dict) or set(bindings)!=set(DEFAULTS):
        raise ValueError('schema')
    result={};errors={};used={}
    for name in DEFAULTS:
        try:chord=canonical(bindings[name])
        except ValueError as exc:
            errors[name]=str(exc)
            continue
        result[name]=chord
        if not chord:continue
        if chord in used:
            errors[name]='conflict';errors[used[chord]]='conflict'
        else:used[chord]=name
    return result,errors


def validate(bindings):
    result,errors=review(bindings)
    if errors:raise ValueError('Invalid or conflicting shortcut')
    return result


def document(bindings):
    return {'format':FORMAT,'bindings':validate(bindings)}


def read_bindings(path):
    data,stamp=read_json(Path(path).absolute(),LIMIT)
    if set(data)!={'format','bindings'} or data['format']!=FORMAT:raise ValueError('Invalid shortcut format')
    return validate(data['bindings']),stamp


class Store:
    def __init__(self,path):self.path=Path(path).absolute()
    def load(self):
        with _LOCK:
            try:return read_bindings(self.path)
            except FileNotFoundError:return dict(DEFAULTS),None
    def save(self,bindings,expected):
        data=document(bindings)
        with _LOCK:
            try:_,stamp=read_bindings(self.path)
            except FileNotFoundError:stamp=None
            if stamp!=expected:raise ValueError('Shortcut settings changed')
            self.path.parent.mkdir(parents=True,exist_ok=True)
            safe_info(self.path.parent,'directory')
            if self.path.exists() or self.path.is_symlink():safe_info(self.path,'file')
            for attempt in range(6):
                try:
                    write_config(self.path,data)
                    break
                except PermissionError:
                    if attempt==5:raise
                    time.sleep(.04*(attempt+1))
                    if self.load()[1]!=expected:raise ValueError('Shortcut settings changed')
            saved,new_stamp=self.load()
            if saved!=data['bindings']:raise ValueError('Shortcut settings changed')
            return saved,new_stamp


def export_bindings(path,bindings):
    return write_new(path,document(bindings),LIMIT)


def event_chord(event):
    if not getattr(event,'ctrl',False) or getattr(event,'alt',False) or getattr(event,'meta',False):
        return None
    if getattr(event,'repeat',False) or getattr(event,'is_repeat',False):return None
    key=getattr(event,'key',None)
    if not isinstance(key,str) or not re.fullmatch('[a-zA-Z]',key):return None
    try:return canonical('Ctrl+'+('Shift+' if getattr(event,'shift',False) else '')+key)
    except ValueError:return None


class Dispatcher:
    """Coalesce rapid navigation/selection repeats; preserve native history semantics."""
    def __init__(self,bindings,clock=time.monotonic):
        self.clock=clock
        self.last=None
        self.configure(bindings)
    def configure(self,bindings):
        self.lookup={chord:action for action,chord in validate(bindings).items() if chord}
        self.last=None
    def action(self,event,*,editing=False,blocked=False):
        if editing or blocked:return None
        chord=event_chord(event)
        action=self.lookup.get(chord)
        if action is None:return None
        now=self.clock()
        if action not in ('undo','redo','redo_alt') and self.last and self.last[0]==chord and now-self.last[1]<.35:return None
        self.last=(chord,now)
        return 'redo' if action=='redo_alt' else action
