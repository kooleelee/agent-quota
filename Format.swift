import Foundation

func render(_ w: QuotaWindow) -> String {
    let base = "\(w.shortLabel) \(w.remainingPercent)%"
    return base + " · " + QuotaFormatter.formatCountdown(for: w.resetState)
}
