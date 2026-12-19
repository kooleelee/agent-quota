"""Agent Quota · Claude Code /acc: answer the typed command in a hook, so no model call or token use."""
from importlib.util import module_from_spec, spec_from_file_location
import json, os, sys
from pathlib import Path

COMMANDS, LANGUAGES, LAYOUTS = ('agent-quota:acc', 'acc'), ('zh', 'en'), ('chat', 'monospace')


def load_runtime():
    spec = spec_from_file_location('_agent_quota_runtime', Path(__file__).resolve().with_name('__init__.py'))
    if spec is None or spec.loader is None: raise OSError('Cannot load Agent Quota runtime')
    rt = module_from_spec(spec); spec.loader.exec_module(rt); return rt


def parse(raw):
    if raw is None: return None, None
    if not isinstance(raw, str): return None
    language = layout = None; words = raw.lower().split()
    for i, w in enumerate(words):
        if w == '--layout':
            if i + 1 == len(words) or words[i + 1] not in LAYOUTS: return None
        elif w in LANGUAGES and language is None: language = w
        elif w in LAYOUTS and layout is None: layout = w
        else: return None
    return language, layout


def block(text):
    return json.dumps({'decision': 'block', 'reason': text, 'hookSpecificOutput': {'hookEventName': 'UserPromptExpansion', 'suppressOriginalPrompt': True}}, ensure_ascii=False)


def prebuild(event, data, runtime=None):
    if isinstance(event, dict) and event.get('hook_event_name') == 'SessionStart' and data and os.path.isabs(data):
        (runtime or load_runtime()).prebuild(Path(data) / 'cache')


def answer(event, data, environ, runtime=None):
    if not isinstance(event, dict) or event.get('hook_event_name') != 'UserPromptExpansion' or event.get('command_name') not in COMMANDS: return ''
    rt = runtime or load_runtime(); parsed = parse(event.get('command_args'))
    lang = (parsed and parsed[0]) or rt._language(None, environ); zh = lang == 'zh'
    if parsed is None: return block('用法：/acc [zh|en] [chat|monospace]' if zh else 'Usage: /acc [zh|en] [chat|monospace]')
    if not data or not os.path.isabs(data):
        return block('Agent Quota 缺少插件数据目录，请将 Claude Code 更新到 2.1.295 或更高版本。' if zh else 'Agent Quota has no plugin data directory. Update Claude Code to 2.1.295 or later.')
    layout = parsed[1] or ('monospace' if environ.get('CLAUDE_CODE_ENTRYPOINT') == 'cli' else 'chat')
    report = rt.run_cached(Path(data) / 'cache', [lang, '--layout', layout], chinese=zh)
    return block(report or ('Agent Quota 没有返回结果。' if zh else 'Agent Quota returned no output.'))


def main():
    try: event = json.load(sys.stdin)
    except (ValueError, RecursionError): event = None
    data = (sys.argv[1] if len(sys.argv) > 1 else '') or os.environ.get('CLAUDE_PLUGIN_DATA', '')
    if isinstance(event, dict) and event.get('hook_event_name') == 'SessionStart':
        try: prebuild(event, data)
        except Exception: pass
        return
    try: output = answer(event, data, os.environ)
    except Exception: output = block('Agent Quota could not run. / Agent Quota 无法运行。')
    if output: print(output)


if __name__ == '__main__': main()
