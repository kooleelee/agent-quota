"""Foundation-compatible TimeZone via libicucore + CoreFoundation (cached, leak-free)."""
import os, re, threading

_GMT = re.compile(r'(?:GMT|UTC)(?:([+-])(?:([0-9]{1,2})(?:[:.]([0-9]{2}))?|([0-9]{2})([0-9]{2})))?')
_icu = _abbreviations = _current = None
_icu_lock, _zone_cache, _MISS = threading.Lock(), {}, object()


def _load():
    global _icu
    if _icu is None:
        import ctypes
        icu, p, i32, st = ctypes.CDLL('/usr/lib/libicucore.dylib'), ctypes.c_void_p, ctypes.c_int32, ctypes.POINTER(ctypes.c_int)
        for name, rt, at in (('ucal_getCanonicalTimeZoneID', i32, [p, i32, p, i32, ctypes.POINTER(ctypes.c_int8), st]),
                             ('ucal_open', p, [p, i32, ctypes.c_char_p, ctypes.c_int, st]), ('ucal_close', None, [p]),
                             ('ucal_setMillis', None, [p, ctypes.c_double, st]), ('ucal_get', i32, [p, ctypes.c_int, st]),
                             ('ucal_getTimeZoneTransitionDate', ctypes.c_int8, [p, ctypes.c_int, ctypes.POINTER(ctypes.c_double), st])):
            fn = getattr(icu, name); fn.restype, fn.argtypes = rt, at
        _icu = (icu, ctypes)
    return _icu


class Zone:
    def __init__(self, identifier, fixed=None, calendar=None):
        self.identifier, self._fixed, self._calendar, self._lock = identifier, fixed, calendar, threading.Lock()
    def __del__(self):
        if (cal := getattr(self, '_calendar', None)) and _icu is not None:
            self._calendar = None
            try: _icu[0].ucal_close(cal)
            except Exception: pass
    def offset(self, t):
        if self._fixed is not None: return self._fixed
        icu, ctypes = _icu; st = ctypes.c_int(0)
        with self._lock:
            icu.ucal_setMillis(self._calendar, t * 1000.0, ctypes.byref(st))
            ms = icu.ucal_get(self._calendar, 15, ctypes.byref(st)) + icu.ucal_get(self._calendar, 16, ctypes.byref(st))
        return int(ms / 1000) if st.value <= 0 else 0
    def next_transition(self, t):
        if self._fixed is not None: return None
        icu, ctypes = _icu; st, date = ctypes.c_int(0), ctypes.c_double(0)
        with self._lock:
            icu.ucal_setMillis(self._calendar, t * 1000.0, ctypes.byref(st))
            found = icu.ucal_getTimeZoneTransitionDate(self._calendar, 0, ctypes.byref(date), ctypes.byref(st))
        return date.value / 1000.0 if found and st.value <= 0 else None

def _gmt(name):
    if (m := _GMT.fullmatch(name)) is None: return None
    sign, hrs, mins, hrs4, mins4 = m.groups()
    if sign is None: return Zone('GMT', 0)
    h, mi = (int(hrs), int(mins or 0)) if hrs is not None else (int(hrs4), int(mins4))
    if mi > 59 or (mag := h * 3600 + mi * 60) > 18 * 3600: return None
    return Zone('GMT' if mag == 0 else 'GMT%s%02d%02d' % (sign, h, mi), mag if sign == '+' else -mag)

def from_identifier(name):
    if not name: return None
    if (hit := _zone_cache.get(name, _MISS)) is not _MISS: return hit
    if (zone := _gmt(name)) is None:
        try: icu, ctypes = _load()
        except OSError: return None
        data = name.encode('utf-16-le', 'surrogatepass')
        src, n, res, sf, st = ctypes.create_string_buffer(data, len(data) + 2), len(data) // 2, ctypes.create_string_buffer(256), ctypes.c_int8(0), ctypes.c_int(0)
        with _icu_lock:
            icu.ucal_getCanonicalTimeZoneID(src, n, res, 128, ctypes.byref(sf), ctypes.byref(st))
            if st.value <= 0 and sf.value:
                st = ctypes.c_int(0)
                if (cal := icu.ucal_open(src, n, b'en_US_POSIX', 1, ctypes.byref(st))) and st.value <= 0: zone = Zone(name, calendar=cal)
                elif cal: icu.ucal_close(cal)
    with _icu_lock:
        if len(_zone_cache) >= 256: _zone_cache.pop(next(iter(_zone_cache)))
        _zone_cache[name] = zone
    return zone

def from_abbreviation(name):
    global _abbreviations
    if _abbreviations is None: from .macos import tz_abbreviations; _abbreviations = tz_abbreviations()
    return from_identifier(ident) if (ident := _abbreviations.get(name)) is not None else _gmt(name)

def lookup(name): return from_identifier(name) or from_abbreviation(name)

def current():
    global _current
    if _current is None:
        from .environment import source_environment
        val = source_environment().get('TZ'); zone = (from_abbreviation(val) or from_identifier(val)) if val else None
        if zone is None:
            try: target = os.readlink('/etc/localtime')
            except OSError: target = ''
            zone = from_identifier(target[idx + 10:]) if (idx := target.find('/zoneinfo/')) >= 0 else None
        _current = zone or Zone('GMT', 0)
    return _current
