"""Command line: ``python -m opsdesk_api.seed [--reset] [--owner you@example.com]``."""

import argparse
import asyncio
import sys

from opsdesk_api.core.config import Settings, get_settings
from opsdesk_api.core.db import Database

from .loader import grant_demo_access, seed_demo_company


async def run(settings: Settings, *, reset: bool, owner: str | None) -> int:
    if settings.env not in ("local", "test"):
        print(f"Refusing to load demo data in the {settings.env} environment.", file=sys.stderr)
        return 1

    # The owner connection: the seed writes rows for a company before anyone is signed in to it.
    db = Database(settings.admin_database_url, pooled=False)
    try:
        async with db.session() as session:
            result = await seed_demo_company(session, reset=reset)
            if owner:
                await grant_demo_access(session, owner)
    finally:
        await db.dispose()

    if result is None:
        print("The demo company is already loaded. Use --reset to delete it and load it again.")
    else:
        print("Loaded the demo company:")
        for table, count in result.counts.items():
            print(f"  {table:<18}{count:>4}")
    if owner:
        print(f"{owner} is an owner of the demo company. Sign in with that address to open it.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m opsdesk_api.seed", description="Load the demo company.")
    parser.add_argument("--reset", action="store_true", help="delete the demo company first, then load it again")
    parser.add_argument("--owner", metavar="EMAIL", help="make the person who signs in with this email an owner")
    args = parser.parse_args(argv)
    return asyncio.run(run(get_settings(), reset=args.reset, owner=args.owner))


if __name__ == "__main__":
    sys.exit(main())
