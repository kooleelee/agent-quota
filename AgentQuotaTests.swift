import AppKit
import CoreText
@main struct AgentQuotaTests {
 static func claudeUsage() {
    let iso = ISO8601DateFormatter()
    let now = iso.date(from: "2026-12-14T19:08:00-08:00")!
    let midnight = iso.date(from: "2026-12-15T00:00:00-08:00")!
    let weekly = iso.date(from: "2026-12-16T20:00:00-08:00")!
    let input = """
    Current session: 3% used · 8m of 5h · resets Dec 15 at 12am (America/Los_Angeles)
    Current week (all models): 17% used · day 5 of 7 · resets Dec 16 at 8pm (America/Los_Angeles)
    Current week (Sonnet only): 0% used • 第 5 天 / 共 7 天 | resets Dec 16 at 8pm (America/Los_Angeles) · extra
    """
    let rows = ClaudeCodeProvider.parseUsageText(input, now: now).windows
    guard rows.map(\.remainingPercent) == [97,83,100],
          rows.map(\.resetState) == [.scheduled(midnight), .scheduled(weekly), .scheduled(weekly)] else {
        print("FAIL: Claude 2.1.345 progress fields:",rows.map(\.resetState)); exit(1)
    }
    func parse(_ suffix: String) -> QuotaResetState? {
        ClaudeCodeProvider.parseUsageText("Current session: 3% used" + suffix, now: now).windows.first?.resetState
    }
    for prefix in [" ", " · ", " - ", " · 1h 8m of 5h · ", " • 8m of 5h | "] {
        precondition(parse(prefix + "resets Dec 15 at 12am (America/Los_Angeles)") == .scheduled(midnight))
    }
    precondition(parse(" · 8m of 5h · resets Dec 15 at 3am (America/Port-au-Prince)") == .scheduled(midnight))
    for suffix in [" · 8m of 5h", " · presets 10pm (UTC)", " · 8m of 5h · resets garbage", " · 8m of 5h\nresets 10pm (UTC)"] {
        precondition(parse(suffix) == .unknown)
    }
    print("OK: Claude legacy and 2.1.345, progress, scopes, time zones and missing/invalid resets")
 }
 static func main() {
    precondition(AgentQuotaIdentity.claudeDirectory == "com.koolee.agent-quota.claude-cli")
    precondition(AntigravityProvider().timeoutSeconds == 22, "Fixture and production timeouts must match")
    claudeUsage()
    let detail = "connection refused secret-123"
    let failure = ProviderError.classifyFailure(provider: .codex, rawDetail: detail)
    precondition(failure.kind == .networkFailure && !String(reflecting: failure).contains("secret-123"))
    let safe = Sanitizer.sanitizeText("\u{1b}[31mHello\u{1b}[0m\n\u{202E}world", maxLength: 16)
    precondition(safe == "Hello world")
    precondition(QuotaWindow.clampFraction(.nan) == 0 && !Sanitizer.isValidEpoch(.infinity))
    for (minutes, expected) in [(1440,"𝟷𝚍"),(20160,"𝟷𝟺𝚍"),(45,"𝟺𝟻𝚖"),(720,"𝟷𝟸𝚑"),
                                (290,"𝟻𝚑"),(310,"𝟻𝚑"),(311,"𝟹𝟷𝟷𝚖"),(1400,"𝟷𝚍"),(10200,"𝟽𝚍")] {
        let period = CodexProvider.period(minutes: minutes, fallback: .unknown)
        let w = QuotaWindow(period: period, remainingFraction: 0.5, resetState: .unknown)
        for terminal in [true,false] {
            let row = render(w, english:true, terminal:terminal)
            guard row.hasPrefix(expected + " ") else { print("FAIL:",row); exit(1) }
        }
    }
    precondition(CodexProvider.period(minutes: nil, fallback: .hours(5)) == .hours(5))
    precondition(CodexProvider.period(minutes: 0, fallback: .days(7)) == .days(7))
    let scoped = ClaudeCodeProvider.parseUsageText("Current week (Sonnet only): 2% used").windows[0]
    precondition(render(scoped, english:true).hasPrefix("Sonnet\n𝟽𝚍 "))
    precondition(!useEnglish("zh-Hans", ["LANG":"en_US.UTF-8"], ["en"]))
    precondition(useEnglish("en", ["LANG":"zh_CN"], ["zh"]))
    precondition(!useEnglish(nil, ["LC_MESSAGES":"zh_TW.UTF-8", "LANG":"en"], []))
    precondition(useEnglish(nil, ["LC_ALL":"en_US", "LC_MESSAGES":"zh_CN"], []))
    precondition(!useEnglish("auto", ["LANG":"C.UTF-8"], ["zh-Hans-CN"]))
    precondition(useEnglish(nil, [:], []))
    precondition(useEnglish(nil, [:], ["fr-FR", "zh"]))
    for accepted in ["", "auto", "AUTO", "zh", "en", "zh-CN", "zh_Hans_CN", "pt-BR", "yue"] {
        precondition(isLanguagePreference(accepted), accepted)
    }
    for refused in ["oops", "-v", "--mcp", "z", "zh-", "zh CN", "../zh", "zh-toolongsubtag"] {
        precondition(!isLanguagePreference(refused), refused)
    }
    print("OK: preference, environment, macOS, English fallback and legacy language arguments")
    let now = Date()
    func window(_ n: Int, _ weekly: Bool, _ state: QuotaResetState? = nil) -> QuotaWindow {
        QuotaWindow(period: weekly ? .days(7) : .hours(5), remainingFraction: Double(n)/100,
                    resetState: state ?? .scheduled(now.addingTimeInterval(weekly ? 183630 : 9270)))
    }
    let rows = (0...100).flatMap { n in
        [render(window(n,false)), render(window(n,true)), render(window(n,false,.unknown),english:true)]
    } + [render(window(100,false,.untouched)), render(window(0,true,.scheduled(now.addingTimeInterval(-1))))]
    for n in 0...100 {
        for weekly in [false, true] {
            let line = render(window(n,weekly), terminal:true)
            precondition(line.prefix { $0 != "%" }.count == 15)
            precondition(line.prefix { $0 != "·" }.count == 17)
            precondition(line.allSatisfy { !$0.isWhitespace || $0 == " " })
        }
    }
    print("OK: monospace 0...100%, both windows: percent column 16, reset column 20")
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
