# Hermes ACC · macOS

**简体中文** · [English](README.en.md)

`/acc` 或 `/acczh` 中文 · `/accen` English。插件版也可以发 `/acc en`、`/acc zh`，快捷命令版请用独立命令。

在 Hermes 单独发送 `/acc`，并行查看 Codex、Claude Code、Antigravity（Gemini）的剩余额度和倒计时。只在查询时运行。也提供给 OpenMausBot 等本地 Agent 使用的标准 MCP 工具。

## 直接发给 Hermes 安装

复制下面这一行到聊天框，无需手动下载文件：

```text
请安装并启用 https://github.com/kooleelee/hermes-acc ，验证 /acc。如果有运行中的消息网关，请提示我何时安全重启，不要强制中断任务。
```

只发 `https://github.com/kooleelee/hermes-acc` 也可以让支持读取 GitHub 的 Agent 查看项目，但网址本身不是安装授权。如果它询问用途，回复「安装并启用」。请在信任源码后确认安装。若已安装旧版插件，请用 `hermes plugins update hermes-acc`，不要同时安装快捷命令版。

## 显示示例

```text
距重置 · 剩余额度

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

从左到右：周期（5 小时 / 7 天）、剩余条、倒计时、剩余百分比。`04h 26m` 表示还有 4 小时 26 分钟。没有有效时间时以 `—` 和状态说明代替。布局不依赖 Markdown 代码围栏或连续空格；需设备字体支持数学等宽字符及盲文点阵。

## OpenMausBot、Claude Desktop 及其他支持本地 stdio MCP 的 Agent

在已登录各家 CLI 的 Mac 上运行（macOS 14+、Swift 6，无需 Hermes）：

```bash
git clone https://github.com/kooleelee/hermes-acc.git
cd hermes-acc
bash install.command --mcp
```

1. 安装脚本编译并放置 `~/.local/share/hermes-acc/acc`，输出含绝对路径的 `mcpServers` JSON，不改动客户端配置。
2. [OpenMausBot](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md)：在 **Plugins → MCP servers → Add server** 粘贴输出的 JSON，确认连接后在新任务中发送「调用 acc_usage，原样显示结果」。其他客户端将 `acc` 合并到现有 `mcpServers`，不要覆盖其他服务。
3. 如果已有本地 Hermes 快捷命令版 v1.4.0，可直接用其可执行文件的绝对路径和参数 `--mcp`。升级独立版用 `git pull --ff-only` 后重跑安装脚本并重连。

MCP 只提供 `acc_usage`（可选参数 `language`：`zh` 默认或 `en`），不开放网络端口，不自动注册 `/acc`。工具跑在启动它的主机上，云端或隔离虚拟机不能直接读取 Mac 上的额度；不要向共享工作区开放。Agent 选择工具、读取结果或生成回复可能消耗模型 Token。要完全避开 Agent 推理，可直接在终端执行 `~/.local/share/hermes-acc/acc`。

## Hermes 终端安装（推荐插件版）

需要 macOS 14+、Swift 6 和已登录的官方 CLI。没有 Swift 时可先运行 `xcode-select --install`。在终端执行：

```bash
hermes plugins install kooleelee/hermes-acc --enable
```

重开 Hermes，单独发送 `/acc`。首次 `/acc` 自动编译并在当前配置的 cache/hermes-acc 下缓存可执行文件。需要 Swift 6 和本机已登录的官方 CLI。卸载用 `hermes plugins remove hermes-acc`。与下面的快捷命令方式二选一，勿重复注册。WhatsApp 等渠道需配置本机网关并允许执行该命令。

## 本地快捷命令安装
1. 需要 macOS 14+、Swift 6 工具链（没有则在终端运行 `xcode-select --install`）、支持 quick_commands 的 Hermes。分别安装并登录官方 `codex`、`claude`、`agy`。不需要 ACC 桌面应用。
2. 解压后在该目录打开终端，运行 `bash install.command`。也可把解压后的文件夹拖到终端中 `cd ` 后面，回车再执行。安装器本地编译，写入当前 `${HERMES_HOME:-$HOME/.hermes}/bin/hermes-acc`，用 `hermes config set` 注册快捷命令，不覆盖同名项。默认使用本机默认配置；其他配置请先确认 `hermes config path` 与 HERMES_HOME 对应。
3. 若输入 `/acc` 没有出现用户命令，完全退出并重开 Hermes。只在自己信任的本地配置使用；共享网关的有权限用户也可能查看额度。远程后端查询的是后端机器。

## WhatsApp：首次安装、启用或插件升级后
1. 在运行 WhatsApp 网关的 Mac 上安装，使用网关对应的 Hermes profile。远程网关不能查询另一台电脑的额度。无需复制登录文件或授权配置。
2. 先在本地发送 `/acc`。若网关已运行，等任务结束，由管理员在 WhatsApp 发送 `/restart`，重连后发送 `/acc`。若无法使用 `/restart`，在相同配置下运行 `hermes gateway restart --detach`，再用 `hermes gateway status` 确认。不要强制中断活动任务。未运行的网关正常启动即可。
3. 仍提示 Unknown command 时，检查同一配置下 `hermes plugins list` 中 hermes-acc 已启用；快捷命令版则用 `hermes config get quick_commands.acc`。权限不足时请管理员检查命令策略，不要开放所有命令。

## 数据和成本
复用 MIT 授权 ACC 用量监测的 Swift 查询核心。Hermes 通过插件命令或本地 exec 直接展示，正常不发模型请求。Codex 读取 app-server 的 account/rateLimits/read；Antigravity 运行 agy usage --json；Claude Code 隔离运行本地 /usage 和 auth status，不保存对话。CLI 自行访问官方服务；本工具不读取密钥，不上传到第三方。Claude 断网或限流可能返回一小时内快照，低于 1% 的使用可能显示 100% 剩余。若未来 Claude 改为模型回答，单次调用可能产生费用，检测到模型调用警告后请勿重复查询。本工具每次独立启动，不跨次保存暂停状态。

## 本地快捷命令卸载或升级
确认是本工具后执行 `hermes config unset quick_commands.acc`，并对已注册的 `accen`、`acczh` 分别执行同样操作，再删除当前 Hermes 配置目录下的 `bin/hermes-acc`。升级时重新安装。请勿分享 Hermes 配置或登录文件。