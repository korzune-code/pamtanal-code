"""Entry point of the standalone executable.

Double-clicked (no arguments) it opens the window; with arguments it is ``pamtanal-clips`` on
the command line, e.g. ``pamtanal-clips.exe D:\\PAMtanal D:\\clips --no-audio``.
"""
from __future__ import annotations

import os
import sys


def _attach_console() -> None:
    """A windowed executable has no console: write to the one it was started from, if any."""
    if sys.stdout is not None:
        return
    stream = None
    if sys.platform == "win32":
        import ctypes
        if ctypes.windll.kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
            stream = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115
    if stream is None:
        stream = open(os.devnull, "w")  # noqa: SIM115
    sys.stdout = sys.stderr = stream


def main() -> None:
    if len(sys.argv) > 1:
        _attach_console()
        from .clips_cli import main as cli
        code = cli()
        sys.stdout.flush()
        sys.exit(code)
    from .clips_gui import run
    run()


if __name__ == "__main__":
    main()
