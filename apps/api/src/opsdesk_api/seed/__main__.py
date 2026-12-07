"""Command line: ``python -m opsdesk_api.seed [--reset]``."""

import argparse
import asyncio
import sys

from opsdesk_api.core.config import Settings, get_settings
from opsdesk_api.core.db import Database

from .loader import seed_demo_company


async def run(settings: Settings, *, reset: bool) -> int:
    if settings.env not in ("local", "test"):
        print(f"Refusing to load demo data in the {settings.env} environment.", file=sys.stderr)
        return 1

    db = Database(settings.database_url.get_secret_value(), pooled=False)
    try:
        async with db.session() as session:
            result = await seed_demo_company(session, reset=reset)
    finally:
        await db.dispose()

    if result is None:
        print("The demo company is already loaded. Use --reset to delete it and load it again.")
        return 0
    print("Loaded the demo company:")
    for table, count in result.counts.items():
        print(f"  {table:<18}{count:>4}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m opsdesk_api.seed", description="Load the demo company.")
    parser.add_argument("--reset", action="store_true", help="delete the demo company first, then load it again")
    args = parser.parse_args(argv)
    return asyncio.run(run(get_settings(), reset=args.reset))


if __name__ == "__main__":
    sys.exit(main())
