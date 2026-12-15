import AppKit
import CoreText
@main struct Test {
 static func main() {
    precondition(!useEnglish("zh-Hans", ["LANG":"en_US.UTF-8"], ["en"]))
    precondition(useEnglish("en", ["LANG":"zh_CN"], ["zh"]))
    precondition(!useEnglish(nil, ["LC_MESSAGES":"zh_TW.UTF-8", "LANG":"en"], []))
    precondition(useEnglish(nil, ["LC_ALL":"en_US", "LC_MESSAGES":"zh_CN"], []))
    precondition(!useEnglish("auto", ["LANG":"C.UTF-8"], ["zh-Hans-CN"]))
    precondition(useEnglish(nil, [:], []))
    precondition(useEnglish(nil, [:], ["fr-FR", "zh"]))
    print("OK: preference, environment, macOS and English fallback")
    let now = Date()
    func window(_ n: Int, _ weekly: Bool, _ state: QuotaResetState? = nil) -> QuotaWindow {
        QuotaWindow(id:"x",label:"x",shortLabel:weekly ? "每周" : "5小时", remainingFraction:Double(n)/100,
                    resetState:state ?? .scheduled(now.addingTimeInterval(weekly ? 183630 : 9270)),windowMinutes:weekly ? 10080 : 300)
    }
    let rows = (0...100).flatMap { n in
        [render(window(n,false)), render(window(n,true)), render(window(n,false,.unknown),english:true)]
    } + [render(window(100,false,.untouched)), render(window(0,true,.scheduled(now.addingTimeInterval(-1))))]
    for english in [false, true] {
        let title = quotaHeading(english: english)
        let words = title.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        guard words == (english ? "Remaining Resets in" : "剩余额度 距重置"), !title.contains("\u{2800}") else {
            print("FAIL: header must use whitespace only between labels:",title); exit(1)
        }
    }
    func normalized(_ row: String) -> String { row.split(whereSeparator: \.isWhitespace).joined(separator: " ") }
    guard normalized(rows[0]) == "𝟻𝚑 ⣀⣀⣀⣀⣀⣀⣀⣀ 𝟶% · 𝟶𝟸𝚑 𝟹𝟺𝚖",
          normalized(render(window(83,true,.unknown))) == "𝟽𝚍 ⣿⣿⣿⣿⣿⣿⣶⣀ 𝟾𝟹% · 𝚄𝚗𝚔𝚗𝚘𝚠𝚗",
          rows.allSatisfy({ !$0.contains("—") && $0.contains("% · ") && !$0.contains("\u{2800}") })
    else { print("FAIL: expected clean quota and short reset time:",rows[0], rows[2]); exit(1) }
    precondition(render(window(100,true)).hasSuffix("𝟷𝟶𝟶% · 𝟶𝟸𝚍 𝟶𝟹𝚑"))
    precondition(render(window(100,true),english:true).hasSuffix("𝟷𝟶𝟶% · 𝟶𝟸𝚍 𝟶𝟹𝚑"))
    precondition(render(window(100,false,.untouched)).hasSuffix("𝟷𝟶𝟶% · 𝙵𝚞𝚕𝚕"))
    precondition(render(window(100,false,.untouched),english:true).hasSuffix("𝟷𝟶𝟶% · 𝙵𝚞𝚕𝚕"))
    precondition(render(window(30,false,.unknown),english:true).hasSuffix("𝟹𝟶% · 𝚄𝚗𝚔𝚗𝚘𝚠𝚗"))
    precondition(render(window(0,false,.scheduled(now.addingTimeInterval(35)))).hasSuffix("𝟶% · 𝟶𝟶𝚑 𝟶𝟷𝚖"))
    precondition(rows.last!.hasSuffix("% · 即将刷新"))
    precondition(render(window(0,true,.scheduled(now.addingTimeInterval(-1))),english:true).hasSuffix("% · 𝙽𝚘𝚠"))
    for font in [NSFont.systemFont(ofSize:16),NSFont(name:"Helvetica Neue",size:16)!,NSFont(name:"Arial",size:16)!,NSFont(name:"PingFang SC",size:16)!,NSFont(name:"Menlo",size:16)!] {
        func x(_ row: String, _ column: Int) -> CGFloat {
            let line = CTLineCreateWithAttributedString(NSAttributedString(string:row,attributes:[.font:font]))
            return CTLineGetOffsetForStringIndex(line, row.prefix(column).utf16.count, nil)
        }
        let terminal = font.fontName.contains("Menlo")
        let samples = terminal ? (0...100).map { render(window($0,false), terminal:true) } : rows
        func resetX(_ row: String) -> CGFloat { x(row,row.prefix { $0 != "·" }.count + 2) }
        let times = samples.map(resetX)
        let bars = samples.map { x($0,3) }
        for lang in [false,true] {
            let title = quotaHeading(english: lang, terminal:terminal)
            let start = title.count - (lang ? "Resets in" : "距重置").count
            if terminal {
                // A terminal allocates two cells per Chinese character, unlike Core Text.
                let cells = title.prefix(start).reduce(0) { $0 + ($1.isASCII ? 1 : 2) }
                precondition(samples.allSatisfy { $0.prefix { $0 != "·" }.count + 2 == cells })
            } else {
                let drift = times.map { abs(x(title,start) - $0) }.max()!
                print(font.fontName,"header drift",drift)
                guard drift < 5 else { print("FAIL: header drift",font.fontName,drift);exit(1) }
            }
        }
        let drift = times.max()! - times.min()!
        print(font.fontName,"reset drift",drift)
        guard bars.max()! - bars.min()! < 0.1, drift < 3 else { print("FAIL: column drift"); exit(1) }
    }
 }
}