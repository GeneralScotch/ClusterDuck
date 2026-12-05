"""`python -m clusterduck` is the command line; with nothing after it, it opens the window."""

import sys

from .cli import main

sys.exit(main())
