import Foundation

// MARK: - Provider Identity & Protocol

public enum ProviderID: String, CaseIterable, Hashable, Sendable {
    case codex
    case claudeCode
    case antigravity

    public var displayName: String {
        switch self {
        case .codex: return "Codex"
        case .claudeCode: return "Claude Code"
        case .antigravity: return "Antigravity (Gemini)"
        }
    }

    public var cliName: String {
        switch self {
        case .codex: return "codex"
        case .claudeCode: return "claude"
        case .antigravity: return "agy"
        }
    }

    public var loginHint: String {
        switch self {
        case .codex: return "codex login"
        case .claudeCode: return "claude auth login"
        case .antigravity: return "agy login"
        }
    }

}

public protocol UsageProvider: Sendable {
    var id: ProviderID { get }
    func fetch() async throws -> ProviderSnapshot
}

public enum QuotaResetState: Equatable, Sendable {
    case untouched
    case scheduled(Date)
    case unknown
}

public struct QuotaWindow: Identifiable, Equatable, Sendable {
    public let id: String
    public let label: String
    public let shortLabel: String
    /// Remaining quota fraction in 0.0 ... 1.0 (sanitized to finite values)
    public let remainingFraction: Double
    public let resetState: QuotaResetState
    public let windowMinutes: Int?

    public init(
        id: String,
        label: String,
        shortLabel: String,
        remainingFraction: Double,
        resetState: QuotaResetState,
        windowMinutes: Int? = nil
    ) {
        self.id = Sanitizer.sanitizeText(id, maxLength: 64)
        self.label = Sanitizer.sanitizeText(label, maxLength: 48)
        self.shortLabel = Sanitizer.sanitizeText(shortLabel, maxLength: 16)
        self.remainingFraction = Self.clampFraction(remainingFraction)
        self.resetState = resetState
        self.windowMinutes = windowMinutes
    }

    /// Only infer an untouched window if the timestamp is missing.
    public static let fullQuotaThreshold = 0.999

    /// The reset rule all three providers share (V-08, R2-22): no reset time, or the 1970 placeholder, means
    /// untouched only when the window is actually full; a plausible date is scheduled; anything else is unknown.
    static func resetState(epoch: Double?, remainingFraction: Double) -> QuotaResetState {
        guard let epoch, epoch.isFinite, epoch > Sanitizer.minValidEpochSeconds else {
            return remainingFraction >= fullQuotaThreshold ? .untouched : .unknown
        }
        return Sanitizer.isValidEpoch(epoch) ? .scheduled(Date(timeIntervalSince1970: epoch)) : .unknown
    }

    private static let isoWithFraction = Date.ISO8601FormatStyle().year().month().day()
        .time(includingFractionalSeconds: true).timeZone(separator: .colon)

    /// RFC 3339 / ISO 8601 timestamps with or without fractional seconds, as the CLIs print them.
    static func parseISO8601(_ raw: String) -> Date? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return (try? Date(trimmed, strategy: isoWithFraction)) ?? (try? Date(trimmed, strategy: Date.ISO8601FormatStyle()))
    }

    public static func clampFraction(_ raw: Double) -> Double {
        guard raw.isFinite else { return 0.0 }
        return min(max(raw, 0.0), 1.0)
    }

    public var remainingPercent: Int {
        Int((remainingFraction * 100.0).rounded())
    }

}

public struct QuotaGroup: Identifiable, Equatable, Sendable {
    public let id: String
    public let title: String
    public let shortTitle: String
    public let windows: [QuotaWindow]

    public init(
        id: String,
        title: String,
        shortTitle: String? = nil,
        windows: [QuotaWindow]
    ) {
        let cleanTitle = Sanitizer.sanitizeText(title, maxLength: 64)
        self.id = Sanitizer.sanitizeText(id, maxLength: 64)
        self.title = cleanTitle
        self.shortTitle = Sanitizer.sanitizeText(shortTitle ?? cleanTitle, maxLength: 24)
        self.windows = Array(windows.prefix(Sanitizer.maxWindowsPerGroup))
    }

}

public struct ProviderSnapshot: Equatable, Sendable {
    public let groups: [QuotaGroup]
    public let usingOverage: Bool

    public init(groups: [QuotaGroup], usingOverage: Bool = false) {
        self.groups = Array(groups.prefix(Sanitizer.maxGroupsPerProvider))
        self.usingOverage = usingOverage
    }
}

// Errors may cross a task boundary; never retain provider output in them.
public enum ProviderErrorKind: String, Equatable, Sendable {
    case cliNotFound
    case invalidConfiguration
    case authRequired
    case networkFailure
    case timeout
    case outputLimitExceeded
    case invalidResponse
    case processFailed
    case cancelled
    case paused
}

public struct ProviderError: Error, Equatable, Sendable {
    public let provider: ProviderID
    public let kind: ProviderErrorKind

    private static let http401Regex = try? NSRegularExpression(
        pattern: #"(?i)(\bhttp[^\s]{0,12}\s+401\b|\bstatus(?:\s*code)?\s*[:=]?\s*401\b|\b401\s+unauthorized\b)"#
    )

    static func from(_ err: ProcessRunnerError, provider: ProviderID) -> ProviderError {
        let kind: ProviderErrorKind
        switch err {
        case .timeout: kind = .timeout
        case .cancelled: kind = .cancelled
        case .outputLimitExceeded: kind = .outputLimitExceeded
        case .launchFailed: kind = .processFailed
        }
        return ProviderError(provider: provider, kind: kind)
    }

    static func classifyFailure(provider: ProviderID, rawDetail: String) -> ProviderError {
        let lower = rawDetail.lowercased()

        let hasHTTP401: Bool = {
            guard let regex = http401Regex else { return false }
            let range = NSRange(rawDetail.startIndex..., in: rawDetail)
            return regex.firstMatch(in: rawDetail, range: range) != nil
        }()

        if lower.contains("unauthenticated")
            || lower.contains("not authenticated")
            || lower.contains("unauthorized")
            || lower.contains("not logged in")
            || lower.contains("login required")
            || lower.contains("invalid_grant")
            || hasHTTP401
            || lower.contains("sign in")
            || (lower.contains("auth") && lower.contains("expired"))
            || (lower.contains("login") && lower.contains("expired"))
            || lower.contains("run /login")
            || lower.contains("token revoked")
            || lower.contains("reached its time limit")
            // Codex `account/rateLimits/read` when logged out / signed in with an API key only (BL-026). Kept exact:
            // a bare "authentication required" also appears in `proxy authentication required (HTTP 407)`.
            || lower.contains("account authentication required")
            || lower.contains("chatgpt authentication required")
        {
            return ProviderError(provider: provider, kind: .authRequired)
        }

        if lower.contains("timed out")
            || lower.contains("i/o timeout")
            || lower.contains("context deadline exceeded")
            || lower.contains("deadline exceeded")
            || lower.contains("request timeout")
        {
            return ProviderError(provider: provider, kind: .timeout)
        }

        if lower.contains("could not resolve host")
            || lower.contains("no such host")
            || lower.contains("failed to lookup address")
            || lower.contains("network is unreachable")
            || lower.contains("no route to host")
            || lower.contains("connection refused")
            || lower.contains("connection reset")
            || lower.contains("connection closed")
            || lower.contains("error sending request for url")
            || lower.contains("proxyconnect")
            || lower.contains("dial tcp")
            || lower.contains("unexpected eof")
            || lower.contains("tls")
            || lower.contains("dns")
            || lower.contains("offline")
            || lower.contains("status = unavailable")
            || lower.contains("502 bad gateway")
            || lower.contains("503 service unavailable")
            || lower.contains("504 gateway timeout")
        {
            return ProviderError(provider: provider, kind: .networkFailure)
        }
        return ProviderError(provider: provider, kind: .processFailed)
    }
}

public enum AgentQuotaIdentity {
    public static let slug = "agent-quota"
    public static let defaultBundleIdentifier = "com.koolee." + slug
}

public enum Sanitizer {
    public static let maxGroupsPerProvider = 16
    public static let maxWindowsPerGroup = 8
    /// Reasonable Unix timestamp bounds: 1970-01-02 .. 2100-01-01
    public static let minValidEpochSeconds: Double = 86_400
    public static let maxValidEpochSeconds: Double = 4_102_444_800

    private static let csiRegex = try? NSRegularExpression(pattern: #"\x1B\[[0-?]*[ -/]*[@-~]"#)
    private static let oscRegex = try? NSRegularExpression(pattern: #"\x1B\][^\x07\x1B]*(\x07|\x1B\\)"#)
    /// Validates a reverse-DNS bundle identifier for the private CLI working directory.
    public static func validatedBundleIdentifier(
        _ raw: String? = Bundle.main.bundleIdentifier,
        fallback: String = AgentQuotaIdentity.defaultBundleIdentifier
    ) -> String {
        guard let candidate = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
              !candidate.isEmpty,
              candidate.count <= 128,
              !candidate.contains(".."),
              !candidate.hasPrefix("."),
              !candidate.hasSuffix(".")
        else {
            return fallback
        }
        let valid = candidate.unicodeScalars.allSatisfy { s in
            (s.value >= 0x30 && s.value <= 0x39) // 0-9
            || (s.value >= 0x41 && s.value <= 0x5A) // A-Z
            || (s.value >= 0x61 && s.value <= 0x7A) // a-z
            || s.value == 0x2E // .
            || s.value == 0x2D // -
        }
        return valid ? candidate : fallback
    }

    public static func isValidEpoch(_ seconds: Double) -> Bool {
        seconds.isFinite && seconds > minValidEpochSeconds && seconds < maxValidEpochSeconds
    }

    /// Strips ANSI, C0/C1 controls, line separators (U+2028/U+2029), and BiDi controls,
    /// collapses whitespace/newlines without bypassing `maxLength` (R2-05), and truncates by Character.
    /// The result is a fixed point: sanitizing it again changes nothing (BL-020, INV-TEXT-4).
    public static func sanitizeText(_ input: String, maxLength: Int) -> String {
        guard maxLength > 0, !input.isEmpty else { return "" }
        // Fast path: pure ASCII without ESC avoids ANSI regexes and Unicode grapheme iteration completely (BL-025).
        // By UAX #29, printable ASCII (0x20...0x7E) never merges into adjacent clusters, so one UTF-8 pass is exact
        // and already a fixed point.
        let utf8 = input.utf8
        var allASCII = true
        var isAlreadyClean = utf8.count <= maxLength
        var prevSpace = true
        var lastByte: UInt8 = 0
        for b in utf8 {
            if b >= 0x80 || b == 0x1B {
                allASCII = false
                break
            }
            if isAlreadyClean {
                if b < 0x20 || b == 0x7F {
                    isAlreadyClean = false
                } else if b == 0x20 {
                    if prevSpace { isAlreadyClean = false }
                    prevSpace = true
                } else {
                    prevSpace = false
                }
                lastByte = b
            }
        }
        if allASCII {
            if isAlreadyClean && lastByte != 0x20 { return input }
            var out: [UInt8] = []
            out.reserveCapacity(min(utf8.count, maxLength))
            var lastWasSpace = true
            for b in utf8 {
                if out.count >= maxLength { break }
                if b == 0x20 || b == 0x09 || b == 0x0A || b == 0x0D {
                    if !lastWasSpace {
                        out.append(0x20)
                        lastWasSpace = true
                    }
                } else if b >= 0x21 && b <= 0x7E {
                    out.append(b)
                    lastWasSpace = false
                }
            }
            if out.last == 0x20 { out.removeLast() }
            return String(decoding: out, as: UTF8.self)
        }

        // General Unicode path: one pass can glue a combining mark, ZWJ or Prepend mark (e.g. U+0600) onto an
        // adjacent space (`a \u{7F}\u{301}` or `%\u{0600}\n`), so repeat until fixed point whenever any non-ASCII
        // character co-occurs with a space or deleted control.
        var (current, isFixedPoint) = sanitizePass(stripANSI(input), maxLength: maxLength)
        while !isFixedPoint {
            let (next, nextFixed) = sanitizePass(current, maxLength: maxLength)
            if next == current { return current }
            current = next
            isFixedPoint = nextFixed
        }
        return current
    }

    private static func sanitizePass(_ withoutANSI: String, maxLength: Int) -> (String, Bool) {
        var cleaned = ""
        cleaned.reserveCapacity(min(withoutANSI.utf8.count, maxLength))
        var count = 0
        var lastWasSpace = true // skips leading whitespace so maxLength isn't wasted (R2-05)
        var sawNonASCII = false
        var sawSpaceOrControl = false

        for ch in withoutANSI {
            if count >= maxLength { break }

            // Check scalars inside the grapheme cluster
            var isWhitespaceCluster = false
            var isForbiddenControl = false
            for scalar in ch.unicodeScalars {
                let v = scalar.value
                if v == 0x20 || v == 0x09 || v == 0x0A || v == 0x0D || v == 0x2028 || v == 0x2029 {
                    isWhitespaceCluster = true
                } else if v < 0x20 || v == 0x7F || (v >= 0x80 && v <= 0x9F) {
                    isForbiddenControl = true
                } else if (v >= 0x202A && v <= 0x202E)
                    || (v >= 0x2066 && v <= 0x2069)
                    || v == 0x200E || v == 0x200F || v == 0x061C
                {
                    isForbiddenControl = true
                } else if v > 0x7E {
                    sawNonASCII = true
                }
            }

            if isForbiddenControl {
                sawSpaceOrControl = true
                continue
            }
            if isWhitespaceCluster {
                sawSpaceOrControl = true
                if !lastWasSpace {
                    cleaned.append(" ")
                    count += 1
                    lastWasSpace = true
                }
                continue
            }

            cleaned.append(ch)
            count += 1
            lastWasSpace = false
        }

        if cleaned.last == " " {
            cleaned.removeLast()
        }
        return (cleaned, !(sawNonASCII && sawSpaceOrControl))
    }

    public static func stripANSI(_ input: String) -> String {
        guard input.contains("\u{1B}") else { return input }
        var result = input
        if let csiRegex {
            let range = NSRange(result.startIndex..., in: result)
            result = csiRegex.stringByReplacingMatches(in: result, range: range, withTemplate: "")
        }
        if let oscRegex {
            let range = NSRange(result.startIndex..., in: result)
            result = oscRegex.stringByReplacingMatches(in: result, range: range, withTemplate: "")
        }
        return result.replacingOccurrences(of: "\u{1B}", with: "")
    }

}

public enum QuotaFormatter {
    private static let maxSafeIntervalSeconds: Double = 365.0 * 100.0 * 86_400.0

    /// Clamp finite deltas before converting to seconds.
    private static func safeDeltaSeconds(_ raw: TimeInterval) -> Int? {
        guard raw.isFinite else { return nil }
        let clamped = min(max(raw, -maxSafeIntervalSeconds), maxSafeIntervalSeconds)
        return Int(clamped.rounded(.towardZero))
    }

    public static func formatShortCountdown(for state: QuotaResetState, now: Date = Date()) -> String {
        switch state {
        case .untouched:
            return "Full"
        case .unknown:
            return "--"
        case let .scheduled(date):
            let rawDelta = date.timeIntervalSince(now)
            guard Sanitizer.isValidEpoch(date.timeIntervalSince1970),
                  let delta = safeDeltaSeconds(rawDelta)
            else {
                return "--"
            }
            if rawDelta <= 0 {
                return "Now"
            }
            let days = delta / 86_400
            let hours = (delta % 86_400) / 3_600
            let minutes = (delta % 3_600) / 60

            if days > 0 {
                return hours > 0 ? "\(days)d \(hours)h" : "\(days)d"
            }
            if hours > 0 {
                return minutes > 0 ? "\(hours)h \(minutes)m" : "\(hours)h"
            }
            return "\(max(minutes, 1))m"
        }
    }

}
