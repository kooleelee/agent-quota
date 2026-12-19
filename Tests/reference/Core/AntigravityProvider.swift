import Foundation

struct AntigravityProvider: UsageProvider, Sendable {
    let id: ProviderID = .antigravity, timeoutSeconds = QueryBudget.antigravity

    func fetch() async throws -> ProviderSnapshot {
        guard let resolved = CLIEnvironment.resolveProviderExecutable(named: id.cliName) else { throw ProviderError(provider: .antigravity, kind: .cliNotFound) }
        let res: ProcessResult
        do { res = try await ProcessRunner.runOneShot(executablePath: resolved.executablePath, arguments: ["usage", "--json"], environment: try CLIEnvironment.providerEnvironment(id, extraSafePathDirs: resolved.extraSafePathDirs), timeoutSeconds: timeoutSeconds, currentDirectoryPath: ProcessRunner.neutralWorkingDirectory) }
        catch let err as ProcessRunnerError { throw ProviderError.from(err, provider: .antigravity) }
        guard res.exitCode == 0 else {
            var detail = res.safeStderrText
            if detail.isEmpty { let out = String(decoding: res.stdout, as: UTF8.self); detail = Self.extractLastEnvelope(from: Array(out.utf8)).flatMap { Self.failureDetail($0.0) } ?? out.trimmingCharacters(in: .whitespacesAndNewlines) }
            throw ProviderError.classifyFailure(provider: .antigravity, rawDetail: Self.extractMeaningfulErrorDetail(from: detail))
        }
        guard let rawText = String(data: res.stdout, encoding: .utf8) else { throw ProviderError(provider: .antigravity, kind: .invalidResponse) }
        return try Self.parseUsageOutput(rawText)
    }

    private static func hasPayload(_ v: JSONValue) -> Bool { v["command"]?["data"]?["groups"]?.array != nil || v["status"]?.string != nil || v["error"]?.string != nil || v["message"]?.string != nil }
    private static func failureDetail(_ v: JSONValue) -> String? { for k in ["error", "message", "response"] { if let s = v[k]?.string, !s.isEmpty { return s } }; return nil }

    static func parseUsageOutput(_ rawText: String) throws -> ProviderSnapshot {
        var str = rawText
        let decoded: JSONValue? = str.withUTF8 { b in
            let r = asciiTrim(b); guard !r.isEmpty else { return nil }
            let slice = UnsafeBufferPointer(start: b.baseAddress! + r.lowerBound, count: r.count)
            if let direct = JSONValue.parse(slice), direct.object != nil { return direct }
            return extractLastEnvelope(from: Array(slice))?.0
        }
        guard let decoded else { throw ProviderError(provider: .antigravity, kind: .invalidResponse) }
        if var st = decoded["status"]?.string, st.withUTF8({ b in let r = asciiTrim(b); return !r.isEmpty && !(r.count == 7 && asciiHasPrefixCI(b, at: r.lowerBound, "success")) }) {
            throw ProviderError.classifyFailure(provider: .antigravity, rawDetail: extractMeaningfulErrorDetail(from: failureDetail(decoded) ?? ""))
        }
        guard let rawGroups = decoded["command"]?["data"]?["groups"]?.array, !rawGroups.isEmpty else { throw ProviderError(provider: .antigravity, kind: .invalidResponse) }
        var groups = [QuotaGroup]()
        for g in rawGroups where groups.count < Sanitizer.maxGroupsPerProvider {
            guard let name = g["name"]?.string, isGeminiGroupName(name), let buckets = g["buckets"]?.array, !buckets.isEmpty else { continue }
            var parsed = [(Int, QuotaWindow)](); parsed.reserveCapacity(buckets.count)
            for b in buckets {
                guard let bid = b["id"]?.string, let frac = b["remaining_fraction"]?.double else { continue }
                let win = b["window"]?.string, (ord, p) = windowMeta(win), rem = QuotaWindow.clampFraction(frac)
                parsed.append((ord, QuotaWindow(period: p, caption: p == .unknown ? (win ?? b["name"]?.string ?? bid) : "", remainingFraction: rem, resetState: parseResetTime(b["reset_time"]?.string, remainingFraction: rem))))
            }
            guard !parsed.isEmpty else { continue }; parsed.sort { $0.0 < $1.0 }
            groups.append(QuotaGroup(shortTitle: name, windows: parsed.prefix(Sanitizer.maxWindowsPerGroup).map(\.1)))
        }
        guard !groups.isEmpty else { throw ProviderError(provider: .antigravity, kind: .invalidResponse) }
        return ProviderSnapshot(groups: groups)
    }

    private static func hasKW(_ b: [UInt8], _ s: Int, _ e: Int) -> Bool {
        b.withUnsafeBufferPointer { buf in let sub = UnsafeBufferPointer(start: buf.baseAddress! + s, count: e - s); return asciiFindCI(sub, "\"command\"") != nil || asciiFindCI(sub, "\"status\"") != nil || asciiFindCI(sub, "\"error\"") != nil || asciiFindCI(sub, "\"message\"") != nil }
    }
    private static func extractLastEnvelope(from b: [UInt8]) -> (JSONValue, Range<Int>)? {
        let n = b.count; guard n >= 2 else { return nil }
        func trySlice(_ s: Int, _ e: Int) -> (JSONValue, Range<Int>)? { guard e > s + 1, hasKW(b, s, e), let v = JSONValue.parse(b, range: s..<e), hasPayload(v) else { return nil }; return (v, s..<e) }
        var end = n; while end > 0 && b[end - 1] <= 32 { end -= 1 }
        if end > 0 && b[end - 1] == 125 { var ls = end - 1; while ls > 0 && b[ls - 1] != 10 && b[ls - 1] != 13 { ls -= 1 }; while ls < end && b[ls] <= 32 { ls += 1 }; if ls < end && b[ls] == 123, let hit = trySlice(ls, end) { return hit } }
        let (ranges, depth) = scanJSONObjectSpans(b)
        if depth == 0 { for (s, e) in ranges.reversed() { if let hit = trySlice(s, e) { return hit } } }
        let maxBudget = 4 * 1024 * 1024; var attempts = 0, decodedBytes = 0, closeScan = n - 1, closeTries = 0
        while closeScan >= 0 && closeTries < 16 && attempts < 512 && decodedBytes <= maxBudget {
            if b[closeScan] != 125 { closeScan -= 1; continue }
            closeTries += 1; var openScan = closeScan - 1
            while openScan >= 0 && attempts < 512 && decodedBytes <= maxBudget {
                if b[openScan] == 123 { attempts += 1; if hasKW(b, openScan, closeScan + 1) { decodedBytes += closeScan + 1 - openScan; if decodedBytes > maxBudget { break }; if let hit = trySlice(openScan, closeScan + 1) { return hit } } }
                openScan -= 1
            }
            closeScan -= 1
        }
        if depth > 0 { for (s, e) in ranges.reversed() { if let hit = trySlice(s, e) { return hit } } }; return nil
    }

    static func extractLastJSONObject(from text: String) -> String? { let b = Array(text.utf8); return extractLastEnvelope(from: b).map { String(decoding: b[$0.1], as: UTF8.self) } }

    private static func windowMeta(_ window: String?) -> (Int, QuotaPeriod) {
        guard var raw = window else { return (3, .unknown) }
        return raw.withUTF8 { b in
            let r = asciiTrim(b); let s = r.lowerBound, len = r.count; guard len > 0 else { return (3, .unknown) }
            if (len == 5 && asciiHasPrefixCI(b, at: s, "daily")) || (len == 3 && asciiHasPrefixCI(b, at: s, "24h")) { return (1, .days(1)) }
            if len == 6 && asciiHasPrefixCI(b, at: s, "weekly") { return (2, .days(7)) }
            guard len >= 2, let val = asciiUInt(b, s..<(r.upperBound - 1)), val > 0 else { return (3, .unknown) }
            switch asciiLower(b[r.upperBound - 1]) { case 100: return (val == 1 ? 1 : (val == 7 ? 2 : 3), .days(val)); case 104: return (val == 5 ? 0 : 3, .hours(val)); case 109: return (3, .minutes(val)); default: return (3, .unknown) }
        }
    }

    static func isGeminiGroupName(_ name: String) -> Bool { var s = name; return s.withUTF8 { asciiFindCI($0, "gemini") != nil && asciiFindCI($0, "claude") == nil && asciiFindCI($0, "gpt") == nil } }

    static func extractMeaningfulErrorDetail(from raw: String) -> String {
        var str = raw
        return str.withUTF8 { b in
            let r = asciiTrim(b); let s = r.lowerBound, e = r.upperBound
            if e - s <= 240 { return String(decoding: UnsafeBufferPointer(start: b.baseAddress! + s, count: e - s), as: UTF8.self) }
            var best: Range<Int>?, bestRank = 0, explicit: Range<Int>?, last: Range<Int>?, i = s
            while i < e {
                var j = i; while j < e && b[j] != 10 && b[j] != 13 { j += 1 }
                var a = i, z = j; while a < z && (b[a] == 32 || b[a] == 9) { a += 1 }; while z > a && (b[z - 1] == 32 || b[z - 1] == 9) { z -= 1 }
                i = j + 1; guard a < z else { continue }
                let sub = UnsafeBufferPointer(start: b.baseAddress! + a, count: z - a)
                if asciiHasPrefixCI(sub, at: 0, "usage:") || asciiHasPrefixCI(sub, at: 0, "run '") || asciiHasPrefixCI(sub, at: 0, "try '") { continue }
                last = a..<z; let k = ProviderError.classifyBytes(sub), rk = k == .authRequired ? 3 : (k == .timeout ? 2 : (k == .networkFailure ? 1 : 0))
                if rk >= bestRank && rk > 0 { bestRank = rk; best = a..<z }
                if best == nil && (asciiHasPrefixCI(sub, at: 0, "error:") || asciiHasPrefixCI(sub, at: 0, "failed to ") || asciiHasPrefixCI(sub, at: 0, "fatal:") || (sub.count >= 6 && (sub[0] == 69 || sub[0] == 70) && isASCIIDigit(sub[1]) && isASCIIDigit(sub[2]) && isASCIIDigit(sub[3]) && isASCIIDigit(sub[4]) && (sub[5] == 32 || sub[5] == 9))) { explicit = a..<z }
            }
            let pick = best ?? explicit ?? last ?? max(s, e - 280)..<e
            return String(decoding: UnsafeBufferPointer(start: b.baseAddress! + pick.lowerBound, count: pick.count), as: UTF8.self)
        }
    }

    static func parseResetTime(_ raw: String?, remainingFraction: Double) -> QuotaResetState {
        guard let raw, raw.utf8.contains(where: { $0 > 32 }) else { return QuotaWindow.resetState(epoch: nil, remainingFraction: remainingFraction) }
        return QuotaWindow.parseISO8601(raw).map { QuotaWindow.resetState(epoch: $0.timeIntervalSince1970, remainingFraction: remainingFraction) } ?? .unknown
    }
}
