from __future__ import annotations


class HarnessError(Exception):
    """Base class for all user-facing harness errors."""


class ConfigError(HarnessError):
    """Invalid or missing configuration/prompt."""


class ProviderError(HarnessError):
    """Model provider failure (network, HTTP, empty response, missing key)."""


class BudgetExceededError(HarnessError):
    """The per-command chat-call budget has been exhausted."""


class ContextBudgetError(HarnessError):
    """The minimal writing context does not fit the configured budget."""


class JsonParseError(HarnessError, ValueError):
    """No valid JSON value could be extracted from model output."""


class FrontmatterError(HarnessError, ValueError):
    """Malformed YAML frontmatter in a markdown document."""


class StateProposalError(HarnessError):
    """The state model did not return a valid proposal JSON."""

    def __init__(self, message: str, raw: str) -> None:
        super().__init__(message)
        self.raw = raw


class NotFoundError(HarnessError):
    """A requested story, file, or resource does not exist."""


class ConflictError(HarnessError):
    """An operation conflicts with existing data (e.g. a duplicate name)."""


class ValidationError(HarnessError):
    """User-provided input failed validation."""
