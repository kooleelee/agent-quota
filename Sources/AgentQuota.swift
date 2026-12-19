import Foundation

@main struct AgentQuota {
    static let version = AgentQuotaVersion.value
    private static let providers = ProviderRegistry.makeDefaultProviders(version: version)
    enum Output: Sendable { case snapshot(ProviderSnapshot), failure(ProviderErrorKind) }
    typealias Report = [ProviderID: Output]

    static func main() async {
        var args = Array(CommandLine.arguments.dropFirst())
        let usage = "Agent Quota · agent-quota [zh|en] [--layout chat|monospace] | --mcp | --version | --help\nagent-quota                                    Automatic language / 自动选择语言\nagent-quota [zh|en] [--layout chat|monospace]  Language and layout for this query / 指定本次查询的语言和布局\nagent-quota --mcp [--layout chat|monospace]    MCP server and its default layout / MCP 服务及默认布局"
        func invalid() -> Never { try? FileHandle.standardError.write(contentsOf: Data((usage + "\n").utf8)); exit(2) }
        var layout: QuotaLayout?
        if let idx = args.firstIndex(of: "--layout") { guard idx + 1 < args.count, let v = QuotaLayout(rawValue: args[idx + 1]) else { invalid() }; args.removeSubrange(idx...idx + 1); layout = v }
        guard args.count <= 1, !args.contains("--layout") else { invalid() }
        switch args.first {
        case "--mcp": await serveMCP(defaultLayout: layout ?? .chat)
        case "--version" where layout == nil:
            #if QUOTA_FIXTURES
            print("Agent Quota \(version) [offline]")
            #else
            print("Agent Quota \(version)")
            #endif
        case "--help", "-h": guard layout == nil else { invalid() }; print(usage)
        case let pref where pref.map(isLanguagePreference) ?? true: print(renderReport(await fetchReport(), english: useEnglish(pref), layout: layout ?? (isatty(STDOUT_FILENO) == 1 ? .monospace : .chat)))
        default: invalid()
        }
    }

    static func fetchReport() async -> Report {
        await withTaskGroup(of: (ProviderID, Output).self) { g in
            for p in providers { g.addTask { do { return (p.id, .snapshot(try await p.fetch())) } catch let e as ProviderError { return (p.id, .failure(e.kind)) } catch { return (p.id, .failure(.processFailed)) } } }
            var rows = Report(); for await (id, v) in g { rows[id] = v }; return rows
        }
    }

    static func renderReport(_ rows: Report, english: Bool, layout: QuotaLayout, mcp: Bool = false) -> String {
        let terminal = layout == .monospace
        let width = max(2, rows.values.flatMap { out -> [Int] in guard case let .snapshot(s) = out else { return [] }; return s.groups.flatMap(\.windows).map { periodLabel($0).count } }.max() ?? 2)
        var lines = [quotaHeading(english: english, terminal: terminal, periodWidth: width)]
        for provider in providers {
            let id = provider.id; lines.append("\n" + id.displayName)
            switch rows[id] {
            case .failure(let k): lines.append(k.message(for: id, english: english, mcp: mcp))
            case .snapshot(let snap):
                if snap.usingOverage { lines.append(english ? "⚠ Extra usage billing is active" : "⚠ 正在使用超额按量计费") }
                let vis = snap.groups.filter { !$0.windows.isEmpty }; if vis.isEmpty { lines.append(english ? "No quota data" : "暂无额度数据") }
                for (g, title) in zip(vis, groupTitles(vis)) { if vis.count > 1 { lines.append(title) }; for w in g.windows { lines.append(render(w, terminal: terminal, periodWidth: width)) } }
            case nil: lines.append(english ? "Query failed" : "查询失败")
            }
        }
        return lines.joined(separator: "\n")
    }
}

extension ProviderErrorKind {
    func message(for id: ProviderID, english: Bool, mcp: Bool) -> String {
        switch self {
        case .cliNotFound: english ? "Not found: \(id.cliName)" : "未找到 \(id.cliName)"
        case .authRequired: english ? "Sign in: \(id.loginHint)" : "请运行 \(id.loginHint) 登录"
        case .invalidConfiguration: id.configVariable.map { english ? "Invalid or unsafe \($0)" : "\($0) 无效或不安全" } ?? (english ? "Invalid or unsafe configuration directory" : "配置目录无效或不安全")
        case .networkFailure: english ? "Network unavailable" : "网络不可用"; case .timeout: english ? "Timed out" : "查询超时"
        case .invalidResponse: english ? "Unexpected CLI response" : "无法识别返回数据"; case .outputLimitExceeded: english ? "Response too large" : "返回数据过大"
        case .processFailed: english ? "Query failed" : "查询失败"; case .cancelled: english ? "Query cancelled" : "查询已取消"
        case .paused: mcp ? (english ? "Model call detected (may incur cost). Claude queries paused in this process. Check your Claude CLI version before restarting." : "检测到模型调用（可能计费），本进程已暂停 Claude 查询。请先检查 Claude CLI 版本再重启。")
                          : (english ? "Model call detected (may incur cost). Do not retry until you check your Claude CLI version." : "检测到模型调用（可能计费），请勿重试，先检查 Claude CLI 版本。")
        }
    }
}
