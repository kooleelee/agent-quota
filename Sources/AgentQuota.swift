import Foundation

@main struct AgentQuota {
    static let version = AgentQuotaVersion.value
    static func main() async {
        var args = Array(CommandLine.arguments.dropFirst())
        let usage = """
        Agent Quota · agent-quota [zh|en] [--layout chat|monospace] | --mcp | --version | --help
        agent-quota                                    Automatic language / 自动选择语言
        agent-quota [zh|en] [--layout chat|monospace]  Language and layout for this query / 指定本次查询的语言和布局
        agent-quota --mcp [--layout chat|monospace]    MCP server and its default layout / MCP 服务及默认布局
        """
        func invalid() -> Never {
            try? FileHandle.standardError.write(contentsOf: Data((usage + "\n").utf8))
            exit(2)
        }
        // `--layout X` may appear anywhere, at most once, like the Claude Code /acc options.
        var layout: QuotaLayout?
        if let index = args.firstIndex(of: "--layout") {
            guard index + 1 < args.count, let value = QuotaLayout(rawValue: args[index + 1]) else { invalid() }
            args.removeSubrange(index...index + 1)
            layout = value
        }
        guard args.count <= 1, !args.contains("--layout") else { invalid() }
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
        case let preference where preference.map(isLanguagePreference) ?? true:
            let selected = layout ?? (isatty(STDOUT_FILENO) == 1 ? .monospace : .chat)
            print(renderReport(await fetchReport(), english: useEnglish(preference), layout: selected))
        default: invalid()
        }
    }

    // Keep Claude's pause flag for the lifetime of this MCP process, not just one call.
    private static let providers = ProviderRegistry.makeDefaultProviders(version: version)

    enum Output: Sendable {
        case snapshot(ProviderSnapshot)
        case failure(ProviderErrorKind)
    }

    typealias Report = [ProviderID: Output]

    static func fetchReport() async -> Report {
        var rows = [ProviderID: Output]()
        await withTaskGroup(of: (ProviderID, Output).self) { group in
            for provider in providers {
                group.addTask {
                    let id = provider.id
                    do {
                        let snap = try await provider.fetch()
                        return (id, .snapshot(snap))
                    } catch let e as ProviderError {
                        return (id, .failure(e.kind))
                    } catch { return (id, .failure(.processFailed)) }
                }
            }
            for await (id, value) in group { rows[id] = value }
        }
        return rows
    }

    static func renderReport(_ rows: Report, english: Bool, layout: QuotaLayout, mcp: Bool = false) -> String {
        let terminal = layout == .monospace
        let widths = rows.values.flatMap { output -> [Int] in
            guard case let .snapshot(snapshot) = output else { return [] }
            return snapshot.groups.flatMap(\.windows).map { periodLabel($0).count }
        }
        let width = max(2, widths.max() ?? 2)
        var lines = [quotaHeading(english: english, terminal: terminal, periodWidth: width)]
        for provider in providers {
            let id = provider.id
            lines.append("\n" + id.displayName)
            switch rows[id] {
            case .failure(let kind): lines.append(kind.message(for: id, english: english, mcp: mcp))
            case .snapshot(let snapshot):
                if snapshot.usingOverage {
                    lines.append(english ? "⚠ Extra usage billing is active" : "⚠ 正在使用超额按量计费")
                }
                let visible = snapshot.groups.filter { !$0.windows.isEmpty }
                if visible.isEmpty { lines.append(english ? "No quota data" : "暂无额度数据") }
                for (group, title) in zip(visible, groupTitles(visible)) {
                    if visible.count > 1 { lines.append(title) }
                    for window in group.windows {
                        lines.append(render(window, terminal: terminal, periodWidth: width))
                    }
                }
            case nil: lines.append(english ? "Query failed" : "查询失败")
            }
        }
        return lines.joined(separator: "\n")
    }
}

extension ProviderErrorKind {
    func message(for id: ProviderID, english: Bool, mcp: Bool) -> String {
        switch self {
        case .cliNotFound: return english ? "Not found: \(id.cliName)" : "未找到 \(id.cliName)"
        case .authRequired: return english ? "Sign in: \(id.loginHint)" : "请运行 \(id.loginHint) 登录"
        case .invalidConfiguration:
            // Name the variable so the user knows which override to fix.
            guard let name = id.configVariable else {
                return english ? "Invalid or unsafe configuration directory" : "配置目录无效或不安全"
            }
            return english ? "Invalid or unsafe \(name)" : "\(name) 无效或不安全"
        case .networkFailure: return english ? "Network unavailable" : "网络不可用"
        case .timeout: return english ? "Timed out" : "查询超时"
        case .invalidResponse: return english ? "Unexpected CLI response" : "无法识别返回数据"
        case .outputLimitExceeded: return english ? "Response too large" : "返回数据过大"
        case .processFailed: return english ? "Query failed" : "查询失败"
        case .cancelled: return english ? "Query cancelled" : "查询已取消"
        case .paused:
            if mcp {
                return english ? "Model call detected (may incur cost). Claude queries paused in this process. Check your Claude CLI version before restarting."
                    : "检测到模型调用（可能计费），本进程已暂停 Claude 查询。请先检查 Claude CLI 版本再重启。"
            }
            return english ? "Model call detected (may incur cost). Do not retry until you check your Claude CLI version."
                : "检测到模型调用（可能计费），请勿重试，先检查 Claude CLI 版本。"
        }
    }
}
