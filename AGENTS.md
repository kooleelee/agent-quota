# Agent Quota · install or update / 安装与更新

For AI agents. When the user gives you this repository and says "install this", "update" or 「帮我安装这个」, follow this file. It covers a new installation and an update: check what is there, then take the matching row.

**Scope.** Install for the agent the user is talking to (you), for the current macOS user. Requires macOS 14+ and Swift 6 (`xcrun swiftc --version`; otherwise tell the user to run `xcode-select --install`). On other systems, stop and say so.

**Always.** Change only Agent Quota's own entry: the `agent-quota` plugin, the `/acc` command or the `acc` MCP server. Never rewrite a whole config file, copy tokens, logins or private settings, or touch other clients and profiles. Never restart a gateway or interrupt sessions. Keep the previous version for rollback. Stop and ask only when `acc` / `/acc` belongs to something other than Agent Quota, when you cannot tell which client you are, or when a step fails.

**Source checkout.** Only the rows that run `install.command` need it: use `~/.local/share/agent-quota/src`. Clone `https://github.com/kooleelee/agent-quota.git` there if it is missing, otherwise run `git -C ~/.local/share/agent-quota/src pull --ff-only`. If it has local changes or another origin, stop and ask.

## Hermes

Check `hermes plugins list` and `hermes config get quick_commands.acc`.

| Found | Do |
|---|---|
| plugin `agent-quota` | `hermes plugins update agent-quota` |
| `/acc` quick command that runs a program | In the checkout: `bash install.command --update-binary <that program>`. It replaces the program in place after checking it is Agent Quota, and keeps `<program>.v<old version>`. Do not edit the command or install the plugin. |
| neither | `hermes plugins install kooleelee/agent-quota --enable` (no `--ref`: a pinned install never auto-updates) |
| old plugin `hermes-acc` (the new plugin stays inactive beside it) | Stop and ask before removing it. |
| `/acc` that is not Agent Quota (`Not an Agent Quota program`) | Stop and ask. |

Ask the user to send `/acc`. A plugin install or update starts compiling in the background at once: usually 10–20 seconds, or 2–3 minutes for the first build in a profile. An `/acc` sent earlier waits up to 30 seconds, then replies that it is still compiling; ask the user to send it again a minute later. A new plugin loads into the running gateway without a restart; a terminal session that was already open needs a new session. If the install output asks for `hermes gateway restart`, pass that on and let the user restart when idle. An updated program takes effect at once. Plugins then update themselves daily (`hermes plugins auto-update`).

## Claude Code

Requires Claude Code 2.1.295 or later (`claude --version`); if it is older, ask the user to update Claude Code first. Check `claude plugin list`.

| Found | Do |
|---|---|
| `agent-quota@agent-quota` | `claude plugin marketplace update agent-quota`, then `claude plugin update agent-quota@agent-quota` |
| not installed | `claude plugin marketplace add kooleelee/agent-quota`, then `claude plugin install agent-quota@agent-quota` (user scope, so `/acc` also works in sessions without a folder) |
| another plugin or command named `acc` | Stop and ask. |

Leave an existing `acc` MCP server as it is. Ask the user to start a new session and send `/acc` (the new session compiles in the background; the first build takes 2–3 minutes), and tell them that success looks like a blocked prompt with the report and no model reply: a hook card in the desktop app, `UserPromptExpansion operation blocked by hook:` in the terminal.

## Other MCP clients

Targets: OpenMausBot `openmausbot`, Claude Desktop `claude-desktop`, Cursor `cursor`, VS Code `vscode`, Codex CLI `codex`, any other stdio client `mcp`.

1. In the checkout run `bash install.command --target <target>`. It builds `~/.local/share/agent-quota/<target>/<version>/agent-quota` (or reuses it), changes no client settings and prints the `acc` entry or command.
2. Register with the client's own MCP management, user-wide unless the user named a project:
   - no `acc`: add the printed entry;
   - `acc` runs an older Agent Quota (a path under `~/.local/share/agent-quota/`, or its `--version` prints `Agent Quota`): change only that entry's command and args to the printed values (Codex: `codex mcp remove acc`, then the printed `codex mcp add`). Keep the old version folder;
   - `acc` runs something else: stop and ask;
   - OpenMausBot: use `--target openmausbot`, never Hermes commands. Servers added by the bot start disabled, so ask the user to enable `acc` under Plugins → MCP servers ([guide](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md));
   - no permission to edit the client: give the user the printed entry and say setup is pending.
3. When `acc_usage` is listed (often only in a new session), call it once and show the text exactly as returned.

## Terminal only

`bash install.command --target cli`, then offer the printed alias. Do not edit shell startup files. Check with `<path> --version`.

## Report

In a few lines: installed, updated (old → new version) or already current; where; how to verify (`/acc` or `acc_usage`); how to roll back. Say separately whether it was built, registered, enabled and verified; a build or a tool listing is not a live query. Never post quota numbers publicly.

## For contributors / 贡献者

Run `AGENT_QUOTA_BUILD_TEST=1 python3 -B -m unittest discover -v -s Tests` in a scratch environment. This skips the optional SDK test. For full verification use Python 3.10+ with `mcp` installed and add `AGENT_QUOTA_SDK_TEST=1` before `python3`; a missing SDK then fails the run. These are offline contributor checks, not installation steps.
