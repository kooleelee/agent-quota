# Agent Quota

[简体中文](README.md) · **English** · [Installation boundaries](AGENTS.md)

Check **Codex, Claude Code and Antigravity (Gemini)** quota and reset times on a Mac. Run it as a standalone command, a local stdio MCP server or a native Hermes command. **OpenMausBot does not require Hermes.**

## Paste into your agent

```text
Set up https://github.com/kooleelee/agent-quota only in your current application. Follow AGENTS.md. Ask me if the target is unclear. Stop on conflicts. Do not modify another app, remove previous installs or restart gateways. Verify in the intended app.
```

**OpenMausBot only**

```text
Connect https://github.com/kooleelee/agent-quota to OpenMausBot only. Preview --target openmausbot. If acc already exists, verify it rather than replacing it. Do not touch Hermes. If you cannot add an MCP server here, return the JSON. Verify acc_usage.
```

A URL alone is not permission to install. Choose the **client where you want the results**, not the quota provider. To check Codex usage from Cursor, choose `cursor`. The installer does not scan other apps, copy login files, edit client configurations or restart gateways. Review requests made by third-party agents and plugin managers separately.

## Choose one target

Requires macOS 14+, Swift 6 (`xcode-select --install` if needed) and official CLIs signed in for the providers you want: `codex`, `claude`, `agy`. No ACC desktop app is needed.

| Client | `--target` | Next step |
|---|---|---|
| OpenMausBot | `openmausbot` | Paste JSON in Plugins → MCP servers → Add server |
| Claude Desktop | `claude-desktop` | Merge `acc` into `mcpServers` |
| Cursor | `cursor` | Merge `acc` into `mcpServers` |
| VS Code | `vscode` | Merge `acc` into `servers` in `mcp.json` |
| Codex CLI | `codex` | Review the printed `codex mcp add` command before running |
| Claude Code | `claude-code` | Review the printed `claude mcp add` command before running |
| Other local clients | `mcp` | Adapt standard stdio JSON to your client |
| Terminal | `cli` | Run the printed executable path |
| Hermes | `hermes` | Prints native plugin instructions only; no changes |

### MCP and CLI

Example for [OpenMausBot](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md). Substitute your target as needed. Check for an existing `acc` entry before proceeding.

```bash
git clone https://github.com/kooleelee/agent-quota.git
cd agent-quota
bash install.command --target openmausbot --dry-run
bash install.command --target openmausbot
```

1. Preview makes no changes. The build installs only `~/.local/share/agent-quota/<target>/2.0.0/acc`. Missing, multiple or invalid targets, the old installer flag `--mcp`, and existing destination files are rejected. Allow about a minute for compilation.
2. **Generated configuration does not mean connected.** Add only the printed entry to the intended client. Never replace a whole configuration. For manual entry, use the absolute executable path and `--mcp` as the executable argument, not an installer flag.
3. Check for the `acc_usage` tool, then ask the agent to call it and return the output verbatim. MCP does not register `/acc`. The optional `language` parameter accepts `en` or `zh`. In terminal mode run the printed command directly; `--version` works offline.

### Hermes only

Only when the requested target is Hermes and the intended profile has no legacy plugin or `/acc` quick command:

```bash
hermes plugins install kooleelee/agent-quota --enable
```

Reopen Hermes and send **`/acc`**. The first request compiles and caches the executable. A pre-existing quick command or legacy `hermes-acc` plugin directory skips registration, with no automatic migration. For WhatsApp or Telegram, use the Mac and profile running the gateway. If the command is unknown, the admin can restart when idle. Never interrupt active work.

## Example

```text
Resets in · Remaining

Codex
𝟻𝚑 ⣿⣿⣄⣀⣀⣀⣀⣀ 𝟶𝟹𝚑 𝟺𝟾𝚖 27%
𝟽𝚍 ⣿⣿⣿⣿⣄⣀⣀⣀ 𝟶𝟼𝚍 𝟶𝟼𝚑 52%

Claude Code
𝟻𝚑 ⣿⣿⣿⣿⣿⣿⣿⣷ 𝟶𝟷𝚑 𝟸𝟸𝚖 99%
𝟽𝚍 ⣿⣿⣿⣿⣿⣿⣶⣀ 𝟶𝟸𝚍 𝟷𝟶𝚑 83%

Antigravity (Gemini)
𝟻𝚑 ⣿⣿⣿⣿⣿⣿⣦⣀ 𝟶𝟷𝚑 𝟹𝟶𝚖 82%
𝟽𝚍 ⣿⣿⣿⣿⣿⣶⣀⣀ 𝟶𝟻𝚍 𝟶𝟽𝚑 70%
```

Window → remaining gauge → countdown → remaining percentage. Missing timestamps show status instead. Language follows Hermes display preferences, process locale, then macOS preferred language. Non-Chinese or unknown defaults to English. Messaging gateways use the host environment, not phone settings. Fonts must support mathematical monospace and Braille glyphs.

## Migration and removal

Formerly `hermes-acc`. The `/acc` command and `acc_usage` tool remain. **Working installations need no migration.** Never remove a previous installation to onboard a different app. A legacy binary may be shared. Confirm ownership, paths and user consent before migration. Do not register two copies in a client.

- MCP / CLI: build the next release separately. Switch only the selected client after checking its new path. Keep the previous binary for rollback. Disconnect the entry before removing an unused target/version directory.
- Hermes 2.x: `hermes plugins update agent-quota` or `hermes plugins remove agent-quota`. These commands do not manage legacy plugin IDs or quick commands.

## Privacy and cost

Based on the MIT-licensed [ACC Usage Monitor](https://github.com/kooleelee/acc-usage-monitor). Queries run concurrently on demand, not on a schedule. Codex uses `account/rateLimits/read`, Claude Code uses isolated `/usage` and `auth status`, and Antigravity runs `agy usage --json`. Provider CLIs manage credentials and network access. Claude may show a cached result up to an hour old or round usage below 1% down to zero. If a future CLI sends `/usage` to a model, one query may incur costs; stop retrying if warned.

CLI and native Hermes commands do not need an LLM turn. MCP clients may use tokens to invoke tools or process results. The server uses stdio, not a listening port. Use trusted local clients only: remote or sandboxed hosts may lack access to Mac CLIs, and shared workspace users may see quotas. Configuration and protocol support do not imply end-to-end tests in every app.
