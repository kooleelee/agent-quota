"""Swift build inputs and POSIX directory guards shared by the installer, plugins and tests."""
import os, re, stat, subprocess, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANIFEST = (ROOT / 'plugin.yaml').read_bytes()
_fields = re.findall(r'^version[ \t]*:(.*)$', MANIFEST.decode('utf-8'), re.M)
if len(_fields) != 1 or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', _fields[0].strip()): raise ValueError('Expected one version: X.Y.Z in plugin.yaml')
VERSION = _fields[0].strip()

SWIFT = ROOT / 'Sources'
COMMON = sorted((SWIFT / 'Core').glob('*.swift')) + [SWIFT / 'Format.swift']
SOURCES = COMMON + [SWIFT / 'MCP.swift', SWIFT / 'AgentQuota.swift']
BUILD_TIMEOUT, PREBUILD_TIMEOUT = 240, 600
CODEX_SECONDS, CLAUDE_SECONDS, AUTH_SECONDS = 20, 20, 4
AGY_SECONDS = 22
QUERY_TIMEOUT = max(CODEX_SECONDS, CLAUDE_SECONDS + AUTH_SECONDS, AGY_SECONDS) + 4


def owned(info, mask=0o022): return info.st_uid == os.getuid() and not (info.st_mode & mask)


def generate_version(directory):
    path = Path(directory) / 'AgentQuotaVersion.swift'
    with path.open('x', encoding='utf-8') as f:
        f.write(f'enum AgentQuotaVersion {{ static let value = "{VERSION}" }}\n'
                f'enum QueryBudget {{ static let codex: Double = {CODEX_SECONDS}; static let claude: Double = {CLAUDE_SECONDS}; static let auth: Double = {AUTH_SECONDS}; static let antigravity: Double = {AGY_SECONDS} }}\n')
    return path


def module_cache(cache_root, *, create=False):
    modules = cache_root / 'swift-modules'
    if create:
        try: modules.mkdir(mode=0o700)
        except FileExistsError: pass
    try: info = modules.lstat()
    except FileNotFoundError:
        if create: raise
        return None
    if not stat.S_ISDIR(info.st_mode) or not owned(info, 0o077): raise OSError(f'Unsafe Swift module cache / 模块缓存不安全: {modules}')
    return modules


def compile_swift(target, cache_root, *, mode='cli', capture_output=False, timeout=BUILD_TIMEOUT):
    if mode not in ('cli', 'fixtures', 'unit'): raise ValueError('Unknown Swift build mode')
    modules, sources, flags = module_cache(cache_root, create=True), (COMMON + [ROOT / 'Tests' / 'AgentQuotaTests.swift'] if mode == 'unit' else SOURCES), (['-D', 'QUOTA_FIXTURES'] if mode == 'fixtures' else [])
    with tempfile.TemporaryDirectory(dir=target.parent) as stage:
        env = {'PATH': '/usr/bin:/bin', 'HOME': str(Path.home()), 'TMPDIR': stage, 'CLANG_MODULE_CACHE_PATH': str(modules)}
        subprocess.run(['/usr/bin/xcrun', 'swiftc', '-swift-version', '6', '-O', '-wmo', '-module-cache-path', modules, *flags, *sources, generate_version(stage), '-o', target], check=True, capture_output=capture_output, cwd=ROOT, env=env, timeout=timeout)
    target.chmod(0o700)


def update_examples(text):
    text = re.sub(r'`v[0-9]+\.[0-9]+\.[0-9]+` · ', f'`v{VERSION}` · ', text, count=1)
    return re.sub(r'(\.local/share/agent-quota/(?:cli|<目标>|<target>)/)[0-9]+\.[0-9]+\.[0-9]+/agent-quota', lambda m: m[1] + VERSION + '/agent-quota', text)


def update_plugin_manifest(text):
    updated, count = re.subn(r'("version"\s*:\s*")[^"]*(")', lambda m: m[1] + VERSION + m[2], text, count=1)
    if count != 1: raise ValueError('Expected one "version" in .claude-plugin/plugin.json')
    return updated


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--update-docs', action='store_true', required=True); p.parse_args()
    for name in ('README.md', 'README.en.md'): (ROOT / name).write_text(update_examples((ROOT / name).read_text(encoding='utf-8')), encoding='utf-8')
    m = ROOT / '.claude-plugin' / 'plugin.json'; m.write_text(update_plugin_manifest(m.read_text(encoding='utf-8')), encoding='utf-8')
