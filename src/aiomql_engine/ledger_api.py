"""Load the accepted SDK-free ledger without executing aiomql's trading root.

Uses the isolated-package pattern already exercised by A10. One cached private
namespace owns its models/coordinator; callers use this module's ledger types,
not objects loaded independently under another package name. No ledger code or
semantics are copied. Loading occurs only for explicitly configured recovery.
"""

import importlib.util
from pathlib import Path
import sys
from threading import RLock

_LOCK = RLock()
_PACKAGE = '_aiomql_engine_ledger'


def load_ledger():
    with _LOCK:
        if _PACKAGE in sys.modules:
            return sys.modules[_PACKAGE]
        folder = Path(__file__).resolve().parents[1] / 'aiomql' / 'ledger'
        spec = importlib.util.spec_from_file_location(
            _PACKAGE, folder / '__init__.py', submodule_search_locations=[str(folder)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[_PACKAGE] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            for name in tuple(sys.modules):
                if name == _PACKAGE or name.startswith(_PACKAGE + '.'):
                    del sys.modules[name]
            raise
        return module
