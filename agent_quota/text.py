"""Swift String semantics: pooled ICU grapheme clusters, NFC canonical keys, fixed-point sanitizer."""
import re, threading, unicodedata

WHITESPACES = frozenset('\t\u0020\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u202f\u205f\u3000')
WHITESPACES_AND_NEWLINES = WHITESPACES | frozenset('\n\u000b\u000c\r\u0085\u2028\u2029')
_SPACE_SCALARS = frozenset(' \t\n\r\u2028\u2029')
_SIMPLE_CLUSTER = re.compile(r'[\x20-\x7e\u3000-\u3029\u3030-\u303f\u4e00-\u9fff\uff01-\uff5e]*')
_ANSI_RE = re.compile(r'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))?')
_ASCII_CLEAN, _ASCII_TOKEN = re.compile(r'(?:[\x21-\x7e]+(?: [\x21-\x7e]+)*)?'), re.compile(r'[\x21-\x7e]+|[ \t\n\r]+')
_icu, _ubrk, _icu_lock = None, None, threading.Lock()


def trim(text, characters):
    s, e = 0, len(text)
    while s < e and text[s] in characters: s += 1
    while e > s and text[e - 1] in characters: e -= 1
    return text[s:e]


def canonical(text): return text if text.isascii() else unicodedata.normalize('NFC', text)
def swift_lower(text): return text.lower() if '\u03a3' not in text else ''.join(c.lower() for c in text)
def strip_ansi(text): return _ANSI_RE.sub('', text) if '\x1b' in text else text
def graphemes(text): b = grapheme_boundaries(text); return [text[a:c] for a, c in zip(b, b[1:])]
def grapheme_count(text): return len(grapheme_boundaries(text)) - 1
def grapheme_prefix(text, count): b = grapheme_boundaries(text); return text[:b[min(count, len(b) - 1)]]


def _load_icu():
    global _icu, _ubrk
    if _icu is None:
        import ctypes
        icu, p, i32, st = ctypes.CDLL('/usr/lib/libicucore.dylib'), ctypes.c_void_p, ctypes.c_int32, ctypes.POINTER(ctypes.c_int)
        for name, rt, at in (('ubrk_open', p, [ctypes.c_int, ctypes.c_char_p, p, i32, st]),
                             ('ubrk_setText', None, [p, p, i32, st]), ('ubrk_next', i32, [p])):
            fn = getattr(icu, name); fn.restype, fn.argtypes = rt, at
        status = ctypes.c_int(0); _ubrk = icu.ubrk_open(0, b'', None, 0, ctypes.byref(status))
        if status.value > 0 or not _ubrk: raise RuntimeError('ICU character break iterator unavailable')
        _icu = (icu, ctypes)
    return _icu


def grapheme_boundaries(text):
    if not text: return [0]
    if text.isascii():
        if '\r\n' not in text: return list(range(len(text) + 1))
        bounds, i, n = [0], 0, len(text)
        while i < n: i += 2 if text.startswith('\r\n', i) else 1; bounds.append(i)
        return bounds
    if _SIMPLE_CLUSTER.fullmatch(text) is not None: return list(range(len(text) + 1))
    with _icu_lock:
        icu, ctypes = _load_icu(); encoded = text.encode('utf-16-le', 'surrogatepass'); units = len(encoded) // 2
        buf, status = ctypes.create_string_buffer(encoded, len(encoded)), ctypes.c_int(0)
        icu.ubrk_setText(_ubrk, buf, units, ctypes.byref(status))
        if status.value > 0: raise RuntimeError('ICU ubrk_setText failed')
        ub = [0]
        while (off := icu.ubrk_next(_ubrk)) >= 0: ub.append(off)
    if units == len(text): return ub
    to_idx, u = {}, 0
    for idx, ch in enumerate(text): to_idx[u] = idx; u += 2 if ord(ch) > 0xFFFF else 1
    to_idx[u] = len(text)
    return [to_idx[x] for x in ub]


def _forbidden(v): return v < 0x20 or v == 0x7F or 0x80 <= v <= 0x9F or 0x202A <= v <= 0x202E or 0x2066 <= v <= 0x2069 or v in (0x200E, 0x200F, 0x061C)


def sanitize_text(text, max_length):
    if max_length <= 0 or not text or ('\x1b' in text and not (text := strip_ansi(text))): return ''
    if text.isascii():
        if len(text) <= max_length and _ASCII_CLEAN.fullmatch(text) is not None: return text
        out, n, last_sp = [], 0, True
        for m in _ASCII_TOKEN.finditer(text):
            if (tok := m.group(0))[0] <= ' ':
                if not last_sp and n < max_length: out.append(' '); n += 1; last_sp = True
            else: take = tok[:max_length - n]; out.append(take); n += len(take); last_sp = False
            if n >= max_length: break
        return res[:-1] if (res := ''.join(out)).endswith(' ') else res
    cur, fixed = _sanitize_pass(text, max_length)
    while not fixed:
        nxt, fixed = _sanitize_pass(cur, max_length)
        if nxt == cur: return cur
        cur = nxt
    return cur


def _sanitize_pass(text, max_length):
    pieces, count, last_sp, saw_non_ascii, saw_special = [], 0, True, False, False
    for cluster in graphemes(text):
        if count >= max_length: break
        is_sp = is_bad = False
        for ch in cluster:
            if ch in _SPACE_SCALARS: is_sp = True
            elif _forbidden(ord(ch)): is_bad = True
            elif ord(ch) > 0x7E: saw_non_ascii = True
        if is_bad: saw_special = True
        elif is_sp:
            saw_special = True
            if not last_sp: pieces.append(' '); count += 1; last_sp = True
        else: pieces.append(cluster); count += 1; last_sp = False
    cleaned = ''.join(pieces)
    if cleaned.endswith(' ') and (len(cleaned) < 2 or ord(cleaned[-2]) < 0x80 or graphemes(cleaned)[-1] == ' '): cleaned = cleaned[:-1]
    return cleaned, not (saw_non_ascii and saw_special)
