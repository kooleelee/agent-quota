import Foundation

func render(_ w: QuotaWindow) -> String {
    let label = ["5小时": "5h", "每周": "7d"][w.shortLabel] ?? w.shortLabel
    let width = label.reduce(0) { $0 + ($1.isASCII ? 1 : 2) }
    let percent = "\(w.remainingPercent)%"
    let gap = String(repeating: " ", count: max(2, 8 - width) + max(0, 4 - percent.count))
    return label + gap + percent + "  " + QuotaFormatter.formatShortCountdown(for: w.resetState)
}
