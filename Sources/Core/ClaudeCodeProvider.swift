import Foundation
import Darwin
import os

actor ClaudeCodeProvider: UsageProvider {
    nonisolated let id: ProviderID = .claudeCode
    static let usageArguments = ["-p", "/usage", "--output-format", "json", "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config", "--tools", ""]
    static let authStatusArguments = ["auth", "status", "--json"], quietEnvironment = ["DISABLE_ERROR_REPORTING": "1", "DISABLE_AUTOUPDATER": "1"]
    static let maxUsageOutputBytes = 262_144, maxAuthOutputBytes = 65_536, maxUsageLineLength = 512, maxUndatedResetDistance: TimeInterval = 35 * 86_400, loginExpiryWarningWindow: TimeInterval = 3 * 24 * 3600

    struct ModelCallDetected: Error, Equatable {}
    struct ParsedUsageText: Equatable { var windows: [QuotaWindow]; var usingOverage: Bool }

    private struct TZSpan { let tz: TimeZone, start: Double, end: Double, transition: Double, offBefore: Int64, offAfter: Int64, multi: Bool }
    private static let tzCache = OSAllocatedUnfairLock(initialState: [(key: [UInt8], span: TZSpan?)]())
    private var pausedAfterModelCall = false

    func fetch() async throws -> ProviderSnapshot {
        guard !pausedAfterModelCall else { throw Self.modelCallPausedError() }
        guard let resolved = Self.resolveExecutable() else { throw ProviderError(provider: id, kind: .cliNotFound) }
        let env = try CLIEnvironment.providerEnvironment(id, extraSafePathDirs: resolved.extraSafePathDirs).merging(Self.quietEnvironment) { _, q in q }
        let cwd = Self.preparedWorkingDirectory() ?? "/", deadline = UptimeClock.now() + QueryBudget.claude + QueryBudget.auth
        let usage: ProcessResult
        do { usage = try await ProcessRunner.runOneShot(executablePath: resolved.executablePath, arguments: Self.usageArguments, environment: env, timeoutSeconds: QueryBudget.claude, maxStdoutBytes: Self.maxUsageOutputBytes, currentDirectoryPath: cwd) }
        catch let err as ProcessRunnerError { throw ProviderError.from(err, provider: .claudeCode) }
        do { return try Self.parseUsageCommandOutput(stdout: usage.stdout, stderr: usage.stderr, exitCode: usage.exitCode, stderrTruncated: usage.stderrTruncated) }
        catch is ModelCallDetected { pausedAfterModelCall = true; throw Self.modelCallPausedError() }
        catch let error as ProviderError where error.kind == .processFailed {
            let rem = deadline - UptimeClock.now()
            guard rem > 0, !Task.isCancelled, let res = try? await ProcessRunner.runOneShot(executablePath: resolved.executablePath, arguments: Self.authStatusArguments, environment: env, timeoutSeconds: min(rem, QueryBudget.auth), maxStdoutBytes: Self.maxAuthOutputBytes, currentDirectoryPath: cwd),
                  Self.decodeLastJSON(from: res.stdout, accept: { $0["loggedIn"]?.bool != nil })?["loggedIn"]?.bool == false else { throw error }
            throw ProviderError(provider: .claudeCode, kind: .authRequired)
        }
    }

    static func addingNodeForLegacyInstall(_ r: ResolvedExecutable) -> ResolvedExecutable {
        guard CLIEnvironment.legacyFallbackPaths.contains(where: { r.executablePath.hasPrefix(URL(fileURLWithPath: $0).resolvingSymlinksInPath().path + "/") }), let node = CLIEnvironment.findExecutableResolved(named: "node") else { return r }
        return ResolvedExecutable(executablePath: r.executablePath, extraSafePathDirs: r.extraSafePathDirs + node.extraSafePathDirs.filter { !r.extraSafePathDirs.contains($0) })
    }
    private static func resolveExecutable() -> ResolvedExecutable? {
        guard let r = CLIEnvironment.resolveProviderExecutable(named: ProviderID.claudeCode.cliName) else { return nil }
        #if QUOTA_FIXTURES
        return r
        #else
        return addingNodeForLegacyInstall(r)
        #endif
    }
    static func modelCallPausedError() -> ProviderError { ProviderError(provider: .claudeCode, kind: .paused) }
    static func preparedWorkingDirectory() -> String? {
        let path = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true).appendingPathComponent(AgentQuotaIdentity.claudeDirectory, isDirectory: true).path
        if mkdir(path, 0o700) != 0 && errno != EEXIST { return nil }
        var st = stat(); return lstat(path, &st) == 0 && (st.st_mode & S_IFMT) == S_IFDIR && st.st_uid == getuid() && (st.st_mode & 0o077) == 0 ? path : nil
    }

    private static func isModelCall(_ o: JSONValue) -> Bool {
        func pos(_ k: String) -> Bool { (o[k]?.double ?? o[k]?.string.flatMap { Double($0.trimmingCharacters(in: .whitespaces)) }) ?? 0 > 0 }
        return pos("num_turns") || pos("total_cost_usd") || (o["local_command"]?.string.map { $0 != "usage" } ?? false)
    }

    static func parseUsageCommandOutput(stdout: Data, stderr: Data, exitCode: Int32, now: Date = Date(), stderrTruncated: Bool = false) throws -> ProviderSnapshot {
        let obj = decodeLastJSON(from: stdout, accept: { isModelCall($0) || $0["is_error"]?.bool != nil || $0["result"]?.string != nil || $0["credential_expires_at"]?.string != nil }, prioritizing: isModelCall)
        if let obj, isModelCall(obj) { throw ModelCallDetected() }
        var text = obj?["result"]?.string ?? ""
        let isErr = obj?["is_error"]?.bool == true, loginExp = obj?["credential_expires_at"]?.string.flatMap(QuotaWindow.parseISO8601), loginEnded = loginExp.map { now >= $0 } ?? false
        if exitCode == 0, obj != nil, !isErr, !loginEnded { let p = parseUsageText(text, now: now); if !p.windows.isEmpty { return ProviderSnapshot(groups: [QuotaGroup(shortTitle: "Claude", windows: p.windows)], usingOverage: p.usingOverage) } }
        let (hasPct, mentionsLogin) = text.withUTF8 { b in (hasUsedPercent(b), asciiFindCI(b, "/login") != nil || asciiFindCI(b, "auth login") != nil) }
        let noData = exitCode == 0 && obj != nil && !isErr && !hasPct, inExp = loginExp.map { now >= $0.addingTimeInterval(-loginExpiryWarningWindow) } ?? false
        if loginEnded || (noData && (mentionsLogin || inExp)) { throw ProviderError(provider: .claudeCode, kind: .authRequired) }
        if exitCode == 0, obj != nil, !isErr {
            if noData { let k = ProviderError.classifyFailure(provider: .claudeCode, rawDetail: text).kind; throw ProviderError(provider: .claudeCode, kind: (k == .authRequired || k == .timeout) ? k : .networkFailure) }
            throw ProviderError(provider: .claudeCode, kind: .invalidResponse)
        }
        let sn = text.trimmingCharacters(in: .whitespacesAndNewlines)
        var detail = sn.isEmpty ? BoundedDataBuffer.safeUTF8Text(from: stderr, truncated: stderrTruncated) : sn
        if detail.isEmpty && obj == nil { detail = String(decoding: stdout, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines) }
        throw ProviderError.classifyFailure(provider: .claudeCode, rawDetail: detail)
    }

    static func parseUsageText(_ raw: String, now: Date = Date()) -> ParsedUsageText {
        var norm = normalizeSpaces(raw)
        return norm.withUTF8 { b in
            let n = b.count; var windows = [QuotaWindow](), overage = false, seenMask: UInt8 = 0, seenOther = [String](), i = 0
            while i < n {
                var j = i; while j < n && b[j] != 10 && b[j] != 13 { j += 1 }
                var a = i, z = j; while a < z && (b[a] == 32 || b[a] == 9) { a += 1 }; while z > a && (b[z - 1] == 32 || b[z - 1] == 9) { z -= 1 }
                i = j + 1; guard a < z else { continue }
                let line = UnsafeBufferPointer(start: b.baseAddress! + a, count: z - a)
                if line.count >= 26 && asciiFindCI(line, "contributing to your usage") != nil { break }
                guard line.count <= maxUsageLineLength * 3 else { continue }
                if (19...40).contains(line.count) && isOverageStatus(line) { overage = true; continue }
                guard let (colon, pct, restStart) = splitUsageLine(line), let (bit, slug, period, cap) = windowKind(UnsafeBufferPointer(start: line.baseAddress!, count: colon)) else { continue }
                if bit != 0 { if (seenMask & bit) != 0 { continue }; seenMask |= bit } else { if seenOther.contains(slug) { continue }; seenOther.append(slug) }
                let rem = QuotaWindow.clampFraction((100 - min(max(pct, 0), 100)) / 100)
                let rs: QuotaResetState = resetsText(in: UnsafeBufferPointer(start: line.baseAddress! + restStart, count: line.count - restStart)).map { parseResetBytes($0, now: now).flatMap { Sanitizer.isValidEpoch($0.timeIntervalSince1970) ? .scheduled($0) : nil } ?? .unknown } ?? QuotaWindow.resetState(epoch: nil, remainingFraction: rem)
                windows.append(QuotaWindow(period: period, caption: cap, remainingFraction: rem, resetState: rs))
            }
            return ParsedUsageText(windows: windows, usingOverage: overage)
        }
    }

    private static func isOverageStatus(_ b: UnsafeBufferPointer<UInt8>) -> Bool {
        var s = 0, e = b.count; if e > 0 && (b[e - 1] == 46 || b[e - 1] == 33) { e -= 1 }
        if asciiHasPrefixCI(b, at: s, "you're ") { s += 7 } else if asciiHasPrefixCI(b, at: s, "you\u{2019}re ") { s += 9 } else if asciiHasPrefixCI(b, at: s, "you are ") { s += 8 }
        if asciiHasPrefixCI(b, at: s, "now ") { s += 4 } else if asciiHasPrefixCI(b, at: s, "currently ") { s += 10 }
        return e - s == 19 && asciiHasPrefixCI(b, at: s, "using your overages")
    }

    private static func splitUsageLine(_ b: UnsafeBufferPointer<UInt8>) -> (Int, Double, Int)? {
        let n = b.count; var colon = -1; for k in 0..<min(n, 241) where b[k] == 58 { colon = k; break }; guard colon > 0 else { return nil }
        if colon > 80 && String(decoding: UnsafeBufferPointer(start: b.baseAddress!, count: colon), as: UTF8.self).count > 80 { return nil }
        var p = colon + 1; while p < n && (b[p] == 32 || b[p] == 9) { p += 1 }
        var iv = 0, id = 0; while p < n && isASCIIDigit(b[p]) { iv = iv * 10 + Int(b[p] - 48); id += 1; p += 1 }; guard (1...3).contains(id) else { return nil }
        var pct = Double(iv)
        if p < n && b[p] == 46 { p += 1; var fd = 0, sc = 0.1; while p < n && isASCIIDigit(b[p]) { pct += Double(b[p] - 48) * sc; sc *= 0.1; fd += 1; p += 1 }; guard (1...4).contains(fd) else { return nil } }
        while p < n && (b[p] == 32 || b[p] == 9) { p += 1 }; guard p < n && b[p] == 37 else { return nil }; p += 1
        while p < n && (b[p] == 32 || b[p] == 9) { p += 1 }
        guard p + 4 <= n && asciiHasPrefixCI(b, at: p, "used") && (p + 4 == n || !isASCIIWord(b[p + 4])) else { return nil }; return (colon, pct, p + 4)
    }

    private static func windowKind(_ raw: UnsafeBufferPointer<UInt8>) -> (UInt8, String, QuotaPeriod, String)? {
        let tr = asciiTrim(raw, spacesOnly: true), title = UnsafeBufferPointer(start: raw.baseAddress! + tr.lowerBound, count: tr.count)
        if asciiFindCI(title, "session") != nil { return (1, "", .hours(5), "") }
        guard asciiFindCI(title, "week") != nil else { return nil }
        var open = -1, close = -1; for k in 0..<title.count { if title[k] == 40 && open < 0 { open = k } else if title[k] == 41 { close = k } }
        guard open >= 0 && open < close else { return (2, "", .days(7), "") }
        let sr = asciiTrim(UnsafeBufferPointer(start: title.baseAddress! + open + 1, count: close - open - 1), spacesOnly: true); guard !sr.isEmpty else { return (2, "", .days(7), "") }
        let sc = UnsafeBufferPointer(start: title.baseAddress! + open + 1 + sr.lowerBound, count: sr.count)
        if asciiFindCI(sc, "all models") != nil { return (2, "", .days(7), "") }; if asciiFindCI(sc, "sonnet") != nil { return (4, "", .days(7), "Sonnet") }; if asciiFindCI(sc, "opus") != nil { return (8, "", .days(7), "Opus") }
        let s = String(decoding: sc, as: UTF8.self), name = Sanitizer.sanitizeText(s, maxLength: 16), slug = String(Sanitizer.sanitizeText(s, maxLength: 64).lowercased().unicodeScalars.filter { CharacterSet.alphanumerics.contains($0) })
        return !name.isEmpty && !slug.isEmpty ? (0, slug, .days(7), name) : nil
    }

    private static func resetsText(in b: UnsafeBufferPointer<UInt8>) -> UnsafeBufferPointer<UInt8>? {
        let n = b.count; var i = 0, boundary = true
        while i < n {
            if boundary {
                var p = i; while p < n && (b[p] == 32 || b[p] == 9) { p += 1 }
                if p + 7 <= n && asciiHasPrefixCI(b, at: p, "resets") && (b[p + 6] == 32 || b[p + 6] == 9) {
                    var vs = p + 7; while vs < n && (b[vs] == 32 || b[vs] == 9) { vs += 1 }; var ve = vs
                    while ve < n && b[ve] != 124 && !(b[ve] == 0xC2 && ve + 1 < n && b[ve + 1] == 0xB7) && !(b[ve] == 0xE2 && ve + 2 < n && b[ve + 1] == 0x80 && b[ve + 2] == 0xA2) { ve += 1 }
                    while ve > vs && (b[ve - 1] == 32 || b[ve - 1] == 9) { ve -= 1 }; return vs < ve ? UnsafeBufferPointer(start: b.baseAddress! + vs, count: ve - vs) : nil
                }
            }
            let c = b[i]
            if c == 45 || c == 124 { boundary = true; i += 1 } else if c == 0xC2 && i + 1 < n && b[i + 1] == 0xB7 { boundary = true; i += 2 } else if c == 0xE2 && i + 2 < n && b[i + 1] == 0x80 && (b[i + 2] == 0xA2 || b[i + 2] == 0x93) { boundary = true; i += 3 } else { boundary = false; i += 1 }
        }; return nil
    }

    private static func parseMonth(_ b: UnsafeBufferPointer<UInt8>, _ s: Int, _ e: Int) -> Int? {
        var end = e; if end - s > 1 && b[end - 1] == 46 { end -= 1 }; let len = end - s; guard (3...9).contains(len) else { return nil }
        @inline(__always) func eq(_ l: StaticString) -> Bool { l.utf8CodeUnitCount == len && asciiHasPrefixCI(b, at: s, l) }
        switch asciiLower(b[s]) {
        case 106: return eq("jan") || eq("january") ? 1 : (eq("jun") || eq("june") ? 6 : (eq("jul") || eq("july") ? 7 : nil))
        case 102: return eq("feb") || eq("february") ? 2 : nil; case 109: return eq("mar") || eq("march") ? 3 : (eq("may") ? 5 : nil)
        case 97: return eq("apr") || eq("april") ? 4 : (eq("aug") || eq("august") ? 8 : nil); case 115: return eq("sep") || eq("sept") || eq("september") ? 9 : nil
        case 111: return eq("oct") || eq("october") ? 10 : nil; case 110: return eq("nov") || eq("november") ? 11 : nil; case 100: return eq("dec") || eq("december") ? 12 : nil
        default: return nil
        }
    }

    private static func lookupSpan(_ tzBytes: UnsafeBufferPointer<UInt8>?, nowSec: Double) -> TZSpan? {
        let len = tzBytes?.count ?? 0, addr = tzBytes?.baseAddress.map { UInt(bitPattern: $0) } ?? 0
        return tzCache.withLock { cache in
            var idx = -1; let ptr = UnsafeRawPointer(bitPattern: addr)
            for k in 0..<cache.count where cache[k].key.count == len && (len == 0 || memcmp(cache[k].key, ptr!, len) == 0) {
                idx = k; guard let sp = cache[k].span else { return nil }
                if nowSec >= sp.start + 36 * 86_400 && nowSec <= sp.end - 36 * 86_400 { return sp }; break
            }
            let rawKey: [UInt8] = len > 0 ? Array(UnsafeBufferPointer(start: ptr!.assumingMemoryBound(to: UInt8.self), count: len)) : []
            let zone: TimeZone? = len > 0 ? { let s = String(decoding: rawKey, as: UTF8.self); return TimeZone(identifier: s) ?? TimeZone(abbreviation: s) }() : TimeZone.current
            guard let zone else { if idx < 0 && cache.count < 64 { cache.append((rawKey, nil)) }; return nil }
            let start = nowSec - 80 * 86_400, end = nowSec + 80 * 86_400, t1 = zone.nextDaylightSavingTimeTransition(after: Date(timeIntervalSince1970: start))?.timeIntervalSince1970
            let hasT1 = t1 != nil && t1! <= end, trans = hasT1 ? t1! : Double.infinity, t2 = hasT1 ? zone.nextDaylightSavingTimeTransition(after: Date(timeIntervalSince1970: t1! + 1))?.timeIntervalSince1970 : nil
            let ob = Int64(zone.secondsFromGMT(for: Date(timeIntervalSince1970: start)))
            let sp = TZSpan(tz: zone, start: start, end: end, transition: trans, offBefore: ob, offAfter: hasT1 ? Int64(zone.secondsFromGMT(for: Date(timeIntervalSince1970: trans + 1))) : ob, multi: t2 != nil && t2! <= end)
            if idx >= 0 { cache[idx].span = sp } else if cache.count < 64 { cache.append((rawKey, sp)) }; return sp
        }
    }

    static func parseResetText(_ raw: String, now: Date = Date()) -> Date? { var norm = normalizeSpaces(raw); return norm.withUTF8 { parseResetBytes($0, now: now) } }

    private static func parseResetBytes(_ b: UnsafeBufferPointer<UInt8>, now: Date) -> Date? {
        var s = 0, e = b.count; for k in 0..<e where b[k] == 10 || b[k] == 13 { return nil }
        @inline(__always) func trimR() { while e > s && b[e - 1] == 32 { e -= 1 } }
        while s < e && b[s] == 32 { s += 1 }; trimR(); var tzBytes: UnsafeBufferPointer<UInt8>?
        if e > s && b[e - 1] == 41 {
            var open = e - 2; while open >= s && b[open] != 40 && b[open] != 41 { open -= 1 }; guard open >= s && b[open] == 40 else { return nil }
            var ts = open + 1, te = e - 1; while ts < te && b[ts] == 32 { ts += 1 }; while te > ts && b[te - 1] == 32 { te -= 1 }
            guard ts < te else { return nil }; tzBytes = UnsafeBufferPointer(start: b.baseAddress! + ts, count: te - ts); e = open; trimR()
        }
        let nowSec = now.timeIntervalSince1970; guard let span = lookupSpan(tzBytes, nowSec: nowSec), e - s >= 3 else { return nil }
        if b[e - 1] == 46 { e -= 1 }; guard e > s && asciiLower(b[e - 1]) == 109 else { return nil }; e -= 1; trimR()
        if e > s && b[e - 1] == 46 { e -= 1 }; guard e > s && (asciiLower(b[e - 1]) == 97 || asciiLower(b[e - 1]) == 112) else { return nil }
        let isPM = asciiLower(b[e - 1]) == 112; e -= 1; trimR()
        func readBack() -> (Int, Int)? { var k = e; while k > s && isASCIIDigit(b[k - 1]) { k -= 1 }; guard k < e, let v = asciiUInt(b, k..<e) else { return nil }; let l = e - k; e = k; return (v, l) }
        guard let (v1, l1) = readBack() else { return nil }; let h12: Int, minute: Int
        if e > s && b[e - 1] == 58 { guard l1 == 2 && v1 <= 59 else { return nil }; e -= 1; guard let (h, hl) = readBack(), hl <= 2 else { return nil }; h12 = h; minute = v1 } else { guard l1 <= 2 else { return nil }; h12 = v1; minute = 0 }
        guard (1...12).contains(h12) else { return nil }; let h24 = (h12 % 12) + (isPM ? 12 : 0); trimR(); var pMonth: Int?, pDay: Int?, pYear: Int?
        if e > s {
            if b[e - 1] == 44 { e -= 1 } else if e - s >= 3 && b[e - 3] == 32 && asciiHasPrefixCI(b, at: e - 2, "at") { e -= 3 }
            var t = (0..<0, 0..<0, 0..<0), tc = 0, p = s
            while p < e { while p < e && (b[p] == 32 || b[p] == 44) { p += 1 }; let st = p; while p < e && b[p] != 32 && b[p] != 44 { p += 1 }; if st < p { if tc == 0 { t.0 = st..<p } else if tc == 1 { t.1 = st..<p } else if tc == 2 { t.2 = st..<p }; tc += 1 } }
            guard (tc == 2 || tc == 3), let m = parseMonth(b, t.0.lowerBound, t.0.upperBound), (1...2).contains(t.1.count), let d = asciiUInt(b, t.1), (1...31).contains(d) else { return nil }
            pMonth = m; pDay = d; if tc == 3 { guard t.2.count == 4, let y = asciiUInt(b, t.2), y >= 1 else { return nil }; pYear = y }
        }
        func visit(year: Int, month: Int, day: Int, maxDist: Double? = nil, _ sink: (Double) -> Void) {
            guard let wall = civilToEpoch(year: year, month: month, day: day, hour: h24, minute: minute) else { return }
            if let lim = maxDist, abs(Double(wall - span.offBefore) - nowSec) > lim { return }
            if !span.multi { let c1 = Double(wall - span.offBefore), c2 = Double(wall - span.offAfter); if min(c1, c2) >= span.start && max(c1, c2) <= span.end { if c1 < span.transition { sink(c1) }; if span.transition.isFinite && c2 >= span.transition { sink(c2) }; return } }
            var cal = Calendar(identifier: .gregorian); cal.timeZone = span.tz
            guard let d = cal.date(from: DateComponents(era: 1, year: year, month: month, day: day, hour: h24, minute: minute, second: 0)) else { return }
            func ok(_ dt: Date) -> Bool { let c = cal.dateComponents([.era, .year, .month, .day, .hour, .minute], from: dt); return c.era == 1 && c.year == year && c.month == month && c.day == day && c.hour == h24 && c.minute == minute }
            guard ok(d) else { return }; sink(d.timeIntervalSince1970); let s2 = d.addingTimeInterval(3600); if ok(s2) { sink(s2.timeIntervalSince1970) }
        }
        let nowOff = nowSec < span.transition ? span.offBefore : span.offAfter, today = civilFromEpoch(Int64(floor(nowSec)) + nowOff); var best = Double.nan, bestDist = Double.infinity
        if let m = pMonth, let d = pDay {
            if let y = pYear { visit(year: y, month: m, day: d) { t in let dd = abs(t - nowSec); if dd < bestDist { bestDist = dd; best = t } }; return best.isNaN ? nil : Date(timeIntervalSince1970: best) }
            for y in (today.year - 1)...(today.year + 1) { visit(year: y, month: m, day: d, maxDist: 45 * 86_400) { t in let dd = abs(t - nowSec); if dd < bestDist { bestDist = dd; best = t } } }
            return !best.isNaN && bestDist <= Self.maxUndatedResetDistance ? Date(timeIntervalSince1970: best) : nil
        }
        visit(year: today.year, month: today.month, day: today.day) { t in if t >= nowSec && best.isNaN { best = t } }
        if !best.isNaN { return Date(timeIntervalSince1970: best) }
        let tom = civilFromEpoch(Int64(floor(nowSec)) + nowOff + 86_400); visit(year: tom.year, month: tom.month, day: tom.day) { t in if best.isNaN { best = t } }; return best.isNaN ? nil : Date(timeIntervalSince1970: best)
    }

    private static func hasUsedPercent(_ b: UnsafeBufferPointer<UInt8>) -> Bool {
        for i in 0..<b.count where isASCIIDigit(b[i]) {
            var j = i + 1; while j < b.count && (b[j] == 32 || b[j] == 9) { j += 1 }
            if j < b.count && b[j] == 37 { j += 1; while j < b.count && (b[j] == 32 || b[j] == 9) { j += 1 }; if j + 4 <= b.count && asciiHasPrefixCI(b, at: j, "used") && (j + 4 == b.count || !isASCIIWord(b[j + 4])) { return true } }
        }
        return false
    }
    private static func normalizeSpaces(_ text: String) -> String {
        var s = text
        guard s.withUTF8({ b in for i in 0..<b.count where b[i] >= 0xC0 { if (b[i] == 0xC2 && i + 1 < b.count && b[i + 1] == 0xA0) || (b[i] == 0xE2 && i + 2 < b.count && b[i + 1] == 0x80 && (b[i + 2] == 0xAF || b[i + 2] == 0x89 || b[i + 2] == 0x87)) { return true } }; return false }) else { return text }
        var out = ""; out.reserveCapacity(text.utf8.count); for sc in text.unicodeScalars { let v = sc.value; if v == 0x202F || v == 0x00A0 || v == 0x2009 || v == 0x2007 { out.append(" ") } else { out.unicodeScalars.append(sc) } }; return out
    }
    private static func decodeLastJSON(from data: Data, accept: (JSONValue) -> Bool, prioritizing: ((JSONValue) -> Bool)? = nil) -> JSONValue? {
        var last: JSONValue?
        func take(_ o: JSONValue) -> Bool { guard o.object != nil && accept(o) else { return false }; if prioritizing?(o) ?? true { last = o; return true }; if last == nil { last = o }; return false }
        if let w = JSONValue.parse(data) { if take(w) { return last }; if let a = w.array { for item in a.reversed() where take(item) { return last } }; if last != nil { return last } }
        let b = Array(data); var end = b.count
        while end > 0 {
            var start = end; while start > 0 && b[start - 1] != 10 && b[start - 1] != 13 { start -= 1 }; var s = start, e = end
            while s < e && (b[s] == 32 || b[s] == 9) { s += 1 }; while e > s && (b[e - 1] == 32 || b[e - 1] == 9) { e -= 1 }
            if e - s >= 3 && b[s] == 0xEF && b[s + 1] == 0xBB && b[s + 2] == 0xBF { s += 3 }
            if e > s && b[s] == 123 && b[e - 1] == 125, let o = JSONValue.parse(b, range: s..<e), take(o) { return last }; end = start > 0 ? start - 1 : 0
        }
        if last != nil { return last }
        for (s, e) in scanJSONObjectSpans(b).spans.reversed() { if let o = JSONValue.parse(b, range: s..<e), take(o) { return last } }; return last
    }
}
