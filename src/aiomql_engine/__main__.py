"""Module execution delegates to the same callable composition root."""

from .entrypoint import main, run_cli

if __name__ == "__main__":
    raise SystemExit(run_cli(main))
