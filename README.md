# Agent Quota

**简体中文** · [English](README.en.md) · [Agent 安装说明 / AGENTS.md](AGENTS.md) · `v2.5.2` · [Releases](https://github.com/kooleelee/agent-quota/releases)

在 Mac 上一次查看 Codex、Claude Code 和 Antigravity（Gemini）还剩多少额度、多久重置。每行从左到右是周期、剩余进度条、剩余百分比和重置倒计时。

> **给 AI Agent**：安装或更新前，先读本仓库的 [AGENTS.md](AGENTS.md) 并照做。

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

## 安装或更新

对你正在用的 Agent（Hermes、Claude Code、OpenMausBot、Cursor 等）说一句：

```text
帮我安装这个 https://github.com/kooleelee/agent-quota
```

装过的话，同一句话会更新到最新版。Agent 按 [AGENTS.md](AGENTS.md) 判断是新装还是更新、该用哪种方式，只改 Agent Quota 自己的条目，并保留旧版以便回退。想自己动手，见下文「自己安装」。

## 在哪里查看额度？

例如，在 Cursor 里查 Codex 额度，目标就选 `cursor`。Agent Quota 的项目目录和可执行文件都叫 `agent-quota`。为兼容已有配置，MCP 服务键保留 `acc`，工具名为 `acc_usage`。Hermes 和 Claude Code 插件注册 `/acc`。终端、Hermes 原生命令和 Claude Code 插件不需要模型生成回复；MCP 客户端让模型选择工具或整理结果时会消耗对话 Token。

|使用位置 | `--target` | 如何接入 | 对话 Token |
|---|---|---|---|
| Claude Code `/acc` | 不需要 | `claude plugin` 安装插件，见下文 | 0 |
| OpenMausBot | `openmausbot` | 在客户端添加 `acc`，再启用 | 经模型调用时消耗 |
| Claude Desktop | `claude-desktop` | 将 `acc` 合并到 `mcpServers` | 经模型调用时消耗 |
| Cursor | `cursor` | 将 `acc` 合并到 MCP 配置的 `mcpServers` | 经模型调用时消耗 |
| VS Code | `vscode` | 将 `acc` 合并到 `mcp.json` 的 `servers` | 经模型调用时消耗 |
| Codex CLI | `codex` | 输出 `codex mcp add` 命令，确认后自行执行 | 经模型调用时消耗 |
| Claude Code | `claude-code` | 输出 `claude mcp add` 命令，确认后自行执行 | 经模型调用时消耗 |
| 其他本地 stdio 客户端 | `mcp` | 标准 MCP JSON，按客户端要求添加 | 经模型调用时消耗 |
| 终端 | `cli` | 输出可直接执行的本机路径 | 0 |
| Hermes | `hermes` | 只显示原生插件安装提示，不做任何更改 | 0 |

Claude Code 优先使用插件（零 Token）；`claude-code` 目标只在想让模型通过 MCP 查询时使用，安装器输出的命令默认 `--scope local`，需在目标项目目录执行。Codex 等客户端可能使用用户级配置。

需要 macOS 14+ 和 Swift 6（可用 `xcode-select --install` 安装工具链）。想查哪家，就先登录对应的官方 CLI：`codex`、`claude` 或 `agy`。Agent Quota 可独立运行，无需额外的桌面应用。

## 自己安装

### Claude Code `/acc`（插件）

在 Claude Code 中输入 `/acc`，由插件的本地 hook 直接显示报告，**不经过模型，不消耗对话 Token**。需要 Claude Code 2.1.295 或更高版本。

```bash
claude plugin marketplace add kooleelee/agent-quota
claude plugin install agent-quota@agent-quota
```

- 也可以在 Claude Code 里输入 `/plugin install agent-quota --marketplace kooleelee/agent-quota` 一步完成。默认装到用户级（所有项目可用）；只想装到当前项目时加 `--scope project` 或 `--scope local`。
- 新开会话后发送 **`/acc`**。首次使用会编译程序，约需半分钟到一分钟，之后每次只查询。程序缓存在 `~/.claude/plugins/data/` 下该插件的目录，卸载插件时一并删除。
- 可选参数：`/acc zh`、`/acc en` 指定语言，`/acc monospace`、`/acc chat` 指定布局。终端版默认等宽布局，桌面应用和 IDE 默认聊天布局。
- Claude Code 会把报告标为“已阻止的提示”：桌面应用显示为“钩子已阻止您的提示词”警告卡片，终端在报告上方显示 `UserPromptExpansion operation blocked by hook:`。这表示命令已由本地 hook 处理、未发给模型，属正常现象。
- 插件与 MCP 互不影响：已添加的 `acc` MCP 服务可以保留，供模型在对话中按需查询。
- 移除：`claude plugin uninstall agent-quota@agent-quota`。

### MCP 或终端

先检查目标客户端是否已有 Agent Quota（MCP 服务键 `acc`）。下面以 OpenMausBot 为例，其他目标请同时替换两处 `openmausbot`。核对预览后再运行最后一行。

```bash
git clone https://github.com/kooleelee/agent-quota.git
cd agent-quota
bash install.command --target openmausbot --dry-run
bash install.command --target openmausbot
```

- `--dry-run` 不写入文件。同版本已编译过时直接复用并再次输出接入方式；同版本目录中有其他 `agent-quota` 或 `acc`，或目标路径不安全时，预览与安装都会报错并停止。未指定目标时只显示终端使用说明。正式编译约需一分钟，程序保存在 `~/.local/share/agent-quota/<目标>/2.5.2/agent-quota`，安装器不修改客户端设置。
- 一次只能指定一个目标。安装器拒绝 `--mcp`，也不会覆盖已有程序。手动配置 MCP 时，命令填输出的绝对路径，参数按输出的 `args` 逐项填写。
- 只添加输出中的 `acc` 条目，保留原配置。[OpenMausBot](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md) 优先用内置 MCP 管理功能；也可以把 JSON 粘贴到 Plugins → MCP servers → Add server。Bot 添加的服务默认关闭，请在应用内检查并启用 `acc`。
- 工具列表出现 `acc_usage` 后，发送「调用 acc_usage，原样显示结果」。可选参数 `language` 接受 `zh` 或 `en`。

#### OpenMausBot 与代码块对齐

v2.0.2 的 `acc_usage` 支持可选参数 `layout`。如果用 Markdown 代码块显示，请发送：

> 调用 acc_usage，参数为 {"layout":"monospace"}。用纯文本代码块原样显示，保留所有空格。

- `monospace`：适合代码块和终端。百分比右对齐，每缺一位只补一个普通空格。新生成的 OpenMausBot 配置默认使用此模式。
- `chat`：适合普通聊天文字，直接显示，不要套代码块。其他 MCP 目标默认使用此模式。单次调用可覆盖默认值，不影响 Hermes `/acc`。
- **从 v2.0.1 升级**：旧版不支持 `layout`。先用当前源码编译，确认后只更新已有 `acc` 条目的程序路径与参数 `["--mcp", "--layout", "monospace"]`，再重新连接并刷新工具列表。不要添加第二个服务。暂不升级时，请让 Agent 直接输出文本，不套代码块。

#### 终端

以下命令适用于当前源码。v2.0.1 使用旧文件名 `acc`；已有安装请以安装器输出的路径为准，不要直接改名或重复安装。

如果选了 `--target cli`，直接运行安装器输出的路径，或为当前终端设置别名：

```bash
alias agent-quota='"$HOME/.local/share/agent-quota/cli/2.5.2/agent-quota"'
agent-quota --version
```

`--version` 可离线检查版本。输入 `agent-quota` 自动选择语言，`agent-quota zh` 或 `agent-quota en` 只指定本次查询的语言。终端默认等宽布局，管道和重定向默认聊天布局（含不换行空格）。可用 `agent-quota en --layout monospace` 或 `agent-quota --layout chat` 覆盖，`--layout` 可放在任意位置。无效参数不会查询额度，错误用法写入 stderr，退出码为 2。

### 仅限 Hermes

需要 Hermes 0.21.6 或更高版本。当前配置没有 `/acc` 快捷命令时，安装原生插件（不要加 `--ref`，否则会固定在该提交、不再自动更新）：

```bash
hermes plugins install kooleelee/agent-quota --enable
```

重新打开 Hermes，发送 **`/acc`**。首次调用编译并缓存程序。之后由 Hermes 每天自动更新（`hermes plugins auto-update`），也可以手动运行 `hermes plugins update agent-quota`。Agent Quota 也已收录在 Hermes 插件目录中：`hermes plugins install agent-quota` 安装经 Hermes 审核的版本，目录条目更新后才会升级。插件检测到同名快捷命令或旧 `hermes-acc` 插件目录时跳过注册，不自动迁移。WhatsApp、Telegram 等需要在运行网关的 Mac 和对应配置中安装。若网关尚未识别命令，由管理员自行选择空闲时段重启；不要强制打断会话。

## 显示与语言

- 周期标签如 `𝟷𝚍`、`𝟷𝟺𝚍` 和 `𝟺𝟻𝚖` 在中英文中保持一致。整份报告按最长周期标签调整列宽。无法识别的周期单独显示原名，周期列使用 `??`。
- **Claude Code 2.1.345**：v2.0.1 修复了 5 小时和每周额度的倒计时。即使 `/usage` 在百分比后插入 `8m of 5h` 或 `day 5 of 7`，也能读取后面的 `resets` 时间。旧版格式仍然支持。
- 没有重置时间时，`𝙵𝚞𝚕𝚕` 表示满额，`𝚄𝚗𝚔𝚗𝚘𝚠𝚗` 表示重置时间未知，不影响剩余百分比。即使显示 100%，只要有有效的重置时间，仍会显示倒计时。
- 终端和聊天窗口分别调整列间距。两种语言都用等宽的 `𝙵𝚞𝚕𝚕` 和 `𝚄𝚗𝚔𝚗𝚘𝚠𝚗`。到达重置时间时，中文显示「即将刷新」，英文显示 `𝙽𝚘𝚠`。字体需支持盲文点阵和数学等宽字符，实际对齐效果因客户端而异。
- 自动选择语言时依次参考 Hermes 界面设置、进程语言环境和 macOS 首选语言。非中文或无法识别时默认英文。网关读取主机设置，不读取手机语言。
- 为兼容旧版 Hermes 快捷命令，终端的单个语言参数也可以是空值、`auto` 或 BCP-47 代码（如 `zh-CN`、`pt-BR`），非中文按英文显示。因此任何两三个字母的词（如 `foo`）都会当作语言代码，按英文查询一次，而不会报用法错误。

## 旧版、更新与移除

Agent Quota 从 2.0.0 起在 Hermes 中只注册 `/acc`。语言由环境自动决定，不再使用其他命令或参数切换。**建议使用 Claude 的 MCP 用户升级到 v2.0.2 或更高版本，以获得进程内暂停保护。** 不要为安装到另一客户端而清理旧版。旧版独立 MCP 可能由多个客户端共用。迁移前要确认所有者、路径和用户意愿，勿将新旧版同时注册到同一客户端。

- MCP / CLI：安装器提示同一目标的其他版本，保留旧文件；同版本已有 `acc` 或 `agent-quota` 时拒绝写入。新版本在不同目录编译。核对新路径后只切换选定客户端，保留旧版以便回退。移除时先断开对应条目，确认无人再使用后才删除该目标的版本目录。
- Agent Quota 2.x 的 Hermes 插件：`hermes plugins update agent-quota` 或 `hermes plugins remove agent-quota`，不适用于旧 ID 或快捷命令版。
- Claude Code 插件：`claude plugin update agent-quota@agent-quota` 或 `claude plugin uninstall agent-quota@agent-quota`。只在版本号变化时更新。
- 旧版 Hermes 快捷命令：用 `hermes config get quick_commands.acc` 找到它运行的程序，在仓库目录执行 `bash install.command --update-binary <程序路径>`。安装器先确认它是 Agent Quota，再原地替换，并把旧程序保留为 `<程序路径>.v<旧版本>`；输出里有回滚命令。无需同时安装插件。

## 隐私、成本与限制

基于 MIT 授权的 [ACC 用量监测](https://github.com/kooleelee/acc-usage-monitor)。按需并行查询，不轮询。Codex 使用 `account/rateLimits/read`；Claude Code 隔离运行 `/usage`，仅在命令失败且原因不明确时用 `auth status` 辅助判断登录状态；Antigravity 使用 `agy usage --json`。工具不直接读取登录凭证，各 CLI 自行连接官方服务。Claude 可能返回一小时内缓存、舍入小于 1% 的使用量；如未来 CLI 将 `/usage` 发给模型，单次查询可能计费，收到提示后勿重试。

自动选择语言时，依次读取 Hermes 的 `display.language`、区域环境变量，以及 macOS 首选语言的第一项（`defaults read -g AppleLanguages`）。编译出的程序只继承主目录、用户、临时目录、区域、`PATH`、代理和各 CLI 的配置目录变量（`CODEX_HOME`、`CLAUDE_CONFIG_DIR`、`XDG_*`）。各家 CLI 拿到的 `PATH` 是重新组装、逐一检查过的系统与工具目录，而不是原样继承；`CODEX_HOME` 只传给 Codex，`CLAUDE_CONFIG_DIR` 只传给 Claude Code。

Antigravity 只显示非空的 Gemini 组。多个组按返回顺序分别显示组名和额度（最多 16 组，每组 8 个周期），单组不重复显示组名。组名经清理、截短后如有重名，按顺序加编号。周期根据服务返回的时长判断，不从组名或模型名猜测。

**暂停范围**：检测到模型调用后，当前 MCP 进程不再运行 Claude，Codex 和 Antigravity 仍可查询。检测发生在调用之后，不能防止首次费用。重启 MCP 会清除暂停状态；终端与 Hermes 每次查询都启动新进程，不跨进程保留暂停。请先确认 Claude CLI 版本及行为，再恢复查询。

终端、Hermes 原生命令和 Claude Code 插件的 `/acc` 无需模型生成回复；MCP 客户端选择工具、处理结果可能消耗 Token。只启用本机可信客户端，MCP 使用 stdio，不监听端口。远程主机或沙箱可能无法访问 Mac 的 CLI；共享工作区成员可能看到用量。支持标准协议和配置格式，不代表已在每个客户端内逐一实测。

**MCP 并发**：同一进程内重叠的 `acc_usage` 请求共享一次额度查询，各自选择语言和布局。查询期间仍可响应 `ping` 和 `tools/list`。取消通知只撤销对应请求的回复，不会中断凭证刷新或模型调用检测。服务忽略空白行，其他无法解析的 JSON 返回 `-32700`。最多同时等待 128 个查询请求。

`acc_usage` 的 `language`、`layout` 值无效或含未知字段时，返回 `isError: true` 的工具结果，不发起查询。未知工具或请求结构错误仍返回协议错误。

**自定义配置**：仅将 `CODEX_HOME` 交给 Codex、`CLAUDE_CONFIG_DIR` 交给 Claude。请使用自己拥有且不允许组或其他用户写入的绝对目录（非临时目录，父目录也需可信）。不安全时该服务停止查询，不切换到默认账户。Hermes 也会转发 `LC_CTYPE` 及 XDG 的配置、数据和缓存目录，不传递 API 密钥。Antigravity 登录请运行 `agy login`。

Hermes 在当前配置的 `cache/agent-quota` 内编译，Claude Code 插件在 `~/.claude/plugins/data/` 下该插件目录的 `cache` 内编译，两者都只转发上述环境变量。运行成功后尝试保留当前程序和最近的一份历史程序，不清理独立客户端安装。Codex、Antigravity 和 Claude 的查询超时分别为 20、22 和 20 秒。Claude 额外登录诊断最多 4 秒。检测到超额计费时会显示警告。

**Swift 编译缓存**：每个 MCP / CLI 目标在 `~/.local/share/agent-quota/<目标>/swift-modules` 下跨版本复用模块，Hermes 在当前配置的 `cache/agent-quota/swift-modules` 下复用，Claude Code 插件在插件数据目录（`${CLAUDE_PLUGIN_DATA}`）的 `cache/swift-modules` 下复用。目录仅限当前用户，不跨客户端共享，不存放额度或登录信息。安装器不会自动删除缓存；移除目标时，确认没有编译任务后可单独删除该目标的 `swift-modules`。

## 本地开发

仓库目录为 `agent-quota`，Swift 入口为 `AgentQuota.swift` 中的 `AgentQuota`。`install.command` 调用 `install_agent_quota.py`。以下命令在仓库根目录运行，安装测试使用临时目录。

以下离线测试包括安装器真实编译、Swift 解析与排版、Hermes 适配器、Claude Code hook、CLI 和 MCP。默认跳过可选的 Python SDK 测试。

版本号只在 `plugin.yaml` 修改，再运行 `python3 -B build_support.py --update-docs` 更新示例和 `.claude-plugin/plugin.json`。安装器、Hermes 与测试共用 `build_support.py`，在临时目录生成 Swift 版本号与查询超时配置。

```bash
AGENT_QUOTA_BUILD_TEST=1 python3 -B -m unittest -v test_install test_runtime test_adapter test_claude_hook
```

完整验证请使用已安装 `mcp` SDK（已验证 2.3.0）的 Python 3.10+，在 `python3` 前加 `AGENT_QUOTA_SDK_TEST=1`。显式启用后，缺少 SDK 会导致测试失败。`test_runtime.py` 使用独立测试程序和模拟 CLI 运行 `test_mcp.py`，不读取真实额度。若直接设置 `AGENT_QUOTA_SERVER` 指向正式程序运行 `test_mcp.py`，则会发起实际查询，请先确认授权与费用风险。
