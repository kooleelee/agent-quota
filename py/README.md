# Agent Quota · Python port / Python 移植

> Branch `rewrite/python` only. Nothing here ships to users until the cutover below.
> 只在 `rewrite/python` 分支；切换之前，这里的任何内容都不会发给用户。

Goal: replace the Swift build (2–3 minutes the first time, after every Command Line Tools update) with
Python that runs at once. The port must print **byte-for-byte the same report** as the Swift version
until the cutover; `Tests/test_parity.py` enforces that.

目标：用无需编译的 Python 取代 Swift 构建（首次 2–3 分钟，每次更新 Command Line Tools 后还要重来）。
切换之前，Python 版输出必须与 Swift 版**逐字节相同**，由 `Tests/test_parity.py` 检查。

## Rules / 规则

1. **Python 3.9, standard library only.** `/usr/bin/python3` on macOS is 3.9 (Claude Code hook, MCP);
   Hermes runs 3.14. No f-string `=`, `match`, `X | Y` types or `zip(strict=)`. ctypes into system
   libraries is allowed (ICU, CoreFoundation, CFNetwork), because the Swift version uses the same ones.
2. **Parity first.** Port behaviour, not intent. When Swift does something odd, copy it and note it in
   "Foundation behaviour" below; a fix belongs in Swift on `main` first, then gets ported.
3. **Never touch the Swift code or the shipping Python on this branch** (`Sources/`, `__init__.py`,
   `claude_hook.py`, `install_agent_quota.py`, `build_support.py`, `hooks/`, …). They change only on
   `main`, and reach this branch by merging `main`. New files go in `py/` and `Tests/` (new test files only).
4. **Startup time matters.** CLT Python 3.9 takes about 0.17 s to start and 0.3 s more for `subprocess`,
   `json` and `re` on an M1 Air. Import heavy modules lazily; never import `importlib.util`, `typing`,
   `tempfile` or `pathlib` on the query path (`constants.py` reads `build_support.py` as text for this reason).
5. **One module per provider** (`providers/codex.py`, `claude_code.py`, `antigravity.py`), so agents can
   work in parallel without touching the same file. Shared modules (`jsonvalue`, `models`, `text`, `tz`,
   `environment`, `process`, `report`, `mcp`) change only with a parity run of everything.

## Layout / 结构

| Python | Swift | Notes |
|---|---|---|
| `agent-quota` | – | Launcher: `py/agent-quota [zh\|en] [--layout chat\|monospace]` |
| `agent_quota/cli.py` | `AgentQuota.swift` | Arguments, concurrent query (threads), printed report |
| `agent_quota/mcp.py` | `MCP.swift` | `--mcp`: stdio JSON-RPC, one query in flight, byte templates |
| `agent_quota/report.py` | `Format.swift`, `renderReport`, `ProviderErrorKind.message` | Layout characters: read `docs/layout.md` |
| `agent_quota/models.py` | `Models.swift` | Values, error kinds, `classifyBytes`, ISO 8601, civil dates, countdowns |
| `agent_quota/text.py` | `Sanitizer`, Swift `String` | Grapheme clusters through ICU, Foundation trimming sets |
| `agent_quota/jsonvalue.py` | `JSONValue` (`Models.swift`) | `json` with hooks: pairs with last-wins lookup, Int64, depth 64 |
| `agent_quota/tz.py` | `TimeZone` | Identifier, abbreviation and `TimeZone.current` rules through ICU `ucal_*` and CF |
| `agent_quota/environment.py` | `CLIEnvironment.swift` | CLI discovery, safe directories, child environment |
| `agent_quota/macos.py` | CoreFoundation / CFNetwork | Preferred languages and system proxy through ctypes |
| `agent_quota/process.py` | `ProcessRunner.swift` | `runOneShot`, line sessions, termination guard, bounded buffers |
| `agent_quota/providers/*.py` | `*Provider.swift`, `ProviderRegistry` (`Models.swift`) | One module per provider |
| `agent_quota/constants.py` | `build_support.py` | Version and query budgets, read from the repository files |
| `preview/claude-code/` | `claude_hook.py`, `hooks/` | Local `/accpy` preview plugin for Claude Code (see "Preview") |
| `SYNCED_FROM` | – | Last `main` commit whose `Sources/` the port matches |

## Status / 进度

| Part | State | Owner / notes |
|---|---|---|
| Report layout, languages, arguments | Ported, parity-tested | |
| Models, sanitizer, failure classification, ISO 8601 | Ported, parity-tested | |
| `JSONValue` decoding and escaping | Ported, parity-tested | |
| CLI discovery, child environment, system proxy | Ported, parity-tested | |
| `ProcessRunner` (one-shot and line sessions) | Ported, parity-tested through the providers | |
| Codex (`app-server` JSON-RPC) | Ported, parity-tested | |
| Claude Code (`/usage`, reset texts, time zones, pause after a model call, legacy Node shim) | Ported, parity-tested | |
| Antigravity | Ported, parity-tested | |
| MCP server (`--mcp`) | Ported, parity-tested | |
| Hermes / Claude Code / installer switch | Not started | See "Cutover" |

Claim a row before starting (write your name or branch in "Owner / notes" and commit), so two agents
never port the same file. 开工前先在表里认领，避免两个 agent 改同一个文件。

## Speed / 速度

Measured on 2026-12-18 on an M1 MacBook Air (8 GB): median of 7 runs, the Swift fixtures build and
the port side by side, next to a fake `codex` that answers at once (a real `codex app-server` adds about 2 s
to every row).

| | Start (`--version`) | Query, fake codex | Before the first query |
|---|---|---|---|
| Swift | 0.04 s | 0.53 s | Build: 150–180 s with a cold module cache, about 13 s warm |
| Python 3.9 (Command Line Tools) | 0.42 s | 0.76 s | Nothing |
| Python 3.14 (shipped with Hermes) | 0.12 s | 0.42 s | Nothing |

With the real CLIs (2026-12-19, v2.7.0, median of 3) a query takes 7.7 s in Swift and 7.9 s in Python 3.9:
the CLIs dominate, the port adds about a quarter of a second.

Most of the 3.9 start is imports (`python3 -X importtime`): `threading` with `functools` and
`collections` about 0.1 s, `re` about 0.07 s, `ctypes` 0.02 s. `--version` and `--help` need none of them.

## Working in parallel / 并行开发

- Never switch branches in `~/agent-quota` (the main checkout): the user's Claude Code plugin reads it live.
  Use your own worktree: `git worktree add ~/agent-quota-py rewrite/python` (this one), or
  `git worktree add -b rewrite/python-<topic> ~/agent-quota-<topic> rewrite/python` for a separate task,
  then merge it back into `rewrite/python`.
- `main` ships to users and is changed only there. Its changes come here by merge:

  ```sh
  git -C ~/agent-quota-py merge main      # in the rewrite worktree
  AGENT_QUOTA_SWIFT_CACHE=~/.cache/agent-quota-parity /usr/bin/python3 -B -m unittest discover -v -s Tests -p test_parity.py
  ```

  `SyncTests.test_every_swift_change_is_ported` then lists the `Sources/` commits not ported yet.
  Port them, make the parity test pass, and set `py/SYNCED_FROM` to the newest of them in the same commit.
- A merge conflict can only come from `main` changing a file that this branch also changed. This branch
  adds files and changes none of `main`'s, so merges stay clean; keep it that way.
- Push `rewrite/python` only when the user agrees: every push runs CI on GitHub.

## Parity tests / 对比测试

`Tests/test_parity.py` builds the Swift fixtures binary (`-D QUOTA_FIXTURES`) and runs it and the Python
port on the same fake CLIs, comparing exit status, stdout, stderr and what each fake CLI saw
(arguments, working folder, environment as recorded by `sh`, and what it read on stdin).

- `ProbeTests` builds `Tests/parity_probe.swift` with the Swift sources and runs it and
  `Tests/parity_probe.py` on the corpora in `Tests/parity_corpus.py` (JSON, escaping, ISO 8601,
  classification, sanitizer, languages, titles, each provider's parser, reset texts under several `TZ`,
  proxy settings). Add a corpus item for every parser change.
- `ParityTests` runs both builds end to end on scripted fake `codex`, `claude` and `agy` (`fake_cli.py`):
  every layout, error paths, environments, MCP sessions.
- `PythonRuntimeTests` reruns `Tests/test_runtime.py` against the port. `SyncTests` checks `SYNCED_FROM`.
- Builds are cached in `$AGENT_QUOTA_SWIFT_CACHE/parity-<hash of the inputs>` under a file lock, so
  several test processes share one build. Split a run with `-k` (for example `-k ProbeTests`,
  `-k ParityTests.test_codex`, `-k ParityTests.test_claude`) and run a few at once; don't start many
  processes before the cache exists, each would build both binaries.

- Fixture mode is turned on only by the test launcher, which calls `cli.main(args, fixtures=True)`:
  CLIs are looked up next to the launcher and temporary folders are allowed, like the Swift build.
  No argument or variable can turn it on in a real run.
- Set `AGENT_QUOTA_SWIFT_CACHE` to a private folder to keep the Swift module cache between runs
  (the first build takes 2–3 minutes, later ones seconds). `AGENT_QUOTA_PARITY_PYTHON` picks another
  interpreter, e.g. the one Hermes ships.
- The test resolves the cache path (`/tmp/x` becomes `/private/tmp/x`). When you build by hand with the
  same cache, pass the resolved path: `swift-frontend` crashes when one module cache is reached through
  two spellings ("module '…' is defined in both …").
- Add a scenario for every behaviour you port, including error paths. Reset times must be relative
  to the scenario (`later()`), with a 30-second margin.

## Preview in Hermes and Claude Code / 在 Hermes 和 Claude Code 里预览

`/accpy` runs the port from this worktree next to the shipping `/acc`, which stays untouched. Nothing is
pushed or merged. Change the user's clients only with their consent. The preview runs whatever this
worktree holds, uncommitted edits included.
在客户端里用 `/accpy` 预览 Python 版，`/acc` 不变；改用户的客户端配置前先征得同意。

- **Hermes**, an exec quick command next to `/acc` (the desktop and iPhone apps read it at once;
  WhatsApp and Telegram may need a gateway restart, which only the user does):

  ```sh
  hermes config set quick_commands.accpy.type exec
  hermes config set quick_commands.accpy.command "$HOME/agent-quota-py/py/agent-quota \"\$('/Applications/Hermes Agent.app/Contents/Resources/agent-payload/bin/hermes' config get display.language 2>/dev/null || true)\""
  hermes config set quick_commands.accpy.description "Agent Quota · Python 预览 / Python port preview"
  ```

- **Claude Code**, a user-scope plugin read in place from `preview/claude-code/` (new sessions only).
  `preview_hook.py` reuses `claude_hook.py` and replaces only `run_cached` with `py/agent-quota`:

  ```sh
  claude plugin marketplace add ~/agent-quota-py/py/preview/claude-code
  claude plugin install agent-quota-py@agent-quota-preview
  ```

  Zero-token check: `claude -p --strict-mcp-config --max-turns 1 --output-format json "/accpy" < /dev/null`
  must report `num_turns` 0 and `total_cost_usd` 0.
- **Remove**:

  ```sh
  hermes config unset quick_commands.accpy
  claude plugin uninstall agent-quota-py@agent-quota-preview
  claude plugin marketplace remove agent-quota-preview
  ```

## Foundation behaviour / Foundation 行为

Probed with small Swift programs on macOS 27 (Swift 6, Command Line Tools). Copy these; don't "fix" them.

- `NSHomeDirectory()` ignores `$HOME` (use `pwd`); `NSTemporaryDirectory()` ignores `$TMPDIR`
  (`os.confstr(65537)`, `_CS_DARWIN_USER_TEMP_DIR`).
- `URL.resolvingSymlinksInPath()` also strips `/private` when the path without it exists
  (`/private/var/folders/…` → `/var/folders/…`); `URL.standardized` keeps `//`; `NSString.appendingPathComponent`
  collapses `//`. See `environment.py`.
- Foundation starts children in their own process group but keeps the terminal. Python 3.11+ matches
  (`process_group=0`); 3.9 and 3.10 start a new session instead (no controlling terminal).
- `Process` launches `launchPath.standardizingPath`: `/private/var/x` runs as `/var/x` when that exists,
  which is what a child sees as `$0` (`process._launch_path`).
- `Date` stores seconds since 2001-01-01: every instant goes through `models.swift_date`
  (`(t - 978307200) + 978307200`), and countdowns subtract both sides from the reference date first.
  This changes the last bits of far dates (1969 and earlier).
- `TimeZone(identifier:)` accepts `GMT`/`UTC` offsets (`GMT+8`, `UTC-03:30`, at most 18 hours), then ICU
  canonical system IDs, case-sensitive (`Factory` yes, `Etc/Unknown` no, `UTC` becomes `GMT`).
  `TimeZone(abbreviation:)` uses CoreFoundation's abbreviation dictionary (`BST` is `Asia/Dhaka`), then the
  offset form. `TimeZone.current` tries `$TZ` as an abbreviation, then as an identifier, then
  `/etc/localtime` (a leading `:` is not understood). See `tz.py`.
- `Calendar(identifier: .gregorian)` is Julian before 1582-10-15 (only reached by reset texts that name
  a far year).
- `Double(String)` is `strtod` (hex floats, `inf`, `nan`, leading spaces rejected): `claude_code.swift_double`.
- `String(decoding:as: UTF8.self)` replaces each invalid sequence with U+FFFD the way Swift does
  (`errors='replace'` matches it on every corpus item).
- Swift `String`: `==`, `Set` and `Dictionary` use canonical equivalence (`text.canonical`), `<` compares
  NFC scalars, `count` and `prefix` count grapheme clusters (ICU), `trimmingCharacters` works on scalars
  with Foundation's sets (Python's `strip()` also trims U+001C–U+001F).
- `Double.rounded()` rounds half away from zero (`models.rounded`; Python's `round()` rounds half to even).
- `range(of:options:.regularExpression)` anchors `$` at the very end (use `re.fullmatch`).
- `Locale.preferredLanguages` is `CFLocaleCopyPreferredLanguages` (`macos.py`).

## Python interpreter pitfalls / Python 解释器的坑

Swift has none of these; each one broke a parity case before it was handled.

- **Always run `python3 -I -X utf8`** (the launcher's shebang, the test launcher, any interpreter you
  start). Without `-X utf8`, Python 3.9 stops before running any code when `LANG`, `LC_ALL` or
  `LC_CTYPE` names a locale without a codeset, such as `LANG=en_US` or `LANG=zh_CN`:
  `Fatal Python error: config_get_locale_encoding: … nl_langinfo(CODESET) failed`.
  必须用 `-I -X utf8` 启动，否则 `LANG=zh_CN` 这类不带编码的设置会让 Python 3.9 直接启动失败。
- **Locale coercion (PEP 538).** With `LC_ALL` unset or empty and the C locale (no `LANG`, `LANG=C`, an
  unknown locale), Python sets `LC_CTYPE=C.UTF-8` in its own environment before our code runs, and `-I`
  ignores `PYTHONCOERCECLOCALE`. `environment.source_environment()` puts back the `LC_CTYPE` the process
  was started with (`macos.exec_environment()`, sysctl `KERN_PROCARGS2`, as `ps -E` reads it). Read the
  process environment only through `source_environment()`, never `os.environ`.
- `/usr/bin/python3` is an `xcrun` shim and the Command Line Tools `python3` is another stub: they add
  `SDKROOT`, `CPATH`, `LIBRARY_PATH`, `MANPATH`, `__PYVENV_LAUNCHER__` and `__CF_USER_TEXT_ENCODING`.
  The CLI environment is a whitelist, so none of them reach a CLI; keep it that way.

Known differences, accepted:

- Swift's `hasPrefix` and `contains` compare grapheme clusters, Python's compare code points (only
  matters for paths or CLI messages with combining marks).
- Unicode tables: NFC (`text.canonical`) and the letter test for Claude window names use Python's
  `unicodedata` (Unicode 13.0 in 3.9); Swift uses newer tables. Only characters added since differ.
  Grapheme clusters already go through ICU.
- `TimeZone(identifier: "GMT+12:60")`: Swift accepts minutes above 59, the port does not.
- Where Swift traps (see below), the port keeps going instead.

## Swift bugs found while porting / 移植时发现的 Swift 问题

Not fixed here (fixes belong on `main`). The port copies the observable behaviour, except where Swift crashes.

- `JSONValue` accepts an unterminated top-level string that contains an escape (`"a\"b`). No caller can
  reach it, since every caller expects an object.
- `CodexProvider`: `Dictionary(uniqueKeysWithValues:)` traps on duplicate or canonically equal
  `rateLimitsByLimitId` keys. The port keeps the last one.
- `ClaudeCodeProvider.splitUsageLine` traps on `Int` overflow when 19 or more digits follow the colon.
  The port treats the line as unreadable.
- `runOneShot`: a child that closes stdout and stderr but keeps running is never stopped, because
  `markLogicalCompletion` disables the timeout kill and `waitUntilExit` then waits forever. The port
  copies this (`process.run_one_shot`); fix both together.
- The shipping hook and `install.command` start Python 3.9 without `-X utf8`, so `LANG=zh_CN` (no codeset)
  stops `/usr/bin/python3` before any code runs.

## Cutover / 切换

1. All providers and MCP ported, parity green (done on 2026-12-19 against `main` 52a6de7); still to do:
   CI, and the user's check with real CLIs through `/accpy`.
2. On `main`: `run_cached` (Hermes and Claude Code) and the MCP/CLI installer get a switch, Swift by
   default; the Python port ships next to Swift for a release, used only when switched on.
3. Then the default flips to Python, Swift stays one release as a fallback, then Swift is removed.

Each step is a normal release on `main`, with the user's approval.
