import Foundation

struct CodexProvider: UsageProvider, Sendable {
    let id: ProviderID = .codex, clientVersion: String
    private static let followUp = Data("{\"jsonrpc\":\"2.0\",\"method\":\"initialized\",\"params\":{}}\n{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"account/rateLimits/read\",\"params\":null}\n".utf8)

    func fetch() async throws -> ProviderSnapshot {
        guard let resolved = CLIEnvironment.resolveProviderExecutable(named: id.cliName) else { throw ProviderError(provider: .codex, kind: .cliNotFound) }
        let env = try CLIEnvironment.providerEnvironment(id, extraSafePathDirs: resolved.extraSafePathDirs)
        var req = Array("{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"clientInfo\":{\"name\":".utf8)
        JSONValue.appendEscaped(AgentQuotaIdentity.slug, to: &req); req += ",\"version\":".utf8; JSONValue.appendEscaped(clientVersion, to: &req); req += "},\"capabilities\":{}}}\n".utf8
        final class HS: @unchecked Sendable { var sent = false }; let hs = HS()
        return try await ProcessRunner.runLineSession(provider: .codex, executablePath: resolved.executablePath, arguments: ["app-server", "--stdio"], environment: env, timeoutSeconds: QueryBudget.codex, maxLineBytes: 262_144, maxTotalStdoutBytes: 1_048_576, maxLines: 500, initialWrite: Data(req)) { line, atEOF, write in
            guard let out = try Self.parseJSONRPCLine(line) else { return nil }
            if case .initializeOK = out { if !hs.sent && !atEOF { hs.sent = true; try write(Self.followUp) }; return nil }
            if case .rateLimits(let snap) = out { return snap }; return nil
        }
    }

    enum RPCLineOutcome: Equatable, Sendable { case initializeOK, rateLimits(ProviderSnapshot) }

    static func parseJSONRPCLine(_ lineData: Data, decoder: JSONDecoder = JSONDecoder()) throws -> RPCLineOutcome? {
        guard let root = JSONValue.parse(lineData), root["method"] == nil, let id = root["id"]?.int64, id == 1 || id == 2 else { return nil }
        if let err = root["error"], err.object != nil { throw ProviderError.classifyFailure(provider: .codex, rawDetail: err["message"]?.string ?? "JSON-RPC error \(err["code"]?.int64.map(String.init) ?? err["code"]?.string ?? "unknown")") }
        if id == 1 { return .initializeOK }
        guard let res = root["result"], res.object != nil else { throw ProviderError(provider: .codex, kind: .invalidResponse) }
        func win(_ v: JSONValue?) -> CodexRateLimitWindowDTO? { v?.object != nil ? v!["usedPercent"]?.double.map { CodexRateLimitWindowDTO(usedPercent: $0, windowDurationMins: v!["windowDurationMins"]?.int, resetsAt: v!["resetsAt"]?.double) } : nil }
        func snap(_ v: JSONValue) -> CodexRateLimitSnapshotDTO? { v.object == nil ? nil : CodexRateLimitSnapshotDTO(limitId: v["limitId"]?.string, limitName: v["limitName"]?.string, primary: win(v["primary"]), secondary: win(v["secondary"])) }
        var byId: [String: CodexRateLimitSnapshotDTO]?; if let ps = res["rateLimitsByLimitId"]?.object { byId = Dictionary(uniqueKeysWithValues: ps.compactMap { k, v in snap(v).map { (k, $0) } }) }
        return .rateLimits(try parseRateLimitsResult(CodexRateLimitsResult(rateLimits: res["rateLimits"].flatMap(snap), rateLimitsByLimitId: byId)))
    }

    static func parseRateLimitsResult(_ result: CodexRateLimitsResult) throws -> ProviderSnapshot {
        var entries = [(String, CodexRateLimitSnapshotDTO)]()
        if let byId = result.rateLimitsByLimitId, !byId.isEmpty { for k in byId.keys.sorted(by: { $0 != $1 && ($0 == "codex" || ($1 != "codex" && $0 < $1)) }) { if let s = byId[k] { entries.append((k, s)) } } }
        else if let p = result.rateLimits { entries.append((p.limitId ?? "codex", p)) }
        guard !entries.isEmpty else { throw ProviderError(provider: .codex, kind: .invalidResponse) }
        var groups = [QuotaGroup]()
        for (key, s) in entries where groups.count < Sanitizer.maxGroupsPerProvider {
            var wins = [QuotaWindow]()
            for (dto, fb) in [(s.primary, QuotaPeriod.hours(5)), (s.secondary, QuotaPeriod.days(7))] {
                guard let d = dto else { continue }; let rem = (100 - (d.usedPercent.isFinite ? min(max(d.usedPercent, 0), 100) : 100)) / 100
                wins.append(QuotaWindow(period: period(minutes: d.windowDurationMins, fallback: fb), remainingFraction: rem, resetState: QuotaWindow.resetState(epoch: d.resetsAt, remainingFraction: rem)))
            }
            guard !wins.isEmpty else { continue }; let rawName = s.limitName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            groups.append(QuotaGroup(shortTitle: key == "codex" ? "Codex" : (rawName.isEmpty ? key : rawName), windows: wins))
        }
        guard !groups.isEmpty else { throw ProviderError(provider: .codex, kind: .invalidResponse) }; return ProviderSnapshot(groups: groups)
    }

    static func period(minutes: Int?, fallback: QuotaPeriod) -> QuotaPeriod {
        guard let m = minutes, m > 0 else { return fallback }
        switch m { case 290...310: return .hours(5); case 1400...1480: return .days(1); case 10000...10200: return .days(7); default: return m.isMultiple(of: 1440) ? .days(m / 1440) : (m.isMultiple(of: 60) ? .hours(m / 60) : .minutes(m)) }
    }
}

struct CodexRateLimitsResult: Decodable { let rateLimits: CodexRateLimitSnapshotDTO?; let rateLimitsByLimitId: [String: CodexRateLimitSnapshotDTO]? }
struct CodexRateLimitSnapshotDTO: Decodable { let limitId: String?; let limitName: String?; let primary: CodexRateLimitWindowDTO?; let secondary: CodexRateLimitWindowDTO? }
struct CodexRateLimitWindowDTO: Decodable { let usedPercent: Double; let windowDurationMins: Int?; let resetsAt: Double? }
