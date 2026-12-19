import Foundation
import AppKit
import CoreText
import Darwin

/// Deterministic PRNG (SplitMix64) + Property-Based Testing harness covering every historically fixed Swift bug
/// across all 21 commits plus newly discovered implicit-invariant counterexamples.
struct RNG {
    var state: UInt64
    init(seed: UInt64) { self.state = seed }
    mutating func next() -> UInt64 {
        state &+= 0x9E3779B97F4A7C15
        var z = state
        z = (z ^ (z >> 30)) &* 0xBF58476D1CE4E5B9
        z = (z ^ (z >> 27)) &* 0x94D049BB133111EB
        return z ^ (z >> 31)
    }
    mutating func int(_ range: ClosedRange<Int>) -> Int {
        let span = UInt64(range.upperBound - range.lowerBound) + 1
        return range.lowerBound + Int(next() % span)
    }
    mutating func bool() -> Bool { (next() & 1) == 1 }
    mutating func pick<T>(_ arr: [T]) -> T { arr[int(0...(arr.count - 1))] }
    mutating func asciiWord(_ lenRange: ClosedRange<Int>) -> String {
        let alpha = Array("abcdefghijklmnopqrstuvwxyz")
        return String((0..<int(lenRange)).map { _ in pick(alpha) })
    }
}

func forAll(_ name: String, trials: Int = 200, rng: inout RNG, _ body: (inout RNG) -> Void) {
    for t in 0..<trials {
        let snap = rng.state
        body(&rng)
        _ = (t, snap)
    }
    print("PROP OK [\(trials) trials]: \(name)")
}

@main struct PropertyTests {
    static func main() {
        let seed = ProcessInfo.processInfo.environment["AGENT_QUOTA_PROP_SEED"].flatMap(UInt64.init) ?? 0xA6E4_707A_2026_1218
        var rng = RNG(seed: seed)
        print("Running Swift Property-Based Tests (seed=\(seed))")
        propFormat(&rng)
        propSanitizerAndModels(&rng)
        propClaude(&rng)
        propCodex(&rng)
        propAntigravity(&rng)
        propCLIEnvAndBuffer(&rng)
        print("ALL SWIFT PROPERTY TESTS PASSED")
    }

    // MARK: - Module 1: Format / Layout / Language (Bugs 1.1-1.6 + C10 + C12 + CE-11)
    static func propFormat(_ rng: inout RNG) {
        let now = Date(timeIntervalSince1970: 1797304080)
        // 1.2: Exhaustive gauge monotonicity & endpoints + monospace column identity + chat spacing
        let emptyBar = "⣀⣀⣀⣀⣀⣀⣀⣀", fullBar = "⣿⣿⣿⣿"
        var prevUnits = -1
        for p in 0...100 {
            let w = QuotaWindow(period: .hours(5), remainingFraction: Double(p) / 100.0, resetState: .untouched)
            let row = render(w, terminal: true, periodWidth: 2)
            let bar = String(row.split(separator: " ")[1])
            precondition(bar.count == 8, "gauge len != 8 for \(p)")
            if p == 0 { precondition(bar == emptyBar) }
            else if p == 100 { precondition(bar == fullBar + fullBar) } // 8 full cells
            else { precondition(bar != emptyBar && bar != fullBar + fullBar) }
            let levels = Array("⣀⣄⣤⣦⣶⣷⣿")
            let units = bar.reduce(0) { $0 + (levels.firstIndex(of: $1) ?? -1) }
            precondition(units >= prevUnits, "gauge non-monotonic at \(p)")
            prevUnits = units
        }

        forAll("1.2-1.4 Format monospace/chat column alignment, period isolation & language-neutral reset", trials: 300, rng: &rng) { r in
            let p = r.int(0...100)
            let periods: [QuotaPeriod] = [.minutes(r.int(1...999)), .hours(r.int(1...99)), .days(r.int(1...30)), .unknown, .days(0), .hours(-r.int(1...99))]
            let period = r.pick(periods)
            let captions = ["", "5小时", "每周", "每日", "14d", "Sonnet", "\u{1B}[31mEvil\nLine\u{1B}[0m", "中文标题"]
            let caption = r.pick(captions)
            let states: [QuotaResetState] = [
                .untouched, .unknown,
                .scheduled(now.addingTimeInterval(Double(r.int(-3600...2_000_000)))),
                .scheduled(Date(timeIntervalSince1970: 100)) // invalid epoch
            ]
            let st = r.pick(states)
            let w = QuotaWindow(period: period, caption: caption, remainingFraction: Double(p) / 100.0, resetState: st)
            let wPlain = QuotaWindow(period: period, caption: "", remainingFraction: Double(p) / 100.0, resetState: st)
            // 1.3: caption never affects periodLabel; non-positive period -> "??"
            let pl = periodLabel(w)
            precondition(pl == periodLabel(wPlain), "caption affected periodLabel: \(caption)")
            switch period {
            case .days(let n) where n <= 0, .hours(let n) where n <= 0, .minutes(let n) where n <= 0:
                precondition(pl == "??", "non-positive period not ??: \(pl)")
            case .unknown:
                precondition(pl == "??", "unknown period not ??: \(pl)")
            default:
                precondition(pl.count >= 2 && "𝚍𝚑𝚖".contains(pl.last!))
            }
            let width = max(2, pl.count + r.int(0...3))
            // Monospace exact column invariant
            let mRow = render(w, terminal: true, periodWidth: width)
            let dataLine = mRow.split(separator: "\n").last.map(String.init) ?? mRow
            precondition(dataLine.prefix { $0 != "%" }.count == 13 + width, "monospace % col mismatch: \(dataLine)")
            precondition(dataLine.prefix { $0 != "·" }.count == 15 + width, "monospace · col mismatch: \(dataLine)")
            precondition(dataLine.allSatisfy { !$0.isWhitespace || $0 == " " }, "non-ASCII whitespace in monospace")
            for eng in [false, true] {
                let h = quotaHeading(english: eng, terminal: true, periodWidth: width)
                let start = h.count - (eng ? "Resets in" : "距重置").count
                let cells = h.prefix(start).reduce(0) { $0 + ($1.isASCII ? 1 : 2) }
                precondition(cells == 17 + width, "heading cell mismatch: \(cells) vs \(17 + width)")
            }
            // Chat: no double ASCII spaces; language-neutral reset field (no CJK, no em-dash)
            let cRow = render(w, terminal: false, periodWidth: width)
            let cData = cRow.split(separator: "\n").last.map(String.init) ?? cRow
            precondition(!cData.contains("  "), "double space in chat row: \(cData)")
            if let dot = cData.firstIndex(of: "·") {
                let resetField = String(cData[cData.index(after: dot)...])
                precondition(!resetField.contains("—") && resetField.unicodeScalars.allSatisfy { $0.value < 0x4E00 || $0.value > 0x9FFF },
                             "non-neutral reset: \(resetField)")
            }
        }

        // 1.5 + C10: groupTitles uniqueness, length <= 24, no double/leading/trailing spaces, idempotence
        forAll("1.5+C10 groupTitles uniqueness, bounds, whitespace & idempotence", trials: 300, rng: &rng) { r in
            let w = QuotaWindow(period: .days(1), remainingFraction: 1, resetState: .untouched)
            let pool = ["", "   ", "\u{00A0}", "Gemini Pro", "Gemini Pro (1)", "Gemini Pro (2)",
                        "Gemini 3 Pro Previe Alpha", "Gemini 3 Pro Previe Beta", "Gemini " + String(repeating: "x", count: 30),
                        "A (1)", "A", "中文分组 名称 测试 长标题 截断边界"]
            let k = r.int(0...20)
            let groups = (0..<k).map { _ in QuotaGroup(shortTitle: r.pick(pool), windows: [w]) }
            let titles = groupTitles(groups)
            precondition(titles.count == k)
            precondition(Set(titles).count == k, "duplicate titles: \(titles)")
            for t in titles {
                precondition(t.count <= QuotaGroup.titleLimit, "over limit: \(t)")
                precondition(!t.contains("  "), "double space: \(t)")
                precondition(t.first != " " && t.last != " ", "leading/trailing space: '\(t)'")
            }
            // Idempotence: feeding resulting titles back changes nothing
            let again = groupTitles(titles.map { QuotaGroup(shortTitle: $0, windows: [w]) })
            precondition(again == titles, "not idempotent: \(titles) vs \(again)")
        }

        // 1.6 + C12: useEnglish neutral skipping, UTF-8 non-match, isLanguagePreference rejects trailing \n
        forAll("1.6+C12 useEnglish & isLanguagePreference", trials: 300, rng: &rng) { r in
            let neutrals = [nil, "", "auto", "AUTO", "C", "C.UTF-8", "POSIX", "und", "und-Latn", "UTF-8", "utf-8", "  C  "]
            let zhTags = ["zh", "ZH", "zh-CN", "zh_TW.UTF-8", "zho", "cmn-Hans", "yue_HK"]
            let enTags = ["en", "en_US.UTF-8", "fr-FR", "ja_JP", "de@euro", "pt-BR"]
            let nPref = r.pick(neutrals)
            let zh = r.pick(zhTags), en = r.pick(enTags)
            precondition(!useEnglish(nPref, ["LC_ALL": r.pick(neutrals) ?? "", "LANG": zh], [en]), "neutral pref failed to fall through to zh")
            precondition(useEnglish(nPref, ["LC_ALL": r.pick(neutrals) ?? "", "LANG": en], [zh]), "neutral pref failed to fall through to en")
            precondition(!useEnglish(zh, ["LC_ALL": en, "LANG": en], [en]), "explicit zh overridden")
            precondition(useEnglish(en, ["LC_ALL": zh, "LANG": zh], [zh]), "explicit en overridden")
            // Valid preferences accepted; trailing newline / traversal / flags rejected
            let valid = r.pick(["", "auto", "AUTO", "zh", "en", "zh-CN", "zh_Hans_CN", "pt-BR", "yue"])
            precondition(isLanguagePreference(valid), "rejected valid: \(valid)")
            for bad in [valid + "\n", valid + "\r\n", "-" + r.asciiWord(1...4), "../" + valid, valid + " extra", "x", "abcd", "zh-toolongsubtag9"] {
                if !bad.isEmpty { precondition(!isLanguagePreference(bad), "accepted invalid: \(bad.debugDescription)") }
            }
        }
    }

    // MARK: - Module 2: Sanitizer & Models (Bugs 2.1-2.4 + 2.3A/B)
    static func propSanitizerAndModels(_ rng: inout RNG) {
        let chunks = ["a", "Z", " ", "\t", "\n", "\r\n", "\u{0000}", "\u{0007}", "\u{000B}", "\u{000C}", "\u{007F}",
                      "\u{0085}", "\u{009B}31m", "\u{1B}[31m", "\u{1B}[0m", "\u{1B}[\u{1B}[31m31m", "\u{1B}]0;t\u{07}",
                      "\u{1B}]0;unclosed", "\u{2028}", "\u{2029}", "\u{202E}", "\u{2066}", "\u{200E}", "\u{061C}",
                      "\u{0301}", "\u{0600}", "\u{200D}", "中", "文", "🇺🇸"]
        forAll("2.4 Sanitizer idempotence, length cap, control stripping & ASCII equivalence", trials: 500, rng: &rng) { r in
            let s = (0..<r.int(0...24)).map { _ in r.pick(chunks) }.joined()
            let maxL = r.int(-2...40)
            let out = Sanitizer.sanitizeText(s, maxLength: maxL)
            let out2 = Sanitizer.sanitizeText(out, maxLength: maxL)
            precondition(out == out2, "non-idempotent: \(s.debugDescription) -> \(out.debugDescription) -> \(out2.debugDescription)")
            precondition(out.count <= max(0, maxL), "exceeded maxLength \(maxL): \(out.count)")
            precondition(!out.contains("  ") && out.first != " " && out.last != " ", "bad spaces: \(out.debugDescription)")
            for sc in out.unicodeScalars {
                let v = sc.value
                precondition(v >= 0x20 && v != 0x7F && !(0x80...0x9F).contains(v) && v != 0x2028 && v != 0x2029
                             && !(0x202A...0x202E).contains(v) && !(0x2066...0x2069).contains(v)
                             && v != 0x200E && v != 0x200F && v != 0x061C, "forbidden scalar U+\(String(v, radix: 16))")
            }
        }

        forAll("2.1-2.3 ProviderError zero secret leakage, whole-word tls/dns, proxy 407 & priority", trials: 300, rng: &rng) { r in
            let secret = "SECRET-\(r.next())"
            let providers: [ProviderID] = [.codex, .claudeCode, .antigravity]
            let p = r.pick(providers)
            // Embedded tls/dns inside alpha words must NOT match networkFailure
            let embedded = "\(r.asciiWord(1...5))\(r.bool() ? "tls" : "dns")\(r.asciiWord(1...5)) \(secret)"
            let eEmb = ProviderError.classifyFailure(provider: p, rawDetail: embedded)
            precondition(eEmb.kind == .processFailed, "embedded matched: \(embedded) -> \(eEmb.kind)")
            precondition(!String(reflecting: eEmb).contains(secret))
            // Underscore-delimited or whole-word tls/dns MUST match networkFailure
            let sep = r.pick([" ", "_", "-", ":", "/"])
            let whole = "err\(sep)\(r.bool() ? "TLS" : "DNS")\(sep)failure \(secret)"
            precondition(ProviderError.classifyFailure(provider: p, rawDetail: whole).kind == .networkFailure, "missed: \(whole)")
            // Proxy 407, certificate authority expired, design in -> never authRequired
            precondition(ProviderError.classifyFailure(provider: p, rawDetail: "HTTP 407 Proxy Unauthorized \(secret)").kind != .authRequired)
            precondition(ProviderError.classifyFailure(provider: p, rawDetail: "TLS certificate authority expired \(secret)").kind == .networkFailure)
            precondition(ProviderError.classifyFailure(provider: p, rawDetail: "failed to parse design in file \(secret)").kind == .processFailed)
            // Priority: auth > timeout > network
            let mixed = "dial tcp failed; context deadline exceeded; HTTP/2 401 \(secret)"
            precondition(ProviderError.classifyFailure(provider: p, rawDetail: mixed).kind == .authRequired)
            let toNet = "connection refused; request timeout \(secret)"
            precondition(ProviderError.classifyFailure(provider: p, rawDetail: toNet).kind == .timeout)
            // Config variable & login hint metadata invariants (2.3)
            precondition(!p.loginHint.isEmpty && p.loginHint.contains("login"))
            if p == .codex { precondition(p.configVariable == "CODEX_HOME") }
            if p == .claudeCode { precondition(p.configVariable == "CLAUDE_CONFIG_DIR") }
            if p == .antigravity { precondition(p.configVariable == nil && p.loginHint == "agy login") }
        }

        forAll("2.4 QuotaWindow/Formatter numerical & epoch extremes never crash", trials: 300, rng: &rng) { r in
            let vals: [Double] = [.nan, .infinity, -.infinity, -0.0, -1e9, 0.0, 0.5, 0.999, 1.0, 1e9, Double(r.int(-500...500)) / 100.0]
            let f = r.pick(vals)
            let clamped = QuotaWindow.clampFraction(f)
            precondition(clamped.isFinite && clamped >= 0 && clamped <= 1)
            let ep = r.pick([nil, .nan, .infinity, -.infinity, 0, 86_400, 86_401, 1797304080, 4_102_444_799, 4_102_444_800, 1e15])
            let st = QuotaWindow.resetState(epoch: ep, remainingFraction: clamped)
            let cd = QuotaFormatter.formatShortCountdown(for: st, now: Date(timeIntervalSince1970: 1797304080))
            precondition(!cd.isEmpty)
        }
    }

    // MARK: - Module 3: ClaudeCodeProvider (Bugs 3.1-3.10 + C6 + C7 + CE-3 + CE-12 + 3.4A)
    static func propClaude(_ rng: inout RNG) {
        let now = QuotaWindow.parseISO8601("2026-12-14T19:08:00-08:00")!
        let midnight = QuotaWindow.parseISO8601("2026-12-15T00:00:00-08:00")!

        // 3.1: Progress fields & hyphenated timezones
        forAll("3.1 Claude progress fields & hyphenated timezones", trials: 200, rng: &rng) { r in
            let seps = [" · ", " • ", " | ", " - ", " – "]
            let fillers = ["8m of 5h", "day 5 of 7", "第 5 天 / 共 7 天", "1h 23m elapsed"]
            var suffix = ""
            for _ in 0..<r.int(0...3) { suffix += r.pick(seps) + r.pick(fillers) }
            let tz = r.bool() ? "America/Los_Angeles" : "America/Port-au-Prince"
            let timeStr = tz == "America/Los_Angeles" ? "Dec 15 at 12am" : "Dec 15 at 3am"
            let tail = r.bool() ? r.pick([" · extra", " | tail", ""]) : ""
            let line = "Current session: \(r.int(0...100))% used\(suffix)\(r.pick(seps))resets \(timeStr) (\(tz))\(tail)"
            let parsed = ClaudeCodeProvider.parseUsageText(line, now: now)
            precondition(parsed.windows.count == 1 && parsed.windows[0].resetState == .scheduled(midnight), "failed: \(line) -> \(parsed)")
        }

        // 3.2, 3.3, 3.4, C6: ModelCallDetected dominance over NDJSON, arrays, schema drift, invalid UTF-8 & trailing {}
        forAll("3.2-3.4+C6 Claude ModelCallDetected dominates NDJSON, arrays, corrupt UTF-8 & schema drift", trials: 250, rng: &rng) { r in
            let signals = [
                #"{"num_turns":1,"result":{}}"#,
                #"{"num_turns":"2","result":[]}"#,
                #"{"total_cost_usd":0.001,"is_error":"weird"}"#,
                #"{"total_cost_usd":"0.05"}"#,
                #"{"local_command":"compact","result":"ok"}"#
            ]
            let sig = r.pick(signals)
            let mode = r.int(0...2)
            var data = Data()
            if mode == 0 { // NDJSON with random noise + invalid UTF-8 bytes before & after
                for _ in 0..<r.int(0...3) { data.append(Data(#"{"type":"status"}"#.utf8)); data.append(0x0A) }
                if r.bool() { data.append(Data([0xFF, 0xFE, 0x80, 0x0A])) }
                data.append(Data(sig.utf8)); data.append(0x0A)
                for _ in 0..<r.int(0...3) { data.append(Data(#"{"debug":"done"}"#.utf8)); data.append(0x0A) }
                if r.bool() { data.append(Data([0xFE, 0xFF, 0x0A])) }
            } else if mode == 1 { // JSON array
                data = Data("[\n\(sig),\n{\"num_turns\":0,\"result\":\"Current session: 1% used\"}\n]".utf8)
            } else { // Pretty-printed multiline with log prefix
                data = Data("WARN: startup\n{\n  \"num_turns\": 1,\n  \"result\": {}\n}\n".utf8)
            }
            do {
                _ = try ClaudeCodeProvider.parseUsageCommandOutput(stdout: data, stderr: Data(), exitCode: 0, now: now)
                preconditionFailure("missed model call for mode=\(mode)")
            } catch is ClaudeCodeProvider.ModelCallDetected {
                // expected
            } catch {
                preconditionFailure("wrong error instead of ModelCallDetected: \(error)")
            }
        }

        // 3.5: Overage affirmative-only & cutoff before "contributing to your usage"
        forAll("3.5 Claude usingOverage zero false positives", trials: 150, rng: &rng) { r in
            let negs = ["Not using your overages", "You're not using your overages.", "Using your overages is disabled",
                        "Never using your overages", "What's contributing to your usage\nUsing your overages"]
            let neg = ClaudeCodeProvider.parseUsageText("Current session: 5% used\n" + r.pick(negs), now: now)
            precondition(!neg.usingOverage, "false positive overage")
            let aff = r.pick(["Using your overages", "You're using your overages.", "You are currently using your overages!", "now using your overages"])
            let pos = ClaudeCodeProvider.parseUsageText("Current session: 5% used\n  \(aff)  \nWhat's contributing to your usage", now: now)
            precondition(pos.usingOverage, "missed affirmative overage: \(aff)")
        }

        // 3.6, 3.10, CE-3, CE-12: Reset date validity, unknown TZ, bogus month, DST spring-forward & fall-back
        forAll("3.6+3.10+CE3+CE12 Claude parseResetText TZ, month, DST & 35d bound", trials: 200, rng: &rng) { r in
            // Unknown timezone -> nil
            precondition(ClaudeCodeProvider.parseResetText("Dec 15 at 12am (Mars/\(r.asciiWord(4...10)))", now: now) == nil)
            // Bogus month prefix -> nil
            let bogusMonth = r.pick(["Jan", "Feb", "Mar", "Apr", "Jun", "Dec"]) + r.asciiWord(2...5)
            precondition(ClaudeCodeProvider.parseResetText("\(bogusMonth) 15 at 8pm (UTC)", now: now) == nil, "accepted bogus month \(bogusMonth)")
            // Invalid calendar dates -> nil
            precondition(ClaudeCodeProvider.parseResetText(r.pick(["Feb 30 at 1pm (UTC)", "Apr 31 at 1pm (UTC)", "Feb 29, 2026 at 1pm (UTC)"]), now: now) == nil)
            // DST spring-forward gap -> nil
            let mar8 = QuotaWindow.parseISO8601("2026-03-08T09:00:00Z")!
            precondition(ClaudeCodeProvider.parseResetText("Mar 8 at 2:30am (America/Los_Angeles)", now: mar8) == nil)
            // DST fall-back repeated hour: 01:45 PDT -> "1:30am" must pick 01:30 PST (0.75h ahead), NOT tomorrow (24.75h)!
            let fallNow = QuotaWindow.parseISO8601("2026-11-01T08:45:00Z")!
            let fallHit = ClaudeCodeProvider.parseResetText("1:30am (America/Los_Angeles)", now: fallNow)
            precondition(fallHit != nil && abs(fallHit!.timeIntervalSince(fallNow) - 2700) < 1, "DST fall-back wrong: \(String(describing: fallHit))")
            // Valid undated date near now satisfies |d - now| <= 35d
            let day = r.int(1...28)
            if let d = ClaudeCodeProvider.parseResetText("Dec \(day) at \(r.int(1...12)):\(String(format: "%02d", r.int(0...59)))\(r.bool() ? "am" : "pm") (UTC)", now: now) {
                precondition(abs(d.timeIntervalSince(now)) <= ClaudeCodeProvider.maxUndatedResetDistance)
            }
        }

        // 3.7, 3.4A, 3.8, C7: Exit-0 error classification & non-ASCII/long scope deduplication
        forAll("3.7+3.8+C7 Claude exit-0 errors & non-ASCII/long scopes", trials: 150, rng: &rng) { r in
            // Timeout on exit 0 with no usage data stays .timeout
            do {
                _ = try ClaudeCodeProvider.parseUsageCommandOutput(stdout: Data(#"{"result":"Request timed out"}"#.utf8), stderr: Data(), exitCode: 0, now: now)
                preconditionFailure("should fail")
            } catch let e as ProviderError { precondition(e.kind == .timeout, "expected timeout got \(e.kind)") } catch { preconditionFailure() }
            // Trailing unrelated {} does not hide valid usage line
            let trail = Data("{\"result\":\"Current session: 10% used\"}\n{\"debug\":\"done\"}\n".utf8)
            let snap = try! ClaudeCodeProvider.parseUsageCommandOutput(stdout: trail, stderr: Data(), exitCode: 0, now: now)
            precondition(snap.groups[0].windows[0].remainingPercent == 90)
            // Non-ASCII and shared-prefix scopes stay distinct and never drop
            let pfx = String(repeating: "X", count: r.int(16...30))
            let text = """
            Current week (中文模型\(r.int(1...9))): 10% used
            Current week (5小时): 20% used
            Current week (5分钟): 30% used
            Current week (\(pfx) A): 40% used
            Current week (\(pfx) B): 50% used
            """
            let wins = ClaudeCodeProvider.parseUsageText(text, now: now).windows
            precondition(wins.count == 5 && wins.allSatisfy { $0.caption.count <= 16 }, "scope drop/collision: \(wins)")
        }
    }

    // MARK: - Module 4: CodexProvider (Bugs 4.1-4.2 + C9)
    static func propCodex(_ rng: inout RNG) {
        forAll("4.1-4.2+C9 Codex empty slots, strict weak order, period & RPC safety", trials: 250, rng: &rng) { r in
            let nEmpty = r.int(0...8), nValid = r.int(1...24)
            var dict = [String: CodexRateLimitSnapshotDTO]()
            for i in 0..<nEmpty { dict["aaa-empty-\(i)"] = CodexRateLimitSnapshotDTO(limitId: nil, limitName: nil, primary: nil, secondary: nil) }
            let hasCodex = r.bool()
            if hasCodex {
                dict["codex"] = CodexRateLimitSnapshotDTO(limitId: "codex", limitName: nil,
                    primary: CodexRateLimitWindowDTO(usedPercent: Double(r.int(-10...120)), windowDurationMins: r.int(1...20000), resetsAt: nil),
                    secondary: nil)
            }
            for i in 0..<(hasCodex ? max(0, nValid - 1) : nValid) {
                let u: Double = r.int(0...9) == 0 ? .nan : Double(r.int(-5...110))
                dict["limit-\(String(format: "%02d", i))"] = CodexRateLimitSnapshotDTO(
                    limitId: nil, limitName: "Pool \(i)",
                    primary: CodexRateLimitWindowDTO(usedPercent: u, windowDurationMins: r.int(-10...20000), resetsAt: nil),
                    secondary: nil)
            }
            let snap = try! CodexProvider.parseRateLimitsResult(CodexRateLimitsResult(rateLimits: nil, rateLimitsByLimitId: dict))
            precondition(snap.groups.count == min(nValid, 16), "count mismatch: \(snap.groups.count) vs \(min(nValid, 16))")
            precondition(snap.groups.allSatisfy { !$0.windows.isEmpty })
            if hasCodex { precondition(snap.groups[0].shortTitle == "Codex") }
            // Period invariants
            let m = r.int(-50...30000)
            let p = CodexProvider.period(minutes: m, fallback: .hours(5))
            if m <= 0 { precondition(p == .hours(5)) } else { precondition(p != .unknown) }
            // CFBoolean & notification safety
            precondition(try! CodexProvider.parseJSONRPCLine(Data(#"{"jsonrpc":"2.0","id":true,"result":{}}"#.utf8)) == nil)
            precondition(try! CodexProvider.parseJSONRPCLine(Data(#"{"jsonrpc":"2.0","id":1,"method":"notify"}"#.utf8)) == nil)
        }
    }

    // MARK: - Module 5: AntigravityProvider (Bugs 5.1-5.5 + C4 + C5 + 4.3B)
    static func propAntigravity(_ rng: inout RNG) {
        forAll("5.1-5.5+C4+C5+4.3B Antigravity metadata, groups, sorting, errors & byte-level extraction", trials: 200, rng: &rng) { r in
            // 5.1 + 5.2 + 5.3: Extra metadata, mixed groups, empty buckets, whitespace/case windows
            let nGem = r.int(1...20), nEmpty = r.int(0...5)
            var gObjs = [String]()
            for i in 0..<nEmpty { gObjs.append(#"{"name":"Gemini Empty \#(i)","buckets":[]}"#) }
            gObjs.append(#"{"name":"Claude / Gemini","buckets":[{"id":"x","window":"5h","remaining_fraction":0.5}]}"#)
            gObjs.append(#"{"name":"GPT-5 Gemini","buckets":[{"id":"y","window":"5h","remaining_fraction":0.5}]}"#)
            for i in 0..<nGem {
                let ws = r.pick([" ", "\\t", "  "])
                gObjs.append(#"{"name":"Gemini \#(i)","buckets":[{"id":"w","window":"\#(ws)WEEKLY\#(ws)","remaining_fraction":0.8},{"id":"d","window":"\#(ws)1D\#(ws)","remaining_fraction":0.6},{"id":"h","window":"\#(ws)5H\#(ws)","remaining_fraction":0.9},{"id":"n","name":"每周","remaining_fraction":0.4}]}"#)
            }
            let payload = #"{"tier":{"nested":true},"plan":123,"status":"SUCCESS","command":{"data":{"groups":[\#(gObjs.joined(separator: ","))]}}}"#
            let snap = try! AntigravityProvider.parseUsageOutput(payload)
            precondition(snap.groups.count == min(nGem, 16))
            precondition(snap.groups[0].windows.map(\.period) == [.hours(5), .days(1), .days(7), .unknown], "sort/period mismatch: \(snap.groups[0].windows)")

            // C4 + C5: Combining mark after quote + unclosed '{' prefix + trailing '}' suffix + "message" error
            let prefix = "I1214 log \"stray { unclosed\n{\"status\":\"starting\"}\n"
            let suffix = "\nI1214 finished }\n"
            let c4Payload = #"{"status":"SUCCESS","command":{"data":{"groups":[{"name":"Gemini \u0301","buckets":[{"id":"a","window":"daily","remaining_fraction":0.5}]}]}}}"#
            let extracted = AntigravityProvider.extractLastJSONObject(from: prefix + c4Payload + suffix)
            precondition(extracted == c4Payload, "C4/C5 extraction failed: \(String(describing: extracted))")
            let msgOnly = AntigravityProvider.extractLastJSONObject(from: "log {\n{\"message\":\"Unauthorized\"}\n")
            precondition(msgOnly == #"{"message":"Unauthorized"}"#, "missed message-only JSON")

            // 5.4 + 4.3B: Higher-priority auth root cause beats later lower-priority network & generic Error lines
            let noise = String(repeating: "I1206 starting component\n", count: 12)
            let verbose = noise + "HTTP/2 401 Unauthorized\nNotice: offline mode\nError: exit status 1\nRun 'agy usage --help'\n"
            let detail = AntigravityProvider.extractMeaningfulErrorDetail(from: verbose)
            precondition(ProviderError.classifyFailure(provider: .antigravity, rawDetail: detail).kind == .authRequired, "priority inverted: \(detail)")
        }
    }

    // MARK: - Module 6: CLIEnvironment & BoundedDataBuffer (Bugs 6.1-6.5 + C1 + C8)
    static func propCLIEnvAndBuffer(_ rng: inout RNG) {
        forAll("6.5+C1 CLIEnvironment.systemProxyEnvironment rejects newline injection, CFBoolean ports & invalid hosts", trials: 250, rng: &rng) { r in
            // Newline injection rejected
            let nl = CLIEnvironment.systemProxyEnvironment(from: ["HTTPEnable": 1, "HTTPProxy": "127.0.0.1\n", "HTTPPort": 8080,
                                                                  "HTTPSEnable": 1, "HTTPSProxy": "::1\n", "HTTPSPort": 8080])
            precondition(nl.isEmpty, "newline injection leaked: \(nl)")
            // CFBoolean port rejected
            let boolPort = CLIEnvironment.systemProxyEnvironment(from: ["HTTPEnable": true, "HTTPProxy": "127.0.0.1", "HTTPPort": true])
            precondition(boolPort.isEmpty, "CFBoolean port accepted: \(boolPort)")
            // Invalid host / bogus IPv6 rejected; valid IPv4-mapped IPv6 accepted
            for badHost in ["..", ".", "---", "-a.com", "a-.com", ":::", "1::2::3", "a:b", "host name"] {
                let res = CLIEnvironment.systemProxyEnvironment(from: ["HTTPEnable": 1, "HTTPProxy": badHost, "HTTPPort": r.int(1...65535)])
                precondition(res.isEmpty, "accepted bad host \(badHost): \(res)")
            }
            let mapped = CLIEnvironment.systemProxyEnvironment(from: ["HTTPEnable": 1, "HTTPProxy": "::ffff:127.0.0.1", "HTTPPort": 8080,
                                                                      "ExceptionsList": ["example.com\n", "*.local"]])
            precondition(mapped["HTTP_PROXY"] == "http://[::ffff:127.0.0.1]:8080")
            precondition(!(mapped["NO_PROXY"] ?? "").contains("\n") && (mapped["NO_PROXY"] ?? "").contains(".local"))
        }

        // C8: Multi-hop symlink via /tmp MUST be rejected when allowTempForTesting=false
        let fm = FileManager.default
        let base = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("aq-prop-\(UUID().uuidString)")
        try? fm.createDirectory(at: base, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: base) }
        let hop2 = base.appendingPathComponent("hop2")
        try? fm.createSymbolicLink(atPath: hop2.path, withDestinationPath: "/usr/bin")
        precondition(CLIEnvironment.safeCanonicalDirectory(hop2.path, allowTempForTesting: false) == nil, "temp symlink allowed")
        precondition(CLIEnvironment.safeCanonicalDirectory("/usr/bin/../bin", allowTempForTesting: false) == nil, ".. traversal allowed")
        precondition(CLIEnvironment.safeCanonicalDirectory("/usr/bin\0/tmp", allowTempForTesting: false) == nil, "NUL byte allowed")

        // 6.4: BoundedDataBuffer exact cap & truncated token drop
        forAll("6.4 BoundedDataBuffer exact cap, empty slice & UTF-8 truncation", trials: 250, rng: &rng) { r in
            let cap = r.int(1...128)
            let buf = BoundedDataBuffer(maxBytes: cap)
            precondition(!buf.append([][...]))
            var total = 0
            for _ in 0..<r.int(1...10) {
                let len = r.int(0...40)
                let chunk = (0..<len).map { _ -> UInt8 in r.pick([0x61, 0x62, 0x20, 0x0A, 0xE4, 0xB8, 0xAD]) }
                total += len
                _ = buf.append(chunk[...])
            }
            let snap = buf.snapshot()
            precondition(snap.data.count == min(total, cap), "cap mismatch")
            precondition(snap.exceeded == (total > cap), "exceeded mismatch")
            let text = buf.safeUTF8Text()
            if snap.exceeded && !snap.data.contains(where: { $0 == 0x20 || $0 == 0x0A }) {
                precondition(text.isEmpty, "truncated single token not dropped")
            }
        }
    }
}
