"""An in-memory source, and the dataset directory it opens and writes."""

import json
from copy import deepcopy
from hashlib import sha256
from mimetypes import MimeTypes
from pathlib import Path

from csp.core import VERSION, current_instant, instant, present

# The built-in table only, so a media type does not depend on the machine.
MEDIA_TYPES = MimeTypes()
_AVAILABILITY = ("recorded", "assumed")
_LAYOUT = ("csp.json", "coverage.jsonl", "items", "attachments", "samples")
_DIGEST = frozenset("0123456789abcdef")


def _read_file(path):
    # Only a line feed ends a record; a string may hold other line separators.
    lines = path.read_text(encoding="utf-8").split("\n")
    return [json.loads(line) for line in lines if line.strip()]


def _read_lines(directory):
    """Read every JSON Lines file of a directory, in file name order."""
    return [value for path in sorted(directory.glob("*.jsonl")) for value in _read_file(path)]


def _write_lines(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = (json.dumps(value, ensure_ascii=False) for value in values)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def _instant(item):
    # An item appended without a usable instant is left for the query to refuse.
    try:
        return instant(item.get("availableAt"))
    except ValueError:
        return None


class Source:
    """A history held in memory: item versions, their files, and optional samples."""

    def __init__(self, path=None, *, clock=current_instant):
        # A plain list: a version built elsewhere, such as a profile's item, is appended to it.
        self.items = []
        self.samples = []
        self.profile = None
        # Without a cut the source is live: its history is complete up to now.
        self.cut = None
        # The mark of the items that carry none; without it they stay unmarked.
        self.availability = None
        # One declaration per subject whose history ends at another cut than the source's.
        self.coverage = []
        self._clock = clock
        self._files = {}
        self._directory = None
        if path is not None:
            self._load(Path(path))

    def _load(self, directory):
        manifest = json.loads((directory / "csp.json").read_text(encoding="utf-8"))
        if manifest["version"] != VERSION:
            raise ValueError("Unsupported dataset version")
        instant(manifest["cut"])
        self.cut = manifest["cut"]
        # A null default is not an absent one: it would pass assumed times as recorded.
        if "availability" in manifest and manifest["availability"] not in _AVAILABILITY:
            raise ValueError("Unknown availability")
        self.availability = manifest.get("availability")
        self.profile = manifest.get("profile")
        self.items = _read_lines(directory / "items")
        self.samples = _read_lines(directory / "samples")
        if (directory / "coverage.jsonl").is_file():
            self.coverage = _read_file(directory / "coverage.jsonl")
        self._check()
        files = directory / "attachments"
        held = {
            "items": len(self.items),
            "attachments": sum(path.is_file() for path in files.iterdir()) if files.is_dir() else 0,
            "samples": len(self.samples),
        }
        # A missing or extra line or file would change what the cut declares complete.
        if manifest.get("counts", held) != held:
            raise ValueError("The dataset does not hold the counts it declares")
        self._directory = directory

    def _check(self):
        """Refuse an availability mark or a coverage declaration that a reader cannot apply."""
        marks = [item["availability"] for item in self.items if "availability" in item]
        if self.availability is not None:
            marks.append(self.availability)
        if any(mark not in _AVAILABILITY for mark in marks):
            raise ValueError("Unknown availability")
        subjects = set()
        for declaration in self.coverage:
            subject = declaration.get("subject")
            if not isinstance(subject, str) or not subject:
                raise ValueError("A coverage line names its subject")
            # Two declarations for one subject leave its cut unknown.
            if subject in subjects:
                raise ValueError("Two coverage lines name the same subject")
            subjects.add(subject)
            cut = declaration.get("cut")
            instant(cut)
            types = declaration.get("types", ["any"])
            if not isinstance(types, list) or not types:
                raise ValueError("A coverage line that limits types names at least one")
            if any(not (isinstance(kind, str) and kind) for kind in types):
                raise ValueError("A coverage line names its types as text")
            if any(types.count(kind) > 1 for kind in types):
                raise ValueError("A coverage line names each type once")
            window = declaration.get("window", {"start": cut, "end": cut})
            bounds = window if isinstance(window, dict) else {}
            instant(bounds.get("start"))
            instant(bounds.get("end"))

    def add(
        self,
        reference,
        *,
        text=None,
        content=None,
        file=None,
        type=None,
        subject=None,
        context=None,
        valid_time=None,
        available_at=None,
        availability=None,
        version=None,
        withdrawn=None,
    ):
        """Add one item version and return it; only `reference` is required."""
        if text is not None and content is not None:
            raise ValueError("Give text or content, not both")
        item = {
            "reference": reference,
            "type": type,
            "subject": subject,
            "context": context,
            "validTime": valid_time,
            # Without a declared instant, the version became readable when it was added.
            "availableAt": available_at or self._clock(),
            "availability": availability,
            "content": content if text is None else text,
            "withdrawn": True if withdrawn else None,
        }
        available = instant(item["availableAt"])
        if availability is not None and availability not in _AVAILABILITY:
            raise ValueError("Unknown availability")
        data = None
        if file is not None:
            data = Path(file).read_bytes()
            digest = sha256(data).hexdigest()
            media_type = MEDIA_TYPES.guess_type(str(file))[0] or "application/octet-stream"
            item["attachments"] = [{"mediaType": media_type, "size": len(data), "digest": digest}]
        # A copy, so a caller that edits what it passed does not rewrite the version.
        item = deepcopy(present(item))
        # Without a declared version, the whole item names it: a correction of a time or
        # a return to earlier content is a new version, and the same item twice is one.
        whole = json.dumps(item, sort_keys=True).encode("utf-8")
        item["version"] = version or sha256(whole).hexdigest()
        versions = [held for held in self.items if held.get("reference") == reference]
        same = next((held for held in versions if held.get("version") == item["version"]), None)
        # Two versions of one reference at one instant would leave every later query unanswered.
        if same is None and any(_instant(held) == available for held in versions):
            raise ValueError("Another version of this reference has the same availableAt")
        if data is not None:
            self._files[digest] = data
        if same is not None:
            return same
        self.items.append(item)
        return item

    def history(self, request):
        """Return every version held and the coverage declared for the request's subject."""
        declaration = {"coverage": self._coverage(request.get("subject"))}
        if self.profile is not None:
            declaration["profile"] = self.profile
        # Copies, so a caller that edits a Snapshot does not rewrite the history.
        items = deepcopy(self.items)
        # A recorded default says what an unmarked item already means.
        if self.availability == "assumed":
            for item in items:
                item.setdefault("availability", "assumed")
        return items, declaration

    def _coverage(self, subject):
        cut = self.cut or self._clock()
        if subject is None:
            return self._shared(cut)
        for declaration in self.coverage:
            if declaration["subject"] == subject:
                return deepcopy(declaration)
        return {"cut": cut}

    def _shared(self, cut):
        """Return what every declared coverage has in common, for a request that names no subject."""
        cuts = [cut, *(declaration["cut"] for declaration in self.coverage)]
        shared = {"cut": min(cuts, key=instant)}
        limits = [declaration["types"] for declaration in self.coverage if "types" in declaration]
        if limits:
            # No common type leaves an empty list, which no request stays inside.
            shared["types"] = [kind for kind in limits[0] if all(kind in limit for limit in limits)]
        windows = [
            declaration["window"] for declaration in self.coverage if "window" in declaration
        ]
        if windows:
            # Windows that do not overlap leave a start after the end, which spans no request.
            shared["window"] = {
                "start": max((window["start"] for window in windows), key=instant),
                "end": min((window["end"] for window in windows), key=instant),
            }
        return shared

    def open(self, digest):
        """Return the bytes of a file by its SHA-256 hex digest."""
        if digest in self._files:
            return self._files[digest]
        # A digest is checked before it names a file, so it cannot leave the directory.
        if self._directory is not None and len(digest) == 64 and set(digest) <= _DIGEST:
            path = self._directory / "attachments" / digest
            if path.is_file():
                data = path.read_bytes()
                if sha256(data).hexdigest() == digest:
                    return data
        raise LookupError("No file with this digest")

    def save(self, path):
        """Write the history as a new dataset directory."""
        directory = Path(path)
        # Lines and files left by another dataset would be read as part of this one.
        if any((directory / name).exists() for name in _LAYOUT):
            raise FileExistsError("The directory already holds a dataset")
        # A dataset that cannot be opened again is not written.
        self._check()
        files = {}
        for item in self.items:
            for attachment in item.get("attachments", ()):
                try:
                    files[attachment["digest"]] = self.open(attachment["digest"])
                # A history may describe a file whose bytes it does not hold.
                except LookupError:
                    continue
        _write_lines(directory / "items" / "items.jsonl", self.items)
        if self.samples:
            _write_lines(directory / "samples" / "samples.jsonl", self.samples)
        if self.coverage:
            _write_lines(directory / "coverage.jsonl", self.coverage)
        for digest, data in files.items():
            (directory / "attachments").mkdir(exist_ok=True)
            (directory / "attachments" / digest).write_bytes(data)
        manifest = {
            "version": VERSION,
            "profile": self.profile,
            "cut": self.cut or self._clock(),
            "availability": self.availability,
            "counts": {
                "items": len(self.items),
                "attachments": len(files),
                "samples": len(self.samples),
            },
        }
        manifest = present(manifest)
        (directory / "csp.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        card = directory / "README.md"
        if not card.exists():
            card.write_text(_card(manifest), encoding="utf-8")


def _card(manifest):
    counts = manifest["counts"]
    return (
        "# Dataset\n\n"
        f"A history of {counts['items']} item versions and {counts['attachments']} files, "
        f"complete up to {manifest['cut']}, in the Clinical State Protocol "
        f"{manifest['version']} dataset layout.\n"
    )
