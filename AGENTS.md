# Agent Quota installation rules / 安装边界

## Hard stops / 何时停下

- A URL, repository name or installed app does not grant permission. Confirm one client and workspace from the request. If unclear, ask before writing. Never scan unrelated clients, credentials or profiles.
- Before cloning, previewing or building, check the intended target for an `acc` server, command or destination binary. Report any conflict, including known path and version, and ask. Never overwrite, remove, disable or migrate an installation without separate approval.
- Never copy tokens, login files, pairing data or private settings. Do not change allowlists, grant access to others, restart gateways or interrupt work.

## Target rules / 分目标接入

See [简体中文](README.md) or [English](README.en.md). Preview a new installation with `bash install.command --target TARGET --dry-run`, replacing TARGET with the selected name.

- MCP: build only for that client. Review the output. With approval, use the client's built-in MCP management to add just `acc` to the selected workspace. For Claude Code use `--scope local` in the selected project. If only user-wide registration is available, obtain separate consent first. Never replace the entire configuration. Without access, return the configuration or command and report manual setup pending.
- OpenMausBot: use `--target openmausbot`, never Hermes commands. Prefer built-in MCP management. Bot-added servers start disabled. Ask the user to review and enable the server in the app. For manual setup, paste the JSON under Plugins → MCP servers → Add server. [Client documentation](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md).
- Claude Code `/acc`: install the plugin, not an MCP build: `claude plugin marketplace add kooleelee/agent-quota`, then `claude plugin install agent-quota@agent-quota`. First check `claude plugin list` for agent-quota and for another `/acc`. The default scope is user-wide; obtain consent first or use `--scope project` / `--scope local`. Never edit Claude settings files directly. The `claude-code` MCP target remains for model-driven queries.
- CLI: use `--target cli`. Offer the printed alias without editing shell startup files.
- Hermes: only on explicit request. Check the active profile for `/acc`, `hermes-acc` and `agent-quota` first. The installer prints instructions only. Use the native plugin command from the README for a new installation.

## Verification / 验收

Report build, connection and query separately. For MCP, distinguish **added**, **enabled** and **verified**. Confirm `acc_usage` is listed in the chosen client before calling it with permission. For Hermes verify `/acc`; for the Claude Code plugin ask the user to send `/acc` in a new session (Claude Code shows it as a blocked prompt, a hook warning card in the desktop app or a fixed hook line in the terminal, and no model reply follows); for CLI check `--version` offline. A build, a config snippet or a tool listing does not prove a live quota query succeeded. Report partial failures without publishing private quota data.

## For contributors / 贡献者

Run `AGENT_QUOTA_BUILD_TEST=1 python3 -B -m unittest -v test_install test_runtime test_adapter test_claude_hook` in a scratch environment. This skips the optional SDK test. For full verification use Python 3.10+ with `mcp` installed and add `AGENT_QUOTA_SDK_TEST=1` before `python3`; a missing SDK then fails the run. These are offline contributor checks, not installation steps.
