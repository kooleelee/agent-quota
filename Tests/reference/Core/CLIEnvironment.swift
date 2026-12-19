import Foundation
import Darwin
import os

struct ResolvedExecutable: Equatable, Sendable { let executablePath: String, extraSafePathDirs: [String] }

enum CLIEnvironment {
    private static let homeDir = NSHomeDirectory()
    static let systemSafePaths = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    static let trustedToolPaths = ["/opt/homebrew/bin", "/usr/local/bin", "\(homeDir)/.local/bin", "\(homeDir)/.cargo/bin", "\(homeDir)/.npm-global/bin", "\(homeDir)/.volta/bin", "\(homeDir)/.asdf/shims", "\(homeDir)/.local/share/mise/shims", "\(homeDir)/Library/pnpm", "\(homeDir)/.bun/bin", "/Applications/Antigravity.app/Contents/Resources/app/bin"]
    static var legacyFallbackPaths: [String] { ["\(homeDir)/.claude/local"] }
    private static let versionManagerRoots = [("\(homeDir)/.nvm/versions/node", "bin"), ("\(homeDir)/Library/Application Support/fnm/node-versions", "installation/bin"), ("\(homeDir)/.local/share/fnm/node-versions", "installation/bin")]
    private static let forbiddenTempPrefixes: [String] = {
        var ps = ["/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp", "/var/folders", "/private/var/folders"]
        for raw in [URL(fileURLWithPath: NSTemporaryDirectory()).standardized.path, URL(fileURLWithPath: NSTemporaryDirectory()).resolvingSymlinksInPath().path] {
            var p = raw.lowercased(); while p.count > 1 && p.hasSuffix("/") { p.removeLast() }; if !p.isEmpty && p != "/" && !ps.contains(p) { ps.append(p) }
        }
        return ps
    }()
    private static let allowedEnvKeys = ["HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy"]
    private static let proxyKeys = ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"]
    #if QUOTA_FIXTURES
    private static let allowsFixtureTemp = true
    #else
    private static let allowsFixtureTemp = false
    #endif
    private static let proxyCache = OSAllocatedUnfairLock(initialState: (stamp: -1.0, env: [String: String]()))
    private static let cachedTrustedDirs = trustedToolPaths.compactMap { safeCanonicalDirectory($0, allowTempForTesting: allowsFixtureTemp) }
    private static let cachedBasePath = (systemSafePaths + cachedTrustedDirs.filter { !systemSafePaths.contains($0) }).joined(separator: ":")

    @inline(__always) private static func posixEnv(_ key: String) -> String? { guard let p = getenv(key), p.pointee != 0 else { return nil }; return String(cString: p) }

    static func providerEnvironment(_ provider: ProviderID, extraSafePathDirs: [String]) throws -> [String: String] {
        var env = [String: String](minimumCapacity: 18)
        for k in allowedEnvKeys { if let v = posixEnv(k) { env[k] = v } }
        if !proxyKeys.contains(where: { env[$0] != nil }) {
            let now = UptimeClock.now()
            for (k, v) in proxyCache.withLock({ c -> [String: String] in if now - c.stamp >= 1.0 || c.stamp < 0 { c.env = systemProxyEnvironment(from: currentSystemProxySettings()); c.stamp = now }; return c.env }) where env[k] == nil { env[k] = v }
        }
        env["HOME"] = env["HOME"] ?? homeDir; env["LANG"] = env["LANG"] ?? "en_US.UTF-8"
        if extraSafePathDirs.isEmpty || extraSafePathDirs.allSatisfy({ systemSafePaths.contains($0) }) { env["PATH"] = cachedBasePath }
        else {
            var parts = systemSafePaths
            for d in extraSafePathDirs { if let c = safeCanonicalDirectory(d, allowTempForTesting: allowsFixtureTemp), !parts.contains(c) { parts.append(c) } }
            for c in cachedTrustedDirs where !parts.contains(c) { parts.append(c) }; env["PATH"] = parts.joined(separator: ":")
        }
        if let key = provider.configVariable, let path = posixEnv(key) {
            var info = stat()
            guard path.hasPrefix("/"), !path.utf8.contains(where: { $0 < 32 || $0 == 127 }), let dir = safeCanonicalDirectory(path, allowTempForTesting: allowsFixtureTemp),
                  stat(dir, &info) == 0, info.st_uid == getuid(), info.st_mode & 0o022 == 0 else { throw ProviderError(provider: provider, kind: .invalidConfiguration) }
            env[key] = dir
        }
        return env
    }

    static func currentSystemProxySettings() -> [String: Any] {
        typealias Fn = @convention(c) () -> Unmanaged<CFDictionary>?
        guard let h = dlopen("/System/Library/Frameworks/CFNetwork.framework/CFNetwork", RTLD_LAZY), let sym = dlsym(h, "CFNetworkCopySystemProxySettings") else { return [:] }
        return (unsafeBitCast(sym, to: Fn.self)()?.takeRetainedValue() as? [String: Any]) ?? [:]
    }

    static func systemProxyEnvironment(from settings: [String: Any]) -> [String: String] {
        func proxyURL(_ pfx: String) -> String? {
            guard (settings["\(pfx)Enable"] as? NSNumber)?.boolValue == true, var raw = settings["\(pfx)Proxy"] as? String,
                  let portNum = settings["\(pfx)Port"] as? NSNumber, CFGetTypeID(portNum) != CFBooleanGetTypeID(), (1...65_535).contains(portNum.intValue) else { return nil }
            return raw.withUTF8 { b in
                let r = asciiTrim(b, spacesOnly: true); guard !r.isEmpty else { return nil }
                let sub = UnsafeBufferPointer(start: b.baseAddress! + r.lowerBound, count: r.count)
                if sub.count <= 253 {
                    var lab = 0, prev: UInt8 = 46, ok = true
                    for c in sub { if c == 46 { if lab == 0 || prev == 45 { ok = false; break }; lab = 0 } else if isASCIIDigit(c) || isASCIIAlpha(c) || c == 45 { if lab == 0 && c == 45 { ok = false; break }; lab += 1; if lab > 63 { ok = false; break } } else { ok = false; break }; prev = c }
                    if ok && lab > 0 && prev != 45 { return "http://\(String(decoding: sub, as: UTF8.self)):\(portNum.intValue)" }
                }
                if (2...45).contains(sub.count) && sub.contains(58) && !sub.contains(where: { $0 < 32 || $0 == 127 }) {
                    let s = String(decoding: sub, as: UTF8.self); var addr = in6_addr()
                    if s.withCString({ inet_pton(AF_INET6, $0, &addr) == 1 }) { return "http://[\(s)]:\(portNum.intValue)" }
                }
                return nil
            }
        }
        var env = [String: String]()
        if let s = proxyURL("HTTPS") { env["HTTPS_PROXY"] = s; env["https_proxy"] = s }
        if let s = proxyURL("HTTP") { env["HTTP_PROXY"] = s; env["http_proxy"] = s }
        guard !env.isEmpty else { return [:] }
        var noProxy = ["localhost", "127.0.0.1", "::1"]
        for var raw in ((settings["ExceptionsList"] as? [String]) ?? []).prefix(64) {
            if let s: String = raw.withUTF8({ b in
                var r = asciiTrim(b, spacesOnly: true)
                if r.count >= 2 && b[r.lowerBound] == 42 && b[r.lowerBound + 1] == 46 { r = (r.lowerBound + 1)..<r.upperBound }
                guard (1...253).contains(r.count) else { return nil }
                let sub = UnsafeBufferPointer(start: b.baseAddress! + r.lowerBound, count: r.count)
                return sub.allSatisfy({ isASCIIDigit($0) || isASCIIAlpha($0) || $0 == 46 || $0 == 45 || $0 == 58 || $0 == 47 }) ? String(decoding: sub, as: UTF8.self) : nil
            }), !noProxy.contains(s) { noProxy.append(s) }
        }
        let j = noProxy.joined(separator: ","); env["NO_PROXY"] = j; env["no_proxy"] = j; return env
    }

    private static func listDir(_ path: String) -> [String] {
        guard let dp = opendir(path) else { return [] }; defer { closedir(dp) }; var out = [String]()
        while let ent = readdir(dp) { let n = withUnsafePointer(to: &ent.pointee.d_name) { String(cString: UnsafeRawPointer($0).assumingMemoryBound(to: CChar.self)) }; if n != "." && n != ".." { out.append(n) } }; return out
    }
    private static func naturalDesc(_ a: String, _ b: String) -> Bool {
        let ab = Array(a.utf8), bb = Array(b.utf8); var i = 0, j = 0
        while i < ab.count && j < bb.count {
            if isASCIIDigit(ab[i]) && isASCIIDigit(bb[j]) {
                var ia = i, ib = j, sa = i, sb = j; while ia < ab.count && isASCIIDigit(ab[ia]) { ia += 1 }; while ib < bb.count && isASCIIDigit(bb[ib]) { ib += 1 }
                while sa < ia && ab[sa] == 48 { sa += 1 }; while sb < ib && bb[sb] == 48 { sb += 1 }
                if ia - sa != ib - sb { return (ia - sa) > (ib - sb) }; for k in 0..<(ia - sa) where ab[sa + k] != bb[sb + k] { return ab[sa + k] > bb[sb + k] }; i = ia; j = ib
            } else { let ca = asciiLower(ab[i]), cb = asciiLower(bb[j]); if ca != cb { return ca > cb }; i += 1; j += 1 }
        }; return ab.count > bb.count
    }
    static func findExecutableResolved(named name: String) -> ResolvedExecutable? {
        var probed = [String](); probed.reserveCapacity(24)
        func probe(_ dir: String) -> ResolvedExecutable? { guard dir.hasPrefix("/"), !probed.contains(dir) else { return nil }; probed.append(dir); let cand = dir == "/" ? "/\(name)" : "\(dir)/\(name)"; var st = stat(); guard lstat(cand, &st) == 0, safeCanonicalDirectory(dir) != nil else { return nil }; return resolveWithSafeDirs(candidate: cand) }
        for d in trustedToolPaths + systemSafePaths { if let r = probe(d) { return r } }
        for (root, bin) in versionManagerRoots { var rst = stat(); guard lstat(root, &rst) == 0, safeCanonicalDirectory(root) != nil else { continue }; for e in listDir(root).sorted(by: naturalDesc).prefix(64) { if let r = probe("\(root)/\(e)/\(bin)") { return r } } }
        if let p = posixEnv("PATH") { for d in p.split(separator: ":") { if let r = probe(String(d)) { return r } } }
        for d in legacyFallbackPaths { if let r = probe(d) { return r } }; return nil
    }

    static func resolveProviderExecutable(named name: String) -> ResolvedExecutable? {
        #if QUOTA_FIXTURES
        return validateExec("\(parentDir(of: CommandLine.arguments[0]))/\(name)", allowTemp: true).map { ResolvedExecutable(executablePath: $0.0, extraSafePathDirs: [$0.1]) }
        #else
        return findExecutableResolved(named: name)
        #endif
    }
    static func resolveWithSafeDirs(candidate: String) -> ResolvedExecutable? {
        guard let (valid, parent) = validateExec(candidate, allowTemp: false) else { return nil }
        let orig = parentDir(of: candidate); var extra = [String]()
        if orig != parent, let co = safeCanonicalDirectory(orig) { extra.append(co) }; if !extra.contains(parent) { extra.append(parent) }
        return ResolvedExecutable(executablePath: valid, extraSafePathDirs: extra)
    }

    private static func parentDir(of path: String) -> String { var p = path; while p.count > 1 && p.hasSuffix("/") { p.removeLast() }; guard let s = p.lastIndex(of: "/") else { return "/" }; return s == p.startIndex ? "/" : String(p[..<s]) }
    private static func isSafeOwner(_ st: stat, uid: uid_t, tempRoot: Bool = false) -> Bool { (st.st_uid == uid || st.st_uid == 0) && (tempRoot || ((st.st_mode & S_IWOTH) == 0 && ((st.st_mode & S_IWGRP) == 0 || st.st_gid == 0 || st.st_gid == 80))) }
    private static func resolveAndValidate(_ raw: String, allowFile: Bool, allowTemp: Bool) -> (String, Bool)? {
        guard raw.hasPrefix("/"), !raw.utf8.contains(0) else { return nil }
        let parts = raw.split(separator: "/").map(String.init); guard !parts.contains("..") else { return nil }
        let uid = getuid(); var st = stat(); guard lstat("/", &st) == 0, (st.st_mode & S_IFMT) == S_IFDIR, isSafeOwner(st, uid: uid) else { return nil }
        var resolved = [String](), queue = Array(parts.reversed()), hops = 0, linkBuf = [CChar](repeating: 0, count: Int(PATH_MAX))
        while let comp = queue.popLast() {
            if comp.isEmpty || comp == "." { continue }; if comp == ".." { if !resolved.isEmpty { resolved.removeLast() }; continue }
            let cur = "/" + (resolved + [comp]).joined(separator: "/"); if !allowTemp && isInsideForbiddenTemp(cur) { return nil }
            guard lstat(cur, &st) == 0 else { return nil }; let ft = st.st_mode & S_IFMT
            if ft == S_IFLNK {
                guard (st.st_uid == uid || st.st_uid == 0) && hops < 40 else { return nil }; hops += 1
                let len = readlink(cur, &linkBuf, linkBuf.count - 1); guard len > 0 else { return nil }; linkBuf[len] = 0
                let target = linkBuf.withUnsafeBufferPointer { String(cString: $0.baseAddress!) }; guard !target.utf8.contains(0) else { return nil }
                if target.hasPrefix("/") { resolved.removeAll(keepingCapacity: true) }; queue.append(contentsOf: target.split(separator: "/").map(String.init).reversed())
            } else if ft == S_IFDIR {
                let l = cur.lowercased(); guard isSafeOwner(st, uid: uid, tempRoot: allowTemp && (l == "/tmp" || l == "/private/tmp" || l == "/var/tmp" || l == "/private/var/tmp")) else { return nil }; resolved.append(comp)
            } else if queue.isEmpty && allowFile && ft == S_IFREG { guard isSafeOwner(st, uid: uid) else { return nil }; return (cur, true) } else { return nil }
        }
        let final = resolved.isEmpty ? "/" : "/" + resolved.joined(separator: "/"); return (!allowTemp && isInsideForbiddenTemp(final)) ? nil : (final, false)
    }

    static func safeCanonicalDirectory(_ path: String, allowTempForTesting: Bool = false) -> String? { guard let (r, f) = resolveAndValidate(path, allowFile: false, allowTemp: allowTempForTesting), !f else { return nil }; return r }
    private static func validateExec(_ path: String, allowTemp: Bool) -> (String, String)? { guard let (r, f) = resolveAndValidate(path, allowFile: true, allowTemp: allowTemp), f, access(r, X_OK) == 0 else { return nil }; return (r, parentDir(of: r)) }
    static func isInsideForbiddenTemp(_ resolvedPath: String) -> Bool { let l = resolvedPath.lowercased(); return forbiddenTempPrefixes.contains { l == $0 || l.hasPrefix($0 + "/") } }
}
