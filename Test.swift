import Foundation
@main struct Test {
 static func main() {
    func window(_ state: QuotaResetState, _ amount: Double) -> QuotaWindow {
        QuotaWindow(id:"x",label:"5小时额度",shortLabel:"5小时",remainingFraction:amount,resetState:state,windowMinutes:300)
    }
    let now = Date()
    guard render(window(.scheduled(now.addingTimeInterval(5310)),1)) == "5小时 100% · 1小时28分后重置",
          render(window(.scheduled(now.addingTimeInterval(183630)),0.2)).hasSuffix("2天3小时后重置"),
          render(window(.scheduled(now.addingTimeInterval(35)),0.2)).hasSuffix("1分钟后重置"),
          render(window(.unknown,0.73)) == "5小时 73% · 重置时间未知",
          render(window(.untouched,1)) == "5小时 100% · 满额",
          render(window(.scheduled(now.addingTimeInterval(-30)),0.2)).hasSuffix("即将重置") else { print("FAIL: relative reset"); exit(1) }
    print("OK: hours, days, minutes, unknown, full, expired")
 }
}
