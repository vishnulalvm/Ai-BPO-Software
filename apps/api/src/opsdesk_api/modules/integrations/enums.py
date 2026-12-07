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
