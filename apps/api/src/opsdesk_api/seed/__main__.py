"""Command line: ``python -m opsdesk_api.seed [--reset] [--owner you@example.com]``, or ``--remove``."""

import argparse
import asyncio
import sys

from opsdesk_api.core.config import Settings, get_settings
from opsdesk_api.core.db import Database

from .loader import grant_demo_access, remove_demo_company, seed_demo_company


async def remove(settings: Settings) -> int:
    """Take the demo company out of this database, for a start with a company of one's own."""
    db = Database(settings.admin_database_url, pooled=False)
    try:
        async with db.session() as session:
            removed = await remove_demo_company(session)
    finally:
        await db.dispose()
    if removed:
        print("Removed the demo company and everything in it. Other companies are untouched.")
    else:
        print("The demo company is not in this database. Nothing was removed.")
    return 0


async def run(settings: Settings, *, reset: bool, owner: str | None, removing: bool = False) -> int:
    if settings.env not in ("local", "test"):
        print(f"Refusing to load demo data in the {settings.env} environment.", file=sys.stderr)
        return 1
    if removing:
        return await remove(settings)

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
    parser.add_argument("--remove", action="store_true", help="delete the demo company and load nothing")
    args = parser.parse_args(argv)
    if args.remove and (args.reset or args.owner):
        parser.error("--remove deletes the demo company: it cannot be combined with --reset or --owner")
    return asyncio.run(run(get_settings(), reset=args.reset, owner=args.owner, removing=args.remove))


if __name__ == "__main__":
    sys.exit(main())
