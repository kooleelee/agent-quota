"""Port of `JSONValue` and `scanJSONObjectSpans` (Tests/reference/Core/Models.swift).

Swift parses with its own byte-level parser. Python's C `json` scanner accepts the same grammar
once these differences are closed:

- objects keep every pair in order (`Obj`); a lookup returns the last pair with that key;
- integers that fit Int64 stay `int`, others become `float`; `-0` is the float -0.0;
- NaN, Infinity and numbers that overflow to infinity are rejected;
- a lone surrogate escape (`\\ud800`) is rejected, and nesting is limited to 64 levels;
- invalid UTF-8 decodes to U+FFFD, as `String(decoding:as:)` does.

JSON null is `None`; an absent key or a lookup on a non-object is `MISSING` (Swift `nil`).
"""
import json
import math
import re

MISSING = object()
_INT64_MIN, _INT64_LIMIT = -2 ** 63, 2 ** 63


class Obj(list):
    """A JSON object: (key, value) pairs in document order, duplicates included."""
    __slots__ = ('_index',)

    def get(self, key, default=MISSING):
        try:
            index = self._index
        except AttributeError:
            index = self._index = dict(self)  # later pairs win, like JSONValue's subscript
        return index.get(key, default)


def _reject(_):
    raise ValueError('constant')


def _float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError('not finite')
    return value


def _int(text):
    value = int(text)
    if _INT64_MIN <= value < _INT64_LIMIT:
        return -0.0 if value == 0 and text.startswith('-') else value
    return _float(text)


_DECODER = json.JSONDecoder(object_pairs_hook=Obj, parse_float=_float, parse_int=_int, parse_constant=_reject)
_SURROGATE = re.compile('[\ud800-\udfff]')


def _clean(text):
    return text.isascii() or _SURROGATE.search(text) is None


def _valid(value, depth):
    if depth >= 64:
        return False
    kind = type(value)
    if kind is str:
        return _clean(value)
    if kind is Obj:
        return all(_clean(key) and _valid(item, depth + 1) for key, item in value)
    if kind is list:
        return all(_valid(item, depth + 1) for item in value)
    return True


def parse(data):
    """JSONValue.parse: the value, or MISSING when `data` (bytes) is not exactly one JSON value."""
    try:
        value = _DECODER.decode(bytes(data).decode('utf-8', 'replace'))
    except (ValueError, RecursionError):
        return MISSING
    return value if _valid(value, 0) else MISSING


# Accessors: Swift's optional views of a JSONValue. Each returns None when the view does not apply.

def get(value, key):
    return value.get(key) if type(value) is Obj else MISSING


def string(value):
    return value if type(value) is str else None


def boolean(value):
    return value if value is True or value is False else None


def integer(value):
    """`.int`: only a JSON integer that fits Int64, never 5.0."""
    return value if type(value) is int else None


def int64(value):
    """`.int64`: an integer, or a float with no fractional part inside the Int64 range."""
    if type(value) is int:
        return value
    if type(value) is float and math.isfinite(value) and value % 1 == 0 and _INT64_MIN <= value < _INT64_LIMIT:
        return int(value)
    return None


def double(value):
    if type(value) is float:
        return value
    if type(value) is int:
        return float(value)
    return None


def array(value):
    return value if type(value) is list else None


def obj(value):
    return value if type(value) is Obj else None


_ESCAPES = {0x22: '\\"', 0x5C: '\\\\', 0x08: '\\b', 0x0C: '\\f', 0x0A: '\\n', 0x0D: '\\r', 0x09: '\\t'}
for _code in range(32):
    _ESCAPES.setdefault(_code, '\\u%04x' % _code)


def escaped(text):
    """JSONValue.appendEscaped: a quoted JSON string; "/" and non-ASCII stay as they are."""
    return ('"' + text.translate(_ESCAPES) + '"').encode('utf-8')


_SPECIAL = re.compile(rb'[{}"\\]')


def scan_object_spans(data):
    """scanJSONObjectSpans: (start, end) of every top-level {...} and the depth left open at the end."""
    spans, depth, in_string, escaped_at, start = [], 0, False, -1, -1
    for match in _SPECIAL.finditer(data):
        i = match.start()
        c = data[i]
        if depth > 0 and in_string:
            if i == escaped_at:
                continue
            if c == 0x5C:
                escaped_at = i + 1
            elif c == 0x22:
                in_string = False
        elif depth > 0 and c == 0x22:
            in_string = True
        elif c == 0x7B:
            if depth == 0:
                start = i
            depth += 1
        elif c == 0x7D and depth > 0:
            depth -= 1
            if depth == 0 and start >= 0:
                spans.append((start, i + 1))
                start = -1
    return spans, depth
