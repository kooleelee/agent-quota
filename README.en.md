# Agent Quota

[简体中文](README.md) · **English** · [Installation boundaries](AGENTS.md)

Check remaining Codex, Claude Code and Antigravity (Gemini) quota on your Mac. Each row shows the window, remaining quota bar, time until reset and percentage left.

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

## Choose where to see results

To check Codex from Cursor, choose `cursor`. The terminal executable and MCP server are named `acc`. MCP exposes `acc_usage`, not `/acc`. The native Hermes command and the terminal skip the chat model. An MCP client may spend tokens choosing the tool or summarizing its output.

|Client | `--target` | Next step | Model tokens |
|---|---|---|---|
| OpenMausBot | `openmausbot` | Add `acc` in the client, then enable it | Depends on model use |
| Claude Desktop | `claude-desktop` | Merge `acc` into `mcpServers` | Depends on model use |
| Cursor | `cursor` | Merge `acc` into `mcpServers` | Depends on model use |
| VS Code | `vscode` | Merge `acc` into `servers` in `mcp.json` | Depends on model use |
| Codex CLI | `codex` | Review the printed `codex mcp add` command before running | Depends on model use |
| Claude Code | `claude-code` | Review the printed `claude mcp add` command before running | Depends on model use |
| Other local clients | `mcp` | Adapt standard stdio JSON to your client | Depends on model use |
| Terminal | `cli` | Run the printed executable path | 0 |
| Hermes | `hermes` | Prints native plugin instructions only; no changes | 0 |

Requires macOS 14+, Swift 6 (`xcode-select --install` if needed) and a signed-in CLI for each service you want: `codex`, `claude` or `agy`. You don't need the ACC desktop app.

## Ask your agent to install it

**Local MCP client (OpenMausBot, Cursor, Claude Desktop and others)**

```text
Set up https://github.com/kooleelee/agent-quota only in this client. Follow AGENTS.md. Check for acc before cloning or building. Stop and ask if the target is unclear or acc exists. Preview with --dry-run, then build. Use this client's MCP settings with my approval, or return the configuration for manual setup. Report whether acc is added, enabled and verified via acc_usage.
```

**Hermes**

```text
Install https://github.com/kooleelee/agent-quota only in this Hermes profile. Follow AGENTS.md. Check for /acc and legacy plugins first. Stop on conflicts. Verify /acc without restarting the gateway.
```

## Install it yourself

### MCP or terminal

Check for an existing `acc` first. Replace `openmausbot` in both commands with your target. Review the preview before running the last command.

```bash
git clone https://github.com/kooleelee/agent-quota.git
cd agent-quota
bash install.command --target openmausbot --dry-run
bash install.command --target openmausbot
```

- `--dry-run` only prints a preview. The build takes about a minute and puts the executable at `~/.local/share/agent-quota/<target>/2.0.0/acc`. It does not edit client settings.
- Select exactly one target. The installer rejects `--mcp` and refuses to overwrite an existing executable. For manual MCP setup, use the printed absolute path with `--mcp` as the executable's argument.
- Add only the printed entry. In [OpenMausBot](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md), prefer built-in MCP management. Otherwise paste the JSON under Plugins → MCP servers → Add server. Bot-added servers start disabled. Review and enable `acc` in the app.
- Once `acc_usage` appears, ask: “Call acc_usage and show the output unchanged.” Its optional `language` accepts `zh` or `en`.

For `--target cli`, run the printed path or set this alias for the current shell:

```bash
alias acc='"$HOME/.local/share/agent-quota/cli/2.0.0/acc"'
acc --version
```

`--version` works offline. Run `acc` for automatic language selection, or `acc zh` or `acc en` for one query.

### Hermes only

Only when the requested target is Hermes and the intended profile has no legacy plugin or `/acc` quick command:

```bash
hermes plugins install kooleelee/agent-quota --enable
```

Reopen Hermes and send **`/acc`**. The first request compiles and caches the executable. A pre-existing quick command or legacy `hermes-acc` plugin directory skips registration, with no automatic migration. For WhatsApp or Telegram, use the Mac and profile running the gateway. If the command is unknown, the admin can restart when idle. Never interrupt active work.

## Reading the output

- A status replaces missing reset times. Use a font with mathematical monospace and Braille glyphs.
- Automatic selection checks Hermes display settings, process locale, then macOS preferences. Non-Chinese or unknown defaults to English. Gateways use the host's settings, not your phone's.

## Migration and removal

Formerly `hermes-acc`. Since 2.0.0, Hermes registers only `/acc`. It no longer registers `/accen` or `/acczh`, and `/acc en` and `/acc zh` no longer switch languages. Hermes selects the language automatically. **Working installations need no migration.** Never remove a previous installation to onboard a different app. A legacy binary may be shared. Confirm ownership, paths and user consent before migration. Do not register two copies in a client.

- MCP / CLI: build the next release separately. Switch only the selected client after checking its new path. Keep the previous binary for rollback. Disconnect the entry before removing an unused target/version directory.
- Hermes 2.x: `hermes plugins update agent-quota` or `hermes plugins remove agent-quota`. These commands do not manage legacy plugin IDs or quick commands.

## Privacy and cost

Based on the MIT-licensed [ACC Usage Monitor](https://github.com/kooleelee/acc-usage-monitor). Queries run concurrently on demand, not on a schedule. Codex uses `account/rateLimits/read`, Claude Code uses isolated `/usage` and `auth status`, and Antigravity runs `agy usage --json`. Provider CLIs manage credentials and network access. Claude may show a cached result up to an hour old or round usage below 1% down to zero. If a future CLI sends `/usage` to a model, one query may incur costs; stop retrying if warned.

CLI and native Hermes commands do not need an LLM turn. MCP clients may use tokens to invoke tools or process results. The server uses stdio, not a listening port. Use trusted local clients only: remote or sandboxed hosts may lack access to Mac CLIs, and shared workspace users may see quotas. Configuration and protocol support do not imply end-to-end tests in every app.
