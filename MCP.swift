import Foundation

// Newline-delimited stdio MCP. Only one fixed, read-only tool; no listener or shell.
extension ACC {
    @MainActor static func serveMCP() async {
        typealias Object = [String: Any]
        let versions = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
        while let line = readLine() {
            guard let request = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? Object,
                  let method = request["method"] as? String, let id = request["id"],
                  request["jsonrpc"] as? String == "2.0" else { continue }
            let params = request["params"] as? Object ?? [:]
            var response: Object = ["jsonrpc":"2.0", "id":id]
            switch method {
            case "initialize":
                let version = params["protocolVersion"] as? String ?? ""
                response["result"] = ["protocolVersion": versions.contains(version) ? version : versions[0],
                    "capabilities": ["tools": Object()],
                    "serverInfo": ["name":"agent-quota", "version":ACC.version]] as Object
            case "ping": response["result"] = Object()
            case "tools/list":
                let tool: Object = ["name":"acc_usage", "description":"Remaining Codex, Claude Code and Antigravity quotas on this Mac.",
                    "inputSchema": ["type":"object", "properties":["language":["type":"string", "enum":["zh","en"]] as Object], "additionalProperties":false] as Object,
                    "annotations": ["readOnlyHint":true, "destructiveHint":false, "openWorldHint":true]]
                response["result"] = ["tools":[tool]]
            case "tools/call":
                guard params["name"] as? String == "acc_usage",
                      let args = (params["arguments"] ?? Object()) as? Object,
                      args.keys.allSatisfy({ $0 == "language" }),
                      args["language"] == nil || ["en","zh"].contains(args["language"] as? String ?? "") else {
                    response["error"] = ["code":-32602, "message":"Expected acc_usage with optional language zh or en"] as Object
                    break
                }
                let text = await report(english: useEnglish(args["language"] as? String))
                response["result"] = ["content":[["type":"text", "text":text]]]
            default: response["error"] = ["code":-32601, "message":"Method not found"] as Object
            }
            guard var data = try? JSONSerialization.data(withJSONObject: response) else { continue }
            data.append(10)
            FileHandle.standardOutput.write(data)
        }
    }
}