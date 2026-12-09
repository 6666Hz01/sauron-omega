"""Exception hierarchy for SAURON OMEGA.

Every failure mode is explicit so callers can decide whether an operation is
retryable, fatal, or must fail closed.  No exception ever carries credential
material; callers pass already-redacted messages.
"""


class SauronError(Exception):
    """Base class for all SAURON OMEGA errors."""


class ConfigError(SauronError):
    """Configuration is missing or invalid."""


class CloudflareError(SauronError):
    """Cloudflare API call failed or returned an unusable payload."""


class HttpError(SauronError):
    """Outbound HTTP call failed after retries."""


class ValidationError(SauronError):
    """Input or external response failed validation."""


class InvalidTransition(SauronError):
    """A mission state transition is not allowed."""


class StoreError(SauronError):
    """Persistent store operation failed."""


class GovernanceError(SauronError):
    """An operation was refused by the governance policy."""


class UnsupportedMissionError(SauronError):
    """No worker is registered for the requested mission kind."""


class NotFoundError(SauronError):
    """The requested resource does not exist."""


class ConflictError(SauronError):
    """The request conflicts with current state or another running operation."""


class UnavailableError(SauronError):
    """A capability is not configured or not implemented in this deployment."""
