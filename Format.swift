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

// Digits and unit letters share a monospaced Unicode alphabet in proportional chat views.
private func clock(_ short: String) -> String? {
    let parts = short.split(separator: " ")
    guard let first = parts.first, let unit = first.last, "dhm".contains(unit),
          let major = Int(first.dropLast()) else { return nil }
    let minor = parts.count == 2 ? Int(parts[1].dropLast()) ?? 0 : 0
    func pair(_ n: Int) -> String {
        let digits = Array("𝟶𝟷𝟸𝟹𝟺𝟻𝟼𝟽𝟾𝟿")
        return String(String(format: "%02d", n).compactMap { $0.wholeNumberValue.map { digits[$0] } })
    }
    if unit == "d" { return pair(major) + "𝚍 " + pair(minor) + "𝚑" }
    return pair(unit == "m" ? 0 : major) + "𝚑 " + pair(unit == "m" ? major : minor) + "𝚖"
}

func render(_ w: QuotaWindow, english: Bool = false) -> String {
    let standard = ["5小时": "𝟻𝚑", "每周": "𝟽𝚍"][w.shortLabel]
    let period = standard ?? (w.windowMinutes == 10080 ? "𝟽𝚍" : w.windowMinutes == 300 ? "𝟻𝚑" : w.shortLabel)
    let prefix = standard == nil && period != w.shortLabel ? w.shortLabel + "\n" : ""
    let short = QuotaFormatter.formatShortCountdown(for: w.resetState)
    let lead = prefix + period + " " + gauge(w.remainingPercent) + " "
    let percent = "\(w.remainingPercent)%"
    if let time = clock(short) { return lead + time + " " + percent }
    let state = english ? (["--":"Unknown"][short] ?? short) : (["Full":"满额", "Now":"即将刷新", "--":"未知"][short] ?? short)
    return lead + "— " + percent + " · " + state
}