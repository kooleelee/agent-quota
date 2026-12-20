"""Strict JSONValue parser: ordered Obj pairs, Int64/Double, depth 64, no lone surrogates."""
import math, re

MISSING, _INT64_MIN, _INT64_LIMIT, _DECODER, _RAW = object(), -(1 << 63), 1 << 63, None, None
_SURROGATE, _SPEC = re.compile('[\ud800-\udfff]'), re.compile(rb'[{}"\\]')
_ESCAPES = {0x22: '\\"', 0x5C: '\\\\', 0x08: '\\b', 0x0C: '\\f', 0x0A: '\\n', 0x0D: '\\r', 0x09: '\\t',
            **{c: '\\u%04x' % c for c in range(32) if c not in (8, 9, 10, 12, 13)}}


class Obj(list):
    __slots__ = ('_index',)
    def get(self, key, default=MISSING):
        try: idx = self._index
        except AttributeError: idx = self._index = dict(self)
        return idx.get(key, default)


def _float(text):
    val = float(text)
    if not math.isfinite(val): raise ValueError('not finite')
    return val


def _int(text):
    if len(text) > 20: return _float(text)
    val = int(text)
    return (-0.0 if val == 0 and text.startswith('-') else val) if _INT64_MIN <= val < _INT64_LIMIT else _float(text)


def _valid(val, depth, check_surr):
    if (t := type(val)) is str: return not check_surr or val.isascii() or _SURROGATE.search(val) is None
    if t not in (Obj, list): return True
    if depth >= 64 or (depth == 63 and val): return False
    for item in val:
        v = item[1] if t is Obj else item
        if (t is Obj and check_surr and not item[0].isascii() and _SURROGATE.search(item[0]) is not None) or ((check_surr or type(v) in (Obj, list)) and not _valid(v, depth + 1, check_surr)): return False
    return True


def parse(data):
    global _DECODER
    if _DECODER is None:
        import json
        _DECODER = json.JSONDecoder(object_pairs_hook=Obj, parse_float=_float, parse_int=_int,
                                    parse_constant=lambda _: (_ for _ in ()).throw(ValueError('constant')))
    raw = bytes(data).decode('utf-8', 'replace')
    try: val = _DECODER.decode(raw)
    except (ValueError, RecursionError): return MISSING
    return val if _valid(val, 0, '\\u' in raw or not raw.isascii()) else MISSING


def get(v, k): return v.get(k) if type(v) is Obj else MISSING
def string(v): return v if type(v) is str else None
def boolean(v): return v if v is True or v is False else None
def integer(v): return v if type(v) is int else None
def array(v): return v if type(v) is list else None
def obj(v): return v if type(v) is Obj else None
def double(v): return v if type(v) is float else (float(v) if type(v) is int else None)
def escaped(text): return ('"' + text.translate(_ESCAPES) + '"').encode('utf-8', 'replace')
def int64(v): return v if type(v) is int else (int(v) if type(v) is float and math.isfinite(v) and v % 1 == 0 and _INT64_MIN <= v < _INT64_LIMIT else None)


def _scan_bytes(data, offset=0):
    spans, depth, in_str, esc, start = [], 0, False, -1, -1
    for m in _SPEC.finditer(data, offset):
        i, c = m.start(), data[m.start()]
        if depth > 0 and in_str:
            if i == esc: continue
            if c == 0x5C: esc = i + 1
            elif c == 0x22: in_str = False
        elif depth > 0 and c == 0x22: in_str = True
        elif c == 0x7B:
            if depth == 0: start = i
            depth += 1
        elif c == 0x7D and depth > 0:
            depth -= 1
            if depth == 0 and start >= 0: spans.append((start, i + 1)); start = -1
    return spans, depth

def scan_object_spans(data):
    global _RAW
    if not data.isascii(): return _scan_bytes(data)
    if _RAW is None: import json; _RAW = json.JSONDecoder().raw_decode
    text, spans, pos, n = data.decode('ascii'), [], 0, len(data)
    while pos < n and (start := text.find('{', pos)) >= 0:
        try: _, pos = _RAW(text, start); spans.append((start, pos))
        except (ValueError, RecursionError): tail, d = _scan_bytes(data, start); return spans + tail, d
    return spans, 0
