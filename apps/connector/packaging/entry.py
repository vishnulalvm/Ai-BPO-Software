"""Where the packaged program starts. PyInstaller needs a file of its own: the package's ``__main__`` uses
relative imports, which a file that is run by itself cannot."""

import sys

from opsdesk_connector.cli import main

if __name__ == "__main__":
    sys.exit(main())
