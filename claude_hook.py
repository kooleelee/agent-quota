"""Agent Quota · Claude Code /acc: answer the typed command in a hook, so no model call or token use."""
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sys

COMMANDS = ('agent-quota:acc', 'acc')
LANGUAGES = ('zh', 'en')
LAYOUTS = ('chat', 'monospace')


def load_runtime():
    # Run with python3 -I: load the exact sibling adapter by path, never an ambient module.
    path = Path(__file__).resolve().with_name('__init__.py')
    spec = spec_from_file_location('_agent_quota_runtime', path)
    if spec is None or spec.loader is None:
        raise OSError('Cannot load Agent Quota runtime')
    runtime = module_from_spec(spec)
    spec.loader.exec_module(runtime)
    return runtime


def parse(raw):
    """Optional zh|en and chat|monospace (or --layout X) in any order; None when invalid."""
    language = layout = None
    words = str(raw or '').lower().split()
    for index, word in enumerate(words):
        if word == '--layout':
            if index + 1 == len(words) or words[index + 1] not in LAYOUTS:
                return None
        elif word in LANGUAGES and language is None:
            language = word
        elif word in LAYOUTS and layout is None:
            layout = word
        else:
            return None
    return language, layout


def block(text):
    # The reason is shown to the user and is not added to Claude's context.
    return json.dumps({'decision': 'block', 'reason': text,
                       'hookSpecificOutput': {'hookEventName': 'UserPromptExpansion',
                                              'suppressOriginalPrompt': True}}, ensure_ascii=False)


def prebuild(event, data, runtime=None):
    """SessionStart: compile this version in the background, so the first /acc after an install or
    update does not wait. Prints nothing, since SessionStart output would reach Claude's context."""
    if isinstance(event, dict) and event.get('hook_event_name') == 'SessionStart' and data and os.path.isabs(data):
        (runtime or load_runtime()).prebuild(Path(data) / 'cache')


def answer(event, data, environ, runtime=None):
    """Return the hook's stdout, or '' to leave an unrelated command alone."""
    if not isinstance(event, dict) or event.get('hook_event_name') != 'UserPromptExpansion' \
            or event.get('command_name') not in COMMANDS:
        return ''
    runtime = runtime or load_runtime()
    parsed = parse(event.get('command_args'))
    lang = (parsed and parsed[0]) or runtime._language(None, environ)
    chinese = lang == 'zh'
    if parsed is None:
        return block('用法：/acc [zh|en] [chat|monospace]' if chinese else 'Usage: /acc [zh|en] [chat|monospace]')
    if not data or not os.path.isabs(data):
        return block('Agent Quota 缺少插件数据目录，请将 Claude Code 更新到 2.1.295 或更高版本。' if chinese
                     else 'Agent Quota has no plugin data directory. Update Claude Code to 2.1.295 or later.')
    # Terminals use one cell per character. The desktop and IDE views use proportional fonts.
    layout = parsed[1] or ('monospace' if environ.get('CLAUDE_CODE_ENTRYPOINT') == 'cli' else 'chat')
    report = runtime.run_cached(Path(data) / 'cache', [lang, '--layout', layout], chinese=chinese)
    return block(report or ('Agent Quota 没有返回结果。' if chinese else 'Agent Quota returned no output.'))


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = None
    # The hook passes ${CLAUDE_PLUGIN_DATA}; an empty expansion falls back to the variable itself.
    data = (sys.argv[1] if len(sys.argv) > 1 else '') or os.environ.get('CLAUDE_PLUGIN_DATA', '')
    if isinstance(event, dict) and event.get('hook_event_name') == 'SessionStart':
        try:
            prebuild(event, data)
        except Exception:
            pass  # A missed prebuild only means the first /acc compiles.
        return
    try:
        output = answer(event, data, os.environ)
    except Exception:
        # Still block: a failed hook must never hand /acc to the model.
        output = block('Agent Quota could not run. / Agent Quota 无法运行。')
    if output:
        print(output)


if __name__ == '__main__':
    main()
