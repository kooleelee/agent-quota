import Foundation

extension AgentQuota {
    @MainActor static func serveMCP(defaultLayout: QuotaLayout) async {
        // A client that closes the pipe early ends the server quietly instead of killing it with SIGPIPE.
        signal(SIGPIPE, SIG_IGN)
        let session = MCPSession(defaultLayout: defaultLayout)
        while let line = await session.nextLine() {
            session.receive(line)
        }
        // Piped clients may close stdin before reading the final responses.
        await session.flight?.value
    }
}

// Keep all protocol state and writes on one actor. No socket, no shell and no result cache.
@MainActor private final class MCPSession {
    typealias Object = [String: Any]
    private let versions = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
    private let defaultLayout: QuotaLayout
    private enum RequestKey: Hashable {
        case string([UInt8]) // JSON-RPC IDs must not use Swift String's canonical equivalence.
        case integer(Int64)
    }
    private var pending: [RequestKey: (id: Any, english: Bool, layout: QuotaLayout)] = [:]
    private(set) var flight: Task<Void, Never>?

    init(defaultLayout: QuotaLayout) { self.defaultLayout = defaultLayout }

    func nextLine() async -> String? {
        // One outstanding read: no unbounded queue, no blocking on the actor or Swift task pool.
        await withCheckedContinuation { continuation in
            DispatchQueue.global().async { continuation.resume(returning: readLine()) }
        }
    }

    private func send(_ response: Object) {
        guard var data = try? JSONSerialization.data(withJSONObject: response) else { return }
        data.append(10)
        do {
            try FileHandle.standardOutput.write(contentsOf: data)
        } catch {
            exit(0) // The client is gone; nobody is left to read a reply.
        }
    }

    private func reject(_ code: Int, _ message: String) {
        send(["jsonrpc":"2.0", "id":NSNull(), "error":["code":code, "message":message] as Object])
    }

    /// An omitted or null `params` / `arguments` means no values; anything else must be an object.
    private func object(_ value: Any?) -> Object? {
        value == nil || value is NSNull ? Object() : value as? Object
    }

    private func requestKey(_ id: Any) -> RequestKey? {
        if let string = id as? String { return .string(Array(string.utf8)) }
        guard let n = id as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(),
              let value = Int64(n.stringValue) else { return nil }
        return .integer(value)
    }

    private func finish(_ rows: AgentQuota.Report) {
        for call in pending.values {
            let text = AgentQuota.renderReport(rows, english: call.english, layout: call.layout, mcp: true)
            send(["jsonrpc":"2.0", "id":call.id, "result":["content":[["type":"text", "text":text]]]])
        }
        pending.removeAll()
        flight = nil
    }

    func receive(_ line: String) {
        guard !line.allSatisfy(\.isWhitespace) else { return }
        guard let json = try? JSONSerialization.jsonObject(with: Data(line.utf8), options: .fragmentsAllowed) else {
            reject(-32700, "Parse error")
            return
        }
        guard let request = json as? Object, request["jsonrpc"] as? String == "2.0",
              let method = request["method"] as? String else {
            reject(-32600, "Invalid Request")
            return
        }
        guard let id = request["id"] else {
            if method == "notifications/cancelled", let params = request["params"] as? Object,
               let value = params["requestId"], let key = requestKey(value) {
                // Unsubscribe only this caller. Even the last cancellation must not interrupt
                // token renewal or bypass detection of an unexpected model call.
                pending.removeValue(forKey: key)
            }
            return
        }
        guard let key = requestKey(id), pending[key] == nil else {
            reject(-32600, "Invalid Request")
            return
        }
        guard let params = object(request["params"]) else {
            send(["jsonrpc":"2.0", "id":id, "error":["code":-32602,"message":"Invalid params"] as Object])
            return
        }
        var response: Object = ["jsonrpc":"2.0", "id":id]
        switch method {
        case "initialize":
            let version = params["protocolVersion"] as? String ?? ""
            response["result"] = ["protocolVersion": versions.contains(version) ? version : versions[0],
                "capabilities": ["tools": Object()],
                "serverInfo": ["name":AgentQuotaIdentity.slug, "version":AgentQuota.version]] as Object
        case "ping": response["result"] = Object()
        case "tools/list":
            // Clients route results through a model; ask it not to rewrite the aligned report.
            let tool: Object = ["name":"acc_usage", "description":"Agent Quota · Remaining Codex, Claude Code and Antigravity (Gemini) quota on this Mac. Show the returned text to the user exactly as returned: do not translate, summarize, turn it into a table or add advice. With layout monospace, put it in a plain code block.",
                "inputSchema": ["type":"object", "properties":[
                    "language":["type":"string", "enum":["zh","en"]] as Object,
                    "layout":["type":"string", "enum":QuotaLayout.allCases.map(\.rawValue),
                              "default":defaultLayout.rawValue,
                              "description":"Use monospace for code blocks or terminals; chat for proportional text. Preserve spacing."] as Object
                ], "additionalProperties":false] as Object,
                "annotations": ["readOnlyHint":true, "destructiveHint":false, "openWorldHint":true]]
            response["result"] = ["tools":[tool]]
        case "tools/call":
            guard params["name"] as? String == "acc_usage",
                  let args = object(params["arguments"]) else {
                response["error"] = ["code":-32602, "message":"Expected acc_usage with an optional arguments object"] as Object
                break
            }
            // Input schema errors belong in the tool result so the caller can correct them.
            guard args.keys.allSatisfy({ $0 == "language" || $0 == "layout" }),
                  let layoutName = (args["layout"] ?? defaultLayout.rawValue) as? String,
                  let layout = QuotaLayout(rawValue: layoutName),
                  args["language"] == nil || ["en","zh"].contains(args["language"] as? String ?? "") else {
                let help = "Use only optional language (zh|en) and layout (chat|monospace) strings."
                response["result"] = ["isError":true, "content":[["type":"text", "text":help]]] as Object
                break
            }
            guard pending.count < 128 else {
                response["error"] = ["code":-32000, "message":"Too many pending calls"] as Object
                break
            }
            pending[key] = (id, useEnglish(args["language"] as? String), layout)
            if flight == nil {
                flight = Task {
                    let rows = await AgentQuota.fetchReport()
                    finish(rows)
                }
            }
            return
        default: response["error"] = ["code":-32601, "message":"Method not found"] as Object
        }
        send(response)
    }
}
