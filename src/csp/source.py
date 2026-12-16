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
_DIGEST = frozenset("0123456789abcdef")


def _read_lines(directory):
    """Read every JSON Lines file of a directory, in file name order."""
    return [
        json.loads(line)
        for path in sorted(directory.glob("*.jsonl"))
        # Only a line feed ends a record; a string may hold other line separators.
        for line in path.read_text(encoding="utf-8").split("\n")
        if line.strip()
    ]


def _write_lines(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = (json.dumps(value, ensure_ascii=False) for value in values)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


class Source:
    """A history held in memory: item versions, their files, and optional samples."""

    def __init__(self, path=None, *, clock=current_instant):
        # A plain list: a version built elsewhere, such as a withdrawal, is appended to it.
        self.items = []
        self.samples = []
        self.profile = None
        # Without a cut the source is live: its history is complete up to now.
        self.cut = None
        self.availability = "recorded"
        self._clock = clock
        self._files = {}
        self._directory = None
        if path is not None:
            self._load(Path(path))

    def _load(self, directory):
        manifest = json.loads((directory / "csp.json").read_text(encoding="utf-8"))
        if manifest["version"] != VERSION:
            raise ValueError("Unsupported dataset version")
        if manifest["availability"] not in _AVAILABILITY:
            raise ValueError("Unknown availability")
        instant(manifest["cut"])
        self.cut = manifest["cut"]
        self.availability = manifest["availability"]
        self.profile = manifest.get("profile")
        self.items = _read_lines(directory / "items")
        self.samples = _read_lines(directory / "samples")
        # A missing or extra file of lines would change what the cut declares complete.
        counts = manifest["counts"]
        if (counts["items"], counts["samples"]) != (len(self.items), len(self.samples)):
            raise ValueError("The dataset does not hold the counts it declares")
        self._directory = directory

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
        version=None,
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
            # A copy, so a caller that edits its object does not rewrite the version.
            "content": deepcopy(content) if text is None else text,
        }
        instant(item["availableAt"])
        if file is not None:
            data = Path(file).read_bytes()
            digest = sha256(data).hexdigest()
            media_type = MEDIA_TYPES.guess_type(str(file))[0] or "application/octet-stream"
            item["attachments"] = [{"mediaType": media_type, "size": len(data), "digest": digest}]
            self._files[digest] = data
        item = present(item)
        # Without a declared version, the whole item names it: a correction of a time or
        # a return to earlier content is a new version, and the same item twice is one.
        whole = json.dumps(item, sort_keys=True).encode("utf-8")
        item["version"] = version or sha256(whole).hexdigest()
        for held in self.items:
            if (held["reference"], held["version"]) == (reference, item["version"]):
                return held
        self.items.append(item)
        return item

    def history(self, request):
        """Return every version held and the coverage: complete up to the cut."""
        declaration = {"coverage": {"cut": self.cut or self._clock()}}
        if self.profile is not None:
            declaration["profile"] = self.profile
        # Copies, so a caller that edits a Snapshot does not rewrite the history.
        return deepcopy(self.items), declaration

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
        # Lines left by another dataset would be read as part of this history.
        if any((directory / name).exists() for name in ("csp.json", "items", "samples")):
            raise FileExistsError("The directory already holds a dataset")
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
        f"{manifest['version']} dataset layout. Availability times are "
        f"{manifest['availability']}.\n"
    )
