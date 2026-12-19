"""Foundation's TimeZone as ClaudeCodeProvider uses it, through the ICU in libicucore (the same data).

Probed against Swift (docs/development.md, "Foundation behaviour"):
- `TimeZone(identifier:)` takes "GMT" or "UTC" with an optional offset (+8, -05:30, +0530, +1.30,
  at most 18 hours) as a fixed zone, otherwise an ICU system zone ID, case-sensitive ("BST" is ICU's
  Asia/Dhaka, "Factory" is accepted, "Etc/Unknown" is not);
- `TimeZone(abbreviation:)` maps CFTimeZone's abbreviation dictionary (PDT → America/Los_Angeles);
- `TimeZone.current` is $TZ as an abbreviation, then as an identifier, then /etc/localtime.
"""
import ctypes
import os
import re
import threading

_GMT = re.compile(r'(?:GMT|UTC)(?:([+-])(?:([0-9]{1,2})(?:[:.]([0-9]{2}))?|([0-9]{2})([0-9]{2})))?')
_icu = None
_icu_lock = threading.Lock()


def _load():
    global _icu
    if _icu is None:
        icu = ctypes.CDLL('/usr/lib/libicucore.dylib')
        p, i32 = ctypes.c_void_p, ctypes.c_int32
        status = ctypes.POINTER(ctypes.c_int)
        for name, restype, argtypes in (
                ('ucal_getCanonicalTimeZoneID', i32, [p, i32, p, i32, ctypes.POINTER(ctypes.c_int8), status]),
                ('ucal_open', p, [p, i32, ctypes.c_char_p, ctypes.c_int, status]),
                ('ucal_close', None, [p]),
                ('ucal_setMillis', None, [p, ctypes.c_double, status]),
                ('ucal_get', i32, [p, ctypes.c_int, status]),
                ('ucal_getTimeZoneTransitionDate', ctypes.c_int8, [p, ctypes.c_int, ctypes.POINTER(ctypes.c_double), status])):
            function = getattr(icu, name)
            function.restype, function.argtypes = restype, argtypes
        _icu = icu
    return _icu


def _uchars(text):
    data = text.encode('utf-16-le', 'surrogatepass')
    return ctypes.create_string_buffer(data, len(data) + 2), len(data) // 2


class Zone:
    """offset(t) in seconds east of GMT and next_transition(t) (strictly after t, or None)."""

    def __init__(self, identifier, fixed=None, calendar=None):
        self.identifier = identifier
        self._fixed = fixed
        self._calendar = calendar
        self._lock = threading.Lock()

    def offset(self, t):
        if self._fixed is not None:
            return self._fixed
        icu, status = _icu, ctypes.c_int(0)
        with self._lock:
            icu.ucal_setMillis(self._calendar, t * 1000.0, ctypes.byref(status))
            ms = icu.ucal_get(self._calendar, 15, ctypes.byref(status)) + icu.ucal_get(self._calendar, 16, ctypes.byref(status))
        return int(ms / 1000) if status.value <= 0 else 0

    def next_transition(self, t):
        if self._fixed is not None:
            return None
        icu, status, date = _icu, ctypes.c_int(0), ctypes.c_double(0)
        with self._lock:
            icu.ucal_setMillis(self._calendar, t * 1000.0, ctypes.byref(status))
            found = icu.ucal_getTimeZoneTransitionDate(self._calendar, 0, ctypes.byref(date), ctypes.byref(status))
        return date.value / 1000.0 if found and status.value <= 0 else None


def _gmt(name):
    match = _GMT.fullmatch(name)
    if match is None:
        return None
    sign, hours, minutes, hours4, minutes4 = match.groups()
    if sign is None:
        return Zone('GMT', 0)
    h, m = (int(hours), int(minutes or 0)) if hours is not None else (int(hours4), int(minutes4))
    if m > 59 or h * 3600 + m * 60 > 18 * 3600:
        return None
    seconds = (h * 3600 + m * 60) * (1 if sign == '+' else -1)
    return Zone('GMT' if seconds == 0 else 'GMT%s%02d%02d' % ('+' if seconds > 0 else '-', h, m), seconds)


def from_identifier(name):
    if not name:
        return None
    fixed = _gmt(name)
    if fixed is not None:
        return fixed
    try:
        icu = _load()
    except OSError:
        return None
    source, length = _uchars(name)
    result = ctypes.create_string_buffer(256)
    system, status = ctypes.c_int8(0), ctypes.c_int(0)
    with _icu_lock:
        icu.ucal_getCanonicalTimeZoneID(source, length, result, 128, ctypes.byref(system), ctypes.byref(status))
        if status.value > 0 or not system.value:
            return None
        status = ctypes.c_int(0)
        calendar = icu.ucal_open(source, length, b'en_US_POSIX', 1, ctypes.byref(status))
    if not calendar or status.value > 0:
        return None
    return Zone(name, calendar=calendar)


_abbreviations = None


def _abbreviation_dictionary():
    """CFTimeZoneCopyAbbreviationDictionary, read once."""
    global _abbreviations
    if _abbreviations is None:
        table = {}
        try:
            cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
            p = ctypes.c_void_p
            cf.CFTimeZoneCopyAbbreviationDictionary.restype = p
            cf.CFDictionaryGetCount.restype, cf.CFDictionaryGetCount.argtypes = ctypes.c_long, [p]
            cf.CFDictionaryGetKeysAndValues.argtypes = [p, p, p]
            cf.CFStringGetCString.restype = ctypes.c_bool
            cf.CFStringGetCString.argtypes = [p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
            cf.CFRelease.argtypes = [p]
            dictionary = cf.CFTimeZoneCopyAbbreviationDictionary()
            if dictionary:
                count = cf.CFDictionaryGetCount(dictionary)
                keys, values = (p * count)(), (p * count)()
                cf.CFDictionaryGetKeysAndValues(dictionary, keys, values)

                def text(ref):
                    buffer = ctypes.create_string_buffer(512)
                    return buffer.value.decode('utf-8', 'replace') if cf.CFStringGetCString(ref, buffer, 512, 0x08000100) else None

                for index in range(count):
                    key, value = text(keys[index]), text(values[index])
                    if key is not None and value is not None:
                        table[key] = value
                cf.CFRelease(dictionary)
        except (OSError, AttributeError):
            pass
        _abbreviations = table
    return _abbreviations


def from_abbreviation(name):
    identifier = _abbreviation_dictionary().get(name)
    return from_identifier(identifier) if identifier is not None else _gmt(name)


def lookup(name):
    """TimeZone(identifier:) ?? TimeZone(abbreviation:)."""
    return from_identifier(name) or from_abbreviation(name)


_current = None


def current():
    global _current
    if _current is None:
        from .environment import source_environment
        zone = None
        value = source_environment().get('TZ')
        if value:
            zone = from_abbreviation(value) or from_identifier(value)
        if zone is None:
            try:
                target = os.readlink('/etc/localtime')
            except OSError:
                target = ''
            marker = target.find('/zoneinfo/')
            zone = from_identifier(target[marker + 10:]) if marker >= 0 else None
        _current = zone or Zone('GMT', 0)
    return _current
