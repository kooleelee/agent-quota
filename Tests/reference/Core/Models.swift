import Foundation

enum ProviderID: String, Hashable, Sendable {
    case codex, claudeCode, antigravity
    private var m: (String, String, String, String?) { self == .codex ? ("Codex", "codex", "codex login", "CODEX_HOME") : (self == .claudeCode ? ("Claude Code", "claude", "claude auth login", "CLAUDE_CONFIG_DIR") : ("Antigravity (Gemini)", "agy", "agy login", nil)) }
    var displayName: String { m.0 }; var cliName: String { m.1 }; var loginHint: String { m.2 }; var configVariable: String? { m.3 }
}
protocol UsageProvider: Sendable { var id: ProviderID { get }; func fetch() async throws -> ProviderSnapshot }
enum ProviderRegistry { static func makeDefaultProviders(version: String) -> [any UsageProvider] { [CodexProvider(clientVersion: version), ClaudeCodeProvider(), AntigravityProvider()] } }
enum AgentQuotaIdentity { static let slug = "agent-quota"; static let claudeDirectory = "com.koolee.agent-quota.claude-cli" }
enum QuotaResetState: Equatable, Sendable { case untouched, scheduled(Date), unknown }
enum QuotaPeriod: Equatable, Sendable { case minutes(Int), hours(Int), days(Int), unknown }

@inline(__always) func asciiLower(_ b: UInt8) -> UInt8 { (b >= 65 && b <= 90) ? b + 32 : b }
@inline(__always) func isASCIIAlpha(_ b: UInt8) -> Bool { let c = b | 32; return c >= 97 && c <= 122 }
@inline(__always) func isASCIIDigit(_ b: UInt8) -> Bool { b >= 48 && b <= 57 }
@inline(__always) func isASCIIWord(_ b: UInt8) -> Bool { isASCIIAlpha(b) || isASCIIDigit(b) || b == 95 }
@inline(__always) func isASCIISpace(_ b: UInt8) -> Bool { b == 32 || (b >= 9 && b <= 13) }

@inline(__always) func asciiFindCI(_ hay: UnsafeBufferPointer<UInt8>, _ needle: StaticString, from start: Int = 0) -> Int? {
    let m = needle.utf8CodeUnitCount, end = hay.count - m; guard m > 0, start <= end else { return nil }
    return needle.withUTF8Buffer { nb in
        for i in start...end where asciiLower(hay[i]) == nb[0] {
            var j = 1; while j < m && asciiLower(hay[i + j]) == nb[j] { j += 1 }; if j == m { return i }
        }
        return nil
    }
}
@inline(__always) func asciiHasPrefixCI(_ hay: UnsafeBufferPointer<UInt8>, at i: Int, _ lit: StaticString) -> Bool {
    let m = lit.utf8CodeUnitCount; guard i + m <= hay.count else { return false }
    return lit.withUTF8Buffer { nb in for k in 0..<m where asciiLower(hay[i + k]) != nb[k] { return false }; return true }
}
@inline(__always) func asciiTrim(_ b: UnsafeBufferPointer<UInt8>, spacesOnly: Bool = false) -> Range<Int> {
    var s = 0, e = b.count
    while s < e && (spacesOnly ? (b[s] == 32 || b[s] == 9) : b[s] <= 32) { s += 1 }
    while e > s && (spacesOnly ? (b[e - 1] == 32 || b[e - 1] == 9) : b[e - 1] <= 32) { e -= 1 }
    return s..<e
}
@inline(__always) func asciiUInt(_ b: UnsafeBufferPointer<UInt8>, _ r: Range<Int>) -> Int? {
    guard !r.isEmpty else { return nil }; var v = 0
    for k in r { guard isASCIIDigit(b[k]) else { return nil }; let (p1, o1) = v.multipliedReportingOverflow(by: 10), (p2, o2) = p1.addingReportingOverflow(Int(b[k] - 48)); guard !o1 && !o2 else { return nil }; v = p2 }
    return v
}

func civilToEpoch(year: Int, month: Int, day: Int, hour: Int, minute: Int, second: Int = 0) -> Int64? {
    guard (1...9999).contains(year), (1...12).contains(month), (0...23).contains(hour), (0...59).contains(minute), (0...59).contains(second) else { return nil }
    let leap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0
    guard day >= 1 && day <= (month == 2 ? (leap ? 29 : 28) : ((month == 4 || month == 6 || month == 9 || month == 11) ? 30 : 31)) else { return nil }
    let y = Int64(month <= 2 ? year - 1 : year), era = (y >= 0 ? y : y - 399) / 400, yoe = y - era * 400
    let doy = (153 * Int64(month + (month > 2 ? -3 : 9)) + 2) / 5 + Int64(day) - 1
    return (era * 146_097 + yoe * 365 + yoe / 4 - yoe / 100 + doy - 719_468) * 86_400 + Int64(hour * 3600 + minute * 60 + second)
}
func civilFromEpoch(_ epoch: Int64) -> (year: Int, month: Int, day: Int) {
    let z = (epoch >= 0 ? epoch / 86_400 : (epoch - 86_399) / 86_400) + 719_468, era = (z >= 0 ? z : z - 146_096) / 146_097, doe = z - era * 146_097
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365, doy = doe - (365 * yoe + yoe / 4 - yoe / 100), mp = (5 * doy + 2) / 153, m = mp + (mp < 10 ? 3 : -9)
    return (Int(yoe + era * 400 + (m <= 2 ? 1 : 0)), Int(m), Int(doy - (153 * mp + 2) / 5 + 1))
}

struct QuotaWindow: Equatable, Sendable {
    static let fullQuotaThreshold = 0.999
    let period: QuotaPeriod, caption: String, remainingFraction: Double, resetState: QuotaResetState
    init(period: QuotaPeriod, caption: String = "", remainingFraction: Double, resetState: QuotaResetState) {
        self.period = period; self.caption = Sanitizer.sanitizeText(caption, maxLength: 16); self.remainingFraction = Self.clampFraction(remainingFraction); self.resetState = resetState
    }
    static func clampFraction(_ raw: Double) -> Double { raw.isFinite ? min(max(raw, 0), 1) : 0 }
    var remainingPercent: Int { Int((remainingFraction * 100.0).rounded()) }
    static func resetState(epoch: Double?, remainingFraction: Double) -> QuotaResetState {
        guard let epoch, epoch.isFinite, epoch > Sanitizer.minValidEpochSeconds else { return remainingFraction >= fullQuotaThreshold ? .untouched : .unknown }
        return Sanitizer.isValidEpoch(epoch) ? .scheduled(Date(timeIntervalSince1970: epoch)) : .unknown
    }
    static func parseISO8601(_ raw: String) -> Date? {
        var str = raw
        return str.withUTF8 { b in
            let r = asciiTrim(b); let s = r.lowerBound, e = r.upperBound; guard e - s >= 20 else { return nil }
            guard let y = asciiUInt(b, s..<(s + 4)), b[s + 4] == 45, let mo = asciiUInt(b, (s + 5)..<(s + 7)), b[s + 7] == 45,
                  let d = asciiUInt(b, (s + 8)..<(s + 10)), b[s + 10] == 84 || b[s + 10] == 116 || b[s + 10] == 32,
                  let h = asciiUInt(b, (s + 11)..<(s + 13)), b[s + 13] == 58, let mi = asciiUInt(b, (s + 14)..<(s + 16)), b[s + 16] == 58,
                  let sec = asciiUInt(b, (s + 17)..<(s + 19)), let base = civilToEpoch(year: y, month: mo, day: d, hour: h, minute: mi, second: sec) else { return nil }
            var p = s + 19, frac = 0.0
            if p < e && b[p] == 46 { p += 1; var sc = 0.1, saw = false; while p < e && isASCIIDigit(b[p]) { frac += Double(b[p] - 48) * sc; sc *= 0.1; p += 1; saw = true }; guard saw else { return nil } }
            guard p < e else { return nil }
            if (b[p] == 90 || b[p] == 122) && p + 1 == e { return Date(timeIntervalSince1970: Double(base) + frac) }
            guard b[p] == 43 || b[p] == 45 else { return nil }
            let sign = b[p] == 43 ? 1 : -1; p += 1; guard p + 2 <= e, let oh = asciiUInt(b, p..<(p + 2)), oh <= 23 else { return nil }; p += 2
            if p < e && b[p] == 58 { p += 1 }; guard p + 2 == e, let om = asciiUInt(b, p..<(p + 2)), om <= 59 else { return nil }
            return Date(timeIntervalSince1970: Double(base - Int64(sign * (oh * 3600 + om * 60))) + frac)
        }
    }
}

struct QuotaGroup: Equatable, Sendable {
    static let titleLimit = 24
    let shortTitle: String, windows: [QuotaWindow]
    init(shortTitle: String, windows: [QuotaWindow]) { self.shortTitle = Sanitizer.sanitizeText(shortTitle, maxLength: Self.titleLimit); self.windows = Array(windows.prefix(Sanitizer.maxWindowsPerGroup)) }
}
struct ProviderSnapshot: Equatable, Sendable {
    let groups: [QuotaGroup], usingOverage: Bool
    init(groups: [QuotaGroup], usingOverage: Bool = false) { self.groups = Array(groups.prefix(Sanitizer.maxGroupsPerProvider)); self.usingOverage = usingOverage }
}
enum ProviderErrorKind: String, Equatable, Sendable { case cliNotFound, invalidConfiguration, authRequired, networkFailure, timeout, outputLimitExceeded, invalidResponse, processFailed, cancelled, paused }

struct ProviderError: Error, Equatable, Sendable {
    let provider: ProviderID, kind: ProviderErrorKind
    static func from(_ err: ProcessRunnerError, provider: ProviderID) -> ProviderError { ProviderError(provider: provider, kind: err == .timeout ? .timeout : (err == .cancelled ? .cancelled : (err == .outputLimitExceeded ? .outputLimitExceeded : .processFailed))) }
    static func classifyFailure(provider: ProviderID, rawDetail: String) -> ProviderError { var s = rawDetail; return ProviderError(provider: provider, kind: s.withUTF8(classifyBytes)) }

    static func classifyBytes(_ b: UnsafeBufferPointer<UInt8>) -> ProviderErrorKind {
        let n = b.count; guard n >= 3 else { return .processFailed }
        @inline(__always) func at(_ i: Int, _ lit: StaticString) -> Bool { asciiHasPrefixCI(b, at: i, lit) }
        func http401(_ i: Int) -> Bool {
            guard (i == 0 || !isASCIIWord(b[i - 1])) && (i + 3 == n || !isASCIIWord(b[i + 3])) else { return false }
            var j = i; while j > 0 && isASCIISpace(b[j - 1]) { j -= 1 }
            if j < i { var k = j; while k > 0 && !isASCIISpace(b[k - 1]) { k -= 1 }; if (4...16).contains(j - k) && at(k, "http") { return true } }
            var p = j; if p > 0 && (b[p - 1] == 58 || b[p - 1] == 61) { p -= 1; while p > 0 && isASCIISpace(b[p - 1]) { p -= 1 } }
            if p >= 4 && at(p - 4, "code") && (p == 4 || !isASCIIWord(b[p - 5])) { p -= 4; while p > 0 && isASCIISpace(b[p - 1]) { p -= 1 } }
            return p >= 6 && at(p - 6, "status") && (p == 6 || !isASCIIWord(b[p - 7]))
        }
        var f: UInt16 = 0 // 1:to 2:net 4:unauth 8:407 16:proxy 32:exp 64:auth 128:authority 256:login
        for i in 0..<(n - 2) {
            switch (UInt16(asciiLower(b[i])) << 8) | UInt16(asciiLower(b[i + 1])) {
            case 0x6163: if at(i, "account authentication required") { return .authRequired }
            case 0x6175: f |= at(i, "authority") ? 128 : (at(i, "auth") ? 64 : 0)
            case 0x6368: if at(i, "chatgpt authentication required") { return .authRequired }
            case 0x636F: f |= at(i, "context deadline exceeded") ? 1 : (at(i, "connection refused") || at(i, "connection reset") || at(i, "connection closed") || at(i, "could not resolve host") ? 2 : 0)
            case 0x6465, 0x692F, 0x7469: if at(i, "deadline exceeded") || at(i, "i/o timeout") || at(i, "timed out") { f |= 1 }
            case 0x6469, 0x6572, 0x6661, 0x6E65, 0x6F66, 0x7374, 0x3530:
                if at(i, "dial tcp") || at(i, "error sending request for url") || at(i, "failed to lookup address") || at(i, "network is unreachable") || at(i, "offline") || at(i, "status = unavailable") || at(i, "502 bad gateway") || at(i, "503 service unavailable") || at(i, "504 gateway timeout") { f |= 2 }
            case 0x646E, 0x746C: if asciiLower(b[i + 2]) == 115 && (i == 0 || !isASCIIAlpha(b[i - 1])) && (i + 3 == n || !isASCIIAlpha(b[i + 3])) { f |= 2 }
            case 0x6578: if at(i, "expired") { f |= 32 }
            case 0x696E, 0x7275, 0x746F: if at(i, "invalid_grant") || at(i, "run /login") || at(i, "token revoked") { return .authRequired }
            case 0x6C6F: if at(i, "login required") { return .authRequired }; if at(i, "login") { f |= 256 }
            case 0x6E6F: if at(i, "not authenticated") || at(i, "not logged in") { return .authRequired }; if at(i, "no such host") || at(i, "no route to host") { f |= 2 }
            case 0x7072: f |= (at(i, "proxyconnect") ? 2 : 0) | (at(i, "proxy") ? 16 : 0)
            case 0x7265: if at(i, "reached its time limit") { return .authRequired }; if at(i, "request timeout") { f |= 1 }
            case 0x7369: if at(i, "sign in") && (i == 0 || !isASCIIAlpha(b[i - 1])) { return .authRequired }
            case 0x756E: if at(i, "unauthenticated") { return .authRequired }; f |= at(i, "unauthorized") ? 4 : (at(i, "unexpected eof") ? 2 : 0)
            case 0x3430: if b[i + 2] == 49 && http401(i) { return .authRequired }; if b[i + 2] == 55 { f |= 8 }
            default: break
            }
        }
        if ((f & 4) != 0 && (f & 24) != 24) || ((f & 32) != 0 && ((f & 256) != 0 || ((f & 64) != 0 && (f & 128) == 0))) { return .authRequired }
        return (f & 1) != 0 ? .timeout : ((f & 2) != 0 ? .networkFailure : .processFailed)
    }
}

enum Sanitizer {
    static let maxGroupsPerProvider = 16, maxWindowsPerGroup = 8, minValidEpochSeconds: Double = 86_400, maxValidEpochSeconds: Double = 4_102_444_800
    static func isValidEpoch(_ s: Double) -> Bool { s.isFinite && s > minValidEpochSeconds && s < maxValidEpochSeconds }

    static func sanitizeText(_ input: String, maxLength: Int) -> String {
        guard maxLength > 0, !input.isEmpty else { return "" }
        var str = input
        if let fast: String = str.withUTF8({ b in
            let n = b.count; var clean = n <= maxLength, prevSp = true, last: UInt8 = 0
            for i in 0..<n { let c = b[i]; if c >= 0x80 || c == 27 { return nil }; if clean { if c < 32 || c == 127 { clean = false } else if c == 32 { if prevSp { clean = false }; prevSp = true } else { prevSp = false }; last = c } }
            if clean && last != 32 { return input }
            return String(unsafeUninitializedCapacity: min(n, maxLength)) { out in
                var w = 0, lastSp = true, cap = min(n, maxLength)
                for i in 0..<n where w < cap { let c = b[i]; if c == 32 || c == 9 || c == 10 || c == 13 { if !lastSp { out[w] = 32; w += 1; lastSp = true } } else if c >= 33 && c <= 126 { out[w] = c; w += 1; lastSp = false } }
                if w > 0 && out[w - 1] == 32 { w -= 1 }; return w
            }
        }) { return fast }
        let stripped: String = str.withUTF8 { b in
            guard b.contains(27) else { return input }
            return String(unsafeUninitializedCapacity: b.count) { out in
                var i = 0, w = 0, n = b.count
                while i < n {
                    if b[i] == 27 {
                        if i + 1 < n && b[i + 1] == 91 { var j = i + 2; while j < n && b[j] >= 0x30 && b[j] <= 0x3F { j += 1 }; while j < n && b[j] >= 0x20 && b[j] <= 0x2F { j += 1 }; if j < n && b[j] >= 0x40 && b[j] <= 0x7E { i = j + 1; continue } }
                        else if i + 1 < n && b[i + 1] == 93 { var j = i + 2; while j < n && b[j] != 7 && b[j] != 27 { j += 1 }; if j < n && b[j] == 7 { i = j + 1; continue }; if j + 1 < n && b[j] == 27 && b[j + 1] == 92 { i = j + 2; continue } }
                        i += 1; continue
                    }
                    out[w] = b[i]; w += 1; i += 1
                }; return w
            }
        }
        func pass(_ text: String) -> (String, Bool) {
            var out = "", count = 0, lastSp = true, nonASCII = false, spOrCtrl = false; out.reserveCapacity(min(text.utf8.count, maxLength))
            for ch in text where count < maxLength {
                var ws = false, ctrl = false
                for s in ch.unicodeScalars { let v = s.value; if v == 32 || v == 9 || v == 10 || v == 13 || v == 0x2028 || v == 0x2029 { ws = true } else if v < 32 || v == 127 || (v >= 0x80 && v <= 0x9F) || (v >= 0x202A && v <= 0x202E) || (v >= 0x2066 && v <= 0x2069) || v == 0x200E || v == 0x200F || v == 0x061C { ctrl = true } else if v > 126 { nonASCII = true } }
                if ctrl { spOrCtrl = true } else if ws { spOrCtrl = true; if !lastSp { out.append(" "); count += 1; lastSp = true } } else { out.append(ch); count += 1; lastSp = false }
            }
            if out.last == " " { out.removeLast() }; return (out, !(nonASCII && spOrCtrl))
        }
        var (cur, fixed) = pass(stripped); while !fixed { let (nxt, nf) = pass(cur); if nxt == cur { return cur }; cur = nxt; fixed = nf }; return cur
    }
}

enum QuotaFormatter {
    private static let maxSafe: Double = 365.0 * 100.0 * 86_400.0
    static func countdownParts(for state: QuotaResetState, now: Date) -> (kind: UInt8, major: Int, minor: Int) {
        switch state {
        case .untouched: return (0, 0, 0); case .unknown: return (1, 0, 0)
        case let .scheduled(date):
            let raw = date.timeIntervalSince(now); guard Sanitizer.isValidEpoch(date.timeIntervalSince1970), raw.isFinite else { return (1, 0, 0) }
            if raw <= 0 { return (2, 0, 0) }
            let d = Int(min(max(raw, -maxSafe), maxSafe).rounded(.towardZero)), days = d / 86_400, hrs = (d % 86_400) / 3_600, mins = (d % 3_600) / 60
            return days > 0 ? (3, days, hrs) : (4, hrs, hrs > 0 ? mins : max(mins, 1))
        }
    }
    static func formatShortCountdown(for state: QuotaResetState, now: Date = Date()) -> String {
        let p = countdownParts(for: state, now: now)
        return p.kind == 0 ? "Full" : (p.kind == 1 ? "--" : (p.kind == 2 ? "Now" : (p.kind == 3 ? (p.minor > 0 ? "\(p.major)d \(p.minor)h" : "\(p.major)d") : (p.major > 0 ? (p.minor > 0 ? "\(p.major)h \(p.minor)m" : "\(p.major)h") : "\(p.minor)m"))))
    }
}

enum JSONValue: Sendable {
    case null, bool(Bool), int(Int64), double(Double), string(String), array([JSONValue]), object([(String, JSONValue)])
    @inline(__always) subscript(_ key: String) -> JSONValue? { guard case .object(let ps) = self else { return nil }; return ps.last(where: { $0.0.utf8.count == key.utf8.count && $0.0.utf8.elementsEqual(key.utf8) })?.1 }
    var string: String? { if case .string(let s) = self { return s }; return nil }
    var bool: Bool? { if case .bool(let v) = self { return v }; return nil }
    var int: Int? { if case .int(let v) = self { return Int(exactly: v) }; return nil }
    var int64: Int64? { if case .int(let v) = self { return v }; if case .double(let d) = self, d.isFinite && d.truncatingRemainder(dividingBy: 1) == 0 && d >= Double(Int64.min) && d < 9_223_372_036_854_775_808.0 { return Int64(d) }; return nil }
    var double: Double? { if case .double(let d) = self { return d }; if case .int(let v) = self { return Double(v) }; return nil }
    var array: [JSONValue]? { if case .array(let a) = self { return a }; return nil }
    var object: [(String, JSONValue)]? { if case .object(let o) = self { return o }; return nil }

    static func parse(_ b: UnsafeBufferPointer<UInt8>) -> JSONValue? {
        var i = 0; let n = b.count
        @inline(__always) func ws() { while i < n && (b[i] == 32 || b[i] == 9 || b[i] == 10 || b[i] == 13) { i += 1 } }
        func hex4(_ p: inout Int) -> UInt32? { guard p + 4 <= n else { return nil }; var v: UInt32 = 0; for _ in 0..<4 { let c = b[p]; p += 1; let d: UInt32 = c >= 48 && c <= 57 ? UInt32(c - 48) : (c >= 65 && c <= 70 ? UInt32(c - 55) : (c >= 97 && c <= 102 ? UInt32(c - 87) : 16)); guard d < 16 else { return nil }; v = (v << 4) | d }; return v }
        @inline(__always) func str() -> String? {
            i += 1; let s = i; var esc = false
            while i < n { let c = b[i]; if c == 34 { let e = i; i += 1; if !esc { return String(decoding: UnsafeBufferPointer(start: b.baseAddress! + s, count: e - s), as: UTF8.self) }; break }; if c < 32 { return nil }; if c == 92 { esc = true; i += 2 } else { i += 1 } }
            guard esc else { return nil }; var out = [UInt8](); out.reserveCapacity(i - s); var p = s; let end = i - 1
            while p < end {
                let c = b[p]; p += 1; if c != 92 { out.append(c); continue }; guard p < end else { return nil }; let e = b[p]; p += 1
                switch e {
                case 34, 92, 47: out.append(e); case 98: out.append(8); case 102: out.append(12); case 110: out.append(10); case 114: out.append(13); case 116: out.append(9)
                case 117:
                    guard var cp = hex4(&p) else { return nil }
                    if (0xD800...0xDBFF).contains(cp) { guard p + 2 <= end && b[p] == 92 && b[p + 1] == 117 else { return nil }; p += 2; guard let lo = hex4(&p), (0xDC00...0xDFFF).contains(lo) else { return nil }; cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00) } else if (0xDC00...0xDFFF).contains(cp) { return nil }
                    guard let sc = Unicode.Scalar(cp) else { return nil }; out.append(contentsOf: sc.utf8)
                default: return nil
                }
            }; return String(decoding: out, as: UTF8.self)
        }
        @inline(__always) func eat(_ lit: StaticString) -> Bool { let m = lit.utf8CodeUnitCount; guard i + m <= n else { return false }; let ok = lit.withUTF8Buffer { nb in for k in 0..<m where b[i + k] != nb[k] { return false }; return true }; if ok { i += m }; return ok }
        func val(_ d: Int) -> JSONValue? {
            guard d < 64 else { return nil }; ws(); guard i < n else { return nil }
            switch b[i] {
            case 34: return str().map(JSONValue.string)
            case 123: i += 1; ws(); var ps = [(String, JSONValue)](); if i < n && b[i] == 125 { i += 1; return .object(ps) }
                while true { ws(); guard i < n && b[i] == 34, let k = str() else { return nil }; ws(); guard i < n && b[i] == 58 else { return nil }; i += 1; guard let v = val(d + 1) else { return nil }; ps.append((k, v)); ws(); guard i < n else { return nil }; if b[i] == 125 { i += 1; return .object(ps) }; guard b[i] == 44 else { return nil }; i += 1 }
            case 91: i += 1; ws(); var a = [JSONValue](); if i < n && b[i] == 93 { i += 1; return .array(a) }
                while true { guard let v = val(d + 1) else { return nil }; a.append(v); ws(); guard i < n else { return nil }; if b[i] == 93 { i += 1; return .array(a) }; guard b[i] == 44 else { return nil }; i += 1 }
            case 116: return eat("true") ? .bool(true) : nil; case 102: return eat("false") ? .bool(false) : nil; case 110: return eat("null") ? .null : nil
            case 45, 48...57:
                let s = i; var neg = false, flt = false
                if b[i] == 45 { neg = true; i += 1; guard i < n else { return nil } }
                if b[i] == 48 { i += 1; if i < n && isASCIIDigit(b[i]) { return nil } } else if b[i] >= 49 && b[i] <= 57 { while i < n && isASCIIDigit(b[i]) { i += 1 } } else { return nil }
                if i < n && b[i] == 46 { flt = true; i += 1; let ds = i; while i < n && isASCIIDigit(b[i]) { i += 1 }; guard i > ds else { return nil } }
                if i < n && (b[i] == 101 || b[i] == 69) { flt = true; i += 1; if i < n && (b[i] == 43 || b[i] == 45) { i += 1 }; let es = i; while i < n && isASCIIDigit(b[i]) { i += 1 }; guard i > es else { return nil } }
                if !flt { var acc: UInt64 = 0, ov = false; for k in (neg ? s + 1 : s)..<i { let (p1, o1) = acc.multipliedReportingOverflow(by: 10), (p2, o2) = p1.addingReportingOverflow(UInt64(b[k] - 48)); if o1 || o2 { ov = true; break }; acc = p2 }; if !ov { if !neg && acc <= UInt64(Int64.max) { return .int(Int64(acc)) }; if neg && acc == 0 { return .double(-0.0) }; if neg && acc <= UInt64(Int64.max) + 1 { return .int(Int64(bitPattern: 0 &- acc)) } } }
                guard let dbl = Double(String(decoding: UnsafeBufferPointer(start: b.baseAddress! + s, count: i - s), as: UTF8.self)), dbl.isFinite else { return nil }; return .double(dbl)
            default: return nil
            }
        }
        guard let v = val(0) else { return nil }; ws(); return i == n ? v : nil
    }
    static func parse(_ data: Data) -> JSONValue? { data.withUnsafeBytes { r in r.bindMemory(to: UInt8.self).baseAddress.flatMap { parse(UnsafeBufferPointer(start: $0, count: r.count)) } } }
    static func parse(_ bytes: [UInt8], range: Range<Int>) -> JSONValue? { bytes.withUnsafeBufferPointer { b in b.baseAddress.flatMap { parse(UnsafeBufferPointer(start: $0 + range.lowerBound, count: range.count)) } } }
    static func appendEscaped(_ s: String, to out: inout [UInt8]) {
        let hex: [UInt8] = [48,49,50,51,52,53,54,55,56,57,97,98,99,100,101,102]; out.append(34)
        for b in s.utf8 { switch b { case 34: out += [92,34]; case 92: out += [92,92]; case 8: out += [92,98]; case 12: out += [92,102]; case 10: out += [92,110]; case 13: out += [92,114]; case 9: out += [92,116]; case 0..<32: out += [92,117,48,48,hex[Int(b>>4)],hex[Int(b&15)]]; default: out.append(b) } }
        out.append(34)
    }
}

func scanJSONObjectSpans(_ b: [UInt8]) -> (spans: [(Int, Int)], depth: Int) {
    var spans = [(Int, Int)](), depth = 0, inStr = false, esc = false, objStart = -1
    for i in 0..<b.count {
        let c = b[i]
        if depth > 0 && inStr { if esc { esc = false } else if c == 92 { esc = true } else if c == 34 { inStr = false } }
        else if depth > 0 && c == 34 { inStr = true } else if c == 123 { if depth == 0 { objStart = i }; depth += 1 }
        else if c == 125 && depth > 0 { depth -= 1; if depth == 0 && objStart >= 0 { spans.append((objStart, i + 1)); objStart = -1 } }
    }
    return (spans, depth)
}
