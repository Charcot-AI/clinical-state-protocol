from dataclasses import dataclass, field
from typing import Any


class ResolverError(Exception):
    """Base error for independent CSP resolution."""


class InvalidRequestError(ResolverError):
    """Raised when a Request violates the protocol contract."""


class HistoryUnavailableError(ResolverError):
    """Raised in strict mode when history order or coverage cannot be proven."""

    def to_operation_outcome(self) -> dict[str, Any]:
        return {
            "resourceType": "OperationOutcome",
            "issue": [
                {
                    "severity": "error",
                    "code": "incomplete",
                    "diagnostics": str(self) or "historyUnavailable",
                }
            ],
        }


@dataclass(frozen=True)
class VersionedRecord:
    reference: str
    version: str
    available_at: str
    resource: dict[str, Any]
    valid_time: str | dict[str, str] | None = None
    deleted: bool = False


@dataclass(frozen=True)
class AuthContext:
    actor: str
    patients: frozenset[str]
    scopes: tuple[str, ...]
    allowed_purposes: frozenset[tuple[str, str]]
    allowed_security_labels: frozenset[str] = field(default_factory=lambda: frozenset({"N"}))
    denied_references: frozenset[str] = field(default_factory=frozenset)
    denied_resource_types: frozenset[str] = field(default_factory=frozenset)
    revoked: bool = False


@dataclass(frozen=True)
class ProjectionRule:
    id: str
    version: str
    fields_by_type: dict[str, tuple[str, ...]] | None = None
    order_by: tuple[str, ...] = ("availableAt", "reference", "version")
    max_items: int | None = None


@dataclass(frozen=True)
class CoverageManifest:
    cut: str
    window_start: str
    window_end: str
    resource_types: frozenset[str]
    manifest_version: str = "1"
