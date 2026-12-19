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
 static func reviewFixes() {
    func kind(_ body: () throws -> Any) -> ProviderErrorKind? {
        do { _ = try body(); return nil } catch let e as ProviderError { return e.kind } catch { return nil }
    }
    // Antigravity: an error in `message` is classified; a root cause beats a later generic line.
    precondition(kind { try AntigravityProvider.parseUsageOutput(#"{"status":"error","message":"Unauthorized"}"#) } == .authRequired)
    let noise = String(repeating: "I1206 starting agent component\n", count: 10)
    let verbose = noise + "dial tcp: lookup example.invalid: no such host\nError: exit status 1\nRun 'agy usage --help'"
    precondition(AntigravityProvider.extractMeaningfulErrorDetail(from: verbose).hasPrefix("dial tcp"))
    let loggedOut = noise + "Error: request failed\nE1206 login required for this account\nError: exit status 1"
    let detail = AntigravityProvider.extractMeaningfulErrorDetail(from: loggedOut)
    precondition(ProviderError.classifyFailure(provider: .antigravity, rawDetail: detail).kind == .authRequired, detail)
    // Whole-word TLS / DNS only.
    precondition(ProviderError.classifyFailure(provider: .codex, rawDetail: "tls handshake failed").kind == .networkFailure)
    precondition(ProviderError.classifyFailure(provider: .codex, rawDetail: "outlasts dnsmasq").kind == .processFailed)
    // Claude: unknown zone is unknown, not local time; other sign-in prompts after exit 0 mean sign in.
    precondition(ClaudeCodeProvider.parseResetText("Dec 15 at 12am (Mars/Olympus_Mons)") == nil)
    precondition(ClaudeCodeProvider.parseResetText("Dec 15 at 12am (UTC)") != nil)
    precondition(kind { try ClaudeCodeProvider.parseUsageCommandOutput(
        stdout: Data(#"{"result":"Not logged in. Token expired."}"#.utf8), stderr: Data(), exitCode: 0) } == .authRequired)
    precondition(kind { try ClaudeCodeProvider.parseUsageCommandOutput(
        stdout: Data(#"{"result":"Usage is temporarily unavailable."}"#.utf8), stderr: Data(), exitCode: 0) } == .networkFailure)
    // Invalid UTF-8 on one line must not hide a model-call marker on another.
    var marked = Data(#"{"num_turns":1,"result":"hi"}"#.utf8); marked.append(Data([0x0A, 0xFF, 0xFE, 0x0A]))
    do { _ = try ClaudeCodeProvider.parseUsageCommandOutput(stdout: marked, stderr: Data(), exitCode: 0); preconditionFailure("no detection") }
    catch is ProviderError { preconditionFailure("model call hidden by invalid UTF-8") } catch {}
    // Scopes sharing a 16-character prefix stay separate windows with 16-character captions.
    let scopes = ClaudeCodeProvider.parseUsageText("""
    Current week (Experimental Model A): 10% used
    Current week (Experimental Model B): 20% used
    """).windows
    precondition(scopes.count == 2 && scopes.allSatisfy { $0.caption.count <= 16 }, "\(scopes)")
    // Codex: an entry without windows never takes one of the 16 group slots.
    let ids = (0..<17).map { String(format: "limit-%02d", $0) }
    var byId = ids.dropFirst().map { #""\#($0)":{"primary":{"usedPercent":10}}"# }
    byId.insert(#""\#(ids[0])":{}"#, at: 0)
    let json = Data(#"{"rateLimitsByLimitId":{\#(byId.joined(separator: ","))}}"#.utf8)
    let result = try! JSONDecoder().decode(CodexRateLimitsResult.self, from: json)
    precondition(try! CodexProvider.parseRateLimitsResult(result).groups.count == 16)
    // Renumbered group titles never end the stem with a space.
    let window = QuotaWindow(period: .days(1), remainingFraction: 1, resetState: .untouched)
    let same = QuotaGroup(shortTitle: "Gemini 3 Pro Previe Alpha", windows: [window])
    precondition(groupTitles([same, same]).allSatisfy { !$0.contains("  ") }, "\(groupTitles([same, same]))")
    print("OK: review fixes (Antigravity errors, TLS/DNS words, Claude zones and sign-in, Codex group cap, titles)")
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
            let row = render(w, terminal:terminal)
            guard row.hasPrefix(expected + " ") else { print("FAIL:",row); exit(1) }
        }
    }
    precondition(CodexProvider.period(minutes: nil, fallback: .hours(5)) == .hours(5))
    precondition(CodexProvider.period(minutes: 0, fallback: .days(7)) == .days(7))
    let scoped = ClaudeCodeProvider.parseUsageText("Current week (Sonnet only): 2% used").windows[0]
    precondition(render(scoped).hasPrefix("Sonnet\n𝟽𝚍 "))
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
    reviewFixes()
    let now = Date()
    func window(_ n: Int, _ weekly: Bool, _ state: QuotaResetState? = nil) -> QuotaWindow {
        QuotaWindow(period: weekly ? .days(7) : .hours(5), remainingFraction: Double(n)/100,
                    resetState: state ?? .scheduled(now.addingTimeInterval(weekly ? 183630 : 9270)))
    }
    let rows = (0...100).flatMap { n in
        [render(window(n,false)), render(window(n,true)), render(window(n,false,.unknown))]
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
    // Braille blanks pad like spaces but are not whitespace, so no client trims or rewrites them.
    func normalized(_ text: String) -> String {
        text.split { $0.isWhitespace || $0 == "\u{2800}" }.joined(separator: " ")
    }
    for english in [false, true] {
        let words = normalized(quotaHeading(english: english))
        guard words == (english ? "Remaining Resets in" : "剩余额度 距重置") else {
            print("FAIL: header must use blanks only between labels:",words); exit(1)
        }
    }
    guard normalized(rows[0]) == "𝟻𝚑 ⣀⣀⣀⣀⣀⣀⣀⣀ 𝟶% · 𝟶𝟸𝚑 𝟹𝟺𝚖",
          normalized(render(window(83,true,.unknown))) == "𝟽𝚍 ⣿⣿⣿⣿⣿⣿⣶⣀ 𝟾𝟹% · 𝚄𝚗𝚔𝚗𝚘𝚠𝚗",
          rows.allSatisfy({ !$0.contains("—") && $0.contains("% · ") })
    else { print("FAIL: expected clean quota and short reset time:",rows[0], rows[2]); exit(1) }
    // Rows are language-neutral: every reset state uses the monospace alphabet.
    precondition(render(window(100,true)).hasSuffix("𝟷𝟶𝟶% · 𝟶𝟸𝚍 𝟶𝟹𝚑"))
    precondition(render(window(100,false,.untouched)).hasSuffix("𝟷𝟶𝟶% · 𝙵𝚞𝚕𝚕"))
    precondition(render(window(30,false,.unknown)).hasSuffix("𝟹𝟶% · 𝚄𝚗𝚔𝚗𝚘𝚠𝚗"))
    precondition(render(window(0,false,.scheduled(now.addingTimeInterval(35)))).hasSuffix("𝟶% · 𝟶𝟶𝚑 𝟶𝟷𝚖"))
    precondition(rows.last!.hasSuffix("% · 𝙽𝚘𝚠"))
    // Chat text: proportional fonts; monospace card fonts (the Hermes apps' command card), where
    // Chinese is one em wide, not two cells; and WhatsApp, where Hermes turns every Unicode space
    // into an ASCII space. Menlo appears as a card font and as a terminal.
    let system = NSFont.systemFont(ofSize:16), menlo = NSFont(name:"Menlo",size:16)!
    let fonts = [system,NSFont(name:"Helvetica Neue",size:16)!,NSFont(name:"Arial",size:16)!,
                 NSFont.monospacedSystemFont(ofSize:16, weight:.regular),menlo]
    let cases: [(NSFont, Bool, Bool)] = fonts.map { ($0, false, false) } + [(system, false, true), (menlo, true, false)]
    for (font, terminal, whatsapp) in cases {
        let surface = terminal ? "terminal" : whatsapp ? "WhatsApp" : "chat"
        func shown(_ text: String) -> String {
            // gateway/platforms/whatsapp_common.py: _OUTBOUND_ODD_SPACE_RE, one UTF-16 unit each.
            whatsapp ? text.replacingOccurrences(of: "[\u{00a0}\u{1680}\u{180e}\u{2000}-\u{200a}\u{202f}\u{205f}\u{3000}]",
                                                 with: " ", options: .regularExpression) : text
        }
        func x(_ row: String, _ column: Int) -> CGFloat {
            let line = CTLineCreateWithAttributedString(NSAttributedString(string:shown(row),attributes:[.font:font]))
            return CTLineGetOffsetForStringIndex(line, row.prefix(column).utf16.count, nil)
        }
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
                // HTML collapses runs of ASCII spaces; chat spacing must not rely on them.
                precondition(!title.contains("  ") && samples.allSatisfy { !$0.contains("  ") })
                // Against the average row: one- and two-digit rows sit slightly right of 100% rows.
                let drift = abs(x(title,start) - times.reduce(0,+) / CGFloat(times.count))
                print(font.fontName,surface,"header drift",drift)
                guard drift < 5 else { print("FAIL: header drift",font.fontName,drift);exit(1) }
            }
        }
        let drift = times.max()! - times.min()!
        print(font.fontName,surface,"reset drift",drift)
        guard bars.max()! - bars.min()! < 0.1, drift < 3 else { print("FAIL: column drift"); exit(1) }
    }
 }
}
