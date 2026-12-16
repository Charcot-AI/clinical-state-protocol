import re
import subprocess
import sys
from pathlib import Path

import pytest

from csp import HistoryUnavailable, query

SRC = Path(__file__).resolve().parents[1] / "src"
PAGE = {"reference": "wiki/sepsis-pathway", "version": "1", "availableAt": "2025-11-03T12:00:00Z"}


class Listed:
    """The smallest source: a list of item versions and a coverage cut."""

    def __init__(self, versions, cut="2026-01-01T00:00:00Z"):
        self._versions = versions
        self._cut = cut

    def history(self, request):
        return self._versions, {"coverage": {"cut": self._cut}}


def test_package_imports_without_any_dependency():
    # -S hides installed packages, so only the standard library is available.
    code = f"import sys; sys.path.insert(0, {str(SRC)!r}); import csp; print(csp.query.__name__)"
    command = [sys.executable, "-S", "-c", code]
    result = subprocess.run(command, capture_output=True, text=True, check=False)

    assert result.stdout.strip() == "query", result.stderr


@pytest.mark.parametrize("module", ["core.py", "receipt.py"])
def test_core_names_no_fhir_field(module):
    text = (SRC / "csp" / module).read_text(encoding="utf-8")
    fhir_names = (
        "fhir|resourceType|versionId|lastUpdated|issued|effective|occurrence|encounter|patient"
        "|entered-in-error|status|meta|started|period"
    )

    assert re.findall(fhir_names, text, re.IGNORECASE) == []


def test_empty_request_reads_what_is_available_now():
    later = PAGE | {"version": "2", "availableAt": "2025-12-01T12:00:00Z"}

    snapshot, receipt = query({}, Listed([PAGE, later]), now="2025-11-15T00:00:00Z")

    assert snapshot == {"version": "0.2.0", "asOf": "2025-11-15T00:00:00Z", "items": [PAGE]}
    assert receipt["asOf"] == snapshot["asOf"]
    assert [item["version"] for item in receipt["items"]] == ["1"]
    assert receipt["coverage"] == {"cut": "2026-01-01T00:00:00Z"}


def test_default_cutoff_is_the_current_instant():
    snapshot, _ = query({}, Listed([PAGE], cut="9999-01-01T00:00:00Z"))

    assert snapshot["items"] == [PAGE]
    assert snapshot["asOf"].endswith("Z")


@pytest.mark.parametrize(
    "version",
    [
        {key: value for key, value in PAGE.items() if key != "availableAt"},
        PAGE | {"availableAt": "2025-11-03T12:00:00"},
        PAGE | {"availableAt": "2025-11-03"},
        {key: value for key, value in PAGE.items() if key != "version"},
    ],
    ids=["no-availability", "no-timezone", "date-only", "no-version"],
)
def test_version_without_identity_or_availability_is_refused(version):
    with pytest.raises(HistoryUnavailable) as refusal:
        query({"asOf": "2025-12-01T00:00:00Z"}, Listed([version]))

    assert refusal.value.code == "historyUnavailable"


def test_source_without_a_coverage_cut_is_refused():
    class Undeclared:
        def history(self, request):
            return [PAGE], {}

    with pytest.raises(HistoryUnavailable):
        query({"asOf": "2025-12-01T00:00:00Z"}, Undeclared())


@pytest.mark.parametrize(
    "request_data",
    [{"type": ["page"]}, {"version": "0.1.0"}, {"asOf": "2025-12-01"}],
    ids=["misspelled-filter", "other-version", "cutoff-without-time"],
)
def test_invalid_request_is_an_error_and_not_a_refusal(request_data):
    with pytest.raises(ValueError) as error:
        query(request_data, Listed([PAGE]))

    assert not isinstance(error.value, HistoryUnavailable)
