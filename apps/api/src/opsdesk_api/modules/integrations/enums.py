from enum import StrEnum


class IntegrationKind(StrEnum):
    GMAIL = "gmail"
    SHEETS = "sheets"
    EXCEL = "excel"
    TALLY = "tally"
    ERP = "erp"
    CRM = "crm"
    FOLDERS = "folders"


class IntegrationStatus(StrEnum):
    CONNECTED = "connected"
    NOT_CONNECTED = "not_connected"
    ATTENTION = "attention"


class WriteKind(StrEnum):
    """What an agent put outside Opsdesk, by how it is corrected and taken back."""

    ROWS = "rows"  # added at the end of a sheet
    CELLS = "cells"  # written over what was there
    VOUCHER = "voucher"  # posted in the accounts
    FILE = "file"  # saved in a folder of the office computer
    CALL = "call"  # done with a tool of an MCP server: Opsdesk can do neither, and says so
