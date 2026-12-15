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

// A single Unicode family for all bar cells. Padding depends on layout.
private func gauge(_ percent: Int) -> String {
    let levels = Array("⣀⣄⣤⣦⣶⣷⣿")
    let units = percent == 0 ? 0 : percent == 100 ? 48 : min(47, max(1, (percent * 48 + 50) / 100))
    return String((0..<8).map { levels[max(0, min(6, units - $0 * 6))] })
}

enum QuotaLayout: String, CaseIterable, Sendable {
    case chat, monospace
}

// Terminals and code blocks use one space per cell. In chat, two nonbreaking spaces
// approximate a digit and survive whitespace collapsing in the desktop view.
private func padding(_ count: Int, terminal: Bool) -> String {
    String(repeating: terminal ? " " : "\u{00a0}\u{00a0}", count: count)
}

func quotaHeading(english: Bool, terminal: Bool = false, periodWidth: Int = 2) -> String {
    // With a two-cell period the terminal reset field starts at column 20. In proportional
    // text compensate for the different widths of the two localized labels.
    let gap: String
    if terminal {
        gap = padding(english ? 10 : 11, terminal: true)
    } else {
        gap = padding(english ? 6 : 7, terminal: false)
            + String(repeating: "\u{2005}", count: english ? 3 : 4)
            + String(repeating: "\u{2004}", count: 6)
    }
    let space = gap + padding(max(0, periodWidth - 2), terminal: terminal)
    return english ? "Remaining" + space + "Resets in" : "剩余额度" + space + "距重置"
}

private func mono(_ number: String) -> String {
    let digits = Array("𝟶𝟷𝟸𝟹𝟺𝟻𝟼𝟽𝟾𝟿")
    return String(number.compactMap { $0.wholeNumberValue.map { digits[$0] } })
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

// A scoped weekly name is display text, never a period (even if it looks like one).
private extension QuotaWindow {
    var isScopedWeek: Bool { id.hasPrefix("claude-7d-") }
}

func periodLabel(_ w: QuotaWindow) -> String {
    if !w.isScopedWeek, let standard = ["5小时":"𝟻𝚑", "每周":"𝟽𝚍", "每日":"𝟷𝚍"][w.shortLabel] { return standard }
    if let minutes = w.windowMinutes, minutes > 0 {
        if minutes.isMultiple(of: 1440) { return mono(String(minutes / 1440)) + "𝚍" }
        if minutes.isMultiple(of: 60) { return mono(String(minutes / 60)) + "𝚑" }
        return mono(String(minutes)) + "𝚖"
    }
    let raw = w.shortLabel.lowercased()
    if let unit = raw.last, let suffix = ["d":"𝚍", "h":"𝚑", "m":"𝚖"][String(unit)],
       let n = Int(raw.dropLast()), n > 0 {
        return mono(String(n)) + suffix
    }
    return "??"
}

func render(_ w: QuotaWindow, english: Bool = false, terminal: Bool = false, periodWidth: Int = 2) -> String {
    let label = periodLabel(w)
    let period = label + padding(max(0, periodWidth - label.count), terminal: terminal)
    let prefix = (w.isScopedWeek || label == "??") && !w.shortLabel.isEmpty ? w.shortLabel + "\n" : ""
    let short = QuotaFormatter.formatShortCountdown(for: w.resetState)
    let digits = mono(String(w.remainingPercent))
    let percent = padding(3 - digits.count, terminal: terminal) + digits + "%"
    // The mathematical monospace alphabet has no CJK equivalents.
    let reset: String
    switch short {
    case "Full": reset = "𝙵𝚞𝚕𝚕"
    case "--": reset = "𝚄𝚗𝚔𝚗𝚘𝚠𝚗"
    case "Now": reset = english ? "𝙽𝚘𝚠" : "即将刷新"
    default: reset = clock(short) ?? short
    }
    return prefix + [period, gauge(w.remainingPercent), percent, "·", reset].joined(separator: " ")
}
