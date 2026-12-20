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

## End-to-end development & release workflow / 开发与发布完整流程

从改代码、测试、CI 到发版及各渠道分发的完整顺序。Coding agent 在推进开发或发版任务时应按此顺序衔接执行（遇到需要人工登录网页的步骤时直接说明进度与入口），无需等用户反复追问「下一步做什么」。

Full lifecycle from code changes through CI, release, and every distribution channel. Coding agents working on changes or releases should follow this sequence end to end (and state the next step clearly when manual web login is required).

| Stage | Scope | Gate / Artifact |
|---|---|---|
| 1. Branch & develop | All changes | Worktree/topic branch off `main` |
| 2. Version & docs sync | Releases only | `plugin.yaml` + `build_support.py --update-docs` |
| 3. Local verification | All changes | Unit tests + Hermes validate + Claude directory strict validate |
| 4. Push branch & CI | All changes | GitHub Actions `.github/workflows/test.yml` all green |
| 5. Fast-forward `main` | All changes | Push `origin/main`, remove temp branch/worktree (self-hosted Git installs & Claude marketplace live) |
| 6. Tag & GitHub Release | Releases only | `vX.Y.Z`, bilingual GitHub Release, `agent-quota--vX.Y.Z` via `claude plugin tag` |
| 7. Hermes plugin catalog | Releases only | New PR to `NousResearch/hermes-agent` (`plugin-catalog/agent-quota.yaml`) |
| 8. Claude Code marketplace | Releases only | Self-hosted `.claude-plugin/marketplace.json` (already live at Stage 5/6); do not submit to Anthropic's official directory without a Verified organization |
| 9. Live smoke test | Optional / as needed | `/acc` in fresh Hermes & Claude Code sessions, `acc_usage` in MCP (never post real quota numbers) |

### 1. Branch & develop / 分支与开发

- Create an isolated worktree so the main checkout stays on `main`:
  ```sh
  git worktree add -b <topic> /tmp/agent-quota-<topic> main
  ```
- Follow all [Rules](#rules--规则) (Python 3.9 stdlib only, `-I -X utf8`, lazy imports, one module per provider).

### 2. Bump version & sync metadata / 升版本号与同步元数据（仅发版）

- Skip this stage for pure docs/CI maintenance that does not ship a new version.
- Update `version` in `plugin.yaml`, then sync generated version references:
  ```sh
  /usr/bin/python3 -B build_support.py --update-docs
  ```
  This updates `README.md`, `README.en.md`, `.claude-plugin/plugin.json`, and `agent_quota/constants.py`.
- If user-facing behavior, commands, local reads, or compatibility changed, update `README.md`, `README.en.md`, `AGENTS.md`, `.claude-plugin/marketplace.json`, and `docs/development.md`.

### 3. Local verification / 本地全套校验

Run all three checks before pushing:

```sh
# 1) Offline unit & property tests (add AGENT_QUOTA_SDK_TEST=1 on Python 3.10+ with `mcp`)
/usr/bin/python3 -B -m unittest discover -v -s Tests

# 2) Hermes plugin validation in a clean HERMES_HOME (expect: security scan safe, isolation host)
HERMES_HOME="$(mktemp -d)" hermes plugins validate .

# 3) Claude Code plugin & directory strict validation (expect: 0 errors, 0 warnings, 0 findings)
claude plugin validate --profile directory --strict .
```

### 4. Push branch & wait for CI / 推送分支并等待 CI 全绿

- Commit cleanly on the topic branch and push (`git push -u origin <topic>`). Never push untested changes straight to `main`.
- Wait for `.github/workflows/test.yml` to finish green on macOS (system Python 3.9 offline suite + Python 3.12 `AGENT_QUOTA_SDK_TEST=1` MCP SDK suite) with no new workflow deprecation warnings.

### 5. Fast-forward `main` & clean up / 合入 `main` 并清理

```sh
git -C <main-checkout> merge --ff-only <topic>
git -C <main-checkout> push origin main
git -C <main-checkout> worktree remove /tmp/agent-quota-<topic>
git -C <main-checkout> branch -d <topic>
git -C <main-checkout> push origin --delete <topic>
```

Once `origin/main` is pushed, Git-based Hermes installs and the self-hosted Claude Code marketplace (`kooleelee/agent-quota`) immediately serve the new commit. Stop here for docs/CI-only commits; continue to Stages 6–9 for releases.

### 6. Tag & GitHub Release / 打标签与发布 GitHub Release（仅发版）

Run against the release commit on `main` (before any post-release docs-only commits):

```sh
# 1) Annotated SemVer tag
git tag -a vX.Y.Z -m "vX.Y.Z"
git push origin vX.Y.Z

# 2) Bilingual GitHub Release
gh release create vX.Y.Z --title "vX.Y.Z" --notes-file <release-notes.md>

# 3) Claude Code plugin release tag ({name}--v{version}, checks plugin.json vs marketplace.json)
claude plugin tag . --push
```

### 7. Update Hermes plugin catalog / 提交 Hermes 官方插件目录 PR（仅发版）

The Hermes catalog lives in `NousResearch/hermes-agent` at `plugin-catalog/agent-quota.yaml`. Every release requires a **new PR** pinning the exact 40-character release commit SHA (branches, tags, and short SHAs are rejected by Hermes catalog CI).

1. Sync your fork and sparse-checkout the catalog entry + validator:
   ```sh
   gh repo sync kooleelee/hermes-agent -b main
   git clone --depth 1 --filter=blob:none --sparse https://github.com/kooleelee/hermes-agent.git /tmp/hermes-agent-catalog
   git -C /tmp/hermes-agent-catalog sparse-checkout set --no-cone /plugin-catalog/agent-quota.yaml /scripts/validate_plugin_catalog.py
   git -C /tmp/hermes-agent-catalog checkout -b catalog/agent-quota-X.Y.Z
   ```
2. Resolve the full 40-char SHA (`git rev-parse vX.Y.Z^{commit}`) and update `sha`, `version`, and `docs_url` (plus `requires_hermes` / `description` / `capabilities` if changed) in `plugin-catalog/agent-quota.yaml`.
3. Validate the exact release archive and catalog YAML before opening the PR:
   ```sh
   # Export exact pinned commit archive
   rm -rf /tmp/aq-release && mkdir -p /tmp/aq-release
   git archive <40-char-sha> | tar -x -C /tmp/aq-release

   # Hermes plugin + catalog-entry validation (expect: security scan safe, Validation passed)
   HERMES_HOME="$(mktemp -d)" hermes plugins validate /tmp/aq-release --install-deps --catalog-entry /tmp/hermes-agent-catalog/plugin-catalog/agent-quota.yaml

   # Upstream catalog schema validator (requires ruamel.yaml, available in Hermes's bundled Python)
   python3 /tmp/hermes-agent-catalog/scripts/validate_plugin_catalog.py /tmp/hermes-agent-catalog/plugin-catalog/agent-quota.yaml
   ```
4. Commit, push `catalog/agent-quota-X.Y.Z` to `kooleelee/hermes-agent`, and open a PR to `NousResearch/hermes-agent` (`chore(plugin-catalog): bump agent-quota to X.Y.Z`) summarizing the compare range (`<old-sha>...<new-sha>`), changes affecting Hermes, repo files Hermes does not load, and the exact verification commands/results. Clean up `/tmp/hermes-agent-catalog` and `/tmp/aq-release`.

### 8. Claude Code Marketplace distribution / Claude Code 市场分发

- **Official distribution channel (self-hosted marketplace):** Agent Quota distributes on Claude Code via this repository's `.claude-plugin/marketplace.json`. It is already live after Stage 5 (`main`) and tagged at Stage 6 (`agent-quota--vX.Y.Z`). Users install with `claude plugin marketplace add kooleelee/agent-quota && claude plugin install agent-quota@agent-quota`, and update with `claude plugin marketplace update agent-quota && claude plugin update agent-quota@agent-quota`.
- **Anthropic official directory (`claude.ai/directory/manage`) & `anthropics/claude-plugins-official`:**
  - **Do not** open pull requests to `anthropics/claude-plugins-official` (that repository hosts Anthropic's own plugins only).
  - **Do not** submit to `claude.ai/directory/manage` from a personal or unverified account: Anthropic's directory blocks hooks (`UserPromptExpansion` or any other hook type) and local scripts/executables for non-Verified organizations.
  - Only revisit official directory submission if the project is ever published under an Anthropic **Verified organization** (which would also require reading `CLAUDE_PLUGIN_DATA` from the environment instead of passing it as a CLI argument in `hooks/hooks.json`, and submitting the Claude plugin from a dedicated subfolder without repo-root `AGENTS.md` / Hermes files).

### 9. Local live verification / 本机实测验收（按需）

- Start a fresh session in Hermes and Claude Code and send `/acc`; for MCP clients, call `acc_usage` once.
- Never post real quota percentages or account output in public PRs, issues, or release notes.
