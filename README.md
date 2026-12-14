# Hermes ACC · macOS

在 Hermes 本地聊天框单独发送 `/acc`。返回 Codex、Claude Code、Antigravity（Gemini）的**剩余**百分比，每个周期单独一行，使用 ACC 原版中文相对倒计时；满额且未提供时间时显示「满额」。各家独立查询，互不阻塞。只在执行时查询，不自动轮询。

## 插件安装（推荐）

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
确认是本工具后执行 `hermes config unset quick_commands.acc`，再删除当前 Hermes 配置目录下的 `bin/hermes-acc`。升级时重新安装。请勿分享 Hermes 配置或登录文件。
