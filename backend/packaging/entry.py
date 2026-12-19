"""Entry point of the bundled backend program (suju-backend inside SuJu.app).

Same as `python -m app.server`; see packaging/suju-backend.spec.
"""

import sys

from app.server import main

if __name__ == "__main__":
    sys.exit(main())
