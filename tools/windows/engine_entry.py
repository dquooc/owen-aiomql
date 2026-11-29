"""Stable executable launcher for the public engine callable."""

import sys

from aiomql_engine import main
from aiomql_engine.entrypoint import run_cli

if __name__ == '__main__':
    if getattr(sys, 'frozen', False):
        sys.dont_write_bytecode = True
    raise SystemExit(run_cli(main))
