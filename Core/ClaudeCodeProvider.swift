import Foundation
import Darwin

/// Fetches Claude Code quota through the official CLI: `claude -p "/usage"`.
///
/// Login and token renewal stay entirely with Claude Code: Agent Quota never reads credentials, never touches
/// the Keychain and sends no network request of its own. `/usage` should run locally. Detect unexpected model calls before retrying.
/// Every run is isolated: no user/project settings (hooks, plugins, permissions), no MCP servers, no tools,
/// no session persistence, a fixed private empty working directory and the whitelisted environment.
///
/// Never set `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` or `DISABLE_TELEMETRY` here: with either one `/usage` skips the
/// live request and prints the CLI's locally cached snapshot.
actor ClaudeCodeProvider: UsageProvider {
    nonisolated let id: ProviderID = .claudeCode

    static let usageArguments = [
        "-p", "/usage",
        "--output-format", "json",
        "--no-session-persistence",
        "--setting-sources", "",
        "--strict-mcp-config",
        "--tools", ""
    ]
    static let authStatusArguments = ["auth", "status", "--json"]
    /// Queries never send error reports or self-update; verified not to affect live `/usage` data.
    static let quietEnvironment = ["DISABLE_ERROR_REPORTING": "1", "DISABLE_AUTOUPDATER": "1"]
    static let maxUsageOutputBytes = 262_144 // 256 KB
    /// How far from now a reset date printed without a year may be before it is treated as unreadable.
    static let maxUndatedResetDistance: TimeInterval = 35 * 86_400
    static let maxAuthOutputBytes = 65_536 // 64 KB

    /// Title has no colon and is bounded, so there are no overlapping quantifiers.
    private static let usageLineRegex = try? NSRegularExpression(
        pattern: #"^([^:]{1,80}):\s*(\d{1,3}(?:\.\d{1,4})?)\s*%\s*used\b(.*)$"#,
        options: [.caseInsensitive]
    )
    private static let overageStatusRegex = try? NSRegularExpression(
        pattern: #"^(?:you(?:['’]re| are) )?(?:now |currently )?using your overages[.!]?$"#,
        options: [.caseInsensitive]
    )
    private static let anyUsedPercentRegex = try? NSRegularExpression(
        pattern: #"\d\s*%\s*used\b"#,
        options: [.caseInsensitive]
    )
    static let maxUsageLineLength = 512
    /// Claude Code's sign-in has a hard end date; the CLI warns from 3 days before `credential_expires_at`.
    static let loginExpiryWarningWindow: TimeInterval = 3 * 24 * 3600
    // 2.1.345 inserts progress (e.g. `8m of 5h` or `day 5 of 7`) before resets.
    // Match a field, not a fixed position. Keep hyphens inside time zone names.
    private static let resetsSuffixRegex = try? NSRegularExpression(
        pattern: #"(?:^|[·•\-–|])\s*resets\s+([^·•|]+)"#,
        options: [.caseInsensitive]
    )
    private static let trailingTimeZoneRegex = try? NSRegularExpression(
        pattern: #"\s*\(([^()]+)\)\s*$"#
    )
    private static let resetDateRegex = try? NSRegularExpression(
        pattern: #"^(?:([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:,?\s+(\d{4}))?(?:\s*,\s*|\s+at\s+|\s+))?(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?$"#,
        options: [.caseInsensitive]
    )
    private static let monthPrefixes = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]

    /// Thrown by the pure parser when `/usage` was answered by the model instead of the local command.
    struct ModelCallDetected: Error, Equatable {}

    // MCPSession owns the shared query. Cancelling a reply never cancels credential renewal.
    private var pausedAfterModelCall = false

    func fetch() async throws -> ProviderSnapshot {
        guard !pausedAfterModelCall else { throw Self.modelCallPausedError() }
        let resolved = try resolveExecutable()
        let environment = try CLIEnvironment.providerEnvironment(
            id, extraSafePathDirs: resolved.extraSafePathDirs
        ).merging(Self.quietEnvironment) { _, quiet in quiet }
        // Fail closed to `/` rather than inheriting the caller's cwd.
        let workingDirectory = Self.preparedWorkingDirectory() ?? "/"

        let deadline = UptimeClock.now() + QueryBudget.claude + QueryBudget.auth
        let usage: ProcessResult
        do {
            usage = try await ProcessRunner.runOneShot(
                executablePath: resolved.executablePath,
                arguments: Self.usageArguments,
                environment: environment,
                timeoutSeconds: QueryBudget.claude,
                maxStdoutBytes: Self.maxUsageOutputBytes,
                currentDirectoryPath: workingDirectory
            )
        } catch let err as ProcessRunnerError {
            throw ProviderError.from(err, provider: .claudeCode)
        }

        do {
            return try Self.parseUsageCommandOutput(
                stdout: usage.stdout,
                stderr: usage.stderr,
                exitCode: usage.exitCode,
                stderrTruncated: usage.stderrTruncated
            )
        } catch is ModelCallDetected {
            pausedAfterModelCall = true
            throw Self.modelCallPausedError()
        } catch let error as ProviderError where error.kind == .processFailed {
            // Only ambiguous CLI failures need a second process. Never overlap token renewal.
            let remaining = deadline - UptimeClock.now()
            guard remaining > 0, !Task.isCancelled,
                  let auth = await readAuthStatus(budget: min(remaining, QueryBudget.auth), executablePath: resolved.executablePath,
                                                  environment: environment,
                                                  workingDirectory: workingDirectory),
                  auth.loggedIn == false else { throw error }
            throw ProviderError(provider: .claudeCode, kind: .authRequired)
        }
    }

    /// The older ~/.claude/local install is a wrapper that runs `node`; give it the (validated) directory of node too,
    /// e.g. an nvm install, which the isolated PATH would otherwise miss.
    static func addingNodeForLegacyInstall(_ resolved: ResolvedExecutable) -> ResolvedExecutable {
        let isLegacy = CLIEnvironment.legacyFallbackPaths.contains { dir in
            let canonical = URL(fileURLWithPath: dir).resolvingSymlinksInPath().path
            return resolved.executablePath.hasPrefix(canonical + "/")
        }
        guard isLegacy, let node = CLIEnvironment.findExecutableResolved(named: "node") else { return resolved }
        let dirs = resolved.extraSafePathDirs + node.extraSafePathDirs.filter { !resolved.extraSafePathDirs.contains($0) }
        return ResolvedExecutable(executablePath: resolved.executablePath, extraSafePathDirs: dirs)
    }

    private func resolveExecutable() throws -> ResolvedExecutable {
        guard let resolved = CLIEnvironment.resolveProviderExecutable(named: id.cliName) else {
            throw ProviderError(provider: id, kind: .cliNotFound)
        }
        #if QUOTA_FIXTURES
        return resolved
        #else
        return Self.addingNodeForLegacyInstall(resolved)
        #endif
    }

    /// Login diagnosis only; any failure is non-fatal. Output (which includes the account email) is
    /// decoded only for the loggedIn flag and never logged or surfaced.
    private func readAuthStatus(
        budget: TimeInterval,
        executablePath: String,
        environment: [String: String],
        workingDirectory: String
    ) async -> ClaudeAuthStatus? {
        guard let result = try? await ProcessRunner.runOneShot(
            executablePath: executablePath,
            arguments: Self.authStatusArguments,
            environment: environment,
            timeoutSeconds: budget,
            maxStdoutBytes: Self.maxAuthOutputBytes,
            currentDirectoryPath: workingDirectory
        ) else {
            return nil
        }
        return Self.decodeLastJSONObject(ClaudeAuthStatus.self, from: result.stdout)
    }

    static func modelCallPausedError() -> ProviderError {
        ProviderError(provider: .claudeCode, kind: .paused)
    }

    /// Private empty working directory (`0700`, owned by us, not a symlink) so no project files are in scope.
    static func preparedWorkingDirectory() -> String? {
        let path = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
            .appendingPathComponent(AgentQuotaIdentity.claudeDirectory, isDirectory: true)
            .path
        if mkdir(path, 0o700) != 0 && errno != EEXIST { return nil }
        var st = stat()
        guard lstat(path, &st) == 0,
              (st.st_mode & S_IFMT) == S_IFDIR,
              st.st_uid == getuid(),
              (st.st_mode & 0o077) == 0
        else {
            return nil
        }
        return path
    }

    // MARK: - Pure Testable Parsers

    static func parseUsageCommandOutput(
        stdout: Data,
        stderr: Data,
        exitCode: Int32,
        now: Date = Date(),
        stderrTruncated: Bool = false
    ) throws -> ProviderSnapshot {
        // A later JSON status line must never hide evidence of a model call.
        let dto = decodeLastJSONObject(ClaudeCLIResultDTO.self, from: stdout, prioritizing: \.modelCallDetected)
        if dto?.modelCallDetected == true { throw ModelCallDetected() }

        let text = dto?.result ?? ""
        let loginExpiresAt = dto?.credentialExpiresAt.flatMap(QuotaWindow.parseISO8601)
        let loginEnded = loginExpiresAt.map { now >= $0 } ?? false
        if exitCode == 0, let dto, dto.isError != true, !loginEnded {
            let parsed = parseUsageText(text, now: now)
            if !parsed.windows.isEmpty {
                return buildSnapshot(parsed)
            }
        }

        let stderrText = BoundedDataBuffer.safeUTF8Text(from: stderr, truncated: stderrTruncated)
        // Classify bounded text locally. No diagnostic text leaves the provider.
        let snippet = text.trimmingCharacters(in: .whitespacesAndNewlines)

        // The CLI answered normally but printed no quota line: it could not fetch usage and had no recent snapshot.
        let noUsageData = exitCode == 0 && dto != nil && dto?.isError != true && !hasUsedPercent(text)
        let lowerText = text.lowercased()
        let mentionsLogin = lowerText.contains("/login") || lowerText.contains("auth login")
        let inExpiryWindow = loginExpiresAt.map { now >= $0.addingTimeInterval(-loginExpiryWarningWindow) } ?? false
        if loginEnded || (noUsageData && (mentionsLogin || inExpiryWindow)) {
            throw ProviderError(provider: .claudeCode, kind: .authRequired)
        }

        if exitCode == 0, let dto, dto.isError != true {
            // Network, rate limit or service trouble: classify as network without inferring a reset.
            // A real output format change still contains "% used" and falls through to invalidResponse.
            if noUsageData {
                // Other sign-in prompts ("Not logged in", "Token expired") still mean sign in.
                let kind = ProviderError.classifyFailure(provider: .claudeCode, rawDetail: text).kind
                throw ProviderError(provider: .claudeCode, kind: kind == .authRequired ? .authRequired : .networkFailure)
            }
            throw ProviderError(provider: .claudeCode, kind: .invalidResponse)
        }

        var detail = snippet.isEmpty ? stderrText : snippet
        if detail.isEmpty, dto == nil {
            detail = String(decoding: stdout, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        throw ProviderError.classifyFailure(provider: .claudeCode, rawDetail: detail)
    }

    struct ParsedUsageText: Equatable {
        var windows: [QuotaWindow]
        var usingOverage: Bool
    }

    /// Parses `/usage` lines `<title>: <N>% used[ · progress][ · resets <when>]`.
    static func parseUsageText(_ raw: String, now: Date = Date()) -> ParsedUsageText {
        let text = normalizeSpaces(raw)
        var windows: [QuotaWindow] = []
        var usingOverage = false
        var seenIDs = Set<String>()
        guard let lineRegex = usageLineRegex else { return ParsedUsageText(windows: [], usingOverage: false) }

        for rawLine in text.split(whereSeparator: \.isNewline) {
            let line = rawLine.trimmingCharacters(in: .whitespaces)
            // Quota lines come first; the "What's contributing" section holds user-named skills/agents, never quota.
            if line.lowercased().contains("contributing to your usage") { break }
            guard !line.isEmpty, line.utf16.count <= maxUsageLineLength else { continue }
            let range = NSRange(line.startIndex..., in: line)
            if overageStatusRegex?.firstMatch(in: line, range: range) != nil {
                usingOverage = true
                continue
            }
            guard let match = lineRegex.firstMatch(in: line, range: range),
                  let titleRange = Range(match.range(at: 1), in: line),
                  let pctRange = Range(match.range(at: 2), in: line),
                  let restRange = Range(match.range(at: 3), in: line),
                  let usedPct = Double(line[pctRange]), usedPct.isFinite,
                  let kind = windowKind(forTitle: String(line[titleRange])),
                  !seenIDs.contains(kind.id)
            else {
                continue
            }
            seenIDs.insert(kind.id)

            let clampedUsed = min(max(usedPct, 0), 100)
            let remaining = QuotaWindow.clampFraction((100 - clampedUsed) / 100)
            let resetState: QuotaResetState
            if let resetText = resetsText(in: String(line[restRange])) {
                if let date = parseResetText(resetText, now: now), Sanitizer.isValidEpoch(date.timeIntervalSince1970) {
                    resetState = .scheduled(date)
                } else {
                    resetState = .unknown
                }
            } else {
                resetState = QuotaWindow.resetState(epoch: nil, remainingFraction: remaining)
            }
            windows.append(
                QuotaWindow(
                    period: kind.period, caption: kind.caption,
                    remainingFraction: remaining, resetState: resetState
                )
            )
        }

        return ParsedUsageText(windows: windows, usingOverage: usingOverage)
    }

    private struct WindowKind {
        let id: String
        let period: QuotaPeriod
        let caption: String
    }

    private static func windowKind(forTitle rawTitle: String) -> WindowKind? {
        let title = rawTitle.trimmingCharacters(in: .whitespaces)
        let lower = title.lowercased()
        if lower.contains("session") {
            return WindowKind(id: "session", period: .hours(5), caption: "")
        }
        guard lower.contains("week") else { return nil }

        var scope = ""
        if let open = title.firstIndex(of: "("), let close = title.lastIndex(of: ")"), open < close {
            scope = String(title[title.index(after: open)..<close]).trimmingCharacters(in: .whitespaces)
        }
        let scopeLower = scope.lowercased()
        if scope.isEmpty || scopeLower.contains("all models") {
            return WindowKind(id: "week", period: .days(7), caption: "")
        }
        if scopeLower.contains("sonnet") {
            return WindowKind(id: "scope-sonnet", period: .days(7), caption: "Sonnet")
        }
        if scopeLower.contains("opus") {
            return WindowKind(id: "scope-opus", period: .days(7), caption: "Opus")
        }
        // Window captions hold 16 characters; the ID keeps more, so scopes sharing a prefix stay distinct.
        let name = Sanitizer.sanitizeText(scope, maxLength: 16)
        let slug = String(Sanitizer.sanitizeText(scope, maxLength: 64).lowercased().unicodeScalars.filter { CharacterSet.alphanumerics.contains($0) && $0.isASCII })
        guard !name.isEmpty, !slug.isEmpty else { return nil }
        return WindowKind(id: "scope-\(slug)", period: .days(7), caption: name)
    }

    private static func resetsText(in rest: String) -> String? {
        guard let regex = resetsSuffixRegex,
              let match = regex.firstMatch(in: rest, range: NSRange(rest.startIndex..., in: rest)),
              let range = Range(match.range(at: 1), in: rest)
        else {
            return nil
        }
        let value = String(rest[range]).trimmingCharacters(in: .whitespaces)
        return value.isEmpty ? nil : value
    }

    /// Parses Claude Code's reset text, always rendered as en-US: `Dec 7 at 10:30pm (America/Los_Angeles)`,
    /// `Dec 9 at 8pm (…)`, `Jan 2, 2027 at 8pm (…)` (year only when it differs from now), or time only `10:30pm (…)`.
    static func parseResetText(_ raw: String, now: Date = Date()) -> Date? {
        var text = normalizeSpaces(raw).trimmingCharacters(in: .whitespaces)
        var timeZone = TimeZone.current
        // An unknown zone name would shift the countdown by hours: report the reset as unknown instead.
        if let tzRegex = trailingTimeZoneRegex,
           let match = tzRegex.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)),
           let nameRange = Range(match.range(at: 1), in: text),
           let fullRange = Range(match.range, in: text)
        {
            let name = String(text[nameRange]).trimmingCharacters(in: .whitespaces)
            guard let zone = TimeZone(identifier: name) ?? TimeZone(abbreviation: name) else { return nil }
            timeZone = zone
            text = String(text[..<fullRange.lowerBound]).trimmingCharacters(in: .whitespaces)
        }

        guard let regex = resetDateRegex,
              let match = regex.firstMatch(in: text, range: NSRange(text.startIndex..., in: text))
        else {
            return nil
        }
        func group(_ index: Int) -> String? {
            guard let range = Range(match.range(at: index), in: text) else { return nil }
            return String(text[range])
        }

        guard let hour12 = group(4).flatMap(Int.init), (1...12).contains(hour12) else { return nil }
        let minute = group(5).flatMap(Int.init) ?? 0
        guard (0...59).contains(minute) else { return nil }
        let isPM = group(6)?.lowercased() == "p"
        let hour24 = (hour12 % 12) + (isPM ? 12 : 0)

        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let today = calendar.dateComponents([.year, .month, .day], from: now)

        /// The wall-clock time on the given day, or nil for overflowed dates (e.g. Feb 31) and nonexistent DST-gap
        /// times instead of silently shifting them.
        func wallClock(year: Int, month: Int, day: Int) -> Date? {
            let components = DateComponents(year: year, month: month, day: day, hour: hour24, minute: minute, second: 0)
            guard let date = calendar.date(from: components) else { return nil }
            let check = calendar.dateComponents([.month, .day, .hour, .minute], from: date)
            guard check.month == month, check.day == day, check.hour == hour24, check.minute == minute else { return nil }
            return date
        }

        guard let thisYear = today.year, let thisMonth = today.month, let thisDay = today.day else { return nil }
        if let monthName = group(1) {
            let prefix = String(monthName.lowercased().prefix(3))
            guard let monthIndex = monthPrefixes.firstIndex(of: prefix),
                  let day = group(2).flatMap(Int.init), (1...31).contains(day)
            else {
                return nil
            }
            if let year = group(3).flatMap(Int.init) {
                return wallClock(year: year, month: monthIndex + 1, day: day)
            }
            // No year: the occurrence nearest to now. Around New Year `Jan 2` is next year's (and a stale `Dec 30`
            // last year's), whichever zone decided that the year was not worth printing.
            // Quota windows reset within a week, so a nearest date more than 35 days away means this year's date does
            // not exist (Feb 29, a DST gap): unknown, never a date in another year.
            guard let nearest = [thisYear - 1, thisYear, thisYear + 1]
                .compactMap({ wallClock(year: $0, month: monthIndex + 1, day: day) })
                .min(by: { abs($0.timeIntervalSince(now)) < abs($1.timeIntervalSince(now)) }),
                abs(nearest.timeIntervalSince(now)) <= Self.maxUndatedResetDistance
            else { return nil }
            return nearest
        }

        // Time only (an older output form; current CLIs print a date): today while still ahead, otherwise tomorrow.
        // Validate tomorrow through `wallClock` too so DST spring-forward neither drops valid tomorrow times when
        // today's wall-clock time fell in the gap nor silently shifts tomorrow's gap time forward an hour.
        if let todayDate = wallClock(year: thisYear, month: thisMonth, day: thisDay), todayDate >= now {
            return todayDate
        }
        guard let tomorrowStart = calendar.date(byAdding: .day, value: 1, to: calendar.startOfDay(for: now)) else {
            return nil
        }
        let tom = calendar.dateComponents([.year, .month, .day], from: tomorrowStart)
        guard let ty = tom.year, let tm = tom.month, let td = tom.day else { return nil }
        return wallClock(year: ty, month: tm, day: td)
    }

    private static func buildSnapshot(_ parsed: ParsedUsageText) -> ProviderSnapshot {
        let group = QuotaGroup(shortTitle: "Claude", windows: parsed.windows)
        return ProviderSnapshot(groups: [group], usingOverage: parsed.usingOverage)
    }

    private static func hasUsedPercent(_ text: String) -> Bool {
        guard let regex = anyUsedPercentRegex else { return false }
        return regex.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)) != nil
    }

    private static func normalizeSpaces(_ text: String) -> String {
        var out = text
        for space in ["\u{202F}", "\u{00A0}", "\u{2009}", "\u{2007}"] {
            out = out.replacingOccurrences(of: space, with: " ")
        }
        return out
    }

    /// Decodes the whole output, or the last decodable line unless another line takes priority.
    private static func decodeLastJSONObject<T: Decodable>(
        _ type: T.Type, from data: Data, prioritizing: ((T) -> Bool)? = nil
    ) -> T? {
        let decoder = JSONDecoder()
        if let whole = try? decoder.decode(T.self, from: data) { return whole }
        // Lenient decoding: one invalid byte must not hide the other lines, such as a model-call marker.
        let text = String(decoding: data, as: UTF8.self)
        var last: T?
        for line in text.split(whereSeparator: \.isNewline).reversed() {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            guard trimmed.hasPrefix("{"), let lineData = trimmed.data(using: .utf8) else { continue }
            guard let decoded = try? decoder.decode(T.self, from: lineData) else { continue }
            if prioritizing?(decoded) ?? true { return decoded }
            if last == nil { last = decoded }
        }
        return last
    }
}

// MARK: - Internal DTOs

private struct ClaudeAuthStatus: Decodable { let loggedIn: Bool? }

private struct ClaudeCLIResultDTO: Decodable {
    let isError: Bool?
    let result: String?
    let modelCallDetected: Bool
    let credentialExpiresAt: String?

    enum CodingKeys: String, CodingKey {
        case isError = "is_error"
        case result
        case numTurns = "num_turns"
        case totalCostUsd = "total_cost_usd"
        case localCommand = "local_command"
        case credentialExpiresAt = "credential_expires_at"
    }

    init(from decoder: Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        // A changed result shape must not hide a positive turn or cost signal.
        func positive(_ key: CodingKeys) -> Bool {
            if let value = try? fields.decode(Double.self, forKey: key) { return value > 0 }
            guard let raw = try? fields.decode(String.self, forKey: key), let value = Double(raw) else { return false }
            return value > 0
        }
        let command = try? fields.decode(String.self, forKey: .localCommand)
        modelCallDetected = positive(.numTurns) || positive(.totalCostUsd) || (command != nil && command != "usage")
        if modelCallDetected {
            isError = nil
            result = nil
            credentialExpiresAt = nil
        } else {
            isError = try fields.decodeIfPresent(Bool.self, forKey: .isError)
            result = try fields.decodeIfPresent(String.self, forKey: .result)
            credentialExpiresAt = try fields.decodeIfPresent(String.self, forKey: .credentialExpiresAt)
        }
    }
}
