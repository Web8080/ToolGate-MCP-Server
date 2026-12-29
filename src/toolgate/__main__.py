# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: python -m toolgate entry point.
# Connections: delegates to toolgate.cli.

import sys

from toolgate.cli import main

if __name__ == "__main__":
    sys.exit(main())
