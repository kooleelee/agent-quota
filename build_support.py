"""Release metadata, the program layout and POSIX directory guards shared by the installer, plugins and tests."""
import compileall, os, re, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACKAGE, LAUNCHER = ROOT / 'agent_quota', ROOT / 'agent-quota'
MANIFEST = (ROOT / 'plugin.yaml').read_bytes()
_fields = re.findall(r'^version[ \t]*:(.*)$', MANIFEST.decode('utf-8'), re.M)
if len(_fields) != 1 or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', _fields[0].strip()): raise ValueError('Expected one version: X.Y.Z in plugin.yaml')
VERSION = _fields[0].strip()

_constants = {}
exec(compile((PACKAGE / 'constants.py').read_bytes(), str(PACKAGE / 'constants.py'), 'exec'), {}, _constants)
CODEX_SECONDS, CLAUDE_SECONDS, AUTH_SECONDS, AGY_SECONDS, QUERY_TIMEOUT = (_constants[k] for k in ('CODEX_SECONDS', 'CLAUDE_SECONDS', 'AUTH_SECONDS', 'AGY_SECONDS', 'QUERY_TIMEOUT'))
PACKAGE_VERSION = _constants['VERSION']

# The program for a fixed install folder: the installer writes it in place of an older Agent Quota program.
PROGRAM = '''#!/usr/bin/python3 -I -X utf8
"""Agent Quota {version}: runs the program installed in {folder}. Keep that folder."""
import sys
sys.path.insert(0, {folder!r})
from agent_quota.cli import main
sys.exit(main(sys.argv[1:]))
'''


def owned(info, mask=0o022): return info.st_uid == os.getuid() and not (info.st_mode & mask)


def copy_program(folder):
    """Copies the launcher and the package into the new folder `folder` and compiles the bytecode there."""
    folder = Path(folder)
    shutil.copytree(PACKAGE, folder / 'agent_quota', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.copy2(LAUNCHER, folder / 'agent-quota')
    for path in [folder, *folder.rglob('*')]: path.chmod(0o700 if path.is_dir() or path.name == 'agent-quota' else 0o600)
    # Next to the sources, where `python3 -I` looks: Apple's python3 otherwise honours PYTHONPYCACHEPREFIX.
    prefix, sys.pycache_prefix = sys.pycache_prefix, None
    try:
        if not compileall.compile_dir(str(folder / 'agent_quota'), quiet=1): raise OSError('Could not compile the program / 程序编译失败')
    finally: sys.pycache_prefix = prefix
    return folder / 'agent-quota'


def update_examples(text):
    text = re.sub(r'`v[0-9]+\.[0-9]+\.[0-9]+` · ', f'`v{VERSION}` · ', text, count=1)
    return re.sub(r'(\.local/share/agent-quota/(?:cli|<目标>|<target>)/)[0-9]+\.[0-9]+\.[0-9]+/', lambda m: m[1] + VERSION + '/', text)


def update_plugin_manifest(text):
    updated, count = re.subn(r'("version"\s*:\s*")[^"]*(")', lambda m: m[1] + VERSION + m[2], text, count=1)
    if count != 1: raise ValueError('Expected one "version" in .claude-plugin/plugin.json')
    return updated


def update_constants(text):
    updated, count = re.subn(r"^VERSION = '[^']*'$", f"VERSION = '{VERSION}'", text, count=1, flags=re.M)
    if count != 1: raise ValueError("Expected one VERSION = '…' in agent_quota/constants.py")
    return updated


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--update-docs', action='store_true', required=True); p.parse_args()
    for name in ('README.md', 'README.en.md'): (ROOT / name).write_text(update_examples((ROOT / name).read_text(encoding='utf-8')), encoding='utf-8')
    m = ROOT / '.claude-plugin' / 'plugin.json'; m.write_text(update_plugin_manifest(m.read_text(encoding='utf-8')), encoding='utf-8')
    c = PACKAGE / 'constants.py'; c.write_text(update_constants(c.read_text(encoding='utf-8')), encoding='utf-8')
