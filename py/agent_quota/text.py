"""Swift String semantics the report depends on, and the port of `Sanitizer` (Models.swift).

Swift counts and cuts text by grapheme cluster (`Character`), compares strings by canonical
equivalence and trims with Foundation character sets. Python does none of that by default, so:

- grapheme clusters come from ICU (`/usr/lib/libicucore.dylib`), the same rules Swift uses;
- canonical equality and ordering use NFC (`canonical`);
- `trim` takes the exact Foundation sets below; `str.strip()` also trims U+001C–U+001F.
"""
import ctypes
import re
import unicodedata

# CharacterSet.whitespaces: General Category Zs plus U+0009.
WHITESPACES = frozenset('\t\u0020\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008'
                        '\u2009\u200a\u202f\u205f\u3000')
# CharacterSet.whitespacesAndNewlines: Z* plus U+0009–U+000D and U+0085.
WHITESPACES_AND_NEWLINES = WHITESPACES | frozenset('\n\u000b\u000c\r\u0085\u2028\u2029')


def trim(text, characters):
    """`trimmingCharacters(in:)`: removes Unicode scalars, not grapheme clusters, from both ends."""
    start, end = 0, len(text)
    while start < end and text[start] in characters:
        start += 1
    while end > start and text[end - 1] in characters:
        end -= 1
    return text[start:end]


def canonical(text):
    """A key with Swift's String equality: canonically equivalent strings get the same key."""
    return text if text.isascii() else unicodedata.normalize('NFC', text)


def swift_lower(text):
    """String.lowercased(): full case mapping per scalar. Python's lower() also applies the
    final-sigma rule, which depends on context; Swift never does."""
    return text.lower() if '\u03a3' not in text else ''.join(character.lower() for character in text)


# Grapheme clusters through ICU's character break iterator.
_icu = None


def _load_icu():
    global _icu
    if _icu is None:
        icu = ctypes.CDLL('/usr/lib/libicucore.dylib')
        icu.ubrk_open.restype = ctypes.c_void_p
        icu.ubrk_open.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int32,
                                  ctypes.POINTER(ctypes.c_int)]
        icu.ubrk_next.restype = ctypes.c_int32
        icu.ubrk_next.argtypes = [ctypes.c_void_p]
        icu.ubrk_close.restype = None
        icu.ubrk_close.argtypes = [ctypes.c_void_p]
        _icu = icu
    return _icu


def grapheme_boundaries(text):
    """Code point offsets where grapheme clusters start, plus len(text)."""
    if not text:
        return [0]
    if text.isascii():
        # Printable ASCII and controls never join; only CR LF forms one cluster.
        if '\r\n' not in text:
            return list(range(len(text) + 1))
        bounds = [0]
        i = 0
        while i < len(text):
            i += 2 if text.startswith('\r\n', i) else 1
            bounds.append(i)
        return bounds
    icu = _load_icu()
    encoded = text.encode('utf-16-le', 'surrogatepass')
    units = len(encoded) // 2
    buffer = ctypes.create_string_buffer(encoded, len(encoded))
    status = ctypes.c_int(0)
    iterator = icu.ubrk_open(0, b'', buffer, units, ctypes.byref(status))  # 0 = UBRK_CHARACTER
    if status.value > 0 or not iterator:
        raise RuntimeError('ICU character break iterator unavailable')
    try:
        unit_bounds = [0]
        while True:
            offset = icu.ubrk_next(iterator)
            if offset < 0:
                break
            unit_bounds.append(offset)
    finally:
        icu.ubrk_close(iterator)
    if units == len(text):
        return unit_bounds
    # Map UTF-16 offsets back to code points.
    to_index = {}
    unit = 0
    for index, character in enumerate(text):
        to_index[unit] = index
        unit += 2 if ord(character) > 0xFFFF else 1
    to_index[unit] = len(text)
    return [to_index[u] for u in unit_bounds]


def graphemes(text):
    bounds = grapheme_boundaries(text)
    return [text[a:b] for a, b in zip(bounds, bounds[1:])]


def grapheme_count(text):
    return len(grapheme_boundaries(text)) - 1


def grapheme_prefix(text, count):
    """`String.prefix(_:)`: the first `count` grapheme clusters."""
    bounds = grapheme_boundaries(text)
    return text[:bounds[min(count, len(bounds) - 1)]]


# Sanitizer (Models.swift).
_CSI = re.compile('\\[[0-?]*[ -/]*[@-~]')
_OSC = re.compile('\\][^\x07\x1b]*(?:\x07|\x1b\\\\)')
_SPACE_SCALARS = frozenset('\u0020\t\n\r\u2028\u2029')


def strip_ansi(text):
    """One left-to-right pass: a complete CSI or OSC sequence goes, any other ESC goes alone."""
    if '\x1b' not in text:
        return text
    out, i = [], 0
    while True:
        j = text.find('\x1b', i)
        if j < 0:
            out.append(text[i:])
            return ''.join(out)
        out.append(text[i:j])
        match = _CSI.match(text, j + 1) or _OSC.match(text, j + 1)
        i = match.end() if match else j + 1


def _forbidden(value):
    return (value < 0x20 or value == 0x7F or 0x80 <= value <= 0x9F
            or 0x202A <= value <= 0x202E or 0x2066 <= value <= 0x2069
            or value in (0x200E, 0x200F, 0x061C))


def sanitize_text(text, max_length):
    """Strip ANSI, controls, BiDi controls and line separators, collapse whitespace and cut to
    `max_length` grapheme clusters. The result is a fixed point."""
    if max_length <= 0 or not text:
        return ''
    if text.isascii() and '\x1b' not in text:
        # Printable ASCII never merges into adjacent clusters, so one pass over the bytes is exact.
        clean = len(text) <= max_length
        previous_space = True
        last = ''
        for character in text:
            if not clean:
                break
            if character < ' ' or character == '\x7f':
                clean = False
            elif character == ' ':
                if previous_space:
                    clean = False
                previous_space = True
            else:
                previous_space = False
            last = character
        if clean and last != ' ':
            return text
        out = []
        last_was_space = True
        for character in text:
            if len(out) >= max_length:
                break
            if character in ' \t\n\r':
                if not last_was_space:
                    out.append(' ')
                    last_was_space = True
            elif '!' <= character <= '~':
                out.append(character)
                last_was_space = False
        if out and out[-1] == ' ':
            out.pop()
        return ''.join(out)
    # One pass can glue a combining mark, ZWJ or Prepend mark onto an adjacent space, so repeat
    # until nothing changes whenever non-ASCII text met a space or a removed control.
    current, fixed = _sanitize_pass(strip_ansi(text), max_length)
    while not fixed:
        following, following_fixed = _sanitize_pass(current, max_length)
        if following == current:
            return current
        current, fixed = following, following_fixed
    return current


def _sanitize_pass(text, max_length):
    pieces = []
    count = 0
    last_was_space = True  # skips leading whitespace so max_length isn't wasted
    saw_non_ascii = False
    saw_space_or_control = False
    for cluster in graphemes(text):
        if count >= max_length:
            break
        is_space = False
        is_forbidden = False
        for character in cluster:
            value = ord(character)
            if character in _SPACE_SCALARS:
                is_space = True
            elif _forbidden(value):
                is_forbidden = True
            elif value > 0x7E:
                saw_non_ascii = True
        if is_forbidden:
            saw_space_or_control = True
            continue
        if is_space:
            saw_space_or_control = True
            if not last_was_space:
                pieces.append(' ')
                count += 1
                last_was_space = True
            continue
        pieces.append(cluster)
        count += 1
        last_was_space = False
    cleaned = ''.join(pieces)
    # `cleaned.last == " "`: a space after a Prepend mark joins its cluster and stays.
    if cleaned.endswith(' ') and graphemes(cleaned)[-1] == ' ':
        cleaned = cleaned[:-1]
    return cleaned, not (saw_non_ascii and saw_space_or_control)
