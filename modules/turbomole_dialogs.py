"""Shared last-used directory for all TURBOMOLE dialogs."""
from pathlib import Path
import os
from tkinter import filedialog

history = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'AutoChemy'/'turbomole-folder'
_last = None

def remember(path):
    global _last
    folder = Path(path).expanduser().absolute()
    if not folder.is_dir():
        folder = folder.parent
    if not folder.is_dir():
        return
    _last = folder
    try:
        history.parent.mkdir(parents=True,exist_ok=True)
        tmp = history.with_suffix('.'+str(os.getpid()))
        tmp.write_text(str(folder),encoding='utf-8')
        tmp.replace(history)
    except OSError:
        pass

def choose(fn,**kw):
    folder = _last
    if folder is None:
        try:
            folder = Path(history.read_text(encoding='utf-8'))
        except (OSError,ValueError):
            pass
    if folder and folder.is_dir():
        kw['initialdir'] = str(folder)
    elif not kw.get('initialdir'):
        kw['initialdir'] = str(Path.home())
    result = fn(**kw)
    if result:
        remember(result)
    return result

def askopenfilename(**kw):
    return choose(filedialog.askopenfilename,**kw)

def askdirectory(**kw):
    return choose(filedialog.askdirectory,**kw)

def asksaveasfilename(**kw):
    return choose(filedialog.asksaveasfilename,**kw)
