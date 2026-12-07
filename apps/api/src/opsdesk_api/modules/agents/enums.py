from enum import StrEnum


class ModelProvider(StrEnum):
    CLAUDE = "claude"
    OPENAI = "openai"
    GEMINI = "gemini"


class ApprovalPolicy(StrEnum):
    ALWAYS = "always"
    SELECTED = "selected"
    AUTONOMOUS = "autonomous"
