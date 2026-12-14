import Foundation
@main struct Test {
 static func main() {
    func window(_ state: QuotaResetState, _ amount: Double, _ label: String = "5小时", _ minutes: Int = 300) -> QuotaWindow {
        QuotaWindow(id:"x",label:label,shortLabel:label,remainingFraction:amount,resetState:state,windowMinutes:minutes)
    }
    let now = Date()
    guard render(window(.scheduled(now.addingTimeInterval(9270)),1)) == "5h      100%  2h 34m",
          render(window(.scheduled(now.addingTimeInterval(183630)),0.07,"每周",10080)) == "7d        7%  2d 3h",
          render(window(.scheduled(now.addingTimeInterval(35)),0.2,"Sonnet",10080)) == "Sonnet   20%  1m",
          render(window(.unknown,0.73)).hasSuffix("73%  --"),
          render(window(.untouched,1)).hasSuffix("100%  Full"),
          render(window(.scheduled(now.addingTimeInterval(-30)),0.2)).hasSuffix("20%  Now") else { print("FAIL: compact columns"); exit(1) }
    print("OK: aligned 5h/7d/Sonnet, unknown, full, expired")
 }
}
