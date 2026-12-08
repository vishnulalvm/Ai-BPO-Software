"""Print the API's OpenAPI document: ``python -m opsdesk_api.openapi > openapi.json``.

`just contracts` turns it into the TypeScript types the web app uses. Nothing here opens a connection:
the document comes from the routes and their models alone.
"""

import json
import sys

from .core.config import Settings
from .main import create_app


def openapi_document() -> str:
    # Fixed settings, so the output never depends on the machine's .env.
    app = create_app(Settings(_env_file=None, env="test", log_level="ERROR"))
    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    sys.stdout.write(openapi_document())
