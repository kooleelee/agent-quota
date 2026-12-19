"""CoreFoundation and CFNetwork through ctypes: the same system calls the Swift version makes.

- `preferred_languages()` is `Locale.preferredLanguages` (CFLocaleCopyPreferredLanguages).
- `system_proxy_settings()` is CFNetworkCopySystemProxySettings, reduced to the keys
  CLIEnvironment.systemProxyEnvironment reads. Numbers keep both NSNumber views it uses.
- `exec_environment()` is the environment the process started with (sysctl KERN_PROCARGS2, as
  `ps -E` reads it). Swift has no equivalent need: see environment.source_environment().
"""
import ctypes
import os
import sys

_CF_PATH = '/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation'
_CFNETWORK_PATH = '/System/Library/Frameworks/CFNetwork.framework/CFNetwork'
_UTF8 = 0x08000100
_SINT64 = 4
_DOUBLE = 13
_cf = None


class _Range(ctypes.Structure):
    _fields_ = [('location', ctypes.c_long), ('length', ctypes.c_long)]


def _core_foundation():
    global _cf
    if _cf is None:
        cf = ctypes.CDLL(_CF_PATH)
        p, index = ctypes.c_void_p, ctypes.c_long
        signatures = {
            'CFRelease': (None, [p]),
            'CFGetTypeID': (ctypes.c_ulong, [p]),
            'CFStringGetTypeID': (ctypes.c_ulong, []),
            'CFNumberGetTypeID': (ctypes.c_ulong, []),
            'CFBooleanGetTypeID': (ctypes.c_ulong, []),
            'CFArrayGetTypeID': (ctypes.c_ulong, []),
            'CFDictionaryGetTypeID': (ctypes.c_ulong, []),
            'CFStringCreateWithCString': (p, [p, ctypes.c_char_p, ctypes.c_uint32]),
            'CFStringGetLength': (index, [p]),
            'CFStringGetCharacters': (None, [p, _Range, p]),
            'CFNumberGetValue': (ctypes.c_bool, [p, index, p]),
            'CFNumberIsFloatType': (ctypes.c_bool, [p]),
            'CFBooleanGetValue': (ctypes.c_bool, [p]),
            'CFArrayGetCount': (index, [p]),
            'CFArrayGetValueAtIndex': (p, [p, index]),
            'CFDictionaryGetValue': (p, [p, p]),
            'CFLocaleCopyPreferredLanguages': (p, []),
        }
        for name, (restype, argtypes) in signatures.items():
            function = getattr(cf, name)
            function.restype = restype
            function.argtypes = argtypes
        _cf = cf
    return _cf


class Number:
    """An NSNumber as Swift sees it: `boolValue`, `intValue` (Int, ObjC integerValue) and whether
    it is a CFBoolean."""
    __slots__ = ('bool_value', 'int_value', 'is_bool')

    def __init__(self, bool_value, int_value, is_bool=False):
        self.bool_value = bool_value
        self.int_value = int_value
        self.is_bool = is_bool


def _string(cf, ref):
    length = cf.CFStringGetLength(ref)
    buffer = (ctypes.c_uint16 * max(length, 1))()
    cf.CFStringGetCharacters(ref, _Range(0, length), buffer)
    return bytes(buffer)[:length * 2].decode('utf-16-le', 'replace')


def _convert(cf, ref):
    """CFString → str, CFNumber or CFBoolean → Number, CFArray → list, anything else → object()."""
    kind = cf.CFGetTypeID(ref)
    if kind == cf.CFStringGetTypeID():
        return _string(cf, ref)
    if kind == cf.CFBooleanGetTypeID():
        value = bool(cf.CFBooleanGetValue(ref))
        return Number(value, int(value), True)
    if kind == cf.CFNumberGetTypeID():
        if cf.CFNumberIsFloatType(ref):
            double = ctypes.c_double()
            cf.CFNumberGetValue(ref, _DOUBLE, ctypes.byref(double))
            # (NSInteger)double on arm64: toward zero, saturating, NaN → 0.
            value = double.value
            whole = 0 if value != value else int(max(min(value, 2.0**63 - 1024), -2.0**63))
            return Number(value != 0, whole)
        integer = ctypes.c_int64()
        cf.CFNumberGetValue(ref, _SINT64, ctypes.byref(integer))
        return Number(integer.value != 0, integer.value)
    if kind == cf.CFArrayGetTypeID():
        return [_convert(cf, cf.CFArrayGetValueAtIndex(ref, i)) for i in range(cf.CFArrayGetCount(ref))]
    return object()


def preferred_languages():
    try:
        cf = _core_foundation()
        languages = cf.CFLocaleCopyPreferredLanguages()
    except (OSError, AttributeError):
        return []
    if not languages:
        return []
    try:
        values = _convert(cf, languages)
        return [value for value in values if isinstance(value, str)] if isinstance(values, list) else []
    finally:
        cf.CFRelease(languages)


_PROXY_KEYS = ('HTTPEnable', 'HTTPProxy', 'HTTPPort', 'HTTPSEnable', 'HTTPSProxy', 'HTTPSPort', 'ExceptionsList')


def system_proxy_settings():
    """The current macOS proxy settings (System Settings → Network → Proxies); empty when unavailable."""
    try:
        cf = _core_foundation()
        network = ctypes.CDLL(_CFNETWORK_PATH)
        network.CFNetworkCopySystemProxySettings.restype = ctypes.c_void_p
        network.CFNetworkCopySystemProxySettings.argtypes = []
        settings = network.CFNetworkCopySystemProxySettings()
    except (OSError, AttributeError):
        return {}
    if not settings:
        return {}
    try:
        if cf.CFGetTypeID(settings) != cf.CFDictionaryGetTypeID():
            return {}
        result = {}
        for key in _PROXY_KEYS:
            name = cf.CFStringCreateWithCString(None, key.encode(), _UTF8)
            try:
                value = cf.CFDictionaryGetValue(settings, name)
                if value:
                    result[key] = _convert(cf, value)
            finally:
                cf.CFRelease(name)
        return result
    finally:
        cf.CFRelease(settings)


_CTL_KERN, _KERN_ARGMAX, _KERN_PROCARGS2 = 1, 8, 49


def _sysctl(mib, size):
    libc = ctypes.CDLL('/usr/lib/libc.dylib', use_errno=True)
    names = (ctypes.c_int * len(mib))(*mib)
    buffer = ctypes.create_string_buffer(size)
    length = ctypes.c_size_t(size)
    if libc.sysctl(names, len(mib), buffer, ctypes.byref(length), None, ctypes.c_size_t(0)) != 0:
        raise OSError(ctypes.get_errno(), 'sysctl')
    return buffer.raw[:length.value]


def exec_environment():
    """The environment as execve() passed it to this process, first value per name; None when unreadable.

    The kernel keeps the original strings: the executable path, NUL padding, argc arguments, the
    environment, an empty string, then strings of its own. Like `ps`, skip all NULs after the path,
    so an empty argv[0] would shift the arguments by one (no launcher of ours passes one).
    """
    try:
        argmax = int.from_bytes(_sysctl((_CTL_KERN, _KERN_ARGMAX), 4), sys.byteorder, signed=True)
        raw = _sysctl((_CTL_KERN, _KERN_PROCARGS2, os.getpid()), argmax)
    except (OSError, AttributeError, ValueError):
        return None
    if len(raw) < 4:
        return None
    argc = int.from_bytes(raw[:4], sys.byteorder, signed=True)
    parts = raw[4:].split(b'\0')
    index = 1
    while index < len(parts) and not parts[index]:
        index += 1
    index += argc
    if argc < 0 or index > len(parts):
        return None
    environment = {}
    for part in parts[index:]:
        if not part:
            break
        name, separator, value = part.partition(b'=')
        if separator:
            environment.setdefault(os.fsdecode(name), os.fsdecode(value))
    return environment
