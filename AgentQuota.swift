import Foundation

@main struct AgentQuota {
    static let version = "2.0.2"
    static func main() async {
        var args = Array(CommandLine.arguments.dropFirst())
        let usage = """
        Agent Quota · agent-quota [zh | en | --mcp | --version | --help]
        agent-quota          Automatic language / 自动选择语言
        agent-quota [zh|en] [--layout chat|monospace]    One CLI query / 仅本次终端查询
        agent-quota --mcp [--layout chat|monospace]    MCP default layout / MCP 默认布局
        """
        func invalid() -> Never {
            FileHandle.standardError.write(Data((usage + "\n").utf8))
            exit(2)
        }
        var layout: QuotaLayout?
        if args.count >= 2, args[args.count - 2] == "--layout" {
            guard let value = QuotaLayout(rawValue: args.removeLast()) else { invalid() }
            args.removeLast()
            layout = value
        }
        guard args.count <= 1 else { invalid() }
        switch args.first {
        case "--mcp": await serveMCP(defaultLayout: layout ?? .chat)
        case "--version" where layout == nil:
            #if QUOTA_FIXTURES
            print("Agent Quota \(version) [offline]")
            #else
            print("Agent Quota \(version)")
            #endif
        case "--help", "-h":
            guard layout == nil else { invalid() }
            print(usage)
        case nil, "zh", "en":
            let selected = layout ?? (isatty(STDOUT_FILENO) == 1 ? .monospace : .chat)
            print(await report(english: useEnglish(args.first), layout: selected))
        default: invalid()
        }
    }

    // Keep Claude's pause flag for the lifetime of this MCP process, not just one call.
    private static let providers = ProviderRegistry.makeDefaultProviders(version: version)

    private enum Output: Sendable {
        case groups([QuotaGroup])
        case message(String)
    }

    static func report(english: Bool, layout: QuotaLayout) async -> String {
        let failed = english ? "Query failed" : "查询失败"
        var rows = [ProviderID: Output]()
        await withTaskGroup(of: (ProviderID, Output).self) { group in
            for provider in providers {
                group.addTask {
                    let id = provider.id
                    do {
                        let snap = try await provider.fetch()
                        return (id, .groups(snap.groups))
                    } catch let e as ProviderError {
                        if english {
                            switch e.kind {
                            case .cliNotFound: return (id, .message("Not found: \(id.cliName)"))
                            case .authRequired: return (id, .message("Sign in: \(id.loginHint)"))
                            case .timeout: return (id, .message("Timed out"))
                            case .paused: return (id, .message("Model call detected. Do not retry until you check your Claude CLI version."))
                            case .networkFailure: return (id, .message("Network unavailable"))
                            case .invalidResponse: return (id, .message("Unexpected CLI response"))
                            default: return (id, .message(failed))
                            }
                        }
                        switch e.kind {
                        case .cliNotFound: return (id, .message("未找到 \(id.cliName)"))
                        case .authRequired: return (id, .message("请运行 \(id.loginHint) 登录"))
                        case .timeout: return (id, .message("查询超时"))
                        case .paused: return (id, .message("检测到模型调用，请勿重试，先检查 Claude CLI 版本"))
                        default: return (id, .message(e.userMessage))
                        }
                    } catch { return (id, .message(failed)) }
                }
            }
            for await (id, value) in group { rows[id] = value }
        }
        let terminal = layout == .monospace
        let widths = rows.values.flatMap { output -> [Int] in
            guard case let .groups(groups) = output else { return [] }
            return groups.flatMap(\.windows).map { periodLabel($0).count }
        }
        let width = max(2, widths.max() ?? 2)
        var lines = [quotaHeading(english: english, terminal: terminal, periodWidth: width)]
        for provider in providers {
            let id = provider.id
            lines.append("\n" + (id == .antigravity ? "Antigravity (Gemini)" : id.displayName))
            switch rows[id] {
            case .message(let message): lines.append(message)
            case .groups(let groups):
                let visible = groups.filter { !$0.windows.isEmpty }
                if visible.isEmpty { lines.append(english ? "No quota data" : "暂无额度数据") }
                for group in visible {
                    if visible.count > 1 { lines.append(group.shortTitle) }
                    for window in group.windows {
                        lines.append(render(window, english: english, terminal: terminal, periodWidth: width))
                    }
                }
            case nil: lines.append(failed)
            }
        }
        return lines.joined(separator: "\n")
    }
}
