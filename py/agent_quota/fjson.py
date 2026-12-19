"""JSON decoding with the acceptance rules of Foundation's JSONDecoder (macOS 14 and later).

The Swift decoder scans a document once and validates a value only when a Decodable type reads it.
Byte-identical reports need the same rules, so this module copies them. Each rule was probed against
the Swift decoder (py/README.md, "Foundation behaviour"):

- whitespace is space, tab, LF and CR; a UTF-8 byte order mark at the start is skipped;
- objects and arrays may end with a trailing comma; more than 512 nested containers is an error;
- keys are decoded and validated at once; of duplicate or canonically equivalent keys the first wins;
- string values and numbers are validated only when read: a malformed value in a field nobody
  reads does not fail the document, while the same value in a field that is read does;
- true, false and null must be spelled exactly; NaN and Infinity are errors.

Decoders read fields with `optional` (Swift `decodeIfPresent`: missing or null is None) or
`required`, and convert values with `as_int`, `as_double`, `as_string`, `as_bool`, `as_object`
and `as_array`. Each raises JSONError where the Swift decoder throws.
"""
import math
import re

from .text import canonical


class JSONError(ValueError):
    pass


class _Raw:
    """A string (kind 's', the bytes between the quotes) or number token (kind 'n'), unvalidated."""
    __slots__ = ('kind', 'data')

    def __init__(self, kind, data):
        self.kind = kind
        self.data = data


class Object:
    """A JSON object. Keeps the first of canonically equivalent keys, spelled as written."""
    __slots__ = ('_items',)

    def __init__(self):
        self._items = {}

    def _add(self, key, value):
        self._items.setdefault(canonical(key), (key, value))

    def lookup(self, key):
        item = self._items.get(canonical(key))
        return (False, None) if item is None else (True, item[1])

    def items(self):
        return list(self._items.values())


MAX_DEPTH = 512
_WS = re.compile(rb'[ \t\n\r]*')
_STRING = re.compile(rb'"((?:[^"\\]|\\.)*)"', re.S)
_NUMBER = re.compile(rb'[-0-9][-+.0-9eE]*')
_OPEN = (0x7B, 0x5B)


def loads(data):
    data = bytes(data)
    n = len(data)
    skip = _WS.match
    pos = skip(data, 3 if data.startswith(b'\xef\xbb\xbf') else 0).end()
    stack = []  # [container, pending key]
    while True:
        if pos >= n:
            raise JSONError('Unexpected end of data')
        c = data[pos]
        if c in _OPEN:
            if len(stack) >= MAX_DEPTH:
                raise JSONError('Too many nested arrays or dictionaries')
            pos = skip(data, pos + 1).end()
            container = Object() if c == 0x7B else []
            close = 0x7D if c == 0x7B else 0x5D
            if pos < n and data[pos] == close:
                value = container
                pos += 1
            elif c == 0x7B:
                key, pos = _key(data, pos)
                stack.append([container, key])
                continue
            else:
                stack.append([container, None])
                continue
        elif c == 0x22:
            match = _STRING.match(data, pos)
            if match is None:
                raise JSONError('Unterminated string')
            value = _Raw('s', match.group(1))
            pos = match.end()
        elif c == 0x2D or 0x30 <= c <= 0x39:
            match = _NUMBER.match(data, pos)
            value = _Raw('n', match.group(0))
            pos = match.end()
        elif data.startswith(b'true', pos):
            value, pos = True, pos + 4
        elif data.startswith(b'false', pos):
            value, pos = False, pos + 5
        elif data.startswith(b'null', pos):
            value, pos = None, pos + 4
        else:
            raise JSONError('Unexpected character')
        # Attach the value, then close finished containers until another value is due.
        while True:
            if not stack:
                if skip(data, pos).end() != n:
                    raise JSONError('Unexpected data after the document')
                return value
            frame = stack[-1]
            container = frame[0]
            is_array = type(container) is list
            if is_array:
                container.append(value)
            else:
                container._add(frame[1], value)
            pos = skip(data, pos).end()
            if pos >= n:
                raise JSONError('Unexpected end of data')
            close = 0x5D if is_array else 0x7D
            if data[pos] == 0x2C:
                pos = skip(data, pos + 1).end()
                if pos < n and data[pos] == close:  # trailing comma
                    stack.pop()
                    value = container
                    pos += 1
                    continue
                if not is_array:
                    frame[1], pos = _key(data, pos)
                break
            if data[pos] != close:
                raise JSONError('Expected a comma')
            stack.pop()
            value = container
            pos += 1


def _key(data, pos):
    match = _STRING.match(data, pos) if pos < len(data) and data[pos] == 0x22 else None
    if match is None:
        raise JSONError('Expected a key')
    key = _decode_string(match.group(1))
    pos = _WS.match(data, match.end()).end()
    if pos >= len(data) or data[pos] != 0x3A:
        raise JSONError('Expected a colon')
    return key, _WS.match(data, pos + 1).end()


_CONTROL = re.compile('[\x00-\x1f]')
_SURROGATE = re.compile('[\ud800-\udfff]')


def _decode_string(raw):
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise JSONError('Invalid UTF-8') from None
    if _CONTROL.search(text):
        raise JSONError('Unescaped control character')
    if '\\' not in text:
        return text
    import json  # only strings with escapes need it
    try:
        text = json.loads('"' + text + '"')
    except ValueError:
        raise JSONError('Invalid escape') from None
    if _SURROGATE.search(text):
        raise JSONError('Unpaired surrogate')
    return text


_JSON_NUMBER = re.compile(rb'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?')
_INTEGER = re.compile(rb'-?(?:0|[1-9][0-9]*)')
_NONZERO_MANTISSA = re.compile(rb'-?[0-9.]*[1-9]')
_INT_MIN, _INT_MAX = -2**63, 2**63 - 1


def _number_token(value):
    if type(value) is not _Raw or value.kind != 'n':
        raise JSONError('Expected a number')
    return value.data


def as_double(value):
    token = _number_token(value)
    if not _JSON_NUMBER.fullmatch(token):
        raise JSONError('Invalid number')
    number = float(token.decode('ascii'))
    # "Number is not representable": overflow to infinity, or a nonzero literal that underflows to 0.
    if math.isinf(number) or (number == 0.0 and _NONZERO_MANTISSA.match(token)):
        raise JSONError('Number not representable')
    return number


def as_int(value):
    token = _number_token(value)
    if _INTEGER.fullmatch(token):
        number = int(token)
    else:
        # A fraction or exponent must give an integral Double inside Int's range; the value is
        # then the exact decimal truncated (12345678901234567.5 decodes as 12345678901234567).
        double = as_double(value)
        if not double.is_integer() or not _INT_MIN <= double < 2.0**63:
            raise JSONError('Number does not fit in Int')
        from decimal import Decimal
        number = int(Decimal(token.decode('ascii')))
        if abs(number) > _INT_MAX:
            raise JSONError('Number does not fit in Int')
    if not _INT_MIN <= number <= _INT_MAX:
        raise JSONError('Number does not fit in Int')
    return number


def as_string(value):
    if type(value) is not _Raw or value.kind != 's':
        raise JSONError('Expected a string')
    return _decode_string(value.data)


def as_bool(value):
    if type(value) is not bool:
        raise JSONError('Expected a Boolean')
    return value


def as_object(value):
    if type(value) is not Object:
        raise JSONError('Expected an object')
    return value


def as_array(value):
    if type(value) is not list:
        raise JSONError('Expected an array')
    return value


def optional(container, key, convert):
    found, value = container.lookup(key)
    if not found or value is None:
        return None
    return convert(value)


def required(container, key, convert):
    found, value = container.lookup(key)
    if not found or value is None:
        raise JSONError('Missing ' + key)
    return convert(value)
