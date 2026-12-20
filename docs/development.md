# 开发说明 · Development notes

面向修改 Agent Quota 的人和 coding agent。安装与更新见 [AGENTS.md](../AGENTS.md)，聊天布局的字符选择见 [layout.md](layout.md)。

For people and coding agents who change Agent Quota. Installation is in [AGENTS.md](../AGENTS.md), the chat layout characters in [layout.md](layout.md).

## 要点 / In short

- 从 3.0.0 起程序是 Python（`agent_quota/` + 启动器 `agent-quota`），不再在用户机器上编译。
- 2.x 的 Swift 源码冻结在 `Tests/reference/`，只作对比测试的参照，不再更新、不再发布。
- 启动 Python 一律带 `-I -X utf8`。
- 改动后跑 `/usr/bin/python3 -B -m unittest discover -v -s Tests`；改到解析或输出时再跑对比测试。

Since 3.0.0 the program is Python (`agent_quota/` plus the `agent-quota` launcher) and nothing is compiled
on the user's Mac. The 2.x Swift sources are frozen in `Tests/reference/` as the oracle for the parity tests;
they are not updated or shipped any more.

## Rules / 规则

1. **Python 3.9, standard library only.** `/usr/bin/python3` on macOS is 3.9 (Claude Code hook, MCP,
   CLI); Hermes runs its own 3.14. No f-string `=`, `match`, `X | Y` types or `zip(strict=)`. ctypes into
   system libraries is fine (ICU, CoreFoundation, CFNetwork, Core Text in tests).
2. **Always start Python with `-I -X utf8`** (launcher shebang, `install.command`, the hook command,
   the Hermes adapter, tests). See "Python interpreter pitfalls".
3. **Startup time matters.** `/usr/bin/python3` takes about 0.17 s to start and 0.3 s more for
   `subprocess`, `json` and `re` on an M1 Air. Import heavy modules lazily; never import `importlib.util`,
   `typing`, `tempfile` or `pathlib` on the query path. `constants.py` holds literals for this reason.
4. **Behaviour matches 2.x unless a change is deliberate.** The parity tests compare every report with
   the frozen Swift build. A deliberate difference (a bug fix) gets a line under "Differences from 2.x"
   and, if a parity scenario covers it, an explicit exception in `Tests/test_parity.py`.
5. **One module per provider** (`providers/codex.py`, `claude_code.py`, `antigravity.py`). Shared modules
   (`jsonvalue`, `models`, `text`, `tz`, `environment`, `process`, `report`, `mcp`) change only with a
   full parity run.
6. **Version.** Change `version` in `plugin.yaml`, then run `/usr/bin/python3 -B build_support.py --update-docs`;
   it updates the READMEs, `.claude-plugin/plugin.json` and `agent_quota/constants.py`.

## Layout / 结构

| Path | Role | 2.x Swift (in `Tests/reference/`) |
|---|---|---|
| `agent-quota` | Launcher: `agent-quota [zh\|en] [--layout chat\|monospace]`, `--mcp`, `--version` | – |
| `agent_quota/cli.py` | Arguments, concurrent query (threads), printed report | `AgentQuota.swift` |
| `agent_quota/mcp.py` | `--mcp`: stdio JSON-RPC, one query in flight | `MCP.swift` |
| `agent_quota/report.py` | Report text; layout characters: read `docs/layout.md` | `Format.swift` |
| `agent_quota/models.py` | Values, error kinds, failure classification, ISO 8601, countdowns | `Core/Models.swift` |
| `agent_quota/text.py` | Grapheme clusters through ICU, Foundation trimming sets | Swift `String` |
| `agent_quota/jsonvalue.py` | `json` with hooks: last-wins lookup, Int64, depth 64 | `JSONValue` |
| `agent_quota/tz.py` | `TimeZone` rules through ICU `ucal_*` and CoreFoundation | `TimeZone` |
| `agent_quota/environment.py` | CLI discovery, safe folders, child environment | `Core/CLIEnvironment.swift` |
| `agent_quota/macos.py` | Preferred languages, system proxy, launch environment (ctypes) | Foundation |
| `agent_quota/process.py` | One-shot runs, line sessions, termination guard, bounded buffers | `Core/ProcessRunner.swift` |
| `agent_quota/providers/*.py` | One module per provider | `Core/*Provider.swift` |
| `agent_quota/constants.py` | Version and query budgets | – |
| `__init__.py` | Hermes plugin: `/acc`, runs the program in a subprocess | – |
| `claude_hook.py`, `hooks/hooks.json` | Claude Code `UserPromptExpansion` hook | – |
| `install_agent_quota.py`, `install.command` | MCP / CLI install, `--update-binary` | – |
| `build_support.py` | Install copy, launcher template, version sync | – |

How the entry points run the program:

- **Hermes** and **Claude Code** start `[python, -I, -X utf8, -X pycache_prefix=<cache>/pycache, agent-quota, …]`
  from the plugin folder. Python is Hermes's own interpreter, or `/usr/bin/python3` for Claude Code. The cache is
  `<hermes home>/cache/agent-quota` or `${CLAUDE_PLUGIN_DATA}/cache`. When the cache folder is not private
  (owned by the user, not group- or world-writable, not a symlink) they use `-B` instead.
  After a successful run they delete 2.x Swift builds left in that folder (64-hex names, `swift-modules`).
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
| `test_core.py`, `test_core_properties.py` | Parsing, rendering, layout alignment (Core Text), randomized invariants |
| `test_runtime.py` | The program end to end on fake CLIs, process handling |
| `test_mcp.py` | MCP SDK client check, run by `test_runtime.py` when `AGENT_QUOTA_SDK_TEST=1` |
| `test_adapter.py`, `test_claude_hook.py` | Hermes adapter, Claude Code hook (also the exact `hooks.json` command under bare locales) |
| `test_install.py` | Installer, `--update-binary`, failure cleanup |
| `test_properties.py` | Randomized checks across adapter, hook, installer and program |
| `test_parity.py` | Python vs the frozen Swift build (opt-in, below) |

- `AGENT_QUOTA_TEST_PYTHON=<python>` runs the program tests under another interpreter, for example the one
  Hermes ships. A path with a space cannot be a shebang: link it first (`ln -s "<path>" /tmp/aq-py314`).
- `AGENT_QUOTA_PROP_SEED=<n>` replays a property run; each test derives its seed from it and its name.
- `AGENT_QUOTA_SDK_TEST=1` adds the MCP SDK client test (needs Python 3.10+ with `mcp`).

### Parity tests / 对比测试

```sh
AGENT_QUOTA_PARITY_TEST=1 AGENT_QUOTA_SWIFT_CACHE=/private/tmp/aq-parity-cache \
  /usr/bin/python3 -B -m unittest -v Tests/test_parity.py
```

They need Swift 6 (`xcrun swiftc`) and build two binaries from `Tests/reference/`: the program in fixture mode
(`-D QUOTA_FIXTURES`) and `Tests/parity_probe.swift`.

- `ProbeTests` runs `parity_probe.swift` and `parity_probe.py` on the corpora in `parity_corpus.py` (JSON,
  escaping, ISO 8601, classification, sanitizer, languages, titles, each provider's parser, reset texts
  under several `TZ`, proxy settings). Add a corpus item for every parser change.
- `ParityTests` runs both programs on scripted fake `codex`, `claude` and `agy` (`fake_cli.py`): every
  layout, error paths, environments, MCP sessions. It compares exit status, stdout, stderr and what each
  fake CLI saw (arguments, working folder, environment, stdin).
- Builds are cached in `$AGENT_QUOTA_SWIFT_CACHE/parity-<hash of the inputs>` under a file lock. The first
  build takes 2–3 minutes. Split a run with `-k` (`-k ProbeTests`, `-k ParityTests.test_codex`,
  `-k ParityTests.test_claude`) and run a few at once only after the cache exists.
- Pass the resolved cache path (`/private/tmp/…`, not `/tmp/…`): `swift-frontend` crashes when one module
  cache is reached through two spellings ("module '…' is defined in both …").
- `AGENT_QUOTA_PARITY_PYTHON` picks another interpreter for the Python side.
- Fixture mode is turned on only by the test launcher (`cli.main(args, fixtures=True)`): CLIs are looked up
  next to the launcher and temporary folders are allowed. No argument or variable turns it on in a real run.
- Reset times in a scenario must be relative to it (`later()`), with a 30-second margin.

When Python behaviour changes on purpose, the reference stays as it is: record the difference below and
make the parity test expect it.

## Foundation behaviour / Foundation 行为

2.x used Foundation; 3.0 reproduces what users saw. Probed with small Swift programs on macOS 27.
Keep these unless you mean to change the output.

- `NSHomeDirectory()` ignores `$HOME` (use `pwd`); `NSTemporaryDirectory()` ignores `$TMPDIR`
  (`os.confstr(65537)`, `_CS_DARWIN_USER_TEMP_DIR`).
- `URL.resolvingSymlinksInPath()` also strips `/private` when the path without it exists
  (`/private/var/folders/…` → `/var/folders/…`); `URL.standardized` keeps `//`;
  `NSString.appendingPathComponent` collapses `//`. See `environment.py`.
- Foundation starts children in their own process group but keeps the terminal. Python 3.11+ matches
  (`process_group=0`); 3.9 and 3.10 start a new session instead (no controlling terminal).
- `Process` launches `launchPath.standardizingPath`: `/private/var/x` runs as `/var/x` when that exists,
  which is what a child sees as `$0` (`process._launch_path`).
- `Date` stores seconds since 2001-01-01: every instant goes through `models.swift_date`, and countdowns
  subtract both sides from the reference date first. This changes the last bits of far dates.
- `TimeZone(identifier:)` accepts `GMT`/`UTC` offsets (`GMT+8`, `UTC-03:30`, at most 18 hours), then ICU
  canonical system IDs, case-sensitive (`Factory` yes, `Etc/Unknown` no, `UTC` becomes `GMT`).
  `TimeZone(abbreviation:)` uses CoreFoundation's abbreviation dictionary (`BST` is `Asia/Dhaka`), then the
  offset form. `TimeZone.current` tries `$TZ` as an abbreviation, then as an identifier, then
  `/etc/localtime` (a leading `:` is not understood). See `tz.py`.
- `Calendar(identifier: .gregorian)` is Julian before 1582-10-15 (only reached by reset texts naming a far year).
- `Double(String)` is `strtod` (hex floats, `inf`, `nan`; leading spaces rejected): `claude_code.swift_double`.
- Invalid UTF-8 becomes U+FFFD per sequence, as `errors='replace'` does.
- Swift `String`: `==`, `Set` and `Dictionary` use canonical equivalence (`text.canonical`), `<` compares
  NFC scalars, `count` and `prefix` count grapheme clusters (ICU), `trimmingCharacters` works on scalars
  with Foundation's sets (Python's `strip()` also trims U+001C–U+001F).
- `Double.rounded()` rounds half away from zero (`models.rounded`; Python's `round()` rounds half to even).
- `range(of:options:.regularExpression)` anchors `$` at the very end (use `re.fullmatch`).
- `Locale.preferredLanguages` is `CFLocaleCopyPreferredLanguages` (`macos.py`).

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

## Differences from 2.x / 与 2.x 的差异

Fixed in 3.0:

- A child that closed stdout and stderr but kept running was never stopped: 2.x disabled the timeout once
  output ended and then waited for the exit forever. `process.run_one_shot` now waits for the exit only until
  the deadline and then stops the child (`ProcessTests` in `test_runtime.py`).
- The 2.x hook and `install.command` started Python without `-X utf8` (see above).
- Where 2.x trapped, 3.0 keeps going: duplicate or canonically equal Codex `rateLimitsByLimitId` keys (the
  last one wins); 19 or more digits after the colon in a Claude `/usage` line (the line is unreadable).
- Claude Code `decode_last_json` no longer stops before scanning inline object spans when a prioritizing
  model-call object is prefixed with non-JSON noise and followed by a clean JSON line.
- Claude Code reset parsing now resolves non-60-minute DST fall-backs (such as 30 minutes in
  `Australia/Lord_Howe`) and uses the exact `zone.offset(now)` on multi-transition spans (such as
  `Africa/Casablanca` Ramadan transitions).
- `report.group_titles` keeps Prepend-character titles (such as `U+0600`) idempotent under `QuotaGroup`
  sanitization, MCP `tools/call` rejects invalid shadowed duplicate `layout` arguments immediately,
  Node version sorting uses a strict total natural-order key without comparison cycles, and
  `process.run_line_session` classifies drained `stderr` on `EPIPE` instead of discarding it as a generic
  process failure.

Accepted:

- Swift's `hasPrefix` and `contains` compare grapheme clusters, Python's compare code points (only
  matters for paths or CLI messages with combining marks).
- NFC and the letter test for Claude window names use Python's `unicodedata` (Unicode 13.0 in 3.9);
  Swift used newer tables. Grapheme clusters go through ICU in both.
- `TimeZone(identifier: "GMT+12:60")`: Swift accepted minutes above 59, 3.0 does not.
- 2.x `JSONValue` accepted an unterminated top-level string containing an escape (`"a\"b`); no caller
  could reach it, since every caller expects an object.

## Working in parallel / 并行开发

- Never switch branches in the main checkout if a client reads it live (a local Claude Code marketplace
  does). Use a worktree: `git worktree add -b <topic> ~/agent-quota-<topic> main`.
- `main` holds releases only: every push to it reaches Hermes users who installed from Git.
  Work on a branch, wait for CI, then fast-forward `main`.
