# Hermes ACC · macOS

[简体中文](README.md) · **English**

Check remaining Codex, Claude Code and Antigravity (Gemini) quotas on your Mac. The three checks run in parallel on demand, with no polling. Requires macOS 14+, Swift 6 and signed-in official CLIs (`codex`, `claude`, `agy`). Run `xcode-select --install` if you need Apple's command line tools.

## Paste into Hermes

```text
Install and enable https://github.com/kooleelee/hermes-acc and test /accen. If a messaging gateway is running, tell me when to restart it safely. Do not interrupt active tasks.
```

A link alone does not authorize installation. Review the source before approving a third-party plugin. No separate ACC desktop app is required.

## Commands

Send `/accen` for English or `/acc` and `/acczh` for Simplified Chinese. The plugin also accepts `/acc en` and `/acc zh`; use the separate commands with the quick-command installer.

```text
Resets in · Remaining

Codex
𝟻𝚑 ⣿⣿⣿⣿⣿⣿⣀⣀ 𝟶𝟺𝚑 𝟸𝟼𝚖 76%
𝟽𝚍 ⣿⣿⣿⣿⣶⣀⣀⣀ 𝟶𝟼𝚍 𝟶𝟽𝚑 59%

Claude Code
𝟻𝚑 ⣿⣿⣿⣿⣿⣿⣿⣿ 𝟶𝟷𝚑 𝟻𝟿𝚖 100%
𝟽𝚍 ⣿⣿⣿⣿⣿⣿⣶⣀ 𝟶𝟸𝚍 𝟷𝟶𝚑 83%

Antigravity (Gemini)
𝟻𝚑 ⣿⣿⣿⣿⣿⣿⣿⣶ 𝟶𝟸𝚑 𝟶𝟾𝚖 96%
𝟽𝚍 ⣿⣿⣿⣿⣿⣿⣀⣀ 𝟶𝟻𝚍 𝟶𝟽𝚑 74%
```

Each row shows the window (5 hours or 7 days), remaining bar, reset countdown and remaining percentage. `04h 26m` means 4 hours and 26 minutes. Missing times show a dash and a status. Text uses Unicode mathematical monospace and Braille glyphs instead of relying on Markdown fences or repeated spaces. Font support varies.

## Install the Hermes plugin from a terminal

```bash
hermes plugins install kooleelee/hermes-acc --enable
```

Reopen Hermes and send `/accen`. The first run compiles and caches the executable under the active profile's `cache/hermes-acc`. Update with `hermes plugins update hermes-acc`; uninstall with `hermes plugins remove hermes-acc`.

### Alternative: local quick commands

Do not register both versions. From the source folder run `bash install.command`. Check `hermes config path` first. The installer adds commands to that profile and installs `${HERMES_HOME:-$HOME/.hermes}/bin/hermes-acc`. To remove, verify ownership and run `hermes config unset quick_commands.acc`, repeating for `accen` and `acczh` if installed. Then remove the binary. To upgrade, reinstall after removal.

### WhatsApp and other messaging gateways

Install on the Mac and profile running the gateway. Test locally first. Once live tasks finish, ask the admin to send `/restart` or run `hermes gateway restart --detach` in that profile, then check `hermes gateway status`. After reconnection, send `/accen`. If unknown, check `hermes plugins list` or `hermes config get quick_commands.accen` as appropriate. Do not bypass access controls or copy pairing data. Authorized users can see the host's quota.

## OpenMausBot, Claude Desktop and local stdio MCP clients

No Hermes installation required. On the signed-in Mac:

```bash
git clone https://github.com/kooleelee/hermes-acc.git
cd hermes-acc
bash install.command --mcp
```

The script builds `~/.local/share/hermes-acc/acc` and prints JSON with its absolute path. In [OpenMausBot](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md), paste it under **Plugins → MCP servers → Add server**. Elsewhere merge the `acc` entry into `mcpServers`. Ask the agent to call `acc_usage` with `{"language":"en"}` and show the result verbatim. The language is optional and defaults to `zh`. The server uses `--mcp` and opens no network port. It does not add a slash command. Update with `git pull --ff-only`, rerun the script and reconnect. Cloud or sandboxed agents must be able to run the command on the signed-in host. Do not expose it to untrusted workspaces.

## Privacy and costs

Built on the MIT-licensed ACC usage monitor. Hermes slash commands do not require an LLM turn. Codex uses `account/rateLimits/read`; Antigravity uses `agy usage --json`; Claude Code runs an isolated local `/usage` and `auth status`. The CLIs contact their providers. ACC does not read credentials directly. Claude may return a cached snapshot up to an hour old, or round usage under 1% down to zero. If a future CLI routes `/usage` to a model, a call may incur costs. Stop retrying if warned: the guard does not persist between launches. MCP clients may use tokens to request or summarize results. To avoid Agent inference, run `~/.local/share/hermes-acc/acc en` directly.
