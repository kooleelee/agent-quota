import Foundation
import Darwin
import os

enum ProcessRunnerError: Error, Sendable { case launchFailed, timeout, cancelled, outputLimitExceeded }
enum UptimeClock { static func now() -> TimeInterval { TimeInterval(DispatchTime.now().uptimeNanoseconds) / 1_000_000_000 } }
struct ProcessResult: Sendable { let exitCode: Int32, stdout: Data, stderr: Data, stderrTruncated: Bool; init(exitCode: Int32, stdout: Data, stderr: Data, stderrTruncated: Bool = false) { self.exitCode = exitCode; self.stdout = stdout; self.stderr = stderr; self.stderrTruncated = stderrTruncated }; var safeStderrText: String { BoundedDataBuffer.safeUTF8Text(from: stderr, truncated: stderrTruncated) } }

final class BoundedDataBuffer: Sendable {
    private let maxBytes: Int, state = OSAllocatedUnfairLock(initialState: (data: Data(), exceeded: false))
    init(maxBytes: Int) { self.maxBytes = maxBytes }
    @discardableResult func append(_ slice: ArraySlice<UInt8>) -> Bool {
        guard !slice.isEmpty else { return false }
        return state.withLock { s in
            let rem = maxBytes - s.data.count; if rem <= 0 { s.exceeded = true; return true }
            if slice.count > rem { s.data.append(contentsOf: slice.prefix(rem)); s.exceeded = true; return true }
            s.data.append(contentsOf: slice); return false
        }
    }
    func snapshot() -> (data: Data, exceeded: Bool) { state.withLock { $0 } }
    func safeUTF8Text() -> String { let s = snapshot(); return Self.safeUTF8Text(from: s.data, truncated: s.exceeded) }
    static func safeUTF8Text(from data: Data, truncated: Bool) -> String {
        guard !data.isEmpty else { return "" }; let text = String(decoding: data, as: UTF8.self)
        guard truncated else { return text.trimmingCharacters(in: .whitespacesAndNewlines) }
        guard let br = text.lastIndex(where: { $0.unicodeScalars.contains { v in v.value == 32 || v.value == 9 || v.value == 10 || v.value == 13 || v.value == 0x2028 || v.value == 0x2029 } }) else { return "" }
        return String(text[..<br]).trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

final class ProcessTerminationGuard: Sendable {
    enum StopReason: Equatable, Sendable { case none, completed, timeout, cancelled, outputLimitExceeded }
    private struct State: Sendable { var started = false, pid: pid_t = 0, reason: StopReason = .none, signaled = false, reaped = false, killToken: UInt64 = 0 }
    private let state = OSAllocatedUnfairLock(initialState: State()), process: Process
    init(process: Process) { self.process = process }
    var stopReason: StopReason { state.withLock { $0.reason } }
    private func trigger(_ mutate: @Sendable (inout State) -> Void) {
        if let (pid, token) = state.withLock({ s -> (pid_t, UInt64)? in
            mutate(&s); guard s.started && !s.signaled && !s.reaped && s.reason != .none && s.reason != .completed && s.pid > 0 else { return nil }
            s.signaled = true; _ = Darwin.kill(s.pid, SIGTERM); s.killToken &+= 1; return (s.pid, s.killToken)
        }) { DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 0.35) { [weak self] in self?.state.withLock { s in if s.started && !s.reaped && s.pid == pid && s.killToken == token { _ = Darwin.kill(pid, SIGKILL) } } } }
    }
    func markStarted() { let pid = process.processIdentifier; trigger { $0.started = true; $0.pid = pid } }
    func abort(reason: StopReason) { trigger { if $0.reason == .none { $0.reason = reason } } }
    @discardableResult func markLogicalCompletion() -> Bool { state.withLock { guard $0.reason == .none else { return false }; $0.reason = .completed; return true } }
    func markReaped() { state.withLock { $0.reaped = true; $0.killToken &+= 1 } }
    private static func waitExitEvent(pid: pid_t, seconds: TimeInterval) {
        guard seconds > 0 && pid > 0 else { return }; let kq = kqueue(); guard kq >= 0 else { Thread.sleep(forTimeInterval: min(seconds, 0.05)); return }; defer { Darwin.close(kq) }
        var ev = kevent(ident: UInt(pid), filter: Int16(EVFILT_PROC), flags: UInt16(EV_ADD | EV_ONESHOT), fflags: UInt32(NOTE_EXIT), data: 0, udata: nil), out = kevent()
        let ns = Int64(seconds * 1_000_000_000); var ts = timespec(tv_sec: Int(ns / 1_000_000_000), tv_nsec: Int(ns % 1_000_000_000)); _ = kevent(kq, &ev, 1, &out, 1, &ts)
    }
    func ensureReaped(gracePeriodSeconds: TimeInterval = 0.0) {
        let info = state.withLock { ($0.started, $0.pid, $0.reaped, $0.signaled) }; guard info.0 && !info.2 else { return }
        if gracePeriodSeconds > 0 && !info.3 && process.isRunning { Self.waitExitEvent(pid: info.1, seconds: gracePeriodSeconds) }
        if process.isRunning {
            state.withLock { s in if !s.reaped && !s.signaled && s.pid > 0 { s.signaled = true; _ = Darwin.kill(s.pid, SIGTERM) } }
            if process.isRunning { Self.waitExitEvent(pid: info.1, seconds: 0.35) }
            state.withLock { s in if !s.reaped && s.pid > 0 && process.isRunning { _ = Darwin.kill(s.pid, SIGKILL) } }
        }
        process.waitUntilExit(); markReaped()
    }
}

enum ProcessRunner {
    static let defaultMaxStdoutBytes = 1_048_576, defaultMaxStderrBytes = 16_384, neutralWorkingDirectory = "/"
    static func disableSIGPIPE(on fd: Int32) { _ = fcntl(fd, F_SETNOSIGPIPE, 1) }
    private static func check(_ r: ProcessTerminationGuard.StopReason) throws { if r == .timeout { throw ProcessRunnerError.timeout }; if r == .cancelled { throw ProcessRunnerError.cancelled }; if r == .outputLimitExceeded { throw ProcessRunnerError.outputLimitExceeded } }

    private static func runCore<T: Sendable>(
        executablePath: String, arguments: [String], environment: [String: String], cwd: String?, timeoutSeconds: TimeInterval, maxStderrBytes: Int, interactive: Bool, graceSeconds: TimeInterval, initialWrite: Data? = nil,
        onStdout: @escaping @Sendable (ArraySlice<UInt8>, (Data) throws -> Void) throws -> T?,
        onFinish: @escaping @Sendable (Process, ProcessTerminationGuard, BoundedDataBuffer, Bool, Bool, (Data) throws -> Void, () -> Void) throws -> T
    ) async throws -> T {
        let p = Process(); p.executableURL = URL(fileURLWithPath: executablePath); p.arguments = arguments; p.environment = environment
        if let cwd { p.currentDirectoryURL = URL(fileURLWithPath: cwd, isDirectory: true) }
        let outP = Pipe(), errP = Pipe(), inP: Pipe? = interactive ? Pipe() : nil; p.standardOutput = outP; p.standardError = errP
        if let inP { p.standardInput = inP; disableSIGPIPE(on: inP.fileHandleForWriting.fileDescriptor) } else { p.standardInput = FileHandle.nullDevice }
        let g = ProcessTerminationGuard(process: p)
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { cont in
                DispatchQueue.global(qos: .utility).async {
                    cont.resume(with: Result {
                        if g.stopReason == .cancelled { throw ProcessRunnerError.cancelled }
                        let errBuf = BoundedDataBuffer(maxBytes: maxStderrBytes)
                        var outFD = outP.fileHandleForReading.fileDescriptor, errFD = errP.fileHandleForReading.fileDescriptor
                        defer { try? inP?.fileHandleForWriting.close(); g.ensureReaped(gracePeriodSeconds: graceSeconds); try? outP.fileHandleForReading.close(); try? errP.fileHandleForReading.close() }
                        func closeChild() { try? inP?.fileHandleForReading.close(); try? outP.fileHandleForWriting.close(); try? errP.fileHandleForWriting.close() }
                        do { try p.run(); g.markStarted(); closeChild() } catch { closeChild(); throw ProcessRunnerError.launchFailed }
                        let deadline = UptimeClock.now() + timeoutSeconds, tw = DispatchWorkItem { g.abort(reason: .timeout) }
                        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + timeoutSeconds, execute: tw); defer { tw.cancel() }
                        func drainErr() {
                            guard errFD >= 0, !errBuf.snapshot().exceeded else { return }; let end = min(deadline, UptimeClock.now() + 0.2); var b = [UInt8](repeating: 0, count: 4096)
                            while errFD >= 0 && UptimeClock.now() < end && (g.stopReason == .none || g.stopReason == .completed) {
                                var pf = pollfd(fd: errFD, events: Int16(POLLIN), revents: 0); let r = Darwin.poll(&pf, 1, Int32(max(1, min((end - UptimeClock.now()) * 1000, 50))))
                                if r < 0 { if errno == EINTR { continue }; break }; if r == 0 { continue }
                                let n = (pf.revents & Int16(POLLIN | POLLHUP)) != 0 ? Darwin.read(errFD, &b, b.count) : 0
                                if n > 0 { if errBuf.append(b[0..<n]) { break } } else if n == 0 || errno != EINTR { errFD = -1; break }
                            }
                        }
                        func writeFrame(_ d: Data) throws { do { try inP!.fileHandleForWriting.write(contentsOf: d) } catch { try? inP!.fileHandleForWriting.close(); drainErr(); throw error } }
                        if let initialWrite { try writeFrame(initialWrite) }
                        var rb = [UInt8](repeating: 0, count: interactive ? 4096 : 16_384), postExit: TimeInterval?
                        while outFD >= 0 || (!interactive && errFD >= 0) {
                            if g.stopReason == .timeout || g.stopReason == .cancelled || g.stopReason == .outputLimitExceeded { break }
                            let now = UptimeClock.now(); if now >= deadline { g.abort(reason: .timeout); break }
                            if !interactive && !p.isRunning { let cap = postExit ?? min(deadline, now + 0.5); postExit = cap; if now >= cap { break } }
                            var pfds = [pollfd](), sI: Int?, eI: Int?
                            if outFD >= 0 { sI = pfds.count; pfds.append(pollfd(fd: outFD, events: Int16(POLLIN), revents: 0)) }
                            if errFD >= 0 { eI = pfds.count; pfds.append(pollfd(fd: errFD, events: Int16(POLLIN), revents: 0)) }
                            let r = Darwin.poll(&pfds, nfds_t(pfds.count), Int32(min(max((min(deadline, postExit ?? deadline) - now) * 1000, 1), interactive ? 500 : 250)))
                            if r < 0 { if errno == EINTR { continue }; break }; if r == 0 { continue }
                            if let i = eI, pfds[i].revents != 0 { let n = Darwin.read(errFD, &rb, rb.count); if n > 0 { if errBuf.append(rb[0..<n]) && !interactive && !p.isRunning { errFD = -1 } } else if n == 0 || errno != EINTR { errFD = -1 } }
                            if let i = sI, pfds[i].revents != 0 { let n = Darwin.read(outFD, &rb, rb.count); if n > 0 { if let done = try onStdout(rb[0..<n], writeFrame) { _ = g.markLogicalCompletion(); return done } } else if n == 0 || errno != EINTR { outFD = -1 } }
                        }
                        return try onFinish(p, g, errBuf, outFD < 0, errFD < 0, writeFrame, drainErr)
                    })
                }
            }
        } onCancel: { g.abort(reason: .cancelled) }
    }

    static func runOneShot(executablePath: String, arguments: [String], environment: [String: String], timeoutSeconds: TimeInterval, maxStdoutBytes: Int = defaultMaxStdoutBytes, maxStderrBytes: Int = defaultMaxStderrBytes, currentDirectoryPath: String? = nil) async throws -> ProcessResult {
        let outBuf = BoundedDataBuffer(maxBytes: maxStdoutBytes)
        return try await runCore(executablePath: executablePath, arguments: arguments, environment: environment, cwd: currentDirectoryPath, timeoutSeconds: timeoutSeconds, maxStderrBytes: maxStderrBytes, interactive: false, graceSeconds: 0,
            onStdout: { s, _ -> ProcessResult? in if outBuf.append(s) { throw ProcessRunnerError.outputLimitExceeded }; return nil },
            onFinish: { p, g, errBuf, outEOF, errEOF, _, _ in
                if outEOF && errEOF && g.markLogicalCompletion() { p.waitUntilExit(); g.markReaped() } else { g.ensureReaped() }
                try check(g.stopReason); let out = outBuf.snapshot(); if out.exceeded { throw ProcessRunnerError.outputLimitExceeded }
                let err = errBuf.snapshot(); return ProcessResult(exitCode: p.terminationStatus, stdout: out.data, stderr: err.data, stderrTruncated: err.exceeded)
            })
    }

    private final class LineBuf: @unchecked Sendable { var line = Data(), total = 0, lines = 0 }

    static func runLineSession<T: Sendable>(provider: ProviderID, executablePath: String, arguments: [String], environment: [String: String], timeoutSeconds: TimeInterval, maxLineBytes: Int, maxTotalStdoutBytes: Int, maxLines: Int, initialWrite: Data, onLine: @escaping @Sendable (Data, Bool, (Data) throws -> Void) throws -> T?) async throws -> T {
        let buf = LineBuf()
        @Sendable func dispatch(_ raw: Data, eof: Bool, write: (Data) throws -> Void) throws -> T? { var s = raw; if s.last == 13 { s.removeLast() }; guard !s.isEmpty else { return nil }; buf.lines += 1; if buf.lines > maxLines { throw ProcessRunnerError.outputLimitExceeded }; return try onLine(s, eof, write) }
        do {
            return try await runCore(executablePath: executablePath, arguments: arguments, environment: environment, cwd: neutralWorkingDirectory, timeoutSeconds: timeoutSeconds, maxStderrBytes: defaultMaxStderrBytes, interactive: true, graceSeconds: 0.15, initialWrite: initialWrite,
                onStdout: { slice, write in
                    buf.total += slice.count; if buf.total > maxTotalStdoutBytes { throw ProcessRunnerError.outputLimitExceeded }; buf.line.append(contentsOf: slice); var start = buf.line.startIndex
                    while let nl = buf.line[start...].firstIndex(of: 10) { if nl - start > maxLineBytes { throw ProcessRunnerError.outputLimitExceeded }; let item = Data(buf.line[start..<nl]); start = nl + 1; if let val = try dispatch(item, eof: false, write: write) { return val } }
                    if start > buf.line.startIndex { buf.line.removeSubrange(buf.line.startIndex..<start) }; if buf.line.count > maxLineBytes { throw ProcessRunnerError.outputLimitExceeded }; return nil
                },
                onFinish: { _, g, errBuf, _, _, write, drain in
                    if !buf.line.isEmpty, let val = try dispatch(buf.line, eof: true, write: write) { _ = g.markLogicalCompletion(); return val }
                    try check(g.stopReason); drain(); g.ensureReaped(gracePeriodSeconds: 0.15); try check(g.stopReason); throw ProviderError.classifyFailure(provider: provider, rawDetail: errBuf.safeUTF8Text())
                })
        } catch let e as ProviderError { throw e } catch let e as ProcessRunnerError { throw ProviderError.from(e, provider: provider) } catch { throw ProviderError.classifyFailure(provider: provider, rawDetail: error.localizedDescription) }
    }
}
