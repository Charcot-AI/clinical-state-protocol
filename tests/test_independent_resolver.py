import json
from copy import deepcopy
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from csp_independent import (
    AuthContext,
    CoverageManifest,
    HistoryUnavailableError,
    InvalidRequestError,
    ProjectionRule,
    VersionedRecord,
    resolve,
)

ROOT = Path(__file__).resolve().parents[1]
TREAT_PURPOSE = ("http://terminology.hl7.org/CodeSystem/v3-ActReason", "TREAT")
LAB_PROJECTION = {("lab", "1"): ProjectionRule(id="lab", version="1")}


def _read_json(path: str) -> dict:
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def _snapshot_validator() -> Draft202012Validator:
    schema = _read_json("schemas/snapshot.schema.json")
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def _lab_records() -> list[VersionedRecord]:
    at_release = _read_json("examples/lab.json")["atRelease"]["snapshot"]["evidence"]
    return [
        VersionedRecord(
            reference=item["reference"],
            version=item["version"],
            valid_time=item.get("validTime"),
            available_at=item["availableAt"],
            resource=item["resource"],
        )
        for item in at_release
    ]


def _default_auth(**overrides) -> AuthContext:
    params = {
        "actor": "Practitioner/reviewer",
        "patients": frozenset({"Patient/example"}),
        "scopes": ("patient/ServiceRequest.rs", "patient/Observation.rs"),
        "allowed_purposes": frozenset({TREAT_PURPOSE}),
    }
    params.update(overrides)
    return AuthContext(**params)


def _default_coverage(**overrides) -> CoverageManifest:
    params = {
        "cut": "2026-01-01T15:00:00Z",
        "window_start": "2026-01-01T00:00:00Z",
        "window_end": "2026-01-02T00:00:00Z",
        "resource_types": frozenset({"ServiceRequest", "Observation"}),
        "manifest_version": "1",
    }
    params.update(overrides)
    return CoverageManifest(**params)


def test_lab_case_matches_contract_before_and_at_release():
    cases = _read_json("examples/lab.json")
    records = _lab_records()
    auth = _default_auth()
    validator = _snapshot_validator()

    before = resolve(
        cases["beforeRelease"]["request"],
        records,
        historical=auth,
        current=auth,
        projections=LAB_PROJECTION,
        coverage=_default_coverage(cut="2026-01-01T10:00:00Z"),
    )
    validator.validate(before)
    assert before == cases["beforeRelease"]["snapshot"]

    released = resolve(
        cases["atRelease"]["request"],
        records,
        historical=auth,
        current=auth,
        projections=LAB_PROJECTION,
        coverage=_default_coverage(cut="2026-01-01T11:00:00Z"),
    )
    validator.validate(released)
    assert released == cases["atRelease"]["snapshot"]


def test_missing_coverage_manifest_refuses_with_history_unavailable():
    cases = _read_json("examples/lab.json")
    records = _lab_records()
    auth = _default_auth()

    with pytest.raises(HistoryUnavailableError) as exc_info:
        resolve(
            cases["beforeRelease"]["request"],
            records,
            historical=auth,
            current=auth,
            projections=LAB_PROJECTION,
        )

    assert "historyUnavailable" in str(exc_info.value)
    outcome = exc_info.value.to_operation_outcome()
    assert outcome["resourceType"] == "OperationOutcome"
    assert outcome["issue"][0]["severity"] == "error"


def test_revisions_retractions_and_logical_deletions():
    cases = _read_json("examples/lab.json")
    records = _lab_records()
    result_v1 = records[1]

    amended_resource = deepcopy(result_v1.resource)
    amended_resource["meta"]["versionId"] = "2"
    amended_resource["status"] = "amended"
    amended_resource["valueQuantity"]["value"] = 13

    retracted_resource = deepcopy(amended_resource)
    retracted_resource["meta"]["versionId"] = "3"
    retracted_resource["status"] = "entered-in-error"

    records.extend(
        [
            VersionedRecord(
                reference="Observation/lab-result",
                version="2",
                valid_time="2026-01-01T09:00:00Z",
                available_at="2026-01-01T12:00:00Z",
                resource=amended_resource,
            ),
            VersionedRecord(
                reference="Observation/lab-result",
                version="3",
                valid_time="2026-01-01T09:00:00Z",
                available_at="2026-01-01T13:00:00Z",
                resource=retracted_resource,
            ),
            VersionedRecord(
                reference="ServiceRequest/lab-order",
                version="2",
                valid_time="2026-01-01T09:00:00Z",
                available_at="2026-01-01T14:00:00Z",
                resource=records[0].resource,
                deleted=True,
            ),
        ]
    )

    auth = _default_auth()
    coverage = _default_coverage()
    req = deepcopy(cases["atRelease"]["request"])

    # At 11:30, v1 is still the visible version.
    req["asOf"] = "2026-01-01T11:30:00Z"
    snap_1130 = resolve(
        req, records, historical=auth, current=auth, projections=LAB_PROJECTION, coverage=coverage
    )
    assert [(e["reference"], e["version"]) for e in snap_1130["evidence"]] == [
        ("ServiceRequest/lab-order", "1"),
        ("Observation/lab-result", "1"),
    ]

    # At 12:00, the amended v2 supersedes v1.
    req["asOf"] = "2026-01-01T12:00:00Z"
    snap_1200 = resolve(
        req, records, historical=auth, current=auth, projections=LAB_PROJECTION, coverage=coverage
    )
    assert [(e["reference"], e["version"]) for e in snap_1200["evidence"]] == [
        ("ServiceRequest/lab-order", "1"),
        ("Observation/lab-result", "2"),
    ]
    assert snap_1200["evidence"][1]["resource"]["valueQuantity"]["value"] == 13

    # At 13:00, entered-in-error hides the Observation without falling back to v2.
    req["asOf"] = "2026-01-01T13:00:00Z"
    snap_1300 = resolve(
        req, records, historical=auth, current=auth, projections=LAB_PROJECTION, coverage=coverage
    )
    assert [(e["reference"], e["version"]) for e in snap_1300["evidence"]] == [
        ("ServiceRequest/lab-order", "1"),
    ]

    # At 14:00, logical deletion hides the ServiceRequest as well.
    req["asOf"] = "2026-01-01T14:00:00Z"
    snap_1400 = resolve(
        req, records, historical=auth, current=auth, projections=LAB_PROJECTION, coverage=coverage
    )
    assert snap_1400["evidence"] == []


def test_ambiguous_availability_tie_fails_closed():
    cases = _read_json("examples/lab.json")
    records = _lab_records()
    dup = deepcopy(records[1].resource)
    dup["meta"]["versionId"] = "2"
    records.append(
        VersionedRecord(
            reference="Observation/lab-result",
            version="2",
            valid_time="2026-01-01T09:00:00Z",
            available_at="2026-01-01T11:00:00Z",
            resource=dup,
        )
    )

    with pytest.raises(HistoryUnavailableError) as exc_info:
        resolve(
            cases["atRelease"]["request"],
            records,
            historical=_default_auth(),
            current=_default_auth(),
            projections=LAB_PROJECTION,
            coverage=_default_coverage(),
        )

    outcome = exc_info.value.to_operation_outcome()
    assert outcome["resourceType"] == "OperationOutcome"
    assert outcome["issue"][0]["severity"] == "error"


def test_valid_time_half_open_window_and_patient_isolation():
    cases = _read_json("examples/lab.json")
    records = _lab_records()

    other_patient_obs = deepcopy(records[1].resource)
    other_patient_obs["id"] = "other-obs"
    other_patient_obs["subject"] = {"reference": "Patient/other"}
    records.append(
        VersionedRecord(
            reference="Observation/other-obs",
            version="1",
            valid_time="2026-01-01T09:00:00Z",
            available_at="2026-01-01T09:30:00Z",
            resource=other_patient_obs,
        )
    )

    auth = _default_auth(patients=frozenset({"Patient/example", "Patient/other"}))
    coverage = _default_coverage()
    req = deepcopy(cases["atRelease"]["request"])

    # Cross-patient record is excluded even when actor has access to both patients.
    snap = resolve(
        req, records, historical=auth, current=auth, projections=LAB_PROJECTION, coverage=coverage
    )
    assert all(e["reference"] != "Observation/other-obs" for e in snap["evidence"])

    # Half-open [start, end): end == 09:00 excludes records at 09:00.
    req["validTime"] = {"start": "2026-01-01T08:00:00Z", "end": "2026-01-01T09:00:00Z"}
    snap_excluded = resolve(
        req, records, historical=auth, current=auth, projections=LAB_PROJECTION, coverage=coverage
    )
    assert snap_excluded["evidence"] == []

    # Half-open [start, end): start == 09:00 includes records at 09:00.
    req["validTime"] = {"start": "2026-01-01T09:00:00Z", "end": "2026-01-01T09:00:01Z"}
    snap_included = resolve(
        req, records, historical=auth, current=auth, projections=LAB_PROJECTION, coverage=coverage
    )
    assert len(snap_included["evidence"]) == 2


def test_dual_authorization_intersection_and_security_labels():
    cases = _read_json("examples/lab.json")
    records = _lab_records()
    coverage = _default_coverage()
    req = cases["atRelease"]["request"]

    # Current revocation overrides historical permission.
    snap_revoked = resolve(
        req,
        records,
        historical=_default_auth(),
        current=_default_auth(revoked=True),
        projections=LAB_PROJECTION,
        coverage=coverage,
    )
    assert snap_revoked["evidence"] == []

    # Narrower scope in current context intersects with historical scopes.
    snap_narrow = resolve(
        req,
        records,
        historical=_default_auth(),
        current=_default_auth(scopes=("patient/ServiceRequest.rs",)),
        projections=LAB_PROJECTION,
        coverage=coverage,
    )
    assert [e["reference"] for e in snap_narrow["evidence"]] == ["ServiceRequest/lab-order"]

    # Write-only scope never grants read access.
    snap_write_only = resolve(
        req,
        records,
        historical=_default_auth(scopes=("patient/Observation.cu",)),
        current=_default_auth(),
        projections=LAB_PROJECTION,
        coverage=coverage,
    )
    assert snap_write_only["evidence"] == []

    # Consent denial excludes the target reference.
    snap_consent = resolve(
        req,
        records,
        historical=_default_auth(),
        current=_default_auth(denied_references=frozenset({"Observation/lab-result"})),
        projections=LAB_PROJECTION,
        coverage=coverage,
    )
    assert [e["reference"] for e in snap_consent["evidence"]] == ["ServiceRequest/lab-order"]

    # Unknown meta.security label fails closed.
    labeled_records = deepcopy(records)
    labeled_records[1].resource["meta"]["security"] = [{"code": "UNKNOWN-LABEL"}]
    snap_unknown_label = resolve(
        req,
        labeled_records,
        historical=_default_auth(),
        current=_default_auth(),
        projections=LAB_PROJECTION,
        coverage=coverage,
    )
    assert [e["reference"] for e in snap_unknown_label["evidence"]] == ["ServiceRequest/lab-order"]

    # SMART v2 search filter restricts Observations by category.
    categorized = deepcopy(records)
    categorized[1].resource["category"] = [{"coding": [{"code": "laboratory"}]}]
    snap_cat_match = resolve(
        req,
        categorized,
        historical=_default_auth(
            scopes=("patient/ServiceRequest.rs", "patient/Observation.rs?category=laboratory")
        ),
        current=_default_auth(),
        projections=LAB_PROJECTION,
        coverage=coverage,
    )
    assert len(snap_cat_match["evidence"]) == 2

    snap_cat_miss = resolve(
        req,
        categorized,
        historical=_default_auth(
            scopes=("patient/ServiceRequest.rs", "patient/Observation.rs?category=vital-signs")
        ),
        current=_default_auth(),
        projections=LAB_PROJECTION,
        coverage=coverage,
    )
    assert [e["reference"] for e in snap_cat_miss["evidence"]] == ["ServiceRequest/lab-order"]


def test_projection_fields_and_budget():
    cases = _read_json("examples/lab.json")
    records = _lab_records()
    validator = _snapshot_validator()

    projections = {
        ("lab-minimal", "1"): ProjectionRule(
            id="lab-minimal",
            version="1",
            fields_by_type={
                "ServiceRequest": ("id", "status"),
                "Observation": ("id", "status", "valueQuantity"),
            },
            max_items=1,
        )
    }
    req = deepcopy(cases["atRelease"]["request"])
    req["projection"] = {"id": "lab-minimal", "version": "1", "deidentification": "none"}

    snap = resolve(
        req,
        records,
        historical=_default_auth(),
        current=_default_auth(),
        projections=projections,
        coverage=_default_coverage(),
    )
    validator.validate(snap)
    assert len(snap["evidence"]) == 1
    assert set(snap["evidence"][0]["resource"].keys()) == {"resourceType", "id", "status"}


def test_strict_coverage_and_request_validation():
    cases = _read_json("examples/lab.json")
    records = _lab_records()
    req = deepcopy(cases["atRelease"]["request"])

    coverage = _default_coverage(cut="2026-01-01T10:30:00Z")
    with pytest.raises(HistoryUnavailableError):
        resolve(
            req,
            records,
            historical=_default_auth(),
            current=_default_auth(),
            projections=LAB_PROJECTION,
            coverage=coverage,
        )

    bad_req = deepcopy(req)
    bad_req["asOf"] = "2026-01-01T11:00:00"  # missing timezone offset
    with pytest.raises(InvalidRequestError):
        resolve(
            bad_req,
            records,
            historical=_default_auth(),
            current=_default_auth(),
            projections=LAB_PROJECTION,
            coverage=_default_coverage(),
        )
