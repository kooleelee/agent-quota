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
    let rows = (0...100).flatMap { n in [render(window(n,false)),render(window(n,true))] }
    for font in [NSFont.systemFont(ofSize:16),NSFont(name:"Helvetica Neue",size:16)!,NSFont(name:"Arial",size:16)!,NSFont(name:"PingFang SC",size:16)!,NSFont(name:"Menlo",size:16)!] {
        var positions = [[CGFloat](),[CGFloat](),[CGFloat]()]
        for row in rows {
            let line = CTLineCreateWithAttributedString(NSAttributedString(string:row,attributes:[.font:font]))
            for (i,marker) in ["⣿⣀⣤⣶⣷⣄⣦⣧","𝟶","0123456789"].enumerated() {
                let offset = (row as NSString).rangeOfCharacter(from:CharacterSet(charactersIn:marker)).location
                if offset == NSNotFound { print("FAIL: missing new columns"); exit(1) }
                positions[i].append(CTLineGetOffsetForStringIndex(line,offset,nil))
            }
        }
        let delta = positions.map { $0.max()! - $0.min()! }
        print(font.fontName,delta)
        if delta.contains(where:{$0 > 0.1}) { print("FAIL: column drift");exit(1) }
    }
    precondition(rows.first!.hasSuffix("𝟶𝟸𝚑 𝟹𝟺𝚖 0%") && rows.last!.hasSuffix("𝟶𝟸𝚍 𝟶𝟹𝚑 100%"))
    precondition(render(window(100,false,.untouched)).hasSuffix("100% · 满额"))
    precondition(render(window(100,false,.untouched),english:true).hasSuffix("100% · Full"))
    precondition(render(window(30,false,.unknown),english:true).hasSuffix("30% · Unknown"))
    precondition(render(window(0,false,.scheduled(now.addingTimeInterval(35)))).hasSuffix("𝟶𝟶𝚑 𝟶𝟷𝚖 0%"))
 }
}