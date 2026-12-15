# Agent Quota

**简体中文** · [English](README.en.md) · [安装边界 / AGENTS.md](AGENTS.md) · [v2.0.1](https://github.com/kooleelee/agent-quota/releases/tag/v2.0.1)

在 Mac 上一次查看 Codex、Claude Code 和 Antigravity（Gemini）还剩多少额度、多久重置。每行从左到右是周期、剩余进度条、剩余百分比和重置倒计时。

```text
剩余额度           距重置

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

## 在哪里查看额度？

例如，在 Cursor 里查 Codex 额度，目标就选 `cursor`。终端程序和 MCP 服务都叫 `acc`。MCP 客户端调用 `acc_usage`，不注册 `/acc`。终端和 Hermes 原生命令不需要模型生成回复；MCP 客户端让模型选择工具或整理结果时会消耗对话 Token。

|使用位置 | `--target` | 如何接入 | 对话 Token |
|---|---|---|---|
| OpenMausBot | `openmausbot` | 在客户端添加 `acc`，再启用 | 经模型调用时消耗 |
| Claude Desktop | `claude-desktop` | 将 `acc` 合并到 `mcpServers` | 经模型调用时消耗 |
| Cursor | `cursor` | 将 `acc` 合并到 MCP 配置的 `mcpServers` | 经模型调用时消耗 |
| VS Code | `vscode` | 将 `acc` 合并到 `mcp.json` 的 `servers` | 经模型调用时消耗 |
| Codex CLI | `codex` | 输出 `codex mcp add` 命令，确认后自行执行 | 经模型调用时消耗 |
| Claude Code | `claude-code` | 输出 `claude mcp add` 命令，确认后自行执行 | 经模型调用时消耗 |
| 其他本地 stdio 客户端 | `mcp` | 标准 MCP JSON，按客户端要求添加 | 经模型调用时消耗 |
| 终端 | `cli` | 输出可直接执行的本机路径 | 0 |
| Hermes | `hermes` | 只显示原生插件安装提示，不做任何更改 | 0 |

需要 macOS 14+ 和 Swift 6（可用 `xcode-select --install` 安装工具链）。想查哪家，就先登录对应的官方 CLI：`codex`、`claude` 或 `agy`。无需安装 ACC 桌面应用。

## 让 Agent 帮你安装

**本地 MCP 客户端（OpenMausBot、Cursor、Claude Desktop 等）**

```text
只在当前客户端接入 https://github.com/kooleelee/agent-quota 。遵守 AGENTS.md，先检查是否已有 acc，再下载和编译。目标不明确或已有同名条目就停下问我。先用 --dry-run 预览，再编译。经我确认后优先用客户端内置的 MCP 管理功能添加；无权限时给我手动配置。分别说明是否已添加、已启用、已通过 acc_usage 验证。
```

**Hermes 原生命令**

```text
只为当前 Hermes 配置安装 https://github.com/kooleelee/agent-quota 。遵守 AGENTS.md，先检查 /acc 和旧插件，有冲突就停下。安装后验证 /acc，不重启网关。
```

## 自己安装

### MCP 或终端

先检查目标客户端是否已有 `acc`。下面以 OpenMausBot 为例，其他目标请同时替换两处 `openmausbot`。核对预览后再运行最后一行。

```bash
git clone https://github.com/kooleelee/agent-quota.git
cd agent-quota
bash install.command --target openmausbot --dry-run
bash install.command --target openmausbot
```

- `--dry-run` 只显示预览。正式编译约需一分钟，程序保存在 `~/.local/share/agent-quota/<目标>/2.0.1/acc`，安装器不修改客户端设置。
- 一次只能指定一个目标。安装器拒绝 `--mcp`，也不会覆盖已有程序。手动配置 MCP 时，命令填输出的绝对路径，参数填 `--mcp`。
- 只添加输出中的 `acc` 条目，保留原配置。[OpenMausBot](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md) 优先用内置 MCP 管理功能；也可以把 JSON 粘贴到 Plugins → MCP servers → Add server。Bot 添加的服务默认关闭，请在应用内检查并启用 `acc`。
- 工具列表出现 `acc_usage` 后，发送「调用 acc_usage，原样显示结果」。可选参数 `language` 接受 `zh` 或 `en`。

如果选了 `--target cli`，直接运行安装器输出的路径，或为当前终端设置别名：

```bash
alias acc='"$HOME/.local/share/agent-quota/cli/2.0.1/acc"'
acc --version
```

`--version` 可离线检查版本。输入 `acc` 自动选择语言，`acc zh` 或 `acc en` 只指定本次查询的语言。

### 仅限 Hermes

只在目标确实是 Hermes，且当前配置没有旧插件或 `/acc` 快捷命令时执行：

```bash
hermes plugins install kooleelee/agent-quota --enable
```

重新打开 Hermes，发送 **`/acc`**。首次调用编译并缓存程序。插件检测到同名快捷命令或旧 `hermes-acc` 插件目录时跳过注册，不自动迁移。WhatsApp、Telegram 等需要在运行网关的 Mac 和对应配置中安装。若网关尚未识别命令，由管理员自行选择空闲时段重启；不要强制打断会话。

## 显示与语言

- **Claude Code 2.1.345**：v2.0.1 修复了 5 小时和每周额度的倒计时。即使 `/usage` 在百分比后插入 `8m of 5h` 或 `day 5 of 7`，也能读取后面的 `resets` 时间。旧版格式仍然支持。
- 没有重置时间时，`𝙵𝚞𝚕𝚕` 表示满额，`𝚄𝚗𝚔𝚗𝚘𝚠𝚗` 表示重置时间未知，不影响剩余百分比。即使显示 100%，只要有有效的重置时间，仍会显示倒计时。
- 终端和聊天窗口分别调整列间距。两种语言都用等宽的 `𝙵𝚞𝚕𝚕` 和 `𝚄𝚗𝚔𝚗𝚘𝚠𝚗`。到达重置时间时，中文显示「即将刷新」，英文显示 `𝙽𝚘𝚠`。字体需支持盲文点阵和数学等宽字符，实际对齐效果因客户端而异。
- 自动选择语言时依次参考 Hermes 界面设置、进程语言环境和 macOS 首选语言。非中文或无法识别时默认英文。网关读取主机设置，不读取手机语言。

## 旧版、更新与移除

本项目原名 `hermes-acc`，从 2.0.0 起，Hermes 只注册 `/acc`，不再注册 `/accen`、`/acczh`，也不再通过 `/acc en` 或 `/acc zh` 切换语言。语言由环境自动决定。**已有安装正常就不需要迁移。** 不要为安装到另一客户端而清理旧版。旧版独立 MCP 可能由多个客户端共用。迁移前要确认所有者、路径和用户意愿，勿将新旧版同时注册到同一客户端。

- MCP / CLI：新版本在不同目录编译。核对新路径后只切换选定客户端，保留旧版以便回退。移除时先断开对应条目，确认无人再使用后才删除该目标的版本目录。
- Agent Quota 2.x 的 Hermes 插件：`hermes plugins update agent-quota` 或 `hermes plugins remove agent-quota`，不适用于旧 ID 或快捷命令版。
- 旧版 Hermes 快捷命令：先用 `hermes config get quick_commands.acc` 核对目标。确认归属后，备份并仅更新该命令指向的程序，再发送 `/acc` 验证。无需同时安装插件。

## 隐私、成本与限制

基于 MIT 授权的 [ACC 用量监测](https://github.com/kooleelee/acc-usage-monitor)。按需并行查询，不轮询。Codex 使用 `account/rateLimits/read`；Claude Code 隔离运行 `/usage` 与 `auth status`；Antigravity 使用 `agy usage --json`。工具不直接读取登录凭证，各 CLI 自行连接官方服务。Claude 可能返回一小时内缓存、舍入小于 1% 的使用量；如未来 CLI 将 `/usage` 发给模型，单次查询可能计费，收到提示后勿重试。

终端与 Hermes 原生命令无需模型生成回复；MCP 客户端选择工具、处理结果可能消耗 Token。只启用本机可信客户端，MCP 使用 stdio，不监听端口。远程主机或沙箱可能无法访问 Mac 的 CLI；共享工作区成员可能看到用量。支持标准协议和配置格式，不代表已在每个客户端内逐一实测。
