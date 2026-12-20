# 开发说明 · Development notes

面向修改 Agent Quota 的人和 coding agent。安装与更新见 [AGENTS.md](../AGENTS.md)，聊天布局的字符选择见 [layout.md](layout.md)。

For people and coding agents who change Agent Quota. Installation is in [AGENTS.md](../AGENTS.md), the chat layout characters in [layout.md](layout.md).

## 要点 / In short

- 程序是纯 Python（`agent_quota/` + 启动器 `agent-quota`），不再在用户机器上编译。
- 启动 Python 一律带 `-I -X utf8`。
- 改动后跑 `/usr/bin/python3 -B -m unittest discover -v -s Tests`。

Agent Quota is pure Python (`agent_quota/` plus the `agent-quota` launcher) and nothing is compiled on
the user's Mac. Always run `/usr/bin/python3 -B -m unittest discover -v -s Tests` after changes.

## Rules / 规则

1. **Python 3.9, standard library only.** `/usr/bin/python3` on macOS is 3.9 (Claude Code hook, MCP,
   CLI); Hermes runs its own 3.14. No Python 3.10+ syntax (`match`, `X | Y` types, `zip(strict=)`). ctypes into
   system libraries is fine (ICU, CoreFoundation, CFNetwork, Core Text in tests).
2. **Always start Python with `-I -X utf8`** (launcher shebang, `install.command`, the hook command,
   the Hermes adapter, tests). See "Python interpreter pitfalls".
3. **Startup time matters.** `/usr/bin/python3` takes about 0.17–0.23 s to start and 0.3 s more for
   `subprocess`, `json` and `re`. Import heavy modules lazily; never import `importlib.util`, `typing`,
   `tempfile` or `pathlib` on the query path. `constants.py` holds literals for this reason.
4. **One module per provider** (`providers/codex.py`, `claude_code.py`, `antigravity.py`).
5. **Version.** Change `version` in `plugin.yaml`, then run `/usr/bin/python3 -B build_support.py --update-docs`;
   it updates the READMEs, `.claude-plugin/plugin.json` and `agent_quota/constants.py`.

## Layout / 结构

| Path | Role |
|---|---|
| `agent-quota` | Launcher: `agent-quota [zh\|en] [--layout chat\|monospace]`, `--mcp`, `--version` |
| `agent_quota/cli.py` | Arguments, concurrent query (threads), printed report |
| `agent_quota/mcp.py` | `--mcp`: stdio JSON-RPC (`acc_usage`, no arguments), one query in flight |
| `agent_quota/report.py` | Report text; layout characters: read `docs/layout.md` |
| `agent_quota/models.py` | Values, error kinds, failure classification, ISO 8601, countdowns |
| `agent_quota/text.py` | Grapheme clusters through ICU, trimming sets, sanitizer |
| `agent_quota/jsonvalue.py` | `json` with hooks: last-wins lookup, Int64, depth 64 |
| `agent_quota/tz.py` | `TimeZone` rules through ICU `ucal_*`, CoreFoundation, and live `/etc/localtime` tracking |
| `agent_quota/environment.py` | CLI discovery, safe folders, whitelisted child environment, TTL-cached tool dirs |
| `agent_quota/macos.py` | Preferred languages, system proxy, launch environment (ctypes, thread-safe) |
| `agent_quota/process.py` | One-shot runs, line sessions, termination guard, bounded buffers |
| `agent_quota/providers/*.py` | One module per provider |
| `agent_quota/constants.py` | Version and query budgets |
| `__init__.py` | Hermes plugin: `/acc` (no arguments), runs the program in an isolated subprocess |
| `claude_hook.py`, `hooks/hooks.json` | Claude Code `UserPromptExpansion` hook: `/acc` (no arguments), single-process execution |
| `install_agent_quota.py`, `install.command` | MCP / CLI install, `--update-binary` |
| `build_support.py` | Install copy, launcher template, version sync |

How the entry points run the program:

- **Hermes** (long-lived gateway process) starts
  `[python, -I, -X utf8, -X pycache_prefix=<cache>/pycache, agent-quota, <lang>]` in a child process
  using Hermes's own Python, isolating environment, ctypes, and timeout teardown from the gateway.
  The cache is `<hermes home>/cache/agent-quota`; when not private, it passes `-B` instead.
- **Claude Code** (`hooks/hooks.json`) starts `/usr/bin/python3 -I -B -X utf8 claude_hook.py "${CLAUDE_PLUGIN_DATA}"`
  and runs `agent_quota` **in the same process** (no second Python launch). After verifying `${CLAUDE_PLUGIN_DATA}/cache/pycache`
  is private (owned by the user, not group- or world-writable, not a symlink), it sets `sys.pycache_prefix`
  and enables bytecode caching dynamically before importing `agent_quota`; otherwise it keeps `-B`.
- After a successful run both plugins delete legacy 2.x Swift builds left in the cache folder (64-hex names, `swift-modules`).
- **MCP / CLI**: `install.command --target <t>` copies the launcher and package to
  `~/.local/share/agent-quota/<t>/<version>/` with precompiled bytecode (staged, then renamed into place).
  `--update-binary <program>` replaces an older Agent Quota program with a small launcher pointing at
  `~/.local/share/agent-quota/cli/<version>/`, keeping `<program>.v<old version>`.

## Tests / 测试

```sh
/usr/bin/python3 -B -m unittest discover -v -s Tests
```

| File | Covers |
|---|---|
| `test_core.py`, `test_core_properties.py` | Parsing, rendering, edge cases, live timezone/TTL refresh, layout alignment (Core Text), randomized invariants |
| `test_runtime.py` | The program end to end on fake CLIs, process handling |
| `test_mcp.py` | MCP SDK client check, run by `test_runtime.py` when `AGENT_QUOTA_SDK_TEST=1` |
| `test_adapter.py`, `test_claude_hook.py` | Hermes adapter, single-process Claude Code hook (also the exact `hooks.json` command under bare locales) |
| `test_install.py` | Installer, `--update-binary`, failure cleanup |
| `test_properties.py` | Randomized checks across adapter, hook, installer and program |

- `AGENT_QUOTA_TEST_PYTHON=<python>` runs the program tests under another interpreter, for example the one
  Hermes ships. A path with a space cannot be a shebang: link it first (`ln -s "<path>" /tmp/aq-py314`).
- `AGENT_QUOTA_PROP_SEED=<n>` replays a property run; each test derives its seed from it and its name.
- `AGENT_QUOTA_SDK_TEST=1` adds the MCP SDK client test (needs Python 3.10+ with `mcp`; CI runs it automatically under Python 3.12).
- Fixture mode is turned on only by the test launcher (`cli.main(args, fixtures=True)`): CLIs are looked up
  next to the launcher and temporary folders are allowed. No argument or variable turns it on in a real run.

## macOS & system library notes / macOS 与系统库说明

- Home and temporary directories use `pwd` and `os.confstr(65537)` (`_CS_DARWIN_USER_TEMP_DIR`) rather
  than trusting `$HOME` or `$TMPDIR`.
- `resolve_symlinks` strips `/private` when the path without it exists (`/private/var/folders/…` → `/var/folders/…`);
  `process._run_core` does the same for `executable` (`$0`).
- Child processes start in their own process group on Python 3.11+ (`process_group=0`); Python 3.9/3.10
  use `start_new_session=True`.
- `tz.py` supports `GMT`/`UTC` offsets (up to 18 hours), ICU canonical system IDs (`Factory` yes, `Etc/Unknown` no),
  and CoreFoundation timezone abbreviations (`BST` → `Asia/Dhaka`). `tz.current()` checks `$TZ`, then reads
  `/etc/localtime` on each call so long-lived MCP servers follow macOS timezone changes.
- `environment.provider_environment()` caches checked `trusted_tool_paths()` with a 60 s TTL (`TRUSTED_CACHE_TTL`)
  so long-lived MCP servers pick up newly installed tool directories.
- `text.py` uses ICU (`libicucore.dylib`) for grapheme clusters and `WHITESPACES_AND_NEWLINES` (excluding U+001C–U+001F).
- `models.rounded` rounds half away from zero (matching user-facing percentages; Python's `round()` rounds half to even).
- `macos.py` calls CoreFoundation (`CFLocaleCopyPreferredLanguages`, `CFTimeZoneCopyAbbreviationDictionary`),
  CFNetwork (`CFNetworkCopySystemProxySettings`), and `sysctl` (`KERN_PROCARGS2`) with thread-safe lazy initialization.

## Python interpreter pitfalls / Python 解释器的坑

- **`-X utf8` is required.** Without it, Python 3.9 stops before running any code when `LANG`, `LC_ALL` or
  `LC_CTYPE` names a locale without a codeset, such as `LANG=en_US` or `LANG=zh_CN`:
  `Fatal Python error: config_get_locale_encoding: … nl_langinfo(CODESET) failed`.
  不带 `-X utf8` 时，`LANG=zh_CN` 这类不带编码的设置会让 Python 3.9 直接启动失败。
  `test_claude_hook.py` and `test_install.py` start the real commands under such locales.
- **`-I`** keeps `PYTHON*` variables, the user site folder and the current folder out of the program.
  With `-I`, `/usr/bin/python3` writes bytecode next to the sources instead of
  `~/Library/Caches/com.apple.python`; the entry points therefore pass `-X pycache_prefix=` or `-B`.
- **Locale coercion (PEP 538).** With `LC_ALL` unset or empty and the C locale, Python sets
  `LC_CTYPE=C.UTF-8` in its own environment before our code runs, and `-I` ignores `PYTHONCOERCECLOCALE`.
  `environment.source_environment()` puts back the `LC_CTYPE` the process was started with
  (`macos.exec_environment()`, as `ps -E` reads it). Read the process environment only through
  `source_environment()`, never `os.environ`.
- `/usr/bin/python3` is an `xcrun` shim and the Command Line Tools `python3` another stub: they add
  `SDKROOT`, `CPATH`, `LIBRARY_PATH`, `MANPATH`, `__PYVENV_LAUNCHER__` and `__CF_USER_TEXT_ENCODING`.
  The CLI environment is a whitelist, so none of them reach a CLI; keep it that way.

## Working in parallel / 并行开发

- Never switch branches in the main checkout if a client reads it live (a local Claude Code marketplace
  does). Use a worktree: `git worktree add -b <topic> ~/agent-quota-<topic> main`.
- `main` holds releases only: every push to it reaches Hermes users who installed from Git.
  Work on a branch, wait for CI, then fast-forward `main`.
