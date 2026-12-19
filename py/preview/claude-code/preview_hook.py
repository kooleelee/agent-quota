"""Agent Quota · Claude Code /accpy: the Python port answers in a hook, next to the shipping /acc.

Local preview for branch rewrite/python (py/README.md, "Preview"). It reuses the shipping hook
(claude_hook.py) for arguments, language, layout and the blocked-prompt reply, and replaces only the
step that runs the compiled Swift binary (run_cached) with py/agent-quota.
"""
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]  # py/preview/claude-code/preview_hook.py
PORT = ROOT/'py'/'agent-quota'
COMMANDS = ('agent-quota-py:accpy', 'accpy')
TIMEOUT = 60
# The variables run_cached passes to the Swift binary.
ALLOWED = {'HOME', 'USER', 'LOGNAME', 'TMPDIR', 'LANG', 'LC_ALL', 'LC_MESSAGES', 'LANGUAGE', 'LC_CTYPE',
           'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'PATH',
           'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY'}


def load(name, path):
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise OSError(f'Cannot load {path}')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_port(cache, args, *, chinese, build_timeout=None):
    """run_cached without the build: run the Python port with the same environment, folder and errors."""
    env = {key: value for key, value in os.environ.items() if key.upper() in ALLOWED}
    try:
        return subprocess.run([str(PORT), *args], env=env, cwd=ROOT, capture_output=True, text=True,
                              timeout=TIMEOUT, check=True).stdout.strip()
    except subprocess.TimeoutExpired:
        return 'Agent Quota 超时，请稍后重试。' if chinese else 'Agent Quota timed out. Try again later.'
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        detail = (getattr(error, 'stderr', None) or str(error)).strip()[-300:]
        return ('Agent Quota Python 预览无法运行：' if chinese else 'The Agent Quota Python preview could not run: ') + detail


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = None
    data = (sys.argv[1] if len(sys.argv) > 1 else '') or os.environ.get('CLAUDE_PLUGIN_DATA', '')
    try:
        hook = load('_agent_quota_hook', ROOT/'claude_hook.py')
        hook.COMMANDS = COMMANDS
        runtime = hook.load_runtime()
        runtime.run_cached = run_port
        output = hook.answer(event, data, os.environ, runtime=runtime)
    except Exception as error:
        # Still block: a failed hook must never hand the command to the model.
        output = json.dumps({'decision': 'block', 'reason': f'Agent Quota Python preview failed: {error!r}',
                             'hookSpecificOutput': {'hookEventName': 'UserPromptExpansion',
                                                    'suppressOriginalPrompt': True}}, ensure_ascii=False)
    if output:
        print(output)


if __name__ == '__main__':
    main()
