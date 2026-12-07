"""PyInstaller entry point for SnapCast (GUI and CLI executables share it)."""

import os
import sys

from snapcast.__main__ import main

if __name__ == "__main__":
    argv = sys.argv[1:]
    # The console executable (snapcast-cli) always runs the command-line interface.
    if os.path.basename(sys.executable).lower().startswith("snapcast-cli") and argv[:1] != ["cli"]:
        argv = ["cli", *argv]
    sys.exit(main(argv))
