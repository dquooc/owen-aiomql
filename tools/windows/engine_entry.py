"""Stable executable launcher for the public engine callable."""

from aiomql_engine import main
from aiomql_engine.entrypoint import run_cli

if __name__ == '__main__':
    raise SystemExit(run_cli(main))
