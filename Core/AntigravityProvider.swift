import Foundation

struct AntigravityProvider: UsageProvider, Sendable {
    let id: ProviderID = .antigravity
    let timeoutSeconds = QueryBudget.antigravity
    func fetch() async throws -> ProviderSnapshot {
        guard let resolved = CLIEnvironment.resolveProviderExecutable(named: id.cliName) else {
            throw ProviderError(provider: .antigravity, kind: .cliNotFound)
        }

        let result: ProcessResult
        do {
            result = try await ProcessRunner.runOneShot(
                executablePath: resolved.executablePath,
                arguments: ["usage", "--json"],
                environment: CLIEnvironment.whitelistedEnvironment(extraSafePathDirs: resolved.extraSafePathDirs),
                timeoutSeconds: timeoutSeconds,
                currentDirectoryPath: ProcessRunner.neutralWorkingDirectory
            )
        } catch let err as ProcessRunnerError {
            throw ProviderError.from(err, provider: .antigravity)
        }

        guard result.exitCode == 0 else {
            let errText = result.safeStderrText
            // If stderr is empty, try extracting structured JSON error field from stdout for accurate classification.
            var detail = errText
            if detail.isEmpty, let outText = String(data: result.stdout, encoding: .utf8) {
                if let extracted = Self.extractLastJSONObject(from: outText),
                   let jsonData = extracted.data(using: .utf8),
                   let env = try? JSONDecoder().decode(AgyUsageEnvelope.self, from: jsonData)
                {
                    detail = env.error ?? env.response ?? ""
                }
                // Fall back to plain-text stdout when stderr is empty and stdout has no JSON.
                if detail.isEmpty {
                    detail = outText.trimmingCharacters(in: .whitespacesAndNewlines)
                }
            }
            if detail.isEmpty {
                detail = "agy 退出码 \(result.exitCode)"
            } else {
                detail = Self.extractMeaningfulErrorDetail(from: detail)
            }
            throw ProviderError.classifyFailure(
                provider: .antigravity,
                rawDetail: detail)
        }

        guard let rawText = String(data: result.stdout, encoding: .utf8) else {
            throw ProviderError(provider: .antigravity, kind: .invalidResponse)
        }

        return try Self.parseUsageOutput(rawText)
    }

    // MARK: - Pure Testable Parser

    static func parseUsageOutput(_ rawText: String) throws -> ProviderSnapshot {
        let trimmed = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw ProviderError(provider: .antigravity, kind: .invalidResponse)
        }

        let decoder = JSONDecoder()
        let decoded: AgyUsageEnvelope

        if let directData = trimmed.data(using: .utf8),
           let direct = try? decoder.decode(AgyUsageEnvelope.self, from: directData)
        {
            decoded = direct
        } else if let extracted = extractLastJSONObject(from: trimmed),
                  let extractedData = extracted.data(using: .utf8)
        {
            do {
                decoded = try decoder.decode(AgyUsageEnvelope.self, from: extractedData)
            } catch {
                throw ProviderError(provider: .antigravity, kind: .invalidResponse)
            }
        } else {
            throw ProviderError(provider: .antigravity, kind: .invalidResponse)
        }

        if let status = decoded.status?.trimmingCharacters(in: .whitespacesAndNewlines),
           !status.isEmpty,
           status.uppercased() != "SUCCESS"
        {
            let detail = decoded.error ?? decoded.response ?? "status=\(status)"
            throw ProviderError.classifyFailure(provider: .antigravity, rawDetail: detail)
        }

        guard let rawGroups = decoded.command?.data?.groups, !rawGroups.isEmpty else {
            throw ProviderError(provider: .antigravity, kind: .invalidResponse)
        }

        let geminiGroups = rawGroups.lazy.filter { !$0.buckets.isEmpty && Self.isGeminiGroupName($0.name) }
        let groups: [QuotaGroup] = geminiGroups.prefix(Sanitizer.maxGroupsPerProvider).map { group in
            let sortedBuckets = group.buckets.sorted { lhs, rhs in
                bucketSortOrder(lhs.window) < bucketSortOrder(rhs.window)
            }
            let windows = sortedBuckets.prefix(Sanitizer.maxWindowsPerGroup).map { bucket in
                let period = period(for: bucket.window)
                let remaining = QuotaWindow.clampFraction(bucket.remainingFraction)
                return QuotaWindow(
                    period: period,
                    caption: period == .unknown ? (bucket.window ?? bucket.name ?? bucket.id) : "",
                    remainingFraction: remaining,
                    resetState: parseResetTime(bucket.resetTime, remainingFraction: remaining)
                )
            }
            return QuotaGroup(shortTitle: group.name, windows: windows)
        }

        guard !groups.isEmpty else {
            throw ProviderError(provider: .antigravity, kind: .invalidResponse)
        }

        return ProviderSnapshot(groups: groups)
    }

    /// Resilient JSON extractor immune to stray quotes or unmatched `{` in preceding log lines.
    static func extractLastJSONObject(from text: String) -> String? {
        let decoder = JSONDecoder()

        // 1. Fast path: if the final non-empty line is itself a single-line JSON envelope, return it directly.
        // Never return an earlier single-line log object (e.g. `{"status":"starting"}`) over a later pretty-printed
        // multi-line JSON payload: let Step 2 find all objects in order and pick the last.
        let lines = text.split(omittingEmptySubsequences: true, whereSeparator: \.isNewline)
        if let lastLine = lines.last {
            let trimmedLine = lastLine.trimmingCharacters(in: .whitespaces)
            if trimmedLine.hasPrefix("{"), trimmedLine.hasSuffix("}"),
               let data = trimmedLine.data(using: .utf8),
               let env = try? decoder.decode(AgyUsageEnvelope.self, from: data),
               env.hasPayload
            {
                return trimmedLine
            }
        }

        // 2. Balanced brace scan that ONLY enters string mode when depth > 0 (so stray `"` in log prefix never poisons state).
        var candidates: [String] = []
        var depth = 0
        var inString = false
        var escaped = false
        var objectStart: String.Index?

        var idx = text.startIndex
        while idx < text.endIndex {
            let ch = text[idx]
            if depth > 0 && inString {
                if escaped {
                    escaped = false
                } else if ch == "\\" {
                    escaped = true
                } else if ch == "\"" {
                    inString = false
                }
            } else {
                if depth > 0 && ch == "\"" {
                    inString = true
                } else if ch == "{" {
                    if depth == 0 {
                        objectStart = idx
                    }
                    depth += 1
                } else if ch == "}" {
                    if depth > 0 {
                        depth -= 1
                        if depth == 0, let start = objectStart {
                            candidates.append(String(text[start...idx]))
                            objectStart = nil
                        }
                    }
                }
            }
            idx = text.index(after: idx)
        }

        // Validate candidates with JSONDecoder + hasPayload. When `depth > 0` at EOF an unclosed `{` in a log line
        // poisoned the remainder of the scan, so an earlier candidate (e.g. `{"status":"starting"}`) must NOT preempt
        // Step 3 from finding the real JSON object at the end of `text`.
        if depth == 0 {
            for candidate in candidates.reversed() {
                if let data = candidate.data(using: .utf8),
                   let env = try? decoder.decode(AgyUsageEnvelope.self, from: data),
                   env.hasPayload
                {
                    return candidate
                }
            }
        }

        // 3. Last-resort UTF-8 reverse scan with 4 MB decode budget to prevent CPU/memory amplification.
        let utf8 = Data(text.utf8)
        let kwCommand = Data("\"command\"".utf8)
        let kwStatus = Data("\"status\"".utf8)
        let kwError = Data("\"error\"".utf8)
        let maxDecodeBudgetBytes = 4 * 1024 * 1024
        if let endIdx = utf8.lastIndex(of: 0x7D) { // '}'
            var searchEnd = endIdx
            var attempts = 0
            var decodedBytes = 0
            while attempts < 512, let openIdx = utf8[..<searchEnd].lastIndex(of: 0x7B) { // '{'
                attempts += 1
                let slice = utf8[openIdx...endIdx]
                if slice.range(of: kwCommand) != nil || slice.range(of: kwStatus) != nil || slice.range(of: kwError) != nil {
                    decodedBytes += slice.count
                    if decodedBytes > maxDecodeBudgetBytes { break }
                    if let env = try? decoder.decode(AgyUsageEnvelope.self, from: slice),
                       env.hasPayload,
                       let matched = String(data: slice, encoding: .utf8)
                    {
                        return matched
                    }
                }
                if openIdx == utf8.startIndex { break }
                searchEnd = openIdx
            }
        }
        if depth > 0 {
            for candidate in candidates.reversed() {
                if let data = candidate.data(using: .utf8),
                   let env = try? decoder.decode(AgyUsageEnvelope.self, from: data),
                   env.hasPayload
                {
                    return candidate
                }
            }
        }
        return nil
    }

    private static func normalizedWindow(_ window: String?) -> String? {
        window?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    private static func bucketSortOrder(_ window: String?) -> Int {
        switch normalizedWindow(window) {
        case "5h": return 0
        case "daily", "24h": return 1
        case "weekly", "7d": return 2
        default: return 3
        }
    }

    private static func period(for window: String?) -> QuotaPeriod {
        guard let raw = normalizedWindow(window) else { return .unknown }
        switch raw {
        case "daily", "24h": return .days(1)
        case "weekly": return .days(7)
        default:
            guard let n = Int(raw.dropLast()), n > 0 else { return .unknown }
            switch raw.last {
            case "d": return .days(n)
            case "h": return .hours(n)
            case "m": return .minutes(n)
            default: return .unknown
            }
        }
    }

    static func isGeminiGroupName(_ name: String) -> Bool {
        let lower = name.lowercased()
        return lower.contains("gemini") && !lower.contains("claude") && !lower.contains("gpt")
    }

    /// Prefer the failure line over unrelated startup logs when classifying verbose CLI errors.
    static func extractMeaningfulErrorDetail(from raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count > 240 else { return trimmed }

        let lines = trimmed
            .split(omittingEmptySubsequences: true, whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }

        if let explicit = lines.last(where: { line in
            let lower = line.lowercased()
            return lower.hasPrefix("error:") || lower.hasPrefix("failed to ") || lower.hasPrefix("fatal:")
        }) {
            return explicit
        }

        // Before falling back to `lines.last` (which may be CLI help text like `Run 'agy usage --help'`),
        // scan backward for glog error/fatal lines (`E1206 ...` / `F1206 ...`) or actionable failure keywords.
        if let glogOrActionable = lines.last(where: { line in
            let lower = line.lowercased()
            if lower.hasPrefix("usage:") || lower.hasPrefix("run '") || lower.hasPrefix("try '") {
                return false
            }
            if isGlogErrorLine(line) {
                return true
            }
            return lower.contains("unauthenticated")
                || lower.contains("unauthorized")
                || lower.contains("not logged in")
                || lower.contains("timed out")
                || lower.contains("i/o timeout")
                || lower.contains("deadline exceeded")
                || lower.contains("dial tcp")
                || lower.contains("connection refused")
                || lower.contains("connection reset")
        }) {
            return glogOrActionable
        }

        if let tail = lines.last, !tail.isEmpty {
            return tail
        }
        return String(trimmed.suffix(280))
    }

    private static func isGlogErrorLine(_ line: String) -> Bool {
        let bytes = Array(line.utf8)
        guard bytes.count >= 6 else { return false }
        guard bytes[0] == 0x45 || bytes[0] == 0x46 else { return false } // 'E' or 'F'
        for idx in 1...4 where bytes[idx] < 0x30 || bytes[idx] > 0x39 {
            return false
        }
        return bytes[5] == 0x20 || bytes[5] == 0x09
    }

    static func parseResetTime(_ raw: String?, remainingFraction: Double) -> QuotaResetState {
        guard let raw = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return QuotaWindow.resetState(epoch: nil, remainingFraction: remainingFraction)
        }
        // An unreadable time is unknown, never "untouched".
        guard let date = QuotaWindow.parseISO8601(raw) else { return .unknown }
        return QuotaWindow.resetState(epoch: date.timeIntervalSince1970, remainingFraction: remainingFraction)
    }
}

// MARK: - Decoding DTOs

private struct AgyUsageEnvelope: Decodable {
    let status: String?
    let response: String?
    let error: String?
    let command: AgyCommand?

    var hasPayload: Bool {
        command?.data?.groups != nil || status != nil || error != nil
    }
}

private struct AgyCommand: Decodable {
    let data: AgyUsageData?
}

private struct AgyUsageData: Decodable {
    let groups: [AgyGroup]?
}

private struct AgyGroup: Decodable {
    let name: String
    let buckets: [AgyBucket]
}

private struct AgyBucket: Decodable {
    let id: String
    let name: String?
    let window: String?
    let remainingFraction: Double
    let resetTime: String?

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case window
        case remainingFraction = "remaining_fraction"
        case resetTime = "reset_time"
    }
}
