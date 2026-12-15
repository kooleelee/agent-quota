import Foundation

@main struct ACC {
    static let version = "2.0.1"
    static func main() async {
        let args = CommandLine.arguments.dropFirst()
        let usage = """
        Agent Quota · acc [zh | en | --mcp | --version | --help]
        acc           Automatic language / 自动选择语言
        acc zh|en     One CLI query in Chinese or English / 仅本次终端查询指定语言
        acc --mcp     Start the stdio MCP server / 启动本地 MCP 服务
        """
        if args.count > 1 { print(usage); exit(2) }
        switch args.first {
        case "--mcp": await serveMCP()
        case "--version": print("Agent Quota \(version)")
        case "--help", "-h": print(usage)
        default:
            if args.first?.hasPrefix("-") == true { print(usage); exit(2) }
            print(await report(english: useEnglish(args.first), terminal: isatty(STDOUT_FILENO) == 1))
        }
    }

    static func report(english: Bool, terminal: Bool = false) async -> String {
        let failed = english ? "Query failed" : "查询失败"
        let providers: [any UsageProvider] = [CodexProvider(timeoutSeconds: 20),
            ClaudeCodeProvider(timeoutSeconds: 14), AntigravityProvider(timeoutSeconds: 22)]
        var rows = [ProviderID: String]()
        await withTaskGroup(of: (ProviderID, String).self) { group in
            for provider in providers {
                group.addTask {
                    let id = provider.id
                    do {
                        let snap = try await provider.fetch()
                        let values = snap.groups.map { group in
                            let prefix = snap.groups.count > 1 ? group.shortTitle + "\n" : ""
                            return prefix + group.windows.map { render($0, english: english, terminal: terminal) }.joined(separator: "\n")
                        }.joined(separator: "\n")
                        return (id, values.isEmpty ? (english ? "No quota data" : "暂无额度数据") : values)
                    } catch let e as ProviderError {
                        if english {
                            switch e.kind {
                            case .cliNotFound: return (id, "Not found: \(id.cliName)")
                            case .authRequired: return (id, "Sign in: \(id.loginHint)")
                            case .timeout: return (id, "Timed out")
                            case .paused: return (id, "Model call detected. Check your Claude CLI version.")
                            case .networkFailure: return (id, "Network unavailable")
                            case .invalidResponse: return (id, "Unexpected CLI response")
                            default: return (id, failed)
                            }
                        }
                        switch e.kind {
                        case .cliNotFound: return (id, "未找到 \(id.cliName)")
                        case .authRequired: return (id, "请运行 \(id.loginHint) 登录")
                        case .timeout: return (id, "查询超时")
                        case .paused: return (id, "检测到模型调用，请先检查 Claude CLI 版本")
                        default: return (id, e.userMessage)
                        }
                    } catch { return (id, failed) }
                }
            }
            for await (id, value) in group { rows[id] = value }
        }
        var lines = [quotaHeading(english: english, terminal: terminal)]
        for provider in providers {
            let id = provider.id
            lines.append("\n" + (id == .antigravity ? "Antigravity (Gemini)" : id.displayName) + "\n" + (rows[id] ?? failed))
        }
        return lines.joined(separator: "\n")
    }
}