#!/usr/bin/env python3
"""SnapCast USB Manager launcher (source distribution).

Placed at the root of the ``SnapCast/`` folder on the USB drive. It locates
the engine relative to itself, so it works whatever drive letter or mount
point the drive receives.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for candidate in (os.path.join(HERE, "Engine"), os.path.join(HERE, "src")):
    if os.path.isdir(os.path.join(candidate, "snapcast")):
        sys.path.insert(0, candidate)
        break

# Do not write bytecode caches onto the drive (slow, wears flash, clutters it).
sys.dont_write_bytecode = True

from snapcast.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
