"""Request-scoped limits and safe failures for opt-in Qoder account routing."""

from __future__ import annotations

from dataclasses import dataclass

from .credential_store import CredentialError

ROUTING_TIMEOUT_SECONDS = 120
SOURCE_ATTEMPTS = 2


class RoutingExhaustedError(CredentialError):
    """No eligible account succeeded within this request's routing budget."""

    def __init__(self, failures: list[tuple[str, str]], reason: str = "unavailable"):
        self.failures = tuple(failures)
        self.reason = reason
        detail = "; ".join(f"{source}: {status}" for source, status in failures)
        super().__init__(f"No available Qoder account ({reason}). {detail}")


class RoutingBudgetError(CredentialError):
    """The shared inference attempt budget is exhausted."""


class SourceAttemptLimitError(CredentialError):
    """One account used its share of this request's attempts and stays usable."""


@dataclass
class RequestBudget:
    remaining: int

    def consume(self) -> None:
        if self.remaining <= 0:
            raise RoutingBudgetError("The Qoder routing attempt budget is exhausted.")
        self.remaining -= 1
