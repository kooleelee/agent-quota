"""Swift build inputs shared by the installer, isolated Hermes plugin and tests."""
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
# Restrict the one supported unquoted manifest field before using it as a path or Swift literal.
MANIFEST = (ROOT/'plugin.yaml').read_bytes()
_fields = re.findall(r'^version[ \t]*:(.*)$', MANIFEST.decode('utf-8'), re.M)
if len(_fields) != 1 or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', _fields[0].strip()):
    raise ValueError('Expected one version: X.Y.Z in plugin.yaml')
VERSION = _fields[0].strip()

SWIFT = ROOT/'Sources'
COMMON = sorted((SWIFT/'Core').glob('*.swift')) + [SWIFT/'Format.swift']
SOURCES = COMMON + [SWIFT/'MCP.swift', SWIFT/'AgentQuota.swift']
# A first build also fills an empty Swift module cache: 2–3 minutes on a recent Mac, 10–20 seconds after.
# The Claude Code hook allows 300 seconds for a build and a query.
BUILD_TIMEOUT = 240
# The detached build right after an install or update, and an attended installer run.
PREBUILD_TIMEOUT = 600
CODEX_SECONDS = 20
CLAUDE_SECONDS = 20
AUTH_SECONDS = 4
AGY_SECONDS = 22
# Providers run in parallel. Leave time for child startup, shutdown and rendering.
QUERY_TIMEOUT = max(CODEX_SECONDS, CLAUDE_SECONDS + AUTH_SECONDS, AGY_SECONDS) + 4


def generate_version(directory):
    path = Path(directory)/'AgentQuotaVersion.swift'
    with path.open('x', encoding='utf-8') as f:
        f.write(f'enum AgentQuotaVersion {{ static let value = "{VERSION}" }}\n')
        f.write(f'''enum QueryBudget {{
    static let codex: Double = {CODEX_SECONDS}
    static let claude: Double = {CLAUDE_SECONDS}
    static let auth: Double = {AUTH_SECONDS}
    static let antigravity: Double = {AGY_SECONDS}
}}
''')
    return path


def module_cache(cache_root, *, create=False):
    modules = cache_root/'swift-modules'
    if create:
        try:
            modules.mkdir(mode=0o700)
        except FileExistsError:
            pass
    try:
        info = modules.lstat()
    except FileNotFoundError:
        if create:
            raise
        return None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError(f'Unsafe Swift module cache / 模块缓存不安全: {modules}')
    return modules


def compile_swift(target, cache_root, *, mode='cli', capture_output=False, timeout=BUILD_TIMEOUT):
    """Call only with a validated client directory or a private test directory."""
    if mode not in ('cli', 'fixtures', 'unit'):
        raise ValueError('Unknown Swift build mode')
    modules = module_cache(cache_root, create=True)
    sources = COMMON + [ROOT/'Tests'/'AgentQuotaTests.swift'] if mode == 'unit' else SOURCES
    flags = ['-D', 'QUOTA_FIXTURES'] if mode == 'fixtures' else []
    with tempfile.TemporaryDirectory(dir=target.parent) as stage:
        env = {'PATH':'/usr/bin:/bin', 'HOME':str(Path.home()), 'TMPDIR':stage,
               'CLANG_MODULE_CACHE_PATH':str(modules)}
        # One whole-module job: about twice as fast as per-file jobs for these few sources.
        subprocess.run(['/usr/bin/xcrun', 'swiftc', '-swift-version', '6', '-wmo', '-module-cache-path', modules,
                        *flags, *sources, generate_version(stage), '-o', target],
                       check=True, capture_output=capture_output, cwd=ROOT, env=env, timeout=timeout)
    target.chmod(0o700)


def update_examples(text):
    # Keep migration history unchanged; update the source marker and current paths only.
    text = re.sub(r'`v[0-9]+\.[0-9]+\.[0-9]+` · ', f'`v{VERSION}` · ', text, count=1)
    return re.sub(r'(\.local/share/agent-quota/(?:cli|<目标>|<target>)/)[0-9]+\.[0-9]+\.[0-9]+/agent-quota',
                  lambda m: m[1] + VERSION + '/agent-quota', text)


def update_plugin_manifest(text):
    # Claude Code offers updates only when this version changes; keep it equal to plugin.yaml.
    updated, count = re.subn(r'("version"\s*:\s*")[^"]*(")', lambda m: m[1] + VERSION + m[2], text, count=1)
    if count != 1:
        raise ValueError('Expected one "version" in .claude-plugin/plugin.json')
    return updated


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--update-docs', action='store_true', required=True)
    parser.parse_args()
    for name in ('README.md', 'README.en.md'):
        doc = ROOT/name
        doc.write_text(update_examples(doc.read_text(encoding='utf-8')), encoding='utf-8')
    manifest = ROOT/'.claude-plugin'/'plugin.json'
    manifest.write_text(update_plugin_manifest(manifest.read_text(encoding='utf-8')), encoding='utf-8')
