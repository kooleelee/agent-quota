# Agent Quota

**简体中文** · [English](README.en.md) · [安装边界 / AGENTS.md](AGENTS.md)

在 Mac 上一次查看 **Codex、Claude Code、Antigravity（Gemini）** 的剩余额度和重置倒计时。可以在终端独立运行，也可以接入本地 MCP 客户端或使用 Hermes 原生命令。**使用 OpenMausBot 不需要 Hermes。**

## 发给你的 Agent

```text
请只在你当前所在的应用中接入 https://github.com/kooleelee/agent-quota 。先确认目标并遵守 AGENTS.md，不确定就先问我。遇到已有配置请停下，不得修改其他应用、卸载旧版或重启网关。完成后在目标应用内验证。
```

**专给 OpenMausBot**：

```text
仅为 OpenMausBot 接入 https://github.com/kooleelee/agent-quota 的本地 MCP。目标为 openmausbot，先预览，再检查本应用中是否已有 acc。有则只验证，不要覆盖。不要操作 Hermes。若不能在当前应用添加服务器，请给我 JSON。验证工具是 acc_usage。
```

只发送网址不表示授权。**目标是你正在使用的客户端，不是你想查额度的服务。** 例如从 Cursor 查 Codex 额度，应选 `cursor`。安装器不会扫描其他客户端、复制凭证、自动编辑客户端配置或启动网关。应用本身的安装器与第三方 Agent 仍有自己的权限，请核对确认提示。

## 选择一个目标

要求 macOS 14+、Swift 6（可用 `xcode-select --install` 安装工具链）、对应服务的官方 CLI 已登录：`codex`、`claude`、`agy`。无需运行原 ACC 桌面应用。

| 使用位置 | `--target` | 如何接入 |
|---|---|---|
| OpenMausBot | `openmausbot` | 复制 JSON 至 Plugins → MCP servers → Add server |
| Claude Desktop | `claude-desktop` | 将 `acc` 合并到 `mcpServers` |
| Cursor | `cursor` | 将 `acc` 合并到 MCP 配置的 `mcpServers` |
| VS Code | `vscode` | 将 `acc` 合并到 `mcp.json` 的 `servers` |
| Codex CLI | `codex` | 输出 `codex mcp add` 命令，确认后自行执行 |
| Claude Code | `claude-code` | 输出 `claude mcp add` 命令，确认后自行执行 |
| 其他本地 stdio 客户端 | `mcp` | 标准 MCP JSON，按客户端要求添加 |
| 终端 | `cli` | 输出可直接执行的本机路径 |
| Hermes | `hermes` | 只显示原生插件安装提示，不做任何更改 |

### MCP 与终端

以 [OpenMausBot](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md) 为例，其他客户端请替换目标名。先确认当前客户端没有同名服务器：

```bash
git clone https://github.com/kooleelee/agent-quota.git
cd agent-quota
bash install.command --target openmausbot --dry-run
bash install.command --target openmausbot
```

1. 预览不写入文件。正式执行只编译到 `~/.local/share/agent-quota/<目标>/2.0.0/acc`。不指定目标、指定多个目标、使用旧参数 `--mcp`、同一路径已有文件时均停止。编译可能需要约一分钟。
2. **生成配置不等于接入成功。** 仅在指定应用内添加输出的 `acc` 条目；不要覆盖整个配置。若需要手填，命令是输出中的绝对路径，参数为 `--mcp`（这是可执行程序的参数，不是安装参数）。
3. 确认工具列表出现 `acc_usage`，然后发「调用 acc_usage，原样显示结果」。MCP 不会注册 `/acc`。可选参数 `language` 接受 `zh` 或 `en`。终端版直接运行输出的命令，`--version` 可离线检查版本。

### 仅限 Hermes

只在目标确实是 Hermes，且当前配置没有旧插件或 `/acc` 快捷命令时执行：

```bash
hermes plugins install kooleelee/agent-quota --enable
```

重新打开 Hermes，发送 **`/acc`**。首次调用编译并缓存程序。插件检测到同名快捷命令或旧 `hermes-acc` 插件目录时跳过注册，不自动迁移。WhatsApp、Telegram 等需要在运行网关的 Mac 和对应配置中安装。若网关尚未识别命令，由管理员自行选择空闲时段重启；不要强制打断会话。

## 输出

```text
距重置 · 剩余额度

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

周期 → 剩余条 → 距离重置 → 剩余百分比。没有可靠时间时显示状态而不是猜测。自动选择语言：Hermes 界面设置优先，其次是进程语言环境与 macOS 首选语言；非中文或无法识别时默认英文。网关读取运行主机的环境，不读取手机语言。字体需支持数学等宽字符和盲文点阵。

## 旧版、更新与移除

本项目原名 `hermes-acc`，保留 `/acc` 和 `acc_usage`。**已有安装正常就不需要迁移。** 不要为安装到另一客户端而清理旧版。旧版独立 MCP 可能由多个客户端共用。迁移前要确认所有者、路径和用户意愿，勿将新旧版同时注册到同一客户端。

- MCP / CLI：新版本在不同目录编译。核对新路径后只切换选定客户端，保留旧版以便回退。移除时先断开对应条目，确认无人再使用后才删除该目标的版本目录。
- Hermes 2.x：`hermes plugins update agent-quota` 或 `hermes plugins remove agent-quota`，不适用于旧 ID 或快捷命令版。

## 隐私、成本与限制

基于 MIT 授权的 [ACC 用量监测](https://github.com/kooleelee/acc-usage-monitor)。按需并行查询，不轮询。Codex 使用 `account/rateLimits/read`；Claude Code 隔离运行 `/usage` 与 `auth status`；Antigravity 使用 `agy usage --json`。工具不直接读取登录凭证，各 CLI 自行连接官方服务。Claude 可能返回一小时内缓存、舍入小于 1% 的使用量；如未来 CLI 将 `/usage` 发给模型，单次查询可能计费，收到提示后勿重试。

终端与 Hermes 原生命令无需模型生成回复；MCP 客户端选择工具、处理结果可能消耗 Token。只启用本机可信客户端，MCP 使用 stdio，不监听端口。远程主机或沙箱可能无法访问 Mac 的 CLI；共享工作区成员可能看到用量。支持标准协议和配置格式，不代表已在每个客户端内逐一实测。
