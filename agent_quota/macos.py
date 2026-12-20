"""CoreFoundation, CFNetwork and sysctl KERN_PROCARGS2 bindings (lazy-loaded and cached)."""
import os, sys, threading

_CF_PATH = '/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation'
_CFN_PATH = '/System/Library/Frameworks/CFNetwork.framework/CFNetwork'
_PROXY_KEYS = ('HTTPEnable', 'HTTPProxy', 'HTTPPort', 'HTTPSEnable', 'HTTPSProxy', 'HTTPSPort', 'ExceptionsList')
_lock = threading.Lock()
_cf = _cfn = _libc = _proxy_cfkeys = _Range = None


class Number:
    __slots__ = ('bool_value', 'int_value', 'is_bool')
    def __init__(self, bool_value, int_value, is_bool=False): self.bool_value, self.int_value, self.is_bool = bool_value, int_value, is_bool


def _core_foundation():
    global _cf, _Range
    if (cached := _cf) is not None: return cached
    with _lock:
        if _cf is None:
            import ctypes
            class _R(ctypes.Structure): _fields_ = [('location', ctypes.c_long), ('length', ctypes.c_long)]
            cf, p, lg, ul, bl = ctypes.CDLL(_CF_PATH), ctypes.c_void_p, ctypes.c_long, ctypes.c_ulong, ctypes.c_bool
            for rt, at, names in (
                (ul, [], ('CFStringGetTypeID', 'CFNumberGetTypeID', 'CFBooleanGetTypeID', 'CFArrayGetTypeID', 'CFDictionaryGetTypeID')),
                (p, [], ('CFLocaleCopyPreferredLanguages', 'CFTimeZoneCopyAbbreviationDictionary')),
                (lg, [p], ('CFStringGetLength', 'CFArrayGetCount', 'CFDictionaryGetCount')),
                (bl, [p], ('CFNumberIsFloatType', 'CFBooleanGetValue')),
                (None, [p], ('CFRelease',)), (ul, [p], ('CFGetTypeID',)), (p, [p, lg], ('CFArrayGetValueAtIndex',)),
                (p, [p, p], ('CFDictionaryGetValue',)), (None, [p, p, p], ('CFDictionaryGetKeysAndValues',)),
                (bl, [p, lg, p], ('CFNumberGetValue',)), (None, [p, _R, p], ('CFStringGetCharacters',)),
                (p, [p, ctypes.c_char_p, ctypes.c_uint32], ('CFStringCreateWithCString',)),
            ):
                for name in names: fn = getattr(cf, name); fn.restype, fn.argtypes = rt, at
            _Range = _R; _cf = (cf, ctypes)
        return _cf


def _convert(cf, ctypes, ref):
    kind = cf.CFGetTypeID(ref)
    if kind == cf.CFStringGetTypeID():
        n = cf.CFStringGetLength(ref); buf = (ctypes.c_uint16 * max(n, 1))(); cf.CFStringGetCharacters(ref, _Range(0, n), buf)
        return bytes(buf)[:n * 2].decode('utf-16-le', 'replace')
    if kind == cf.CFBooleanGetTypeID(): v = bool(cf.CFBooleanGetValue(ref)); return Number(v, int(v), True)
    if kind == cf.CFNumberGetTypeID():
        if cf.CFNumberIsFloatType(ref):
            d = ctypes.c_double(); cf.CFNumberGetValue(ref, 13, ctypes.byref(d)); v = d.value
            return Number(v != 0, 0 if v != v else int(max(min(v, 2.0 ** 63 - 1024), -2.0 ** 63)))
        i = ctypes.c_int64(); cf.CFNumberGetValue(ref, 4, ctypes.byref(i)); return Number(i.value != 0, i.value)
    if kind == cf.CFArrayGetTypeID(): return [_convert(cf, ctypes, cf.CFArrayGetValueAtIndex(ref, i)) for i in range(cf.CFArrayGetCount(ref))]
    if kind == cf.CFDictionaryGetTypeID():
        n = cf.CFDictionaryGetCount(ref); ks, vs = (ctypes.c_void_p * n)(), (ctypes.c_void_p * n)(); cf.CFDictionaryGetKeysAndValues(ref, ks, vs)
        return {_convert(cf, ctypes, ks[i]): _convert(cf, ctypes, vs[i]) for i in range(n)}
    return object()

def _cf_call(fn_name):
    try: cf, ctypes = _core_foundation(); ref = getattr(cf, fn_name)()
    except (OSError, AttributeError): return None
    if not ref: return None
    try: return _convert(cf, ctypes, ref)
    finally: cf.CFRelease(ref)

def preferred_languages(): return [v for v in vals if isinstance(v, str)] if isinstance(vals := _cf_call('CFLocaleCopyPreferredLanguages'), list) else []
def tz_abbreviations(): return {k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(d := _cf_call('CFTimeZoneCopyAbbreviationDictionary'), dict) else {}

def system_proxy_settings():
    global _cfn, _proxy_cfkeys
    try:
        cf, ctypes = _core_foundation()
        if (cfn := _cfn) is None or (keys := _proxy_cfkeys) is None:
            with _lock:
                if _cfn is None or _proxy_cfkeys is None:
                    lib = ctypes.CDLL(_CFN_PATH)
                    lib.CFNetworkCopySystemProxySettings.restype, lib.CFNetworkCopySystemProxySettings.argtypes = ctypes.c_void_p, []
                    _proxy_cfkeys = tuple((k, cf.CFStringCreateWithCString(None, k.encode(), 0x08000100)) for k in _PROXY_KEYS)
                    _cfn = lib
                cfn, keys = _cfn, _proxy_cfkeys
        if not (settings := cfn.CFNetworkCopySystemProxySettings()): return {}
    except (OSError, AttributeError): return {}
    try: return {k: _convert(cf, ctypes, val) for k, cfkey in keys if (val := cf.CFDictionaryGetValue(settings, cfkey))} if cf.CFGetTypeID(settings) == cf.CFDictionaryGetTypeID() else {}
    finally: cf.CFRelease(settings)

def _sysctl(mib, size):
    global _libc; import ctypes
    if (libc := _libc) is None:
        with _lock:
            if _libc is None:
                lib = ctypes.CDLL('/usr/lib/libc.dylib', use_errno=True)
                lib.sysctl.restype = ctypes.c_int
                lib.sysctl.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_uint, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t]
                _libc = lib
            libc = _libc
    buf, length = ctypes.create_string_buffer(size), ctypes.c_size_t(size)
    if libc.sysctl((ctypes.c_int * len(mib))(*mib), len(mib), buf, ctypes.byref(length), None, ctypes.c_size_t(0)) != 0: raise OSError(ctypes.get_errno(), 'sysctl')
    return buf.raw[:length.value]

def exec_environment():
    try: raw = _sysctl((1, 49, os.getpid()), int.from_bytes(_sysctl((1, 8), 4), sys.byteorder, signed=True))
    except (OSError, AttributeError, ValueError): return None
    if len(raw) < 4: return None
    argc, parts, i = int.from_bytes(raw[:4], sys.byteorder, signed=True), raw[4:].split(b'\0'), 1
    while i < len(parts) and not parts[i]: i += 1
    if argc < 0 or (i := i + argc) > len(parts): return None
    env = {}
    for part in parts[i:]:
        if not part: break
        if (p := part.partition(b'='))[1]: env.setdefault(os.fsdecode(p[0]), os.fsdecode(p[2]))
    return env
