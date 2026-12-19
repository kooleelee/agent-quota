// Parity probe for Tests/test_parity.py: runs the reference Swift functions (Tests/reference/Core and
// Format.swift) on a corpus and prints one canonical line per item, which the Python program must match.
// Usage: parity-probe <mode> <corpus>. Each corpus line holds space-separated fields: "x" + hex bytes,
// or "-" for nil. python_probe() in test_parity.py is the Python side of every mode.
import Foundation

func hex(_ data: Data) -> String { data.map { String(format: "%02x", $0) }.joined() }
func hex(_ text: String) -> String { hex(Data(text.utf8)) }
func bits(_ value: Double) -> String { String(value.bitPattern, radix: 16) }

func field(_ raw: Substring) -> Data? {
    guard raw != "-" else { return nil }
    var data = Data(), index = raw.index(after: raw.startIndex)
    while index < raw.endIndex { let next = raw.index(index, offsetBy: 2); data.append(UInt8(raw[index..<next], radix: 16)!); index = next }
    return data
}
func text(_ data: Data?) -> String? { data.map { String(decoding: $0, as: UTF8.self) } }
func number(_ data: Data?) -> Double { Double(text(data)!)! }

func describe(_ period: QuotaPeriod) -> String {
    switch period { case .minutes(let n): "m\(n)"; case .hours(let n): "h\(n)"; case .days(let n): "d\(n)"; case .unknown: "u" }
}
func describe(_ state: QuotaResetState) -> String {
    switch state { case .untouched: "t"; case .unknown: "x"; case .scheduled(let date): "s" + bits(date.timeIntervalSince1970) }
}
func describe(_ snapshot: ProviderSnapshot) -> String {
    var parts = ["snap o=\(snapshot.usingOverage ? 1 : 0)"]
    for group in snapshot.groups {
        parts.append("g " + hex(group.shortTitle))
        for w in group.windows { parts.append("w \(describe(w.period)) \(hex(w.caption)) \(bits(w.remainingFraction)) \(describe(w.resetState)) \(hex(periodLabel(w)))") }
    }
    return parts.joined(separator: " | ")
}
func describe(_ error: Error) -> String {
    if let error = error as? ProviderError { return "err \(error.kind.rawValue)" }
    if error is ClaudeCodeProvider.ModelCallDetected { return "model" }
    return "other"
}
func dump(_ v: JSONValue) -> String {
    switch v {
    case .null: "n"; case .bool(let b): b ? "T" : "F"; case .int(let i): "i\(i)"; case .double(let d): "d" + bits(d)
    case .string(let s): "s" + hex(s); case .array(let a): "[" + a.map(dump).joined(separator: ",") + "]"
    case .object(let ps): "{" + ps.map { hex($0.0) + ":" + dump($0.1) }.joined(separator: ",") + "}"
    }
}
func proxySettings(_ data: Data) -> [String: Any] { (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:] }

@main struct ParityProbe {
    static func main() throws {
        let args = CommandLine.arguments, mode = args[1]
        let corpus = try String(contentsOfFile: args[2], encoding: .utf8)
        for line in corpus.split(separator: "\n") { print(run(mode, line.split(separator: " ").map(field))) }
    }

    static func run(_ mode: String, _ f: [Data?]) -> String {
        switch mode {
        case "json": return JSONValue.parse(f[0]!).map(dump) ?? "fail"
        case "escape": var out = [UInt8](); JSONValue.appendEscaped(text(f[0])!, to: &out); return hex(Data(out))
        case "iso": return QuotaWindow.parseISO8601(text(f[0])!).map { bits($0.timeIntervalSince1970) } ?? "-"
        case "classify": let b = [UInt8](f[0]!); return b.withUnsafeBufferPointer { ProviderError.classifyBytes($0).rawValue }
        case "sanitize": return hex(Sanitizer.sanitizeText(text(f[1])!, maxLength: Int(number(f[0]))))
        case "lang":
            var env = [String: String]()
            for (k, d) in zip(["LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"], f[1...4]) { if let v = text(d) { env[k] = v } }
            let pref = text(f[0]), preferred = text(f[5]).map { [$0] } ?? []
            return (useEnglish(pref, env, preferred) ? "en" : "zh") + " " + (isLanguagePreference(pref ?? "") ? "1" : "0")
        case "titles": return groupTitles(f.map { QuotaGroup(shortTitle: text($0)!, windows: []) }).map(hex).joined(separator: ",")
        case "codex":
            do {
                switch try CodexProvider.parseJSONRPCLine(f[0]!) {
                case nil: return "skip"; case .initializeOK?: return "init"; case .rateLimits(let s)?: return describe(s)
                }
            } catch { return describe(error) }
        case "claude":
            do { return describe(try ClaudeCodeProvider.parseUsageCommandOutput(stdout: f[3]!, stderr: f[4]!, exitCode: Int32(number(f[0])), now: Date(timeIntervalSince1970: number(f[1])), stderrTruncated: number(f[2]) != 0)) }
            catch { return describe(error) }
        case "claude-text":
            let p = ClaudeCodeProvider.parseUsageText(text(f[0])!, now: Date(timeIntervalSince1970: number(f[1])))
            return describe(ProviderSnapshot(groups: [QuotaGroup(shortTitle: "Claude", windows: p.windows)], usingOverage: p.usingOverage))
        case "reset": return ClaudeCodeProvider.parseResetText(text(f[0])!, now: Date(timeIntervalSince1970: number(f[1]))).map { bits($0.timeIntervalSince1970) } ?? "-"
        case "agy": do { return describe(try AntigravityProvider.parseUsageOutput(text(f[0])!)) } catch { return describe(error) }
        case "agy-detail": return hex(AntigravityProvider.extractMeaningfulErrorDetail(from: text(f[0])!))
        case "agy-extract": return AntigravityProvider.extractLastJSONObject(from: text(f[0])!).map(hex) ?? "-"
        case "proxy": return hex(CLIEnvironment.systemProxyEnvironment(from: proxySettings(f[0]!)).sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }.joined(separator: "\n"))
        default: return "unknown mode"
        }
    }
}
