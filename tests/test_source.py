import json
from hashlib import sha256

import pytest

import csp
from conformance.runner import ROOT, validator
from csp.core import present
from csp.fhir import to_item

NOON = "2026-01-01T12:00:00Z"
SCAN = b"%PDF-1.4 synthetic chest scan"


def source_with_file(tmp_path, **settings):
    scan = tmp_path / "chest-ct.pdf"
    scan.write_bytes(SCAN)
    source = csp.Source(**settings)
    source.add("notes/admission", text="Chest pain for two hours.", available_at=NOON)
    source.add(
        "exams/chest-ct",
        file=scan,
        type="imaging",
        valid_time="2026-01-01T11:00:00Z",
        available_at="2026-01-01T13:00:00Z",
    )
    return source


def test_return_to_earlier_content_and_a_corrected_time_are_new_versions():
    source = csp.Source()
    for hour, value in (("09", "5.1"), ("10", "6.1"), ("11", "5.1")):
        source.add("results/potassium", text=value, available_at=f"2026-01-01T{hour}:00:00Z")
    source.add("notes/visit", text="Seen.", valid_time="2026-01-01T08:00:00Z", available_at=NOON)
    source.add(
        "notes/visit",
        text="Seen.",
        valid_time="2026-01-01T09:00:00Z",
        available_at=NOON[:-2] + "1Z",
    )

    items = {
        i["reference"]: i for i in csp.query({"asOf": "2026-01-02T00:00:00Z"}, source)[0]["items"]
    }

    assert items["results/potassium"]["content"] == "5.1"
    assert items["notes/visit"]["validTime"] == "2026-01-01T09:00:00Z"
    assert len(source.items) == 5


def test_editing_the_object_given_to_add_does_not_rewrite_the_version():
    source = csp.Source()
    content, period = {"value": 6.1}, {"start": "2026-01-01T09:00:00Z", "end": NOON}
    source.add("results/potassium", content=content, valid_time=period, available_at=NOON)
    content["value"] = 3.0
    period["end"] = "2026-01-01T10:00:00Z"

    item = csp.query({"asOf": NOON}, source)[0]["items"][0]
    assert (item["content"], item["validTime"]["end"]) == ({"value": 6.1}, NOON)


def test_reference_alone_is_enough_to_add_and_query():
    source = csp.Source()
    source.add("notes/admission", text="Chest pain for two hours.")

    snapshot, receipt = csp.query({}, source)

    assert [item["content"] for item in snapshot["items"]] == ["Chest pain for two hours."]
    assert [item["reference"] for item in receipt["items"]] == ["notes/admission"]


def test_add_uses_the_clock_and_hashes_content_into_the_version():
    source = csp.Source(clock=lambda: NOON)

    first = source.add("notes/admission", text="Chest pain.")
    same = source.add("notes/admission", text="Chest pain.")
    edited = source.add(
        "notes/admission", text="Chest pain, now resolved.", available_at="2026-01-01T12:00:01Z"
    )

    assert first["availableAt"] == NOON
    assert same == first
    assert edited["version"] != first["version"]
    assert len(source.items) == 2


def test_item_is_hidden_before_it_became_available():
    source = csp.Source(clock=lambda: "2026-01-02T00:00:00Z")
    source.add("notes/admission", text="Chest pain.", available_at=NOON)

    early, _ = csp.query({"asOf": "2026-01-01T11:59:59Z"}, source)
    later, _ = csp.query({"asOf": NOON}, source)

    assert early["items"] == []
    assert [item["reference"] for item in later["items"]] == ["notes/admission"]


def test_cut_refuses_a_later_cutoff():
    source = csp.Source()
    source.add("notes/admission", text="Chest pain.", available_at=NOON)
    source.cut = NOON

    with pytest.raises(csp.HistoryUnavailable):
        csp.query({"asOf": "2026-01-01T12:00:01Z"}, source)


def test_second_version_at_the_same_instant_is_refused_and_later_queries_still_answer():
    source = csp.Source()
    source.add("results/potassium", text="5.1", available_at=NOON)

    with pytest.raises(ValueError, match="availableAt"):
        # The same instant written with another offset.
        source.add("results/potassium", text="6.1", available_at="2026-01-01T13:00:00+01:00")

    assert [item["content"] for item in csp.query({"asOf": NOON}, source)[0]["items"]] == ["5.1"]
    assert len(source.items) == 1


def test_dataset_whose_history_does_not_establish_order_opens_and_refuses_queries(tmp_path):
    source = csp.Source()
    source.cut = NOON
    for version in ("1", "2"):
        source.items.append({"reference": "notes/visit", "version": version, "availableAt": NOON})
    source.save(tmp_path / "dataset")

    with pytest.raises(csp.HistoryUnavailable):
        csp.query({"asOf": NOON}, csp.Source(tmp_path / "dataset"))


def test_withdrawn_version_hides_the_item_from_its_instant_on(tmp_path):
    source = csp.Source()
    source.cut = "2026-01-02T00:00:00Z"
    source.add("notes/visit", text="Seen.", available_at="2026-01-01T09:00:00Z")
    withdrawal = source.add("notes/visit", withdrawn=True, available_at=NOON)
    source.save(tmp_path / "dataset")

    assert withdrawal == present(
        {"reference": "notes/visit", "availableAt": NOON, "withdrawn": True}
    ) | {"version": withdrawal["version"]}
    for held in (source, csp.Source(tmp_path / "dataset")):
        before, _ = csp.query({"asOf": "2026-01-01T11:59:59Z"}, held)
        after, _ = csp.query({"asOf": NOON}, held)
        assert [item["content"] for item in before["items"]] == ["Seen."]
        assert after["items"] == []


def test_text_and_content_together_are_refused():
    with pytest.raises(ValueError):
        csp.Source().add("notes/admission", text="a", content={"b": 1})


def test_fhir_resource_enters_through_the_profile():
    resource = {
        "resourceType": "Observation",
        "id": "k",
        "meta": {"versionId": "1", "lastUpdated": NOON},
        "status": "final",
        "issued": NOON,
        "subject": {"reference": "Patient/example"},
    }
    source = csp.Source(clock=lambda: NOON)
    source.items.append(to_item(resource))

    snapshot, _ = csp.query({"asOf": NOON, "subject": "Patient/example"}, source)

    assert [item["reference"] for item in snapshot["items"]] == ["Observation/k"]


def test_file_is_described_and_opened_by_digest(tmp_path):
    source = source_with_file(tmp_path)
    digest = sha256(SCAN).hexdigest()

    assert source.items[1]["attachments"] == [
        {"mediaType": "application/pdf", "size": len(SCAN), "digest": digest}
    ]
    assert source.open(digest) == SCAN
    with pytest.raises(LookupError):
        source.open("0" * 64)
    with pytest.raises(LookupError):
        source.open("../csp.json")


def test_file_is_read_only_through_a_snapshot_that_lists_it(tmp_path):
    source = source_with_file(tmp_path)
    digest = sha256(SCAN).hexdigest()

    snapshot, _ = csp.query({"asOf": "2026-01-01T13:00:00Z"}, source)

    assert snapshot["items"][1]["attachments"][0]["digest"] == digest
    assert csp.read({"asOf": "2026-01-01T13:00:00Z"}, source, digest) == SCAN
    # At noon the exam was not yet available, so neither was its file.
    with pytest.raises(csp.NotFound):
        csp.read({"asOf": NOON}, source, digest)


def test_saved_dataset_replays_to_the_same_digests(tmp_path):
    source = source_with_file(tmp_path, clock=lambda: "2026-01-02T00:00:00Z")
    source.samples.append({"request": {"asOf": NOON}})
    request = {"asOf": "2026-01-01T13:00:00Z"}
    delivery = {"mediaType": "application/json", "stage": "response-body", "truncated": False}

    source.save(tmp_path / "dataset")
    opened = csp.Source(tmp_path / "dataset")

    snapshot, receipt = csp.query(request, source, delivery=delivery)
    replayed, replayed_receipt = csp.query(request, opened, delivery=delivery)
    assert replayed == snapshot
    assert replayed_receipt["snapshotDigest"] == receipt["snapshotDigest"]
    assert replayed_receipt["bytesDigest"] == receipt["bytesDigest"]
    assert opened.open(sha256(SCAN).hexdigest()) == SCAN
    assert opened.samples == source.samples


def test_saved_dataset_has_the_declared_layout(tmp_path):
    source = source_with_file(tmp_path, clock=lambda: "2026-01-02T00:00:00Z")
    source.profile = "http://example.org/profile"
    source.availability = "assumed"

    source.save(tmp_path / "dataset")

    files = {
        path.relative_to(tmp_path / "dataset").as_posix()
        for path in (tmp_path / "dataset").rglob("*")
        if path.is_file()
    }
    assert files == {
        "README.md",
        "csp.json",
        "items/items.jsonl",
        f"attachments/{sha256(SCAN).hexdigest()}",
    }
    assert json.loads((tmp_path / "dataset/csp.json").read_text(encoding="utf-8")) == {
        "version": "0.2.0",
        "profile": "http://example.org/profile",
        "cut": "2026-01-02T00:00:00Z",
        "availability": "assumed",
        "counts": {"items": 2, "attachments": 1, "samples": 0},
    }
    with pytest.raises(FileExistsError):
        source.save(tmp_path / "dataset")


def test_altered_attachment_is_not_opened(tmp_path):
    source_with_file(tmp_path).save(tmp_path / "dataset")
    digest = sha256(SCAN).hexdigest()
    (tmp_path / "dataset/attachments" / digest).write_bytes(b"other bytes")

    with pytest.raises(LookupError):
        csp.Source(tmp_path / "dataset").open(digest)


def test_text_indexes_what_there_is_and_from_when(tmp_path):
    snapshot, _ = csp.query({"asOf": "2026-01-01T13:00:00Z"}, source_with_file(tmp_path))

    assert csp.text(snapshot) == (
        "State as of 2026-01-01T13:00:00Z: 2 items.\n"
        "\n"
        "- notes/admission, available 2026-01-01T12:00:00Z\n"
        "- exams/chest-ct (imaging), valid 2026-01-01T11:00:00Z, "
        "available 2026-01-01T13:00:00Z, files: application/pdf\n"
    )


def test_tree_holds_the_index_the_items_and_the_listed_files(tmp_path):
    source = source_with_file(tmp_path)
    snapshot, _ = csp.query({"asOf": "2026-01-01T13:00:00Z"}, source)

    files = csp.tree(snapshot, source)

    assert set(files) == {
        "/clinical/README.md",
        "/clinical/notes/admission.txt",
        "/clinical/exams/chest-ct.pdf",
    }
    assert files["/clinical/notes/admission.txt"] == "Chest pain for two hours."
    assert files["/clinical/exams/chest-ct.pdf"] == SCAN
    index = files["/clinical/README.md"]
    assert index.startswith("State as of 2026-01-01T13:00:00Z: 2 items.")
    assert (
        "- notes/admission, available 2026-01-01T12:00:00Z: /clinical/notes/admission.txt" in index
    )
    assert "/clinical/exams/chest-ct.pdf" in index


def test_tree_opens_only_the_files_the_snapshot_lists(tmp_path):
    source = source_with_file(tmp_path)
    opened = []
    read = source.open
    source.open = lambda digest: opened.append(digest) or read(digest)
    snapshot, _ = csp.query({"asOf": NOON}, source)

    files = csp.tree(snapshot, source)

    assert opened == []
    assert SCAN not in files.values()
    assert set(files) == {"/clinical/README.md", "/clinical/notes/admission.txt"}


def test_tree_paths_stay_under_the_prefix_and_never_collide():
    source = csp.Source(clock=lambda: NOON)
    references = ["../../etc/passwd", "/etc/passwd", "a/../../b", "..", "a b", "a?b", "a", "a/b"]
    references += ["a.txt", "a/b.txt", "a_b", "é/ü"]
    for reference in references:
        source.add(reference, text=reference)
    snapshot, _ = csp.query({"asOf": NOON}, source)

    files = csp.tree(snapshot, source, prefix="/work/state")

    assert len(files) == len(references) + 1
    assert sorted(v for k, v in files.items() if not k.endswith("README.md")) == sorted(references)
    for path in files:
        assert path.startswith("/work/state/")
        assert ".." not in path.split("/")
        assert "//" not in path
    # No file sits where another path needs a directory.
    assert not any(a != b and b.startswith(f"{a}/") for a in files for b in files)


def test_tree_keeps_a_file_apart_from_a_directory_of_the_same_name():
    source = csp.Source(clock=lambda: NOON)
    source.add("exams/ct", text="Report.")
    source.add("exams/ct.txt/addendum", text="Addendum.")
    snapshot, _ = csp.query({"asOf": NOON}, source)

    files = csp.tree(snapshot, source)

    assert set(files) == {
        "/clinical/README.md",
        "/clinical/exams/ct-2.txt",
        "/clinical/exams/ct.txt/addendum.txt",
    }


def test_tree_keeps_the_index_apart_from_items_named_like_it():
    source = csp.Source(clock=lambda: NOON)
    for reference in ("README.md", "README", "README.md/addendum", "README.md-2/addendum"):
        source.add(reference, text=reference)
    snapshot, _ = csp.query({"asOf": NOON}, source)

    files = csp.tree(snapshot, source)

    assert files["/clinical/README.md"].startswith("State as of")
    assert len(files) == 5
    assert not any(a != b and b.startswith(f"{a}/") for a in files for b in files)


def test_snapshot_edit_does_not_rewrite_the_history():
    source = csp.Source(clock=lambda: NOON)
    source.add("notes/a", content={"note": "first"})

    snapshot, _ = csp.query({"asOf": NOON}, source)
    snapshot["items"][0]["content"]["note"] = "edited"

    assert csp.query({"asOf": NOON}, source)[0]["items"][0]["content"] == {"note": "first"}


def test_text_with_unicode_line_separators_survives_the_round_trip(tmp_path):
    source = csp.Source(clock=lambda: NOON)
    source.add("notes/a", text="first\u2028second\x85third")

    source.save(tmp_path / "dataset")

    assert csp.Source(tmp_path / "dataset").items == source.items


def saved(tmp_path, source):
    source.save(tmp_path / "dataset")
    return tmp_path / "dataset"


def edit_manifest(directory, **members):
    path = directory / "csp.json"
    manifest = json.loads(path.read_text(encoding="utf-8")) | members
    path.write_text(json.dumps(present(manifest)), encoding="utf-8")


def mixed_source():
    source = csp.Source(clock=lambda: NOON)
    source.availability = "assumed"
    source.add("notes/converted", text="Converted.", available_at="2026-01-01T09:00:00Z")
    source.add(
        "results/lab", text="5.1", available_at="2026-01-01T10:00:00Z", availability="recorded"
    )
    return source


def test_item_availability_overrides_the_dataset_default(tmp_path):
    source = mixed_source()
    opened = csp.Source(saved(tmp_path, source))

    snapshot, receipt = csp.query({"asOf": NOON}, opened)

    assert [item["availability"] for item in snapshot["items"]] == ["assumed", "recorded"]
    # The Receipt states only the time that was assumed.
    assert [entry.get("availability") for entry in receipt["items"]] == ["assumed", None]
    assert "availability" not in receipt["items"][1]
    validator("snapshot").validate(snapshot)
    validator("receipt").validate(receipt)
    assert csp.query({"asOf": NOON}, source)[0] == snapshot


def test_dataset_default_is_not_written_into_the_items(tmp_path):
    source = mixed_source()

    opened = csp.Source(saved(tmp_path, source))

    assert opened.items == source.items
    assert opened.availability == "assumed"
    assert "availability" not in opened.items[0]


def test_dataset_without_availability_leaves_items_unmarked(tmp_path):
    source = csp.Source(clock=lambda: NOON)
    source.add("notes/a", text="a")
    directory = saved(tmp_path, source)

    snapshot, receipt = csp.query({"asOf": NOON}, csp.Source(directory))

    assert "availability" not in json.loads((directory / "csp.json").read_text(encoding="utf-8"))
    assert "availability" not in snapshot["items"][0]
    assert "availability" not in receipt["items"][0]


def test_recorded_default_gives_the_snapshot_of_a_dataset_without_default(tmp_path):
    source = csp.Source(clock=lambda: NOON)
    source.add("notes/a", text="a", available_at="2026-01-01T09:00:00Z")
    source.add("notes/b", text="b", available_at="2026-01-01T10:00:00Z", availability="recorded")
    directory = saved(tmp_path, source)
    plain = csp.query({"asOf": NOON}, csp.Source(directory))
    edit_manifest(directory, availability="recorded")

    opened = csp.Source(directory)
    snapshot, receipt = csp.query({"asOf": NOON}, opened)

    assert (snapshot, receipt) == plain
    assert opened.items == source.items
    # Only the item that states its own mark shows it.
    assert [item.get("availability") for item in snapshot["items"]] == [None, "recorded"]
    assert all("availability" not in entry for entry in receipt["items"])
    opened.save(tmp_path / "again")
    assert csp.Source(tmp_path / "again").items == source.items


@pytest.mark.parametrize("place", ["manifest", "null-manifest", "item"])
def test_unknown_availability_is_refused(tmp_path, place):
    source = csp.Source(clock=lambda: NOON)
    source.add("notes/a", text="a")
    directory = saved(tmp_path, source)
    if place == "manifest":
        edit_manifest(directory, availability="estimated")
    elif place == "null-manifest":
        manifest = json.loads((directory / "csp.json").read_text(encoding="utf-8"))
        text = json.dumps(manifest | {"availability": None})
        (directory / "csp.json").write_text(text, encoding="utf-8")
    else:
        line = json.dumps(source.items[0] | {"availability": "estimated"})
        (directory / "items/items.jsonl").write_text(line + "\n", encoding="utf-8")

    with pytest.raises(ValueError):
        csp.Source(directory)
    with pytest.raises(ValueError):
        source.add("notes/b", text="b", availability="estimated")


def test_schemas_refuse_an_unknown_availability():
    item = {"reference": "notes/a", "version": "1", "availableAt": NOON}
    snapshot = {"version": "0.2.0", "asOf": NOON, "items": [item | {"availability": "estimated"}]}
    entry = {"reference": "notes/a", "version": "1", "digest": "a" * 64, "availability": "recorded"}
    receipt = {
        "version": "0.2.0",
        "asOf": NOON,
        "canonicalization": "csp-jcs-v1",
        "snapshotDigest": "a" * 64,
        "items": [entry],
    }

    assert not validator("snapshot").is_valid(snapshot)
    assert not validator("receipt").is_valid(receipt)


TURN = {
    "input": [{"snapshotDigest": "a" * 64}],
    "output": [{"type": "note", "content": "Stable."}],
    "producedAt": NOON,
}


@pytest.mark.parametrize(
    "extra",
    [{}, {"output": TURN["output"]}, {"turn": TURN}, {"output": TURN["output"], "turn": TURN}],
    ids=["request", "output", "turn", "output-and-turn"],
)
def test_sample_keeps_its_output_and_its_turn(tmp_path, extra):
    source = csp.Source(clock=lambda: NOON)
    source.add("notes/a", text="a")
    source.samples.append({"request": {"asOf": NOON}, "episode": "1", **extra})

    opened = csp.Source(saved(tmp_path, source))

    assert opened.samples == source.samples


def test_request_of_a_sample_returns_the_snapshot_its_turn_names():
    cohort = csp.Source(ROOT / "conformance/cases/cohort")
    samples = [sample for sample in cohort.samples if "turn" in sample]

    assert samples
    for sample in samples:
        validator("turn").validate(sample["turn"])
        _, receipt = csp.query(sample["request"], cohort)
        assert [entry["snapshotDigest"] for entry in sample["turn"]["input"]] == [
            receipt["snapshotDigest"]
        ]


def test_dataset_without_counts_opens(tmp_path):
    source = source_with_file(tmp_path, clock=lambda: "2026-01-02T00:00:00Z")
    directory = saved(tmp_path, source)
    edit_manifest(directory, counts=None)

    assert csp.Source(directory).items == source.items


@pytest.mark.parametrize("member", ["items", "attachments", "samples"])
def test_dataset_that_differs_from_its_counts_is_refused(tmp_path, member):
    source = source_with_file(tmp_path, clock=lambda: "2026-01-02T00:00:00Z")
    source.samples.append({"request": {"asOf": NOON}})
    directory = saved(tmp_path, source)
    counts = json.loads((directory / "csp.json").read_text(encoding="utf-8"))["counts"]
    assert counts == {"items": 2, "attachments": 1, "samples": 1}
    edit_manifest(directory, counts=counts | {member: counts[member] + 1})

    with pytest.raises(ValueError):
        csp.Source(directory)


def test_dataset_with_partial_counts_is_refused(tmp_path):
    directory = saved(tmp_path, source_with_file(tmp_path, clock=lambda: NOON))
    edit_manifest(directory, counts={"items": 2})

    with pytest.raises(ValueError):
        csp.Source(directory)


EARLY, CUT, LATE = "2026-01-01T06:00:00Z", NOON, "2026-01-02T00:00:00Z"


def cohort(tmp_path):
    source = csp.Source()
    source.cut = CUT
    source.coverage.append({"subject": "patients/a", "cut": LATE})
    source.add("notes/a", text="a", subject="patients/a", available_at=EARLY)
    source.add("notes/c", text="c", subject="patients/c", available_at=EARLY)
    return source, csp.Source(saved(tmp_path, source))


@pytest.mark.parametrize("held", ["memory", "disk"])
@pytest.mark.parametrize(
    "request_data,answered",
    [
        ({"subject": "patients/a", "asOf": LATE}, True),
        ({"subject": "patients/a", "asOf": "2026-01-02T00:00:01Z"}, False),
        ({"subject": "patients/c", "asOf": CUT}, True),
        ({"subject": "patients/c", "asOf": LATE}, False),
        ({"asOf": CUT}, True),
        ({"asOf": LATE}, False),
    ],
    ids=["listed", "listed-late", "unlisted", "unlisted-late", "all", "all-late"],
)
def test_cut_of_the_subject_decides_the_refusal(tmp_path, held, request_data, answered):
    source = cohort(tmp_path)[held == "disk"]

    if not answered:
        with pytest.raises(csp.HistoryUnavailable):
            csp.query(request_data, source)
        return
    snapshot, receipt = csp.query(request_data, source)
    subject = request_data.get("subject")
    assert {item["subject"] for item in snapshot["items"]} == (
        {subject} if subject else {"patients/a", "patients/c"}
    )
    listed = subject == "patients/a"
    assert receipt["coverage"] == ({"subject": subject, "cut": LATE} if listed else {"cut": CUT})


def test_request_without_subject_stops_at_the_earliest_subject_cut(tmp_path):
    source, _ = cohort(tmp_path)
    source.coverage.append({"subject": "patients/b", "cut": EARLY})

    assert csp.query({"asOf": EARLY}, source)[1]["coverage"] == {"cut": EARLY}
    with pytest.raises(csp.HistoryUnavailable):
        csp.query({"asOf": CUT}, source)


def window(start, end):
    return {"start": f"2026-01-{start:02}T00:00:00Z", "end": f"2026-01-{end:02}T00:00:00Z"}


@pytest.mark.parametrize("held", ["memory", "disk"])
def test_request_without_subject_is_answered_inside_what_every_line_covers(tmp_path, held):
    source = csp.Source()
    source.cut = CUT
    source.coverage = [
        {"subject": "patients/a", "cut": LATE, "types": ["note", "result"], "window": window(1, 9)},
        {"subject": "patients/b", "cut": LATE, "types": ["result", "note", "order"]},
        {"subject": "patients/c", "cut": LATE, "window": window(3, 12)},
    ]
    source.add("notes/a", text="a", type="note", subject="patients/a", available_at=EARLY)
    if held == "disk":
        source = csp.Source(saved(tmp_path, source))
    inside = {"asOf": CUT, "types": ["note"], "validTime": window(3, 9)}

    _, receipt = csp.query(inside, source)

    assert receipt["coverage"] == {
        "cut": CUT,
        "types": ["note", "result"],
        "window": window(3, 9),
    }
    validator("receipt").validate(receipt)
    for beyond in (
        inside | {"types": ["note", "order"]},
        inside | {"validTime": window(2, 9)},
        inside | {"validTime": window(3, 10)},
        {"asOf": CUT, "types": ["note"]},
        {"asOf": CUT, "validTime": window(3, 9)},
    ):
        with pytest.raises(csp.HistoryUnavailable):
            csp.query(beyond, source)


@pytest.mark.parametrize(
    "first,second",
    [
        ({"types": ["note"]}, {"types": ["result"]}),
        ({"window": window(1, 3)}, {"window": window(5, 9)}),
        ({"window": window(1, 3)}, {"window": window(3, 9)}),
    ],
    ids=["no-common-type", "windows-apart", "windows-that-touch"],
)
def test_request_without_subject_is_refused_when_the_lines_share_nothing(first, second):
    source = csp.Source()
    source.cut = CUT
    source.coverage = [
        {"subject": "patients/a", "cut": CUT} | first,
        {"subject": "patients/b", "cut": CUT} | second,
    ]
    source.add(
        "notes/a",
        text="a",
        type="note",
        subject="patients/a",
        valid_time="2026-01-02T00:00:00Z",
        available_at=EARLY,
    )
    asked = {"asOf": EARLY, "types": ["note"], "validTime": window(1, 3)}

    assert csp.query(asked | {"subject": "patients/a"}, source)[0]["items"]
    for request_data in (asked, {"asOf": EARLY}, asked | {"types": ["result"]}):
        with pytest.raises(csp.HistoryUnavailable):
            csp.query(request_data, source)


@pytest.mark.parametrize(
    "limit",
    [
        {"types": []},
        {"types": "note"},
        {"types": ["note", "note"]},
        {"types": ["note", 7]},
        {"types": [""]},
        {"window": {"start": EARLY}},
        {"window": window(1, 3) | {"end": "x"}},
    ],
    ids=[
        "no-type",
        "types-not-a-list",
        "type-twice",
        "type-not-text",
        "empty-type",
        "window-without-end",
        "end-not-a-time",
    ],
)
def test_coverage_line_with_an_unusable_limit_is_refused(tmp_path, limit):
    source = csp.Source(clock=lambda: NOON)
    source.coverage = [{"subject": "patients/a", "cut": CUT} | limit]

    with pytest.raises(ValueError):
        source.save(tmp_path / "dataset")


def test_coverage_line_limits_the_types_of_its_subject(tmp_path):
    source, _ = cohort(tmp_path)
    source.coverage[0]["types"] = ["note"]
    request = {"subject": "patients/a", "asOf": CUT}

    assert csp.query(request | {"types": ["note"]}, source)[1]["coverage"]["types"] == ["note"]
    with pytest.raises(csp.HistoryUnavailable):
        csp.query(request, source)


def test_coverage_is_saved_beside_the_manifest(tmp_path):
    source, opened = cohort(tmp_path)

    lines = (tmp_path / "dataset/coverage.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == source.coverage == opened.coverage


@pytest.mark.parametrize(
    "lines",
    [
        [{"subject": "patients/a", "cut": CUT}, {"subject": "patients/a", "cut": LATE}],
        [{"cut": CUT}],
        [{"subject": "patients/a"}],
        [{"subject": "patients/a", "cut": "2026-01-01"}],
    ],
    ids=["repeated-subject", "no-subject", "no-cut", "cut-without-time"],
)
def test_unusable_coverage_is_refused(tmp_path, lines):
    source = csp.Source(clock=lambda: NOON)
    directory = saved(tmp_path, source)
    text = "".join(json.dumps(line) + "\n" for line in lines)
    (directory / "coverage.jsonl").write_text(text, encoding="utf-8")

    with pytest.raises(ValueError):
        csp.Source(directory)
    source.coverage = lines
    with pytest.raises(ValueError):
        source.save(tmp_path / "other")


def test_save_refuses_a_directory_that_holds_lines(tmp_path):
    (tmp_path / "dataset/items").mkdir(parents=True)

    with pytest.raises(FileExistsError):
        csp.Source().save(tmp_path / "dataset")


def test_save_refuses_a_directory_that_holds_coverage(tmp_path):
    (tmp_path / "dataset").mkdir()
    (tmp_path / "dataset/coverage.jsonl").write_text("", encoding="utf-8")

    with pytest.raises(FileExistsError):
        csp.Source().save(tmp_path / "dataset")


def test_save_refuses_a_directory_that_holds_files(tmp_path):
    (tmp_path / "dataset/attachments").mkdir(parents=True)

    with pytest.raises(FileExistsError):
        csp.Source().save(tmp_path / "dataset")


def test_tree_delivers_items_of_a_source_without_files():
    class Plain:
        def history(self, request):
            item = {"reference": "notes/a", "version": "1", "availableAt": NOON, "content": "x"}
            return [item], {"coverage": {"cut": NOON}}

    snapshot, _ = csp.query({"asOf": NOON}, Plain())

    assert csp.tree(snapshot, Plain())["/clinical/notes/a.txt"] == "x"
