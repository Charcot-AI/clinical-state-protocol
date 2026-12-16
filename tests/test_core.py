import re
import subprocess
import sys
from hashlib import sha256

import pytest

from conformance.runner import ROOT
from csp import HistoryUnavailable, NotFound, query, read

SRC = ROOT / "src"
PAGE = {"reference": "wiki/sepsis-pathway", "version": "1", "availableAt": "2025-11-03T12:00:00Z"}


class Listed:
    """The smallest source: a list of item versions and a coverage cut."""

    def __init__(self, versions, cut="2026-01-01T00:00:00Z"):
        self._versions = versions
        self._cut = cut

    def history(self, request):
        return self._versions, {"coverage": {"cut": self._cut}}


def test_purpose_and_policy_pass_through_the_core_unread():
    class Ruled(Listed):
        def history(self, request):
            self.asked = request["purpose"]
            return self._versions, {"coverage": {"cut": self._cut}, "policy": {"rules": "7"}}

    source = Ruled([PAGE])

    snapshot, receipt = query({"asOf": "2025-12-01T00:00:00Z", "purpose": "billing"}, source)

    assert source.asked == "billing"
    assert snapshot["items"] == [PAGE]
    assert receipt["policy"] == {"rules": "7"}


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
    [
        {"type": ["page"]},
        {"version": "0.1.0"},
        {"asOf": "2025-12-01"},
        {"purposeOfUse": {"system": "https://example.test/purposes", "code": "billing"}},
        {"purpose": {"system": "https://example.test/purposes", "code": "billing"}},
        {"purpose": ""},
    ],
    ids=[
        "misspelled-filter",
        "other-version",
        "cutoff-without-time",
        "former-purpose-member",
        "purpose-as-an-object",
        "empty-purpose",
    ],
)
def test_invalid_request_is_an_error_and_not_a_refusal(request_data):
    with pytest.raises(ValueError) as error:
        query(request_data, Listed([PAGE]))

    assert not isinstance(error.value, HistoryUnavailable)


MAP = b"synthetic ward map"
MAP_DIGEST = sha256(MAP).hexdigest()
WARD_MAP = {
    "reference": "files/ward-map",
    "version": "1",
    "availableAt": "2025-11-20T12:00:00Z",
    "attachments": [{"mediaType": "image/png", "size": len(MAP), "digest": MAP_DIGEST}],
}
AFTER, BEFORE = {"asOf": "2025-12-01T00:00:00Z"}, {"asOf": "2025-11-10T00:00:00Z"}


class Stored(Listed):
    """A source that also holds files, and remembers which ones it was asked for."""

    def __init__(self, versions, files):
        super().__init__(versions)
        self._files = files
        self.opened = []

    def open(self, digest):
        self.opened.append(digest)
        return self._files[digest]


def test_read_returns_the_bytes_of_a_file_the_snapshot_lists():
    source = Stored([WARD_MAP], {MAP_DIGEST: MAP})

    assert read(AFTER, source, MAP_DIGEST) == MAP


def test_not_found_is_a_lookup_error_with_a_code():
    assert issubclass(NotFound, LookupError)
    assert NotFound.code == "notFound"


def test_read_refuses_a_file_outside_the_snapshot_without_opening_it():
    source = Stored([WARD_MAP], {MAP_DIGEST: MAP, "0" * 64: b"held but listed by no item"})
    refusals = []

    for request, digest in [(BEFORE, MAP_DIGEST), (AFTER, "0" * 64), (AFTER, "f" * 64)]:
        with pytest.raises(NotFound) as refusal:
            read(request, source, digest)
        refusals.append(str(refusal.value))

    # The source is never asked for a file the caller was not shown.
    assert source.opened == []
    assert len(set(refusals)) == 1


@pytest.mark.parametrize(
    "source",
    [
        Listed([WARD_MAP]),
        Stored([WARD_MAP], {}),
        Stored([WARD_MAP], {MAP_DIGEST: b"other bytes"}),
    ],
    ids=["source-without-files", "file-missing", "bytes-do-not-match"],
)
def test_read_refuses_a_listed_file_the_source_cannot_serve(source):
    with pytest.raises(NotFound):
        read(AFTER, source, MAP_DIGEST)


def test_read_refuses_like_the_query_when_the_history_is_unavailable():
    with pytest.raises(HistoryUnavailable):
        read({"asOf": "2026-02-01T00:00:00Z"}, Stored([WARD_MAP], {MAP_DIGEST: MAP}), MAP_DIGEST)
