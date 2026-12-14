import re
from collections.abc import Iterable, Mapping
from copy import deepcopy
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl

from .models import (
    AuthContext,
    CoverageManifest,
    HistoryUnavailableError,
    InvalidRequestError,
    ProjectionRule,
    VersionedRecord,
)

PROTOCOL_VERSION = "0.1.0"
_PATIENT_RE = re.compile(r"^Patient/[A-Za-z0-9.-]{1,64}$")
_ENCOUNTER_RE = re.compile(r"^Encounter/[A-Za-z0-9.-]{1,64}$")
_SCOPE_RE = re.compile(r"^(patient|user|system)/([A-Za-z]+|\*)\.([cruds]+)(?:\?(.+))?$")
_ALLOWED_REQUEST_KEYS = frozenset(
    {
        "version",
        "patient",
        "encounter",
        "asOf",
        "validTime",
        "filters",
        "purposeOfUse",
        "projection",
    }
)


def _parse_timestamp(
    value: Any, *, field_name: str, error_cls: type[Exception] = InvalidRequestError
) -> datetime:
    if not isinstance(value, str) or not value:
        raise error_cls(f"{field_name} must be a non-empty RFC 3339 timestamp")
    normalized = f"{value[:-1]}+00:00" if value.endswith(("Z", "z")) else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise error_cls(f"{field_name} is not a valid timestamp: {value!r}") from exc
    # Require explicit timezone offset to avoid ambiguous ordering across clocks.
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise error_cls(f"{field_name} must include a timezone offset: {value!r}")
    return parsed


def _validate_request(
    request: Mapping[str, Any],
) -> tuple[datetime, tuple[datetime, datetime] | None]:
    if not isinstance(request, Mapping):
        raise InvalidRequestError("request must be a mapping")

    unknown_keys = set(request.keys()) - _ALLOWED_REQUEST_KEYS
    if unknown_keys:
        raise InvalidRequestError(f"unknown request fields: {sorted(unknown_keys)}")

    if request.get("version") != PROTOCOL_VERSION:
        raise InvalidRequestError(f"unsupported protocol version: {request.get('version')!r}")

    patient = request.get("patient")
    if not isinstance(patient, str) or not _PATIENT_RE.match(patient):
        raise InvalidRequestError(f"invalid patient reference: {patient!r}")

    if "encounter" in request:
        encounter = request["encounter"]
        if not isinstance(encounter, str) or not _ENCOUNTER_RE.match(encounter):
            raise InvalidRequestError(f"invalid encounter reference: {encounter!r}")

    as_of_dt = _parse_timestamp(request.get("asOf"), field_name="asOf")

    window: tuple[datetime, datetime] | None = None
    if "validTime" in request:
        vt = request["validTime"]
        if not isinstance(vt, Mapping) or set(vt.keys()) != {"start", "end"}:
            raise InvalidRequestError("validTime must contain only start and end")
        start_dt = _parse_timestamp(vt["start"], field_name="validTime.start")
        end_dt = _parse_timestamp(vt["end"], field_name="validTime.end")
        if start_dt > end_dt:
            raise InvalidRequestError("validTime.start must be <= validTime.end")
        window = (start_dt, end_dt)

    if "filters" in request:
        filters = request["filters"]
        if not isinstance(filters, Mapping) or not set(filters.keys()).issubset({"resourceTypes"}):
            raise InvalidRequestError("filters may only contain resourceTypes")
        if "resourceTypes" in filters:
            rtypes = filters["resourceTypes"]
            if (
                not isinstance(rtypes, list)
                or not rtypes
                or any(not isinstance(rt, str) or not rt for rt in rtypes)
                or len(set(rtypes)) != len(rtypes)
            ):
                raise InvalidRequestError(
                    "filters.resourceTypes must be a non-empty list of unique strings"
                )

    purpose = request.get("purposeOfUse")
    if (
        not isinstance(purpose, Mapping)
        or set(purpose.keys()) != {"system", "code"}
        or not isinstance(purpose.get("system"), str)
        or not purpose["system"]
        or not isinstance(purpose.get("code"), str)
        or not purpose["code"]
    ):
        raise InvalidRequestError("purposeOfUse with system and code is required")

    projection = request.get("projection")
    if (
        not isinstance(projection, Mapping)
        or set(projection.keys()) != {"id", "version", "deidentification"}
        or not isinstance(projection.get("id"), str)
        or not projection["id"]
        or not isinstance(projection.get("version"), str)
        or not projection["version"]
    ):
        raise InvalidRequestError("projection with id, version, and deidentification is required")
    if projection.get("deidentification") != "none":
        raise InvalidRequestError(
            f"unsupported deidentification: {projection.get('deidentification')!r}"
        )

    return as_of_dt, window


def _check_coverage(
    coverage: CoverageManifest | None,
    as_of_dt: datetime,
    window: tuple[datetime, datetime] | None,
    resource_types: list[str] | None,
) -> None:
    if coverage is None:
        raise HistoryUnavailableError("historyUnavailable: coverage manifest is required")
    if not isinstance(coverage.manifest_version, str) or not coverage.manifest_version:
        raise HistoryUnavailableError("historyUnavailable: coverage manifest version is required")

    cut_dt = _parse_timestamp(
        coverage.cut, field_name="coverage.cut", error_cls=HistoryUnavailableError
    )
    if as_of_dt > cut_dt:
        raise HistoryUnavailableError(
            "historyUnavailable: requested asOf exceeds proven coverage cut"
        )

    cov_start = _parse_timestamp(
        coverage.window_start,
        field_name="coverage.window_start",
        error_cls=HistoryUnavailableError,
    )
    cov_end = _parse_timestamp(
        coverage.window_end,
        field_name="coverage.window_end",
        error_cls=HistoryUnavailableError,
    )
    if cov_start > cov_end:
        raise HistoryUnavailableError("historyUnavailable: invalid coverage window")
    if window is not None and (window[0] < cov_start or window[1] > cov_end):
        raise HistoryUnavailableError(
            "historyUnavailable: requested validTime exceeds proven coverage window"
        )

    if not coverage.resource_types:
        raise HistoryUnavailableError("historyUnavailable: coverage declares no resourceTypes")
    if resource_types is not None and not set(resource_types).issubset(coverage.resource_types):
        raise HistoryUnavailableError(
            "historyUnavailable: requested resourceTypes exceed proven coverage"
        )


def _select_as_of_versions(
    records: Iterable[VersionedRecord],
    as_of_dt: datetime,
) -> list[tuple[VersionedRecord, datetime]]:
    by_reference: dict[str, list[tuple[VersionedRecord, datetime]]] = {}
    for record in records:
        avail_dt = _parse_timestamp(
            record.available_at, field_name="availableAt", error_cls=HistoryUnavailableError
        )
        if avail_dt <= as_of_dt:
            by_reference.setdefault(record.reference, []).append((record, avail_dt))

    selected: list[tuple[VersionedRecord, datetime]] = []
    for reference, versions in by_reference.items():
        latest_dt = max(dt for _, dt in versions)
        at_latest = [(rec, dt) for rec, dt in versions if dt == latest_dt]
        if len(at_latest) > 1:
            raise HistoryUnavailableError(
                f"ambiguous version order for {reference} at {at_latest[0][0].available_at}"
            )
        rec, dt = at_latest[0]
        # Retractions and logical deletions take effect from their availability time.
        if rec.deleted or rec.resource.get("status") == "entered-in-error":
            continue
        selected.append((rec, dt))
    return selected


def _extract_valid_time(record: VersionedRecord) -> str | dict[str, str] | None:
    if record.valid_time is not None:
        return record.valid_time
    resource = record.resource
    if isinstance(resource.get("effectiveDateTime"), str):
        return resource["effectiveDateTime"]
    period = resource.get("effectivePeriod")
    if (
        isinstance(period, Mapping)
        and isinstance(period.get("start"), str)
        and isinstance(period.get("end"), str)
    ):
        return {"start": period["start"], "end": period["end"]}
    return None


def _matches_valid_time_window(
    valid_time: str | dict[str, str] | None,
    window: tuple[datetime, datetime],
) -> bool:
    if valid_time is None:
        return False
    win_start, win_end = window
    if isinstance(valid_time, str):
        instant = _parse_timestamp(
            valid_time, field_name="validTime", error_cls=HistoryUnavailableError
        )
        return win_start <= instant < win_end
    if isinstance(valid_time, Mapping) and set(valid_time.keys()) == {"start", "end"}:
        start_dt = _parse_timestamp(
            valid_time["start"], field_name="validTime.start", error_cls=HistoryUnavailableError
        )
        end_dt = _parse_timestamp(
            valid_time["end"], field_name="validTime.end", error_cls=HistoryUnavailableError
        )
        if start_dt > end_dt:
            raise HistoryUnavailableError("record validTime.start exceeds validTime.end")
        if start_dt == end_dt:
            return win_start <= start_dt < win_end
        return start_dt < win_end and end_dt > win_start
    return False


def _resource_patient_reference(resource: Mapping[str, Any]) -> str | None:
    if resource.get("resourceType") == "Patient" and isinstance(resource.get("id"), str):
        return f"Patient/{resource['id']}"
    for field_name in ("subject", "patient"):
        holder = resource.get(field_name)
        if isinstance(holder, Mapping) and isinstance(holder.get("reference"), str):
            return holder["reference"]
    return None


def _matches_clinical_filters(
    record: VersionedRecord,
    valid_time: str | dict[str, str] | None,
    request: Mapping[str, Any],
    window: tuple[datetime, datetime] | None,
) -> bool:
    resource = record.resource
    if _resource_patient_reference(resource) != request["patient"]:
        return False

    if "encounter" in request:
        enc = resource.get("encounter")
        enc_ref = enc.get("reference") if isinstance(enc, Mapping) else None
        if enc_ref != request["encounter"]:
            return False

    filters = request.get("filters")
    if (
        isinstance(filters, Mapping)
        and "resourceTypes" in filters
        and resource.get("resourceType") not in filters["resourceTypes"]
    ):
        return False

    return window is None or _matches_valid_time_window(valid_time, window)


def _matches_token(field_value: Any, token: str) -> bool:
    if "|" in token:
        expected_system, expected_code = token.split("|", 1)
    else:
        expected_system, expected_code = None, token

    if isinstance(field_value, str):
        return expected_system is None and field_value == expected_code

    if isinstance(field_value, list):
        return any(_matches_token(item, token) for item in field_value)

    if isinstance(field_value, Mapping):
        if "coding" in field_value and isinstance(field_value["coding"], list):
            for coding in field_value["coding"]:
                if isinstance(coding, Mapping) and _matches_coding(
                    coding, expected_system, expected_code
                ):
                    return True
        if "code" in field_value:
            return _matches_coding(field_value, expected_system, expected_code)
        if expected_system is None and field_value.get("text") == expected_code:
            return True

    return False


def _matches_coding(
    coding: Mapping[str, Any], expected_system: str | None, expected_code: str
) -> bool:
    code = coding.get("code")
    if not isinstance(code, str):
        return False
    if expected_code and code != expected_code:
        return False
    return expected_system is None or coding.get("system") == expected_system


def _scope_allows_resource(scope: str, resource: Mapping[str, Any]) -> bool:
    match = _SCOPE_RE.match(scope)
    if not match:
        return False
    _, scope_type, perms, query = match.groups()
    if "r" not in perms and "s" not in perms:
        return False
    resource_type = resource.get("resourceType")
    if scope_type != "*" and scope_type != resource_type:
        return False
    if query:
        for param, value in parse_qsl(query, keep_blank_values=True):
            if not any(_matches_token(resource.get(param), part) for part in value.split(",")):
                return False
    return True


def _context_allows_request(ctx: AuthContext, request: Mapping[str, Any]) -> bool:
    if ctx.revoked:
        return False
    if request["patient"] not in ctx.patients:
        return False
    purpose = (request["purposeOfUse"]["system"], request["purposeOfUse"]["code"])
    return purpose in ctx.allowed_purposes


def _context_allows_record(ctx: AuthContext, record: VersionedRecord) -> bool:
    resource = record.resource
    resource_type = resource.get("resourceType")
    if not isinstance(resource_type, str) or not resource_type:
        return False

    if record.reference in ctx.denied_references or resource_type in ctx.denied_resource_types:
        return False

    # Unknown or restricted security labels fail closed.
    meta = resource.get("meta")
    if isinstance(meta, Mapping) and "security" in meta:
        labels = meta["security"]
        if not isinstance(labels, list):
            return False
        for label in labels:
            if not isinstance(label, Mapping):
                return False
            code = label.get("code")
            if not isinstance(code, str) or code not in ctx.allowed_security_labels:
                return False

    return any(_scope_allows_resource(scope, resource) for scope in ctx.scopes)


def _project_resource(resource: Mapping[str, Any], rule: ProjectionRule) -> dict[str, Any]:
    resource_type = resource["resourceType"]
    if rule.fields_by_type is None or resource_type not in rule.fields_by_type:
        return deepcopy(dict(resource))
    allowed_fields = rule.fields_by_type[resource_type]
    projected: dict[str, Any] = {"resourceType": resource_type}
    for key in allowed_fields:
        if key != "resourceType" and key in resource:
            projected[key] = deepcopy(resource[key])
    return projected


def _sort_key(
    item: dict[str, Any],
    available_dt: datetime,
    order_by: tuple[str, ...],
) -> tuple[Any, ...]:
    key_parts: list[Any] = []
    for field_name in order_by:
        if field_name == "availableAt":
            key_parts.append(available_dt)
        elif field_name == "validTime":
            vt = item.get("validTime")
            if isinstance(vt, str):
                key_parts.append((0, _parse_timestamp(vt, field_name="validTime")))
            elif isinstance(vt, Mapping):
                key_parts.append((0, _parse_timestamp(vt["start"], field_name="validTime.start")))
            else:
                key_parts.append((1, available_dt))
        else:
            key_parts.append(str(item.get(field_name, "")))
    return tuple(key_parts)


def resolve(
    request: Mapping[str, Any],
    records: Iterable[VersionedRecord],
    *,
    historical: AuthContext,
    current: AuthContext,
    projections: Mapping[tuple[str, str], ProjectionRule],
    coverage: CoverageManifest | None = None,
) -> dict[str, Any]:
    """Resolve a Request at asOf into an authorized, projected Snapshot."""
    as_of_dt, window = _validate_request(request)

    proj_req = request["projection"]
    proj_key = (proj_req["id"], proj_req["version"])
    if proj_key not in projections:
        raise InvalidRequestError(f"unknown projection: {proj_key[0]}@{proj_key[1]}")
    rule = projections[proj_key]

    filters = request.get("filters")
    rtypes = filters.get("resourceTypes") if isinstance(filters, Mapping) else None
    _check_coverage(coverage, as_of_dt, window, rtypes)

    if not (
        _context_allows_request(historical, request) and _context_allows_request(current, request)
    ):
        return {
            "version": PROTOCOL_VERSION,
            "asOf": request["asOf"],
            "evidence": [],
        }

    selected = _select_as_of_versions(records, as_of_dt)

    authorized_items: list[tuple[dict[str, Any], datetime]] = []
    for record, avail_dt in selected:
        valid_time = _extract_valid_time(record)
        if not _matches_clinical_filters(record, valid_time, request, window):
            continue
        if not (
            _context_allows_record(historical, record) and _context_allows_record(current, record)
        ):
            continue

        evidence_item: dict[str, Any] = {
            "reference": record.reference,
            "version": record.version,
        }
        if valid_time is not None:
            evidence_item["validTime"] = deepcopy(valid_time)
        evidence_item["availableAt"] = record.available_at
        evidence_item["resource"] = _project_resource(record.resource, rule)
        authorized_items.append((evidence_item, avail_dt))

    authorized_items.sort(key=lambda pair: _sort_key(pair[0], pair[1], rule.order_by))
    evidence = [item for item, _ in authorized_items]
    if rule.max_items is not None:
        evidence = evidence[: rule.max_items]

    return {
        "version": PROTOCOL_VERSION,
        "asOf": request["asOf"],
        "evidence": evidence,
    }
