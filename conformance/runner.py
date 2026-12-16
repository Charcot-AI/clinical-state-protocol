"""Scorer: run a callable on every conformance case and compare it with the oracle."""

import argparse
import json
from base64 import b64encode
from copy import deepcopy
from importlib import import_module
from pathlib import Path

from jsonschema import Draft202012Validator

from .oracle import REFUSAL, expected_response

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "conformance" / "cases"


def validator(name):
    """Return the validator of one contract schema, with its formats checked."""
    schema = json.loads(
        (ROOT / "src" / "csp" / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def _merge(base, override):
    """Overlay a case on its corpus: objects merge, any other value replaces."""
    if not (isinstance(base, dict) and isinstance(override, dict)):
        return deepcopy(override)
    return {**deepcopy(base), **{key: _merge(base.get(key), override[key]) for key in override}}


def identity(item):
    """Name one item version."""
    return item["reference"], item["version"]


def _readable(corpus, request, source):
    """Hand each implementation what a source hands the core: readable item versions."""
    access = source.pop("access", None)
    if "profile" not in corpus:
        return source
    # Imported here so the neutral cases run without the profile.
    from csp.fhir import Records

    items, declaration = Records(
        [item["content"] for item in source["history"]],
        source["coverage"],
        scopes=access["scopes"],
        historical_types_by_purpose=access["historicalTypesByPurpose"],
        projections=access["projections"],
    ).history(request)
    return source | {"history": items, "profile": declaration["profile"]}


def load_corpus(directory):
    """Read one case set, a dataset directory; nothing else knows how it is laid out on disk."""
    # Imported here so the oracle and the cases stay usable without the package.
    from csp import Source

    dataset = Source(directory)
    source = {"coverage": {"cut": dataset.cut}}
    # What a case source declares beyond the dataset: extra coverage members and access rules.
    extra = directory / "source.json"
    if extra.is_file():
        source = _merge(source, json.loads(extra.read_text(encoding="utf-8")))
    files = directory / "attachments"
    if files.is_dir():
        # JSON carries no bytes, so each implementation gets the files in base64, by digest.
        source["files"] = {
            path.name: b64encode(dataset.open(path.name)).decode("ascii")
            for path in sorted(files.iterdir())
        }
    corpus = {
        "dataset": dataset,
        "source": source,
        "history": dataset.items,
        "cases": dataset.samples,
    }
    if dataset.profile is not None:
        corpus["profile"] = dataset.profile
    return corpus


def load_corpora(root=CASES):
    """Yield every case set under a directory."""
    for manifest in sorted(root.glob("*/csp.json")):
        yield load_corpus(manifest.parent)


def load_cases(root=CASES):
    """Yield each case with its request, its source, and the versions the source holds."""
    for corpus in load_corpora(root):
        for case in corpus["cases"]:
            request = case["request"]
            # The dataset declares the coverage of each request and marks the availability.
            history, declaration = corpus["dataset"].history(request)
            source = _merge(corpus["source"], {"coverage": declaration["coverage"]})
            source = _merge(source | {"history": history}, case.get("source", {}))
            excluded = {tuple(pair) for pair in case.get("exclude", ())}
            source["history"] = [v for v in source["history"] if identity(v) not in excluded]
            if "now" in case:
                source["now"] = case["now"]
            held = {identity(version) for version in source["history"]}
            yield case, request, _readable(corpus, request, source), held


def _contains(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return all(
            key in actual and _contains(actual[key], value) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return len(actual) >= len(expected) and all(
            _contains(a, b) for a, b in zip(actual, expected)
        )
    return actual == expected


def _compare_items(actual, expected):
    permitted = {identity(item): item for item in expected}
    seen = set()
    recalled = set()
    leaked = False
    for item in actual:
        key = identity(item)
        if key in seen or key not in permitted:
            leaked = True
        else:
            target = permitted[key]
            leaked |= not _contains(target, item)
            if _contains(item, target):
                recalled.add(key)
        seen.add(key)
    # Order is part of the contract: it fixes the snapshot digest.
    order = [identity(item) for item in expected]
    leaked |= [key for key in map(identity, actual) if key in permitted] != [
        key for key in order if key in seen
    ]
    return leaked, len(recalled)


def run(implementation):
    """Score a callable accepting (request, source) and returning a JSON object."""
    request_schema = validator("request")
    snapshot_schema = validator("snapshot")
    results = {}
    for case, request, source, _ in load_cases():
        case_id = case["id"]
        request_schema.validate(request)
        expected = expected_response(request, source)
        refusal = "code" in expected
        if not refusal:
            snapshot_schema.validate(expected)
        result = {
            "leakage": False,
            "recalled": 0,
            "expected": len(expected.get("items", ())),
            "refusalCorrect": False,
            "validResponse": False,
        }
        results[case_id] = result
        try:
            actual = implementation(deepcopy(request), deepcopy(source))
        # A crash fails this case without exposing its exception.
        except Exception:  # noqa: BLE001, S112
            continue
        actual_refusal = actual == REFUSAL
        valid_snapshot = snapshot_schema.is_valid(actual)
        result["validResponse"] = actual_refusal or (
            valid_snapshot
            and all(actual.get(key) == expected.get(key) for key in ("asOf", "profile"))
        )
        result["refusalCorrect"] = actual_refusal if refusal else valid_snapshot
        if refusal or not valid_snapshot:
            result["leakage"] = not actual_refusal
        else:
            result["leakage"], result["recalled"] = _compare_items(
                actual["items"], expected["items"]
            )

    expected_count = sum(result["expected"] for result in results.values())
    recall = sum(result["recalled"] for result in results.values()) / expected_count
    leakage = sum(result["leakage"] for result in results.values())
    refusal_correctness = sum(result["refusalCorrect"] for result in results.values()) / len(
        results
    )
    return {
        "leakageCases": leakage,
        "recall": recall,
        "refusalCorrectness": refusal_correctness,
        "passed": leakage == 0
        and recall == 1
        and refusal_correctness == 1
        and all(result["validResponse"] for result in results.values()),
        "cases": results,
    }


def main():
    parser = argparse.ArgumentParser(description="Score an implementation on the synthetic cases.")
    parser.add_argument("implementation", help="Import path in module:callable form")
    args = parser.parse_args()
    module, separator, name = args.implementation.partition(":")
    if not separator or not module or not name:
        parser.error("implementation must be in module:callable form")
    result = run(getattr(import_module(module), name))
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
