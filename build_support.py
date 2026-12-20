"""Release metadata, program layout and POSIX directory guards shared by installer, plugins and tests."""
import compileall, os, re, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACKAGE, LAUNCHER = ROOT / 'agent_quota', ROOT / 'agent-quota'
_fields = re.findall(r'^version[ \t]*:(.*)$', (ROOT / 'plugin.yaml').read_text('utf-8'), re.M)
if len(_fields) != 1 or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', _fields[0].strip()): raise ValueError('Expected one version: X.Y.Z in plugin.yaml')
VERSION, _constants = _fields[0].strip(), {}
exec(compile((PACKAGE / 'constants.py').read_bytes(), str(PACKAGE / 'constants.py'), 'exec'), {}, _constants)
CODEX_SECONDS, CLAUDE_SECONDS, AUTH_SECONDS, AGY_SECONDS, QUERY_TIMEOUT, PACKAGE_VERSION = (
    _constants[k] for k in ('CODEX_SECONDS', 'CLAUDE_SECONDS', 'AUTH_SECONDS', 'AGY_SECONDS', 'QUERY_TIMEOUT', 'VERSION'))

PROGRAM = ('#!/usr/bin/python3 -I -X utf8\n'
           '# Agent Quota {version}: runs the program installed in {folder!r}. Keep that folder.\n'
           'import sys\nsys.path.insert(0, {folder!r})\nfrom agent_quota.cli import main\nsys.exit(main(sys.argv[1:]))\n')


def owned(info, mask=0o022): return info.st_uid == os.getuid() and not (info.st_mode & mask)

def copy_program(folder):
    folder = Path(folder)
    shutil.copytree(PACKAGE, folder / 'agent_quota', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.copy2(LAUNCHER, folder / 'agent-quota')
    for path in [folder, *folder.rglob('*')]: path.chmod(0o700 if path.is_dir() or path.name == 'agent-quota' else 0o600)
    prefix, sys.pycache_prefix = sys.pycache_prefix, None
    try:
        if not compileall.compile_dir(str(folder / 'agent_quota'), quiet=1): raise OSError('Could not compile the program / 程序编译失败')
    finally: sys.pycache_prefix = prefix
    return folder / 'agent-quota'

def update_examples(text):
    return re.sub(r'(\.local/share/agent-quota/(?:cli|<目标>|<target>)/)[0-9]+\.[0-9]+\.[0-9]+/', lambda m: m[1] + VERSION + '/', re.sub(r'`v[0-9]+\.[0-9]+\.[0-9]+` · ', f'`v{VERSION}` · ', text, count=1))

def _sub1(pat, repl, text, label, flags=0):
    updated, count = re.subn(pat, repl, text, count=1, flags=flags)
    if count != 1: raise ValueError(f'Expected one {label}')
    return updated

def update_plugin_manifest(text): return _sub1(r'("version"\s*:\s*")[^"]*(")', lambda m: m[1] + VERSION + m[2], text, '"version" in .claude-plugin/plugin.json')
def update_constants(text): return _sub1(r"^VERSION = '[^']*'$", f"VERSION = '{VERSION}'", text, "VERSION = '…' in agent_quota/constants.py", re.M)

if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--update-docs', action='store_true', required=True); p.parse_args()
    for pth, fn in ((ROOT / 'README.md', update_examples), (ROOT / 'README.en.md', update_examples),
                    (ROOT / '.claude-plugin' / 'plugin.json', update_plugin_manifest), (PACKAGE / 'constants.py', update_constants)):
        pth.write_text(fn(pth.read_text('utf-8')), 'utf-8')
