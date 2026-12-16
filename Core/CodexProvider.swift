import Foundation
import Darwin

struct CodexProvider: UsageProvider, Sendable {
    let id: ProviderID = .codex
    private let timeoutSeconds = QueryBudget.codex
    let clientVersion: String

    private static let maxLineBytes = 262_144          // 256 KB per JSON-RPC line
    private static let maxTotalStdoutBytes = 1_048_576 // 1 MB total stdout
    private static let maxLines = 500

    func fetch() async throws -> ProviderSnapshot {
        guard let resolved = CLIEnvironment.resolveProviderExecutable(named: id.cliName) else {
            throw ProviderError(provider: .codex, kind: .cliNotFound)
        }

        let process = Process()
        process.executableURL = URL(fileURLWithPath: resolved.executablePath)
        process.arguments = ["app-server", "--stdio"]
        process.environment = try CLIEnvironment.providerEnvironment(id, extraSafePathDirs: resolved.extraSafePathDirs)
        process.currentDirectoryURL = URL(fileURLWithPath: ProcessRunner.neutralWorkingDirectory, isDirectory: true)

        let terminationGuard = ProcessTerminationGuard(process: process)

        return try await ProcessRunner.runDetached(terminationGuard: terminationGuard) {
            try self.fetchSynchronously(process: process, terminationGuard: terminationGuard)
        }
    }

    private func fetchSynchronously(
        process: Process,
        terminationGuard: ProcessTerminationGuard
    ) throws -> ProviderSnapshot {
        // Check pre-start cancellation before spawning child.
        if terminationGuard.stopReason == .cancelled {
            throw ProviderError(provider: .codex, kind: .cancelled)
        }

        let stdinPipe = Pipe()
        let stdoutPipe = Pipe()
        let stderrPipe = Pipe()
        process.standardInput = stdinPipe
        process.standardOutput = stdoutPipe
        process.standardError = stderrPipe

        // Prevent SIGPIPE termination if codex exits before stdin writes complete.
        ProcessRunner.disableSIGPIPE(on: stdinPipe.fileHandleForWriting.fileDescriptor)

        // Synchronously drain stderr alongside stdout via poll() to eliminate async readabilityHandler races.
        let stderrBuffer = BoundedDataBuffer(maxBytes: ProcessRunner.defaultMaxStderrBytes)
        let stdoutFD = stdoutPipe.fileHandleForReading.fileDescriptor
        var stderrFD: Int32 = stderrPipe.fileHandleForReading.fileDescriptor

        defer {
            try? stdinPipe.fileHandleForWriting.close()
            terminationGuard.ensureReaped(gracePeriodSeconds: 0.15)
            try? stdoutPipe.fileHandleForReading.close()
            try? stderrPipe.fileHandleForReading.close()
        }

        do {
            try process.run()
            terminationGuard.markStarted()
            try? stdinPipe.fileHandleForReading.close()
            try? stdoutPipe.fileHandleForWriting.close()
            try? stderrPipe.fileHandleForWriting.close()
        } catch {
            try? stdinPipe.fileHandleForReading.close()
            try? stdoutPipe.fileHandleForWriting.close()
            try? stderrPipe.fileHandleForWriting.close()
            throw ProviderError(provider: .codex, kind: .processFailed)
        }

        if terminationGuard.stopReason == .cancelled {
            throw ProviderError(provider: .codex, kind: .cancelled)
        }

        let deadline = UptimeClock.now() + timeoutSeconds
        let timeoutWork = ProcessRunner.armTimeout(timeoutSeconds, for: terminationGuard)
        defer { timeoutWork.cancel() }

        func throwIfAborted() throws {
            switch terminationGuard.stopReason {
            case .timeout:
                throw ProviderError(provider: .codex, kind: .timeout)
            case .cancelled:
                throw ProviderError(provider: .codex, kind: .cancelled)
            case .outputLimitExceeded:
                throw ProviderError(provider: .codex, kind: .outputLimitExceeded)
            case .none, .completed:
                break
            }
        }

        func drainStderrBounded(maxSeconds: TimeInterval = 0.2) {
            guard stderrFD >= 0, !stderrBuffer.snapshot().exceeded else { return }
            let drainDeadline = min(deadline, UptimeClock.now() + maxSeconds)
            var buf = [UInt8](repeating: 0, count: 4096)
            while stderrFD >= 0 {
                // Loop-head invariants: enforce the uptime deadline and abort stopReason even under continuous stderr writes.
                if UptimeClock.now() >= drainDeadline { break }
                let reason = terminationGuard.stopReason
                if reason != .none && reason != .completed { break }

                let remMs = Int32(max(1, min((drainDeadline - UptimeClock.now()) * 1000.0, 50)))
                var pfd = pollfd(fd: stderrFD, events: Int16(POLLIN), revents: 0)
                let r = Darwin.poll(&pfd, 1, remMs)
                if r < 0 {
                    if errno == EINTR { continue }
                    break
                }
                if r == 0 {
                    continue
                }
                if (pfd.revents & Int16(POLLIN | POLLHUP)) != 0 {
                    let n = Darwin.read(stderrFD, &buf, buf.count)
                    if n > 0 {
                        if stderrBuffer.append(buf[0..<n]) {
                            break
                        }
                    } else if n == 0 || (n < 0 && errno != EINTR) {
                        stderrFD = -1
                        break
                    }
                } else {
                    stderrFD = -1
                    break
                }
            }
        }

        let rpcEncoder = JSONEncoder()
        let rpcDecoder = JSONDecoder()

        func writeJSONLine<T: Encodable>(_ payload: T) throws {
            let encoded: Data
            do {
                encoded = try rpcEncoder.encode(payload)
            } catch {
                throw ProviderError(provider: .codex, kind: .processFailed)
            }
            var framed = encoded
            framed.append(0x0A)
            do {
                try stdinPipe.fileHandleForWriting.write(contentsOf: framed)
            } catch {
                try? stdinPipe.fileHandleForWriting.close()
                // Surface timeout/cancel/limit aborts before classifying EPIPE as processFailed.
                try throwIfAborted()
                drainStderrBounded()
                terminationGuard.ensureReaped(gracePeriodSeconds: 0.15)
                try throwIfAborted()
                let stderrText = stderrBuffer.safeUTF8Text()
                throw ProviderError.classifyFailure(
                    provider: .codex,
                    rawDetail: stderrText.isEmpty ? error.localizedDescription : stderrText)
            }
        }

        try writeJSONLine(
            JSONRPCInitializeRequest(
                id: 1,
                params: .init(
                    clientInfo: .init(name: AgentQuotaIdentity.slug, version: clientVersion),
                    capabilities: .init()
                )
            )
        )

        var lineBuffer = Data()
        var totalBytesRead = 0
        var linesProcessed = 0
        var sentRateLimitsRequest = false
        var readBuf = [UInt8](repeating: 0, count: 4096)

        func processLine(_ lineData: Data) throws -> ProviderSnapshot? {
            guard !lineData.isEmpty else { return nil }
            linesProcessed += 1
            if linesProcessed > Self.maxLines {
                terminationGuard.abort(reason: .outputLimitExceeded)
                throw ProviderError(provider: .codex, kind: .outputLimitExceeded)
            }
            guard let outcome = try Self.parseJSONRPCLine(lineData, decoder: rpcDecoder) else {
                return nil
            }
            switch outcome {
            case .initializeOK:
                if !sentRateLimitsRequest {
                    sentRateLimitsRequest = true
                    try writeJSONLine(JSONRPCInitializedNotification())
                    try writeJSONLine(JSONRPCRateLimitsRequest(id: 2))
                }
                return nil
            case let .rateLimits(snapshot):
                _ = terminationGuard.markLogicalCompletion()
                return snapshot
            }
        }

        while true {
            try throwIfAborted()

            let remainingMs = Int32(min(max((deadline - UptimeClock.now()) * 1000.0, 0), 500))
            if remainingMs <= 0 {
                terminationGuard.abort(reason: .timeout)
                throw ProviderError(provider: .codex, kind: .timeout)
            }

            var pfds: [pollfd] = [
                pollfd(fd: stdoutFD, events: Int16(POLLIN), revents: 0),
                pollfd(fd: stderrFD, events: Int16(POLLIN), revents: 0)
            ]
            let pollCount: nfds_t = stderrFD >= 0 ? 2 : 1
            let pollRes = Darwin.poll(&pfds, pollCount, remainingMs)
            if pollRes == 0 {
                continue
            }
            if pollRes < 0 {
                if errno == EINTR { continue }
                break
            }

            // Drain stderr first when readable; set stderrFD = -1 on EOF/HUP so poll never busy-spins.
            if pollCount == 2 && pfds[1].revents != 0 {
                let n = Darwin.read(stderrFD, &readBuf, readBuf.count)
                if n > 0 {
                    _ = stderrBuffer.append(readBuf[0..<n])
                } else if n == 0 || (n < 0 && errno != EINTR) {
                    stderrFD = -1
                }
            }

            if pfds[0].revents != 0 {
                let bytesRead = Darwin.read(stdoutFD, &readBuf, readBuf.count)
                if bytesRead < 0 {
                    if errno == EINTR { continue }
                    break
                }
                if bytesRead == 0 {
                    break
                }
                totalBytesRead += bytesRead
                if totalBytesRead > Self.maxTotalStdoutBytes {
                    terminationGuard.abort(reason: .outputLimitExceeded)
                    throw ProviderError(provider: .codex, kind: .outputLimitExceeded)
                }
                lineBuffer.append(contentsOf: readBuf[0..<bytesRead])

                // O(N) cursor scan over `lineBuffer`, compacting once per read instead of shifting per line.
                var scanStart = lineBuffer.startIndex
                while let newlineIdx = lineBuffer[scanStart...].firstIndex(of: 0x0A) {
                    let lineLen = newlineIdx - scanStart
                    if lineLen > Self.maxLineBytes {
                        terminationGuard.abort(reason: .outputLimitExceeded)
                        throw ProviderError(provider: .codex, kind: .outputLimitExceeded)
                    }
                    let lineData = Data(lineBuffer[scanStart..<newlineIdx])
                    scanStart = newlineIdx + 1
                    if let snapshot = try processLine(lineData) {
                        return snapshot
                    }
                }
                if scanStart > lineBuffer.startIndex {
                    lineBuffer.removeSubrange(lineBuffer.startIndex..<scanStart)
                }

                if lineBuffer.count > Self.maxLineBytes {
                    terminationGuard.abort(reason: .outputLimitExceeded)
                    throw ProviderError(provider: .codex, kind: .outputLimitExceeded)
                }
            }
        }

        if !lineBuffer.isEmpty, let snapshot = try processLine(lineBuffer) {
            return snapshot
        }

        try throwIfAborted()
        drainStderrBounded()
        terminationGuard.ensureReaped(gracePeriodSeconds: 0.15)
        // Re-check after the grace/reap window so a timeout/cancel arriving during exit isn't misclassified.
        try throwIfAborted()
        let stderrText = stderrBuffer.safeUTF8Text()
        throw ProviderError.classifyFailure(
            provider: .codex,
            rawDetail: stderrText)
    }

    // MARK: - Pure Testable JSON-RPC Parsers (Typed Codable — Immune to CFBoolean Confusion)

    enum RPCLineOutcome: Equatable, Sendable {
        case initializeOK
        case rateLimits(ProviderSnapshot)
    }

    static func parseJSONRPCLine(
        _ lineData: Data,
        decoder: JSONDecoder = JSONDecoder()
    ) throws -> RPCLineOutcome? {
        guard let envelope = try? decoder.decode(JSONRPCEnvelopeHeader.self, from: lineData),
              envelope.method == nil,
              let id = envelope.id
        else {
            return nil
        }

        if id == 1 {
            if let err = envelope.error {
                let rawMsg = err.message ?? "JSON-RPC error \(err.codeDescription)"
                throw ProviderError.classifyFailure(provider: .codex, rawDetail: rawMsg)
            }
            return .initializeOK
        }

        if id == 2 {
            if let err = envelope.error {
                let rawMsg = err.message ?? "JSON-RPC error \(err.codeDescription)"
                throw ProviderError.classifyFailure(provider: .codex, rawDetail: rawMsg)
            }
            let response: JSONRPCRateLimitsResponse
            do {
                response = try decoder.decode(JSONRPCRateLimitsResponse.self, from: lineData)
            } catch {
                throw ProviderError(provider: .codex, kind: .invalidResponse)
            }
            guard let result = response.result else {
                throw ProviderError(provider: .codex, kind: .invalidResponse)
            }
            return .rateLimits(try parseRateLimitsResult(result))
        }

        return nil
    }

    static func parseRateLimitsResult(_ result: CodexRateLimitsResult) throws -> ProviderSnapshot {
        var entries: [(String, CodexRateLimitSnapshotDTO)] = []
        if let byId = result.rateLimitsByLimitId, !byId.isEmpty {
            let sortedKeys = byId.keys.sorted { lhs, rhs in
                if lhs == "codex" { return true }
                if rhs == "codex" { return false }
                return lhs < rhs
            }
            for key in sortedKeys {
                if let snap = byId[key] {
                    entries.append((key, snap))
                }
            }
        } else if let primarySnap = result.rateLimits {
            entries.append((primarySnap.limitId ?? "codex", primarySnap))
        }

        guard !entries.isEmpty else {
            throw ProviderError(provider: .codex, kind: .invalidResponse)
        }

        var groups: [QuotaGroup] = []
        // Cap groups with windows, like Antigravity: an empty entry never displaces a real one.
        for (key, snap) in entries where groups.count < Sanitizer.maxGroupsPerProvider {
            var windows: [QuotaWindow] = []
            if let primary = snap.primary {
                windows.append(buildWindow(primary, fallback: .hours(5)))
            }
            if let secondary = snap.secondary {
                windows.append(buildWindow(secondary, fallback: .days(7)))
            }
            guard !windows.isEmpty else { continue }

            let name = snap.limitName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            let title = key == "codex" ? "Codex" : (name.isEmpty ? key : name)
            groups.append(QuotaGroup(shortTitle: title, windows: windows))
        }

        guard !groups.isEmpty else {
            throw ProviderError(provider: .codex, kind: .invalidResponse)
        }

        return ProviderSnapshot(groups: groups)
    }

    private static func buildWindow(_ dto: CodexRateLimitWindowDTO, fallback: QuotaPeriod) -> QuotaWindow {
        let used = dto.usedPercent.isFinite ? min(max(dto.usedPercent, 0), 100) : 100
        let remaining = (100 - used) / 100
        return QuotaWindow(
            period: period(minutes: dto.windowDurationMins, fallback: fallback),
            remainingFraction: remaining,
            resetState: QuotaWindow.resetState(epoch: dto.resetsAt, remainingFraction: remaining)
        )
    }

    // Codex sometimes reports approximate standard windows. Preserve unusual durations exactly.
    static func period(minutes: Int?, fallback: QuotaPeriod) -> QuotaPeriod {
        guard let minutes, minutes > 0 else { return fallback }
        switch minutes {
        case 290...310: return .hours(5)
        case 1400...1480: return .days(1)
        case 10000...10200: return .days(7)
        default:
            if minutes.isMultiple(of: 1440) { return .days(minutes / 1440) }
            if minutes.isMultiple(of: 60) { return .hours(minutes / 60) }
            return .minutes(minutes)
        }
    }
}

// MARK: - Strict Codable JSON-RPC DTOs

private struct JSONRPCInitializeRequest: Encodable {
    let jsonrpc = "2.0"
    let id: Int
    let method = "initialize"
    let params: Params

    struct Params: Encodable {
        let clientInfo: ClientInfo
        let capabilities: Capabilities
    }
    struct ClientInfo: Encodable {
        let name: String
        let version: String
    }
    struct Capabilities: Encodable {}
}

private struct JSONRPCInitializedNotification: Encodable {
    let jsonrpc = "2.0"
    let method = "initialized"
    let params = EmptyParams()
    struct EmptyParams: Encodable {}
}

private struct JSONRPCRateLimitsRequest: Encodable {
    let jsonrpc = "2.0"
    let id: Int
    let method = "account/rateLimits/read"
    let params: String? = nil

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(jsonrpc, forKey: .jsonrpc)
        try container.encode(id, forKey: .id)
        try container.encode(method, forKey: .method)
        try container.encodeNil(forKey: .params)
    }

    enum CodingKeys: String, CodingKey {
        case jsonrpc, id, method, params
    }
}

private struct JSONRPCErrorDTO: Decodable {
    let codeDescription: String
    let message: String?

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.message = try c.decodeIfPresent(String.self, forKey: .message)
        if let intCode = try? c.decodeIfPresent(Int.self, forKey: .code) {
            self.codeDescription = "\(intCode)"
        } else if let strCode = try? c.decodeIfPresent(String.self, forKey: .code) {
            self.codeDescription = strCode
        } else {
            self.codeDescription = "unknown"
        }
    }

    enum CodingKeys: String, CodingKey { case code, message }
}

private struct JSONRPCEnvelopeHeader: Decodable {
    let id: Int?
    let method: String?
    let error: JSONRPCErrorDTO?
}

private struct JSONRPCRateLimitsResponse: Decodable {
    let result: CodexRateLimitsResult?
}

struct CodexRateLimitsResult: Decodable {
    let rateLimits: CodexRateLimitSnapshotDTO?
    let rateLimitsByLimitId: [String: CodexRateLimitSnapshotDTO]?
}

struct CodexRateLimitSnapshotDTO: Decodable {
    let limitId: String?
    let limitName: String?
    let primary: CodexRateLimitWindowDTO?
    let secondary: CodexRateLimitWindowDTO?
}

struct CodexRateLimitWindowDTO: Decodable {
    let usedPercent: Double
    let windowDurationMins: Int?
    let resetsAt: Double?
}
