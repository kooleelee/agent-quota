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

// A single Unicode family for all bar cells. No Markdown or repeated ASCII spaces.
private func gauge(_ percent: Int) -> String {
    let levels = Array("⣀⣄⣤⣦⣶⣷⣿")
    let units = percent == 0 ? 0 : percent == 100 ? 48 : min(47, max(1, (percent * 48 + 50) / 100))
    return String((0..<8).map { levels[max(0, min(6, units - $0 * 6))] })
}

// A real terminal uses one space per cell. In chat, two nonbreaking spaces
// approximate a digit and survive whitespace collapsing in the desktop view.
private func padding(_ count: Int, terminal: Bool) -> String {
    String(repeating: terminal ? " " : "\u{00a0}\u{00a0}", count: count)
}

func quotaHeading(english: Bool, terminal: Bool = false) -> String {
    // In the terminal the reset field starts at column 20. In proportional
    // text compensate for the different widths of the two localized labels.
    let gap: String
    if terminal {
        gap = padding(english ? 10 : 11, terminal: true)
    } else {
        gap = padding(english ? 6 : 7, terminal: false)
            + String(repeating: "\u{2005}", count: english ? 3 : 4)
            + String(repeating: "\u{2004}", count: 6)
    }
    return english ? "Remaining" + gap + "Resets in" : "剩余额度" + gap + "距重置"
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

func render(_ w: QuotaWindow, english: Bool = false, terminal: Bool = false) -> String {
    let standard = ["5小时": "𝟻𝚑", "每周": "𝟽𝚍"][w.shortLabel]
    let period = standard ?? (w.windowMinutes == 10080 ? "𝟽𝚍" : w.windowMinutes == 300 ? "𝟻𝚑" : w.shortLabel)
    let prefix = standard == nil && period != w.shortLabel ? w.shortLabel + "\n" : ""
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