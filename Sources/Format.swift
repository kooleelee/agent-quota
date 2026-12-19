import Foundation

// Only the host's preferences are available; no chat history or remote detection.
func useEnglish(_ preference: String?, _ env: [String:String] = ProcessInfo.processInfo.environment,
                _ preferred: [String] = Locale.preferredLanguages) -> Bool {
    let choices = [preference, env["LC_ALL"], env["LC_MESSAGES"], env["LANGUAGE"], env["LANG"], preferred.first]
    for choice in choices {
        guard let raw = choice?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              let code = raw.components(separatedBy: CharacterSet(charactersIn: "_-.@:")).first,
              (2...3).contains(code.count), code.allSatisfy({ $0.isASCII && $0.isLetter }),
              code != "und" else { continue }
        return !["zh", "zho", "cmn", "yue"].contains(code)
    }
    return true
}

// Legacy Hermes quick commands pass display.language: empty, "auto" or a BCP-47 tag such as
// zh-CN or pt-BR. Accept those as a preference; anything else is a usage error, not a query.
func isLanguagePreference(_ value: String) -> Bool {
    value.isEmpty || value.lowercased() == "auto"
        || value.range(of: "^[A-Za-z]{2,3}([-_][A-Za-z0-9]{1,8})*$", options: .regularExpression) != nil
}

// A single Unicode family for all bar cells. Padding depends on layout.
private let gaugeLevels = Array("⣀⣄⣤⣦⣶⣷⣿")
private let monoDigits = Array("𝟶𝟷𝟸𝟹𝟺𝟻𝟼𝟽𝟾𝟿")

private func gauge(_ percent: Int) -> String {
    let levels = gaugeLevels
    let units = percent == 0 ? 0 : percent == 100 ? 48 : min(47, max(1, (percent * 48 + 50) / 100))
    return String((0..<8).map { levels[max(0, min(6, units - $0 * 6))] })
}

enum QuotaLayout: String, CaseIterable, Sendable {
    case chat, monospace
}

// Terminals use one space per cell. Chat text may be proportional (Telegram, WhatsApp, the
// Claude desktop app) or monospace without double-width CJK (the Hermes apps' command card),
// and Hermes turns every Unicode space into an ASCII space for WhatsApp. A braille blank comes
// from the same font as the bar in all of them and is about one digit wide. docs/layout.md has
// the measurements and the rejected alternatives: read it before changing these characters.
private func padding(_ count: Int, terminal: Bool) -> String {
    let cell: String = terminal ? " " : "\u{2800}"
    return String(repeating: cell, count: count)
}

func quotaHeading(english: Bool, terminal: Bool = false, periodWidth: Int = 2) -> String {
    // With a two-cell period the terminal reset field starts at column 20. Chat text has no
    // cells, so the gap mirrors a row: a braille blank per bar cell and a no-break space per
    // separator (as wide as an ASCII space in proportional fonts, so WhatsApp keeps the width).
    // The longer English label needs two fewer spaces. AgentQuotaTests.swift measures the drift.
    let gap: String
    if terminal {
        gap = padding(english ? 10 : 11, terminal: true)
    } else {
        let space: String = "\u{00a0}"
        gap = String(repeating: space, count: english ? 2 : 4) + padding(8, terminal: false)
    }
    let space = gap + padding(max(0, periodWidth - 2), terminal: terminal)
    return english ? "Remaining" + space + "Resets in" : "剩余额度" + space + "距重置"
}

private func mono(_ number: String) -> String {
    String(number.compactMap { $0.wholeNumberValue.map { monoDigits[$0] } })
}

private func clock(_ short: String) -> String? {
    let parts = short.split(separator: " ")
    guard let first = parts.first, let unit = first.last, "dhm".contains(unit),
          let major = Int(first.dropLast()) else { return nil }
    let minor = parts.count == 2 ? Int(parts[1].dropLast()) ?? 0 : 0
    func pair(_ n: Int) -> String {
        mono(String(format: "%02d", n))
    }
    if unit == "d" { return pair(major) + "𝚍 " + pair(minor) + "𝚑" }
    return pair(unit == "m" ? 0 : major) + "𝚑 " + pair(unit == "m" ? major : minor) + "𝚖"
}

// Sanitization and truncation can turn distinct names into the same heading.
func groupTitles(_ groups: [QuotaGroup]) -> [String] {
    let names = groups.map(\.shortTitle)
    var reserved = Set(names)
    guard reserved.count < names.count else { return names }
    let counts = Dictionary(grouping: names, by: { $0 }).mapValues(\.count)
    return names.map { name in
        guard counts[name] != 1 else { return name }
        var n = 1
        while true {
            let suffix = " (\(n))"
            let stem = name.prefix(QuotaGroup.titleLimit - suffix.count).trimmingCharacters(in: .whitespaces)
            let title = stem + suffix
            if reserved.insert(title).inserted { return title }
            n += 1
        }
    }
}

func periodLabel(_ w: QuotaWindow) -> String {
    switch w.period {
    case .days(let n): return mono(String(n)) + "𝚍"
    case .hours(let n): return mono(String(n)) + "𝚑"
    case .minutes(let n): return mono(String(n)) + "𝚖"
    case .unknown: return "??"
    }
}

func render(_ w: QuotaWindow, terminal: Bool = false, periodWidth: Int = 2) -> String {
    let label = periodLabel(w)
    let period = label + padding(max(0, periodWidth - label.count), terminal: terminal)
    let prefix = w.caption.isEmpty ? "" : w.caption + "\n"
    let short = QuotaFormatter.formatShortCountdown(for: w.resetState)
    let digits = mono(String(w.remainingPercent))
    let percent = padding(3 - digits.count, terminal: terminal) + digits + "%"
    // Reset states use the mathematical monospace alphabet in every language. It has no CJK
    // equivalents, and a row reads the same even when the host language is unknown.
    let reset: String
    switch short {
    case "Full": reset = "𝙵𝚞𝚕𝚕"
    case "--": reset = "𝚄𝚗𝚔𝚗𝚘𝚠𝚗"
    case "Now": reset = "𝙽𝚘𝚠"
    default: reset = clock(short) ?? short
    }
    return prefix + [period, gauge(w.remainingPercent), percent, "·", reset].joined(separator: " ")
}
