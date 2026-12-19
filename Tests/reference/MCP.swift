import Foundation
import Darwin

extension AgentQuota {
    @MainActor static func serveMCP(defaultLayout: QuotaLayout) async {
        signal(SIGPIPE, SIG_IGN); let session = MCPSession(defaultLayout: defaultLayout)
        let batches = AsyncStream<[Data]> { cont in
            DispatchQueue.global(qos: .userInitiated).async {
                var buf = [UInt8](repeating: 0, count: 16_384), carry = Data(); let maxLine = 1_048_576
                while true {
                    let n = Darwin.read(STDIN_FILENO, &buf, buf.count)
                    if n < 0 { if errno == EINTR { continue }; break }; if n == 0 { break }
                    var chunk = [Data](), start = 0
                    for i in 0..<n where buf[i] == 10 {
                        if carry.isEmpty { chunk.append(i - start <= maxLine ? Data(buf[start..<i]) : Data("{".utf8)) }
                        else { carry.append(contentsOf: buf[start..<i]); chunk.append(carry.count <= maxLine ? carry : Data("{".utf8)); carry.removeAll(keepingCapacity: true) }
                        start = i + 1
                    }
                    if start < n { carry = carry.count + (n - start) <= maxLine + 1 ? carry + buf[start..<n] : Data(repeating: 123, count: maxLine + 1) }
                    if !chunk.isEmpty { cont.yield(chunk) }
                }
                if !carry.isEmpty { cont.yield([carry.count <= maxLine ? carry : Data("{".utf8)]) }; cont.finish()
            }
        }
        for await batch in batches { session.receiveBatch(batch) }; await session.flight?.value
    }
}

@MainActor private final class MCPSession {
    private static let versions = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
    private static let pfx = Array("{\"jsonrpc\":\"2.0\",\"id\":".utf8), pingTail = Array(",\"result\":{}}\n".utf8)
    private static let errParse = Array("{\"jsonrpc\":\"2.0\",\"id\":null,\"error\":{\"code\":-32700,\"message\":\"Parse error\"}}\n".utf8)
    private static let errReq = Array("{\"jsonrpc\":\"2.0\",\"id\":null,\"error\":{\"code\":-32600,\"message\":\"Invalid Request\"}}\n".utf8)
    private static let errHelp = Array(",\"result\":{\"isError\":true,\"content\":[{\"type\":\"text\",\"text\":\"Use only optional language (zh|en) and layout (chat|monospace) strings.\"}]}}\n".utf8)
    private let defaultLayout: QuotaLayout, toolsTail: [UInt8]
    private enum Key: Equatable { case str([UInt8]), int(Int64) }
    private var pending: [(key: Key, idBytes: [UInt8], english: Bool, layout: QuotaLayout)] = []
    private(set) var flight: Task<Void, Never>?

    init(defaultLayout: QuotaLayout) {
        self.defaultLayout = defaultLayout
        self.toolsTail = Array(",\"result\":{\"tools\":[{\"name\":\"acc_usage\",\"description\":\"Agent Quota · Remaining Codex, Claude Code and Antigravity (Gemini) quota on this Mac. Show the returned text to the user exactly as returned: do not translate, summarize, turn it into a table or add advice. With layout monospace, put it in a plain code block.\",\"inputSchema\":{\"type\":\"object\",\"properties\":{\"language\":{\"type\":\"string\",\"enum\":[\"zh\",\"en\"]},\"layout\":{\"type\":\"string\",\"enum\":[\"chat\",\"monospace\"],\"default\":\"\(defaultLayout.rawValue)\",\"description\":\"Use monospace for code blocks or terminals; chat for proportional text. Preserve spacing.\"}},\"additionalProperties\":false},\"annotations\":{\"readOnlyHint\":true,\"destructiveHint\":false,\"openWorldHint\":true}}]}}\n".utf8)
    }

    private func writeOut(_ bytes: [UInt8]) { guard !bytes.isEmpty else { return }; do { try FileHandle.standardOutput.write(contentsOf: Data(bytes)) } catch { exit(0) } }
    private func parseKey(_ val: JSONValue) -> (Key, [UInt8])? {
        if let s = val.string { var enc = [UInt8](); JSONValue.appendEscaped(s, to: &enc); return (.str(Array(s.utf8)), enc) }
        return val.int64.map { (.int($0), Array(String($0).utf8)) }
    }
    private func err(_ id: [UInt8], _ code: Int, _ msg: String, _ out: inout [UInt8]) { out += Self.pfx + id + ",\"error\":{\"code\":\(code),\"message\":".utf8; JSONValue.appendEscaped(msg, to: &out); out += "}}\n".utf8 }
    private func finish(_ rows: AgentQuota.Report) {
        var out = [UInt8]()
        for c in pending { out += Self.pfx + c.idBytes + ",\"result\":{\"content\":[{\"type\":\"text\",\"text\":".utf8; JSONValue.appendEscaped(AgentQuota.renderReport(rows, english: c.english, layout: c.layout, mcp: true), to: &out); out += "}]}}\n".utf8 }
        pending.removeAll(); flight = nil; writeOut(out)
    }
    func receiveBatch(_ lines: [Data]) { var out = [UInt8](); out.reserveCapacity(lines.count * 96); for l in lines { receive(l, &out) }; writeOut(out) }

    private func receive(_ data: Data, _ out: inout [UInt8]) {
        guard data.contains(where: { $0 > 32 }) else { return }
        guard let root = JSONValue.parse(data) else { out += Self.errParse; return }
        guard root.object != nil, root["jsonrpc"]?.string == "2.0", let method = root["method"]?.string else { out += Self.errReq; return }
        guard let rawId = root["id"] else { if method == "notifications/cancelled", let rid = root["params"]?["requestId"], let (k, _) = parseKey(rid) { pending.removeAll { $0.key == k } }; return }
        guard let (key, idB) = parseKey(rawId), !pending.contains(where: { $0.key == key }) else { out += Self.errReq; return }
        let rp = root["params"]; guard rp == nil || { if case .null = rp! { true } else { rp!.object != nil } }() else { err(idB, -32602, "Invalid params", &out); return }
        let params: JSONValue = (rp?.object != nil) ? rp! : .object([])
        switch method {
        case "ping": out += Self.pfx + idB + Self.pingTail
        case "tools/list": out += Self.pfx + idB + toolsTail
        case "initialize":
            let v = params["protocolVersion"]?.string ?? "", p = Self.versions.contains(v) ? v : Self.versions[0]
            out += Self.pfx + idB + ",\"result\":{\"protocolVersion\":\"\(p)\",\"capabilities\":{\"tools\":{}},\"serverInfo\":{\"name\":".utf8; JSONValue.appendEscaped(AgentQuotaIdentity.slug, to: &out); out += ",\"version\":".utf8; JSONValue.appendEscaped(AgentQuota.version, to: &out); out += "}}}\n".utf8
        case "tools/call":
            let ra = params["arguments"]; guard params["name"]?.string == "acc_usage", ra == nil || { if case .null = ra! { true } else { ra!.object != nil } }() else { err(idB, -32602, "Expected acc_usage with an optional arguments object", &out); return }
            var lang: String?, lay: String?, bad = false
            for (k, v) in ra?.object ?? [] { if k == "language" { guard let s = v.string, s == "en" || s == "zh" else { bad = true; break }; lang = s } else if k == "layout" { guard let s = v.string else { bad = true; break }; lay = s } else { bad = true; break } }
            guard !bad, let layout = QuotaLayout(rawValue: lay ?? defaultLayout.rawValue) else { out += Self.pfx + idB + Self.errHelp; return }
            guard pending.count < 128 else { err(idB, -32000, "Too many pending calls", &out); return }
            pending.append((key, idB, useEnglish(lang), layout)); if flight == nil { flight = Task { finish(await AgentQuota.fetchReport()) } }
        default: err(idB, -32601, "Method not found", &out)
        }
    }
}
