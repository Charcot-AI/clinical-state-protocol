"""A second hash of a Turn, written apart from the `csp` package.

Agreement with the reference digest on the conformance cases is evidence that
the canonical form is fixed by the contract and not by one codebase.
"""

import hashlib
import json

_ESCAPES = {
    '"': '\\"',
    "\\": "\\\\",
    "\b": "\\b",
    "\f": "\\f",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
}


class _Literal:
    """A number kept as the text that spelled it."""

    def __init__(self, text):
        self.text = text


class _Members(list):
    """The (name, value) pairs of an object, told apart from an array."""


def _pairs(pairs):
    names = [name for name, _ in pairs]
    if len(names) != len(set(names)):
        raise ValueError("repeated member")
    return _Members(pairs)


def _refuse(_):
    raise ValueError("number outside JSON")


def _text(string):
    out = ['"']
    for char in string:
        if char in _ESCAPES:
            out.append(_ESCAPES[char])
        elif ord(char) < 0x20:
            out.append(f"\\u{ord(char):04x}")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def _number(text):
    # A fraction or an exponent is emitted as written; an integer in its shortest form.
    if set(text) & set(".eE"):
        return text
    whole = int(text)
    if not -(2**53) < whole < 2**53:
        raise ValueError("integer too large to exchange")
    return str(whole)


def _emit(node):
    if isinstance(node, _Literal):
        return _number(node.text)
    if isinstance(node, str):
        return _text(node)
    if isinstance(node, _Members):
        # Members are ordered by the UTF-16 code units of their names.
        members = sorted(node, key=lambda pair: pair[0].encode("utf-16-be"))
        return "{" + ",".join(_text(name) + ":" + _emit(value) for name, value in members) + "}"
    if isinstance(node, list):
        return "[" + ",".join(_emit(value) for value in node) + "]"
    return {True: "true", False: "false", None: "null"}[node]


def turn_digest(text):
    """Return the SHA-256 of the canonical form of the original Turn JSON."""
    if isinstance(text, bytes):
        text = text.decode("utf-8")
    tree = json.loads(
        text,
        parse_int=_Literal,
        parse_float=_Literal,
        parse_constant=_refuse,
        object_pairs_hook=_pairs,
    )
    return hashlib.sha256(_emit(tree).encode("utf-8")).hexdigest()
