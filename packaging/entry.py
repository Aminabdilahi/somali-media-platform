"""PyInstaller entry point for SnapCast (GUI and CLI executables share it)."""

import sys

from snapcast.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
