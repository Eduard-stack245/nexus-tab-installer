"""Load only the installed stable updater, never code from the candidate ZIP."""
import importlib.util
from pathlib import Path


def load_helper():
    path=Path(__file__).resolve().parents[3]/'scripts'/'portable_update.py'
    spec=importlib.util.spec_from_file_location('nexus_portable_update',path)
    helper=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    return helper
