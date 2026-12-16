"""A Snapshot as text for a prompt and as a file tree for an agent."""

import json
import re

from csp.source import MEDIA_TYPES

_INDEX = "README.md"
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def _lines(snapshot, paths):
    """Describe each item on one line: what it is, from when, and where its files are."""
    for item in snapshot["items"]:
        line = f"- {item['reference']}"
        if "type" in item:
            line += f" ({item['type']})"
        valid = item.get("validTime")
        if isinstance(valid, dict):
            valid = f"{valid['start']} to {valid['end']}"
        if valid:
            line += f", valid {valid}"
        line += f", available {item['availableAt']}"
        where = paths.get((item["reference"], item["version"]))
        if where:
            line += f": {', '.join(where)}"
        elif "attachments" in item:
            line += f", files: {', '.join(a['mediaType'] for a in item['attachments'])}"
        yield line


def _index(snapshot, paths):
    count = len(snapshot["items"])
    head = f"State as of {snapshot['asOf']}: {count} item{'' if count == 1 else 's'}."
    return "\n".join([head, "", *_lines(snapshot, paths)]).rstrip("\n") + "\n"


def text(snapshot):
    """Return the short index of a Snapshot, to place in a prompt."""
    return _index(snapshot, {})


def _relative(reference):
    """Turn a reference into a relative path that cannot leave its directory."""
    parts = [_UNSAFE.sub("_", part) for part in reference.split("/")]
    parts = [part for part in parts if part.strip(".")] or ["_"]
    # The index keeps its name, so no item may need a directory called like it.
    if parts[0] == _INDEX and len(parts) > 1:
        parts[0] = f"{_INDEX}-2"
    return "/".join(parts)


def _claim(taken, stem, extension):
    """Return a free path; a file never replaces another file or a directory."""
    number = 1
    while True:
        path = f"{stem}{'' if number == 1 else f'-{number}'}{extension}"
        if path not in taken:
            taken.add(path)
            return path
        number += 1


def _directories(stems):
    """Return every directory the stems need, so no file takes the name of one."""
    return {stem[:end] for stem in stems for end, char in enumerate(stem) if char == "/"}


def tree(snapshot, source, *, prefix="/clinical/"):
    """Return the Snapshot as files under `prefix`: an index, the items, and their files."""
    prefix = prefix if prefix.endswith("/") else f"{prefix}/"
    index = f"{prefix}{_INDEX}"
    stems = [prefix + _relative(item["reference"]) for item in snapshot["items"]]
    files, taken, paths = {index: ""}, {index} | _directories(stems), {}
    # A source without files has no `open`; its items are still delivered.
    attachments = hasattr(source, "open")
    for item, stem in zip(snapshot["items"], stems, strict=True):
        where = paths.setdefault((item["reference"], item["version"]), [])
        if "content" in item:
            content = item["content"]
            # The content is written as it is; text stays readable as text.
            if isinstance(content, str):
                path = _claim(taken, stem, ".txt")
                files[path] = content
            else:
                path = _claim(taken, stem, ".json")
                files[path] = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
            where.append(path)
        for attachment in item.get("attachments", ()) if attachments else ():
            try:
                data = source.open(attachment["digest"])
            # A file the source does not hand over is left out of the tree.
            except LookupError:
                continue
            extension = MEDIA_TYPES.guess_extension(attachment["mediaType"]) or ""
            path = _claim(taken, stem, extension)
            files[path] = data
            where.append(path)
    files[index] = _index(snapshot, paths)
    return files
