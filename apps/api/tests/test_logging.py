"""What the processes write to their logs."""

import logging
from collections.abc import Iterator

import pytest

from opsdesk_api.core.config import Settings
from opsdesk_api.core.logging import configure_logging

CLIENTS = ("httpx", "httpx2", "httpcore")


@pytest.fixture
def logging_as_it_was() -> Iterator[None]:
    root = logging.getLogger()
    before = (root.handlers[:], root.level, {name: logging.getLogger(name).level for name in CLIENTS})
    yield
    root.handlers, root.level = before[0], before[1]
    for name, level in before[2].items():
        logging.getLogger(name).setLevel(level)


@pytest.mark.usefixtures("logging_as_it_was")
def test_the_addresses_that_are_called_are_not_logged(settings: Settings) -> None:
    """An address holds the words a mailbox is searched with and the ids of spreadsheets."""
    configure_logging(settings.model_copy(update={"log_level": "INFO"}))

    for name in CLIENTS:
        assert not logging.getLogger(name).isEnabledFor(logging.INFO)
        assert logging.getLogger(name).isEnabledFor(logging.WARNING)
    assert logging.getLogger("opsdesk.engine").isEnabledFor(logging.INFO)
