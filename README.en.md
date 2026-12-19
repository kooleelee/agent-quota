<img src=".claude-plugin/icon.png" width="96" alt="Agent Quota icon">

# Agent Quota

[简体中文](README.md) · **English** · [Agent install guide / AGENTS.md](AGENTS.md) · `v2.7.0` · [Releases](https://github.com/kooleelee/agent-quota/releases)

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

Requires macOS 14+, Swift 6 (`xcode-select --install` if needed) and a signed-in CLI for each service you want: `codex`, `claude` or `agy`. Agent Quota runs independently; no separate desktop app is required.

## Choose where to see results

Choose where you want to read the report, not which service you want to check: to check Codex from Cursor, choose `cursor`. Hermes, the Claude Code plugin and the terminal skip the chat model. An MCP client may spend tokens choosing the tool or summarizing its output.

| Client | `--target` | Next step | Model tokens |
|---|---|---|---|
| Hermes `/acc` | Not needed | Install the plugin with `hermes plugins install` (below) | 0 |
| Claude Code `/acc` | Not needed | Install the plugin with `claude plugin` (below) | 0 |
| OpenMausBot | `openmausbot` | Add `acc` in the client, then enable it | Depends on model use |
| Claude Desktop | `claude-desktop` | Merge `acc` into `mcpServers` | Depends on model use |
| Cursor | `cursor` | Merge `acc` into `mcpServers` | Depends on model use |
| VS Code | `vscode` | Merge `acc` into `servers` in `mcp.json` | Depends on model use |
| Codex CLI | `codex` | Review the printed `codex mcp add` command before running | Depends on model use |
| Claude Code (MCP) | `claude-code` | Review the printed `claude mcp add` command before running | Depends on model use |
| Other local clients | `mcp` | Adapt standard stdio JSON to your client | Depends on model use |
| Terminal | `cli` | Run the printed executable path | 0 |

In Claude Code prefer the plugin (no model tokens). Use the `claude-code` target only if you want the model to query through MCP; its printed command uses `--scope local` and runs in the intended project. Clients such as Codex may use user-wide settings.

Agent Quota uses `agent-quota` for the project directory and executable. For compatibility, the MCP server key remains `acc` and the tool name remains `acc_usage`.

## Install it yourself

### Hermes `/acc` (plugin)

Requires Hermes 0.21.6 or later. When the profile has no `/acc` quick command, install the native plugin (no `--ref`: a pinned install never auto-updates):

```bash
hermes plugins install kooleelee/agent-quota --enable
```

- Then send **`/acc`**. A running gateway loads the plugin at once; if a terminal session that was already open lacks `/acc`, start a new one. If the install output asks for a gateway restart, the admin can restart when idle. Never interrupt active work.
- After an install or update, the plugin compiles the program in the background, usually in 30–60 seconds; the first build in a Hermes profile also fills a Swift module cache and takes about 2–3 minutes. An `/acc` sent before it finishes waits up to 30 seconds, then replies that it is still compiling; send it again a little later. Later runs only query. Hermes updates the plugin daily (`hermes plugins auto-update`), or run `hermes plugins update agent-quota`.
- For WhatsApp or Telegram, use the Mac and profile running the gateway.
- A pre-existing quick command or legacy `hermes-acc` plugin directory skips registration, with no automatic migration.
- Agent Quota is also listed in the Hermes plugin catalog, but catalog versions update only after review and may lag behind; prefer the command above.

### Claude Code `/acc` (plugin)

Type `/acc` in Claude Code. A local plugin hook prints the report directly: **no model call and no chat tokens**. Requires Claude Code 2.1.295 or later.

```bash
claude plugin marketplace add kooleelee/agent-quota
claude plugin install agent-quota@agent-quota
```

- Or type `/plugin install agent-quota --marketplace kooleelee/agent-quota` in Claude Code. The default scope is user-wide; add `--scope project` or `--scope local` for one project.
- Start a new session and send **`/acc`**. The first session after an install or update starts compiling the program in the background, usually for 30–60 seconds; the first installation also fills a Swift module cache and takes about 2–3 minutes. If you send `/acc` before it finishes, Claude Code shows a progress message saying it may be compiling; later runs only query. The binary is cached in the plugin's directory under `~/.claude/plugins/data/` and removed with the plugin.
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

- `--dry-run` writes nothing. If this version is already built, the installer reuses it and prints the entry again. Both preview and installation stop on unsafe paths or another `agent-quota` or `acc` in the same version directory. Running without arguments shows terminal instructions. It says when it starts compiling. A build usually takes 30–60 seconds; the first build for each target also fills a Swift module cache and takes about 2–3 minutes. It puts the executable at `~/.local/share/agent-quota/<target>/2.7.0/agent-quota`. It does not edit client settings.
- Select exactly one target. The installer refuses to overwrite an existing executable. For manual MCP setup, use the printed absolute path and copy each item in `args` as a separate argument.
- Add only the printed entry. In [OpenMausBot](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md), prefer built-in MCP management. Otherwise paste the JSON under Plugins → MCP servers → Add server. Bot-added servers start disabled. Review and enable `acc` in the app.
- Once `acc_usage` appears, ask: “Call acc_usage and show the output unchanged.” Its optional `language` accepts `zh` or `en`.

#### OpenMausBot and code blocks

`acc_usage` supports the optional `layout` argument. For Markdown code blocks, ask:

> Call acc_usage with {"layout":"monospace"}. Return the result unchanged in a plain-text code block, preserving spaces.

- `monospace`: for code blocks and terminals. Percentages are right-aligned. Each missing digit takes one ASCII space. This is the default in newly generated OpenMausBot configurations.
- `chat`: for chat messages and in-app cards. It aligns in proportional and monospace fonts, such as the command card in the Hermes iPhone app. Display it directly, without a code block. Other MCP targets default to this mode. A per-call override does not affect Hermes `/acc`.

#### Terminal

For `--target cli`, run the printed path or set this alias for the current shell:

```bash
alias agent-quota='"$HOME/.local/share/agent-quota/cli/2.7.0/agent-quota"'
agent-quota --version
```

`--version` works offline. Run `agent-quota` for automatic language selection, or `agent-quota zh` or `agent-quota en` for one query. Terminals default to monospace; pipes and redirects default to chat spacing (Braille blanks and nonbreaking spaces). Override with `agent-quota en --layout monospace` or `agent-quota --layout chat`; `--layout` may appear in any position. Invalid arguments print usage to stderr and exit with code 2 without querying providers.

## Reading the output

- Both languages use periods such as `𝟷𝚍`, `𝟷𝟺𝚍` and `𝟺𝟻𝚖`. The longest period sets the column width for the report. Unrecognized periods keep their original name on a separate line with `??` in the period column.
- The reset column uses the same monospace labels in both languages. When no reset time is available, `𝙵𝚞𝚕𝚕` indicates a full quota and `𝚄𝚗𝚔𝚗𝚘𝚠𝚗` means the reset time is unknown, not the remaining percentage. `𝙽𝚘𝚠` means the reset time has arrived and the quota is about to refresh. A valid countdown still appears at 100%.
- Terminal and chat output use different spacing. Alignment depends on the client and its support for Braille and mathematical monospace glyphs. [docs/layout.md](docs/layout.md) explains the padding characters, the widths measured per client and the alternatives that were rejected.
- Antigravity shows nonempty Gemini groups in the order returned (up to 16 groups, 8 windows per group). Group names appear only when there is more than one group. Names that coincide after sanitization and truncation are numbered in order. Window lengths are not inferred from group or model names.
- Automatic selection checks Hermes display settings, process locale, then macOS preferences. Non-Chinese or unknown defaults to English. Gateways use the host's settings, not your phone's.
- For legacy Hermes quick commands, a single terminal language argument may also be empty, `auto` or a BCP-47 tag such as `zh-CN` or `pt-BR`; non-Chinese shows English. So any two- or three-letter word, such as `foo`, is read as a language code and runs one English query instead of a usage error.

## Updates and removal

- Hermes plugin: `hermes plugins update agent-quota` or `hermes plugins remove agent-quota`. These commands do not manage legacy plugin IDs or quick commands.
- Claude Code plugin: run `claude plugin marketplace update agent-quota`, then `claude plugin update agent-quota@agent-quota`; remove with `claude plugin uninstall agent-quota@agent-quota`. Updates arrive only when the version changes.
- MCP / CLI: the installer reports other versions of the same target and leaves them in place. It refuses to write if `acc` or `agent-quota` already exists in the same version directory. Build the next release separately. Switch only the selected client after checking its new path, keep the previous binary for rollback and do not register two copies in one client. A previous binary may be shared by several clients; do not remove it to set up another app. Disconnect the entry before removing an unused target/version directory.
- Legacy Hermes quick command: find the program it runs with `hermes config get quick_commands.acc`, then run `bash install.command --update-binary <program path>` in the checkout. The installer confirms it is Agent Quota, replaces it in place and keeps `<program path>.v<old version>`; it prints the rollback command. Do not install a second copy as a plugin.

## Privacy, cost and limits

Released under the [MIT License](LICENSE). Based on the MIT-licensed [ACC Usage Monitor](https://github.com/kooleelee/acc-usage-monitor). Queries run concurrently on demand, not on a schedule.

### Privacy and isolation

- Codex uses `account/rateLimits/read`, Claude Code runs isolated `/usage` (with `auth status` only to diagnose ambiguous command failures), and Antigravity runs `agy usage --json`. Provider CLIs manage credentials and network access.
- Automatic language selection reads the Hermes `display.language` setting, the locale variables and, on macOS, the first preferred language (CoreFoundation `CFLocaleCopyPreferredLanguages` / `Locale.preferredLanguages`).
- Each vendor CLI receives only home, user, temporary-directory, locale, proxy and XDG directory variables, and a rebuilt `PATH` of checked system and tool directories instead of the inherited one. `CODEX_HOME` goes only to Codex and `CLAUDE_CONFIG_DIR` only to Claude Code; API keys are never passed. Hermes and the Claude Code plugin also start the program with only these variables.
- Without proxy variables, the HTTP/HTTPS proxies and exceptions from macOS network settings are passed to the CLIs. Proxy credentials, SOCKS and automatic proxy configuration (PAC) are not read.
- **Custom configuration:** for `CODEX_HOME` or `CLAUDE_CONFIG_DIR`, use an absolute, non-temporary directory you own with trusted parents and no group or other write access. An unsafe override stops that provider and names the variable in the report rather than switching accounts. Use `agy login` to sign in to Antigravity.
- Use trusted local clients only. The MCP server uses stdio, not a listening port. Remote or sandboxed hosts may lack access to Mac CLIs, and shared workspace users may see quotas.

### Cost and pause guard

- `/acc` in the terminal, Hermes and the Claude Code plugin does not need an LLM turn. MCP clients may use tokens to invoke tools or process results.
- Claude may show a cached result up to an hour old or round usage below 1% down to zero. If a future CLI sends `/usage` to a model, one query may incur costs; stop retrying if warned. Active extra usage billing displays a warning.
- **Pause scope:** after detecting a model call, the current MCP process skips further Claude runs. Codex and Antigravity remain available. Detection happens after the call and cannot prevent the first charge. Restarting MCP clears the pause. The terminal, Hermes and the Claude Code plugin start a fresh process per query and do not retain it. Check the Claude CLI version and behavior before resuming.

### Technical details

- **Concurrent MCP calls:** Overlapping `acc_usage` calls in one process share one fetch and render independently by language and layout. `ping` and `tools/list` remain available. Cancellation drops only the matching reply; it does not interrupt credential renewal or model-call detection. Blank lines are ignored; other malformed JSON returns `-32700`. Up to 128 calls may wait at once.
- Invalid `language` or `layout` values and unknown input fields return an `acc_usage` tool result with `isError: true` without running a query. Unknown tools and malformed requests still return protocol errors.
- **Timeouts:** 20 seconds for Codex, 22 for Antigravity and 20 for Claude, with up to 4 more seconds for Claude login diagnosis.
- **Build location:** Hermes builds in the active profile’s `cache/agent-quota`; the Claude Code plugin builds in `cache` under its directory in `~/.claude/plugins/data/`. After a successful run, it tries to retain the current and one recent binary without touching standalone installations. The background build after an install or update only compiles: it runs no query and removes nothing.
- **Swift build cache:** Each MCP or CLI target reuses compiled modules across versions in `~/.local/share/agent-quota/<target>/swift-modules`. Hermes uses `cache/agent-quota/swift-modules` in the active profile, and the Claude Code plugin uses `cache/swift-modules` in its plugin data directory (`${CLAUDE_PLUGIN_DATA}`). These private directories are not shared across clients and do not store quota or login data. The installer leaves caches in place. When removing a target, you may remove its `swift-modules` directory once no build is running.
- Configuration and protocol support do not imply end-to-end tests in every app.

## Local development

The repository directory is `agent-quota`. Swift sources live in `Sources/`, with the entry point `AgentQuota` in `Sources/AgentQuota.swift`; tests live in `Tests/`. The root holds only the entry files the plugins and installer need, and the plugin icon is `.claude-plugin/icon.png`. The `install.command` wrapper runs `install_agent_quota.py`. Run these commands from the repository root. Installer tests use a temporary directory.

The offline suite covers a real installer build, Swift parsing and rendering, the Hermes adapter, the Claude Code hook, CLI, MCP, and deterministic property-based tests for historical fixes and invariants (`Tests/PropertyTests.swift`, `Tests/test_properties.py`). It skips the optional Python SDK test by default.

Edit the version only in `plugin.yaml`, then run `python3 -B build_support.py --update-docs` to refresh examples and `.claude-plugin/plugin.json`. The installer, Hermes and tests share `build_support.py`, which generates Swift version and timeout constants in a temporary directory.

```bash
AGENT_QUOTA_BUILD_TEST=1 python3 -B -m unittest discover -v -s Tests
```

For full verification use Python 3.10+ with the `mcp` SDK (tested with 2.3.0) and add `AGENT_QUOTA_SDK_TEST=1` before `python3`. A missing SDK then fails the run. `Tests/test_runtime.py` runs `Tests/test_mcp.py` with a dedicated test build and fixture CLIs, not real quotas. Running `Tests/test_mcp.py` directly with `AGENT_QUOTA_SERVER` pointing to a production binary makes live queries; confirm permission and cost implications first.
