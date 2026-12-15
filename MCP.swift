import Foundation

// Newline-delimited stdio MCP. Only one fixed, read-only tool; no listener or shell.
extension AgentQuota {
    @MainActor static func serveMCP(defaultLayout: QuotaLayout) async {
        typealias Object = [String: Any]
        let versions = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
        func send(_ response: Object) {
            guard var data = try? JSONSerialization.data(withJSONObject: response) else { return }
            data.append(10)
            FileHandle.standardOutput.write(data)
        }
        func reject(_ code: Int, _ message: String) {
            send(["jsonrpc":"2.0", "id":NSNull(), "error":["code":code, "message":message] as Object])
        }
        func validID(_ id: Any) -> Bool {
            if id is String { return true }
            guard let n = id as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return false }
            return Int64(n.stringValue) != nil
        }
        while let line = readLine() {
            guard let json = try? JSONSerialization.jsonObject(with: Data(line.utf8), options: .fragmentsAllowed) else {
                reject(-32700, "Parse error")
                continue
            }
            guard let request = json as? Object, request["jsonrpc"] as? String == "2.0",
                  let method = request["method"] as? String else {
                reject(-32600, "Invalid Request")
                continue
            }
            guard let id = request["id"] else { continue } // Notifications never receive a reply.
            guard validID(id) else {
                reject(-32600, "Invalid Request")
                continue
            }
            guard let params = (request["params"] ?? Object()) as? Object else {
                send(["jsonrpc":"2.0", "id":id, "error":["code":-32602,"message":"Invalid params"] as Object])
                continue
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
                let tool: Object = ["name":"acc_usage", "description":"Agent Quota · Remaining Codex, Claude Code and Antigravity quotas on this Mac.",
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
                      let args = (params["arguments"] ?? Object()) as? Object,
                      args.keys.allSatisfy({ $0 == "language" || $0 == "layout" }),
                      let layoutName = (args["layout"] ?? defaultLayout.rawValue) as? String,
                      let layout = QuotaLayout(rawValue: layoutName),
                      args["language"] == nil || ["en","zh"].contains(args["language"] as? String ?? "") else {
                    response["error"] = ["code":-32602, "message":"Expected acc_usage with optional language (zh|en) and layout (chat|monospace)"] as Object
                    break
                }
                let text = await report(english: useEnglish(args["language"] as? String), layout: layout)
                response["result"] = ["content":[["type":"text", "text":text]]]
            default: response["error"] = ["code":-32601, "message":"Method not found"] as Object
            }
            send(response)
        }
    }
}
