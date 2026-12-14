import Foundation

@main struct ACC {
    static func main() async {
        if CommandLine.arguments.dropFirst().first == "--mcp" {
            await serveMCP()
        } else {
            print(await report())
        }
    }

    static func report() async -> String {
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
                            return prefix + group.windows.map(render).joined(separator: "\n")
                        }.joined(separator: "\n")
                        return (id, values.isEmpty ? "暂无额度数据" : values)
                    } catch let e as ProviderError {
                        switch e.kind {
                        case .cliNotFound: return (id, "未找到 \(id.cliName)")
                        case .authRequired: return (id, "请运行 \(id.loginHint) 登录")
                        case .timeout: return (id, "查询超时")
                        case .paused: return (id, "检测到模型调用，请先检查 Claude CLI 版本")
                        default: return (id, e.userMessage)
                        }
                    } catch { return (id, "查询失败") }
                }
            }
            for await (id, value) in group { rows[id] = value }
        }
        var lines = ["```", "剩余额度 · 距重置"]
        for provider in providers {
            let id = provider.id
            lines.append("\n" + (id == .antigravity ? "Antigravity (Gemini)" : id.displayName) + "\n" + (rows[id] ?? "查询失败"))
        }
        lines.append("```")
        return lines.joined(separator: "\n")
    }
}
