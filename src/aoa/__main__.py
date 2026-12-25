import os
import sys

if not __package__:
    # Run as `python path/to/aoa`: the launchers and the backstop do this so
    # they need neither pip nor PYTHONPATH.
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != here]
    sys.path.insert(0, os.path.dirname(here))

from aoa.cli import main

if __name__ == "__main__":
    sys.exit(main())
