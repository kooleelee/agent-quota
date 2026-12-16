# Agent Quota

[简体中文](README.md) · **English** · [Agent install guide / AGENTS.md](AGENTS.md) · `v2.5.2` · [Releases](https://github.com/kooleelee/agent-quota/releases)

Check remaining Codex, Claude Code and Antigravity (Gemini) quota on your Mac. Each row shows the window, remaining quota bar, percentage left and time until reset.

> **For AI agents:** before installing or updating, read [AGENTS.md](AGENTS.md) in this repository and follow it.

```text
Remaining          Resets in

Codex
𝟻𝚑 ⣿⣿⣄⣀⣀⣀⣀⣀  𝟸𝟽% · 𝟶𝟹𝚑 𝟺𝟾𝚖
𝟽𝚍 ⣿⣿⣿⣿⣄⣀⣀⣀  𝟻𝟸% · 𝟶𝟼𝚍 𝟶𝟼𝚑

Claude Code
𝟻𝚑 ⣿⣿⣿⣿⣿⣿⣿⣷  𝟿𝟿% · 𝟶𝟷𝚑 𝟸𝟸𝚖
𝟽𝚍 ⣿⣿⣿⣿⣿⣿⣶⣀  𝟾𝟹% · 𝟶𝟸𝚍 𝟷𝟶𝚑

Antigravity (Gemini)
𝟻𝚑 ⣿⣿⣿⣿⣿⣿⣦⣀  𝟾𝟸% · 𝟶𝟷𝚑 𝟹𝟶𝚖
𝟽𝚍 ⣿⣿⣿⣿⣿⣶⣀⣀  𝟽𝟶% · 𝟶𝟻𝚍 𝟶𝟽𝚑
```

## Install or update

Tell the agent you use (Hermes, Claude Code, OpenMausBot, Cursor and others):

```text
Install this: https://github.com/kooleelee/agent-quota
```

If it is already installed, the same sentence updates it. Following [AGENTS.md](AGENTS.md), the agent decides between a new install and an update and picks the right method. It changes only Agent Quota's own entry and keeps the previous version for rollback. To do it by hand, see *Install it yourself* below.

## Choose where to see results

To check Codex from Cursor, choose `cursor`. Agent Quota uses `agent-quota` for the project directory and executable. For compatibility, the MCP server key remains `acc` and the tool name remains `acc_usage`. Hermes and the Claude Code plugin register `/acc`. The terminal, the native Hermes command and the Claude Code plugin skip the chat model. An MCP client may spend tokens choosing the tool or summarizing its output.

|Client | `--target` | Next step | Model tokens |
|---|---|---|---|
| Claude Code `/acc` | Not needed | Install the plugin with `claude plugin` (below) | 0 |
| OpenMausBot | `openmausbot` | Add `acc` in the client, then enable it | Depends on model use |
| Claude Desktop | `claude-desktop` | Merge `acc` into `mcpServers` | Depends on model use |
| Cursor | `cursor` | Merge `acc` into `mcpServers` | Depends on model use |
| VS Code | `vscode` | Merge `acc` into `servers` in `mcp.json` | Depends on model use |
| Codex CLI | `codex` | Review the printed `codex mcp add` command before running | Depends on model use |
| Claude Code | `claude-code` | Review the printed `claude mcp add` command before running | Depends on model use |
| Other local clients | `mcp` | Adapt standard stdio JSON to your client | Depends on model use |
| Terminal | `cli` | Run the printed executable path | 0 |
| Hermes | `hermes` | Prints native plugin instructions only; no changes | 0 |

In Claude Code prefer the plugin (no model tokens). Use the `claude-code` target only if you want the model to query through MCP; its printed command uses `--scope local` and runs in the intended project. Clients such as Codex may use user-wide settings.

Requires macOS 14+, Swift 6 (`xcode-select --install` if needed) and a signed-in CLI for each service you want: `codex`, `claude` or `agy`. Agent Quota runs independently; no separate desktop app is required.

## Install it yourself

### Claude Code `/acc` (plugin)

Type `/acc` in Claude Code. A local plugin hook prints the report directly: **no model call and no chat tokens**. Requires Claude Code 2.1.295 or later.

```bash
claude plugin marketplace add kooleelee/agent-quota
claude plugin install agent-quota@agent-quota
```

- Or type `/plugin install agent-quota --marketplace kooleelee/agent-quota` in Claude Code. The default scope is user-wide; add `--scope project` or `--scope local` for one project.
- Start a new session and send **`/acc`**. The first run compiles the program (about 30–60 seconds); later runs only query. The binary is cached in the plugin's directory under `~/.claude/plugins/data/` and removed with the plugin.
- Options: `/acc zh` or `/acc en` for language, `/acc monospace` or `/acc chat` for layout. The terminal defaults to monospace; the desktop app and IDEs default to chat.
- Claude Code marks the report as a blocked prompt: the desktop app shows it in a hook warning card, and the terminal prints `UserPromptExpansion operation blocked by hook:` above it. It means the local hook handled the command and nothing reached the model.
- The plugin and the `acc` MCP server are independent; keep the MCP server if you want the model to query quota during a conversation.
- Remove with `claude plugin uninstall agent-quota@agent-quota`.

### MCP or terminal

Check for an existing Agent Quota installation (MCP key `acc`) first. Replace `openmausbot` in both commands with your target. Review the preview before running the last command.

```bash
git clone https://github.com/kooleelee/agent-quota.git
cd agent-quota
bash install.command --target openmausbot --dry-run
bash install.command --target openmausbot
```

- `--dry-run` writes nothing. If this version is already built, the installer reuses it and prints the entry again. Both preview and installation stop on unsafe paths or another `agent-quota` or `acc` in the same version directory. Running without arguments shows terminal instructions. The build takes about a minute and puts the executable at `~/.local/share/agent-quota/<target>/2.5.2/agent-quota`. It does not edit client settings.
- Select exactly one target. The installer rejects `--mcp` and refuses to overwrite an existing executable. For manual MCP setup, use the printed absolute path and copy each item in `args` as a separate argument.
- Add only the printed entry. In [OpenMausBot](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md), prefer built-in MCP management. Otherwise paste the JSON under Plugins → MCP servers → Add server. Bot-added servers start disabled. Review and enable `acc` in the app.
- Once `acc_usage` appears, ask: “Call acc_usage and show the output unchanged.” Its optional `language` accepts `zh` or `en`.

#### OpenMausBot and code blocks

v2.0.2 supports the optional `layout` argument on `acc_usage`. For Markdown code blocks, ask:

> Call acc_usage with {"layout":"monospace"}. Return the result unchanged in a plain-text code block, preserving spaces.

- `monospace`: for code blocks and terminals. Each missing digit takes one ASCII space. This is the default in newly generated OpenMausBot configurations.
- `chat`: for proportional text. Display it directly, without a code block. Other MCP targets default to this mode. A per-call override does not affect Hermes `/acc`.
- **Upgrading from v2.0.1:** v2.0.1 does not support `layout`. Build the current source first. After approval, update only the existing `acc` entry's executable and arguments `["--mcp", "--layout", "monospace"]`, then reconnect and refresh the tool list. Do not add a duplicate server. Until you upgrade, ask for plain text without a code block.

#### Terminal

The examples below use the current source. The v2.0.1 release uses the previous filename `acc`. For an existing installation, use the path printed by its installer rather than renaming it or installing a second copy.

For `--target cli`, run the printed path or set this alias for the current shell:

```bash
alias agent-quota='"$HOME/.local/share/agent-quota/cli/2.5.2/agent-quota"'
agent-quota --version
```

`--version` works offline. Run `agent-quota` for automatic language selection, or `agent-quota zh` or `agent-quota en` for one query. Terminals default to monospace; pipes and redirects default to chat spacing (including nonbreaking spaces). Override with `agent-quota en --layout monospace` or `agent-quota --layout chat`; `--layout` may appear in any position. Invalid arguments print usage to stderr and exit with code 2 without querying providers.

### Hermes only

Requires Hermes 0.21.6 or later. When the profile has no `/acc` quick command, install the native plugin (no `--ref`: a pinned install never auto-updates):

```bash
hermes plugins install kooleelee/agent-quota --enable
```

Reopen Hermes and send **`/acc`**. The first request compiles and caches the executable. Hermes then updates the plugin daily (`hermes plugins auto-update`), or run `hermes plugins update agent-quota`. Agent Quota is also listed in the Hermes plugin catalog: `hermes plugins install agent-quota` installs the reviewed version, which updates when the catalog entry is bumped. A pre-existing quick command or legacy `hermes-acc` plugin directory skips registration, with no automatic migration. For WhatsApp or Telegram, use the Mac and profile running the gateway. If the command is unknown, the admin can restart when idle. Never interrupt active work.

## Reading the output

- Both languages use periods such as `𝟷𝚍`, `𝟷𝟺𝚍` and `𝟺𝟻𝚖`. The longest period sets the column width for the report. Unrecognized periods keep their original name on a separate line with `??` in the period column.
- **Claude Code 2.1.345:** v2.0.1 restores both five-hour and weekly countdowns. It reads the `resets` timestamp even when `/usage` inserts `8m of 5h` or `day 5 of 7` after the percentage. Earlier formats still work.
- When no reset time is available, `𝙵𝚞𝚕𝚕` indicates a full quota and `𝚄𝚗𝚔𝚗𝚘𝚠𝚗` means the reset time is unknown, not the remaining percentage. A valid countdown still appears at 100%.
- Terminal and chat output use different spacing. Both languages use `𝙵𝚞𝚕𝚕` and `𝚄𝚗𝚔𝚗𝚘𝚠𝚗`. When a reset is due, the label is `𝙽𝚘𝚠` in English or `即将刷新` in Chinese. Alignment depends on the client and its support for Braille and mathematical monospace glyphs.
- Automatic selection checks Hermes display settings, process locale, then macOS preferences. Non-Chinese or unknown defaults to English. Gateways use the host's settings, not your phone's.
- For legacy Hermes quick commands, a single terminal language argument may also be empty, `auto` or a BCP-47 tag such as `zh-CN` or `pt-BR`; non-Chinese shows English. So any two- or three-letter word, such as `foo`, is read as a language code and runs one English query instead of a usage error.

## Migration and removal

Since 2.0.0, Agent Quota registers only `/acc` in Hermes. Language selection is automatic, with no extra commands or flags. **If you query Claude via MCP, upgrade to v2.0.2 or later for the process-level pause guard.** Never remove a previous installation to onboard a different app. A legacy binary may be shared. Confirm ownership, paths and user consent before migration. Do not register two copies in a client.

- MCP / CLI: the installer reports other versions of the same target and leaves them in place. It refuses to write if `acc` or `agent-quota` already exists in the same version directory. Build the next release separately. Switch only the selected client after checking its new path. Keep the previous binary for rollback. Disconnect the entry before removing an unused target/version directory.
- Agent Quota 2.x plugin for Hermes: `hermes plugins update agent-quota` or `hermes plugins remove agent-quota`. These commands do not manage legacy plugin IDs or quick commands.
- Claude Code plugin: `claude plugin update agent-quota@agent-quota` or `claude plugin uninstall agent-quota@agent-quota`. Updates arrive only when the version changes.
- Legacy Hermes quick command: find the program it runs with `hermes config get quick_commands.acc`, then run `bash install.command --update-binary <program path>` in the checkout. The installer confirms it is Agent Quota, replaces it in place and keeps `<program path>.v<old version>`; it prints the rollback command. Do not install a second copy as a plugin.

## Privacy and cost

Based on the MIT-licensed [ACC Usage Monitor](https://github.com/kooleelee/acc-usage-monitor). Queries run concurrently on demand, not on a schedule. Codex uses `account/rateLimits/read`, Claude Code runs isolated `/usage` (with `auth status` only to diagnose ambiguous command failures), and Antigravity runs `agy usage --json`. Provider CLIs manage credentials and network access. Claude may show a cached result up to an hour old or round usage below 1% down to zero. If a future CLI sends `/usage` to a model, one query may incur costs; stop retrying if warned.

Automatic language selection reads the Hermes `display.language` setting, the locale variables and, on macOS, the first preferred language (`defaults read -g AppleLanguages`). The compiled helper receives only home, user, temporary-directory, locale, `PATH`, proxy and CLI configuration-directory variables (`CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `XDG_*`). Each vendor CLI gets a rebuilt `PATH` of checked system and tool directories instead of the inherited one; `CODEX_HOME` goes only to Codex and `CLAUDE_CONFIG_DIR` only to Claude Code.

Antigravity shows nonempty Gemini groups in the order returned (up to 16 groups, 8 windows per group). Group names appear only when there is more than one group. Names that coincide after sanitization and truncation are numbered in order. Window lengths are not inferred from group or model names.

**Pause scope:** after detecting a model call, the current MCP process skips further Claude runs. Codex and Antigravity remain available. Detection happens after the call and cannot prevent the first charge. Restarting MCP clears the pause. CLI and Hermes commands start a fresh process per invocation and do not retain it. Check the Claude CLI version and behavior before resuming.

CLI, native Hermes and Claude Code plugin `/acc` commands do not need an LLM turn. MCP clients may use tokens to invoke tools or process results. The server uses stdio, not a listening port. Use trusted local clients only: remote or sandboxed hosts may lack access to Mac CLIs, and shared workspace users may see quotas. Configuration and protocol support do not imply end-to-end tests in every app.

**Concurrent MCP calls:** Overlapping `acc_usage` calls in one process share one fetch and render independently by language and layout. `ping` and `tools/list` remain available. Cancellation drops only the matching reply; it does not interrupt credential renewal or model-call detection. Blank lines are ignored; other malformed JSON returns `-32700`. Up to 128 calls may wait at once.

Invalid `language` or `layout` values and unknown input fields return an `acc_usage` tool result with `isError: true` without running a query. Unknown tools and malformed requests still return protocol errors.

**Custom configuration:** Only Codex receives `CODEX_HOME`, and only Claude receives `CLAUDE_CONFIG_DIR`. Use an absolute, non-temporary directory you own with trusted parents and no group or other write access. Unsafe overrides stop that provider rather than switching accounts. Hermes also forwards `LC_CTYPE` and XDG config, data and cache directories, not API keys. Use `agy login` to sign in to Antigravity.

Hermes builds in the active profile’s `cache/agent-quota`; the Claude Code plugin builds in `cache` under its directory in `~/.claude/plugins/data/`. Both forward only the variables listed above. After a successful run, it tries to retain the current and one recent binary without touching standalone installations. Query timeouts are 20 seconds for Codex, 22 for Antigravity and 20 for Claude, with up to 4 more seconds for Claude login diagnosis. Active extra usage billing displays a warning.

**Swift build cache:** Each MCP or CLI target reuses compiled modules across versions in `~/.local/share/agent-quota/<target>/swift-modules`. Hermes uses `cache/agent-quota/swift-modules` in the active profile, and the Claude Code plugin uses `cache/swift-modules` in its plugin data directory (`${CLAUDE_PLUGIN_DATA}`). These private directories are not shared across clients and do not store quota or login data. The installer leaves caches in place. When removing a target, you may remove its `swift-modules` directory once no build is running.

## Local development

The repository directory is `agent-quota`. The Swift entry point is `AgentQuota` in `AgentQuota.swift`. The `install.command` wrapper runs `install_agent_quota.py`. Run these commands from the repository root. Installer tests use a temporary directory.

The offline suite covers a real installer build, Swift parsing and rendering, the Hermes adapter, the Claude Code hook, CLI and MCP. It skips the optional Python SDK test by default.

Edit the version only in `plugin.yaml`, then run `python3 -B build_support.py --update-docs` to refresh examples and `.claude-plugin/plugin.json`. The installer, Hermes and tests share `build_support.py`, which generates Swift version and timeout constants in a temporary directory.

```bash
AGENT_QUOTA_BUILD_TEST=1 python3 -B -m unittest -v test_install test_runtime test_adapter test_claude_hook
```

For full verification use Python 3.10+ with the `mcp` SDK (tested with 2.3.0) and add `AGENT_QUOTA_SDK_TEST=1` before `python3`. A missing SDK then fails the run. `test_runtime.py` runs `test_mcp.py` with a dedicated test build and fixture CLIs, not real quotas. Running `test_mcp.py` directly with `AGENT_QUOTA_SERVER` pointing to a production binary makes live queries; confirm permission and cost implications first.
