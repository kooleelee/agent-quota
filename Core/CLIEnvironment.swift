import Foundation
import CFNetwork
import Darwin

struct ResolvedExecutable: Equatable, Sendable {
    let executablePath: String
    /// Validated parent directories (both original symlink bin dir and resolved target dir).
    let extraSafePathDirs: [String]

    init(executablePath: String, extraSafePathDirs: [String]) {
        self.executablePath = executablePath
        self.extraSafePathDirs = extraSafePathDirs
    }
}

/// Safe CLI path discovery and whitelisted child-process environment construction.
enum CLIEnvironment {
    static let systemSafePaths = [
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin"
    ]

    static let trustedToolPaths: [String] = {
        let home = NSHomeDirectory()
        return [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "\(home)/.local/bin",
            "\(home)/.cargo/bin",
            "\(home)/.npm-global/bin",
            "\(home)/.volta/bin",
            "\(home)/.asdf/shims",
            "\(home)/.local/share/mise/shims",
            "\(home)/Library/pnpm",
            "\(home)/.bun/bin",
            "/Applications/Antigravity.app/Contents/Resources/app/bin"
        ]
    }()

    private static let forbiddenTempPrefixes: [String] = {
        var prefixes = [
            "/tmp",
            "/private/tmp",
            "/var/tmp",
            "/private/var/tmp",
            "/var/folders",
            "/private/var/folders"
        ]
        let rawTmp = URL(fileURLWithPath: NSTemporaryDirectory()).standardized.path.lowercased()
        let resolvedTmp = URL(fileURLWithPath: NSTemporaryDirectory()).resolvingSymlinksInPath().path.lowercased()
        for p in [rawTmp, resolvedTmp] where !p.isEmpty && p != "/" {
            let trimmed = p.hasSuffix("/") ? String(p.dropLast()) : p
            if !prefixes.contains(trimmed) {
                prefixes.append(trimmed)
            }
        }
        return prefixes
    }()

    private static let allowedEnvironmentKeys: Set<String> = [
        "HOME",
        "USER",
        "LOGNAME",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_CACHE_HOME",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy"
    ]

    private static let proxyEnvironmentKeys = ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"]

    /// Fail closed rather than accidentally querying the default account. Never forward
    /// one provider's configuration override to another provider or to a client command.
    static func providerEnvironment(_ provider: ProviderID, extraSafePathDirs: [String]) throws -> [String: String] {
        let sourceEnv = ProcessInfo.processInfo.environment
        #if QUOTA_FIXTURES
        let allowTempForTesting = true
        #else
        let allowTempForTesting = false
        #endif
        var env = whitelistedEnvironment(sourceEnv: sourceEnv, extraSafePathDirs: extraSafePathDirs)
        let key: String
        switch provider {
        case .codex: key = "CODEX_HOME"
        case .claudeCode: key = "CLAUDE_CONFIG_DIR"
        case .antigravity: return env
        }
        if let path = sourceEnv[key], !path.isEmpty {
            var info = stat()
            guard path.hasPrefix("/"), !path.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains),
                  let dir = safeCanonicalDirectory(path, allowTempForTesting: allowTempForTesting),
                  stat(dir, &info) == 0, info.st_uid == getuid(), info.st_mode & 0o022 == 0 else {
                throw ProviderError(provider: provider, kind: .invalidConfiguration)
            }
            env[key] = dir
        }
        return env
    }

    /// `systemProxySettings`: the macOS network proxy settings to fall back on; nil reads the current ones.
    static func whitelistedEnvironment(
        sourceEnv: [String: String] = ProcessInfo.processInfo.environment,
        extraSafePathDirs: [String] = [],
        systemProxySettings: [String: Any]? = nil
    ) -> [String: String] {
        var env: [String: String] = [:]
        for key in allowedEnvironmentKeys {
            if let value = sourceEnv[key], !value.isEmpty {
                env[key] = value
            }
        }
        // Hosts without a shell get no proxy variables, while the CLIs only read those variables and
        // ignore the macOS proxy settings. Explicit variables always win; otherwise mirror the system HTTP(S) proxy.
        if !proxyEnvironmentKeys.contains(where: { env[$0] != nil }) {
            let settings = systemProxySettings ?? currentSystemProxySettings()
            env.merge(systemProxyEnvironment(from: settings)) { current, _ in current }
        }
        if env["HOME"] == nil {
            env["HOME"] = NSHomeDirectory()
        }
        if env["LANG"] == nil {
            env["LANG"] = "en_US.UTF-8"
        }

        // Put system directories first, then canonicalized extra dirs (e.g. nvm/fnm bin dir containing matching `node`),
        // then standard trusted tool directories. Never inject uncanonicalized symlink paths into PATH.
        var pathParts = systemSafePaths
        for dir in extraSafePathDirs + trustedToolPaths {
            // Use the very path that was checked; resolving the symlink again could pick up a swapped target.
            guard let canonical = safeCanonicalDirectory(dir) else { continue }
            if !pathParts.contains(canonical) {
                pathParts.append(canonical)
            }
        }
        env["PATH"] = pathParts.joined(separator: ":")
        return env
    }

    /// Searched only after every other location: Claude Code's older per-user install
    /// (~/.claude/local/claude, a wrapper that runs `node`). Last, so a leftover copy never shadows the claude in use.
    static var legacyFallbackPaths: [String] {
        ["\(NSHomeDirectory())/.claude/local"]
    }

    /// The current macOS proxy settings (System Settings → Network → Proxies); empty when unavailable.
    static func currentSystemProxySettings() -> [String: Any] {
        guard let settings = CFNetworkCopySystemProxySettings()?.takeRetainedValue() as? [String: Any] else {
            return [:]
        }
        return settings
    }

    /// Proxy variables matching the enabled HTTP / HTTPS proxies in `settings`. Hosts and ports are validated;
    /// credentials, SOCKS and automatic proxy configuration (PAC) are not carried over.
    static func systemProxyEnvironment(from settings: [String: Any]) -> [String: String] {
        func proxyURL(_ prefix: String) -> String? {
            guard (settings["\(prefix)Enable"] as? NSNumber)?.boolValue == true,
                  let rawHost = (settings["\(prefix)Proxy"] as? String)?.trimmingCharacters(in: .whitespaces),
                  let port = (settings["\(prefix)Port"] as? NSNumber)?.intValue,
                  (1...65_535).contains(port)
            else { return nil }
            let host: String
            if rawHost.range(of: #"^[A-Za-z0-9.\-]{1,253}$"#, options: .regularExpression) != nil {
                host = rawHost
            } else if rawHost.range(of: #"^[0-9A-Fa-f:]{2,39}$"#, options: .regularExpression) != nil {
                host = "[\(rawHost)]"
            } else {
                return nil
            }
            return "http://\(host):\(port)"
        }

        var env: [String: String] = [:]
        if let https = proxyURL("HTTPS") {
            env["HTTPS_PROXY"] = https
            env["https_proxy"] = https
        }
        if let http = proxyURL("HTTP") {
            env["HTTP_PROXY"] = http
            env["http_proxy"] = http
        }
        guard !env.isEmpty else { return [:] }

        var noProxy = ["localhost", "127.0.0.1", "::1"]
        for raw in ((settings["ExceptionsList"] as? [String]) ?? []).prefix(64) {
            var entry = raw.trimmingCharacters(in: .whitespaces)
            if entry.hasPrefix("*.") { entry = String(entry.dropFirst()) }
            guard entry.range(of: #"^[A-Za-z0-9.\-:/]{1,253}$"#, options: .regularExpression) != nil,
                  !noProxy.contains(entry)
            else { continue }
            noProxy.append(entry)
        }
        let joined = noProxy.joined(separator: ",")
        env["NO_PROXY"] = joined
        env["no_proxy"] = joined
        return env
    }

    /// Keep both the original bin directory and the resolved parent for Node shims.
    static func findExecutableResolved(named name: String) -> ResolvedExecutable? {
        func probeDirectory(_ dir: String) -> ResolvedExecutable? {
            guard dir.hasPrefix("/") else { return nil }
            let candidate = (dir as NSString).appendingPathComponent(name)
            // Fast check via lstat (never follows symlinks): skips walking ancestors of directories where the CLI
            // does not even exist, without changing security checks for any path that exists.
            var probeStat = stat()
            guard lstat(candidate, &probeStat) == 0 else { return nil }
            guard isSafeDirectory(dir) else { return nil }
            return resolveWithSafeDirs(candidate: candidate)
        }

        for stage in [trustedToolPaths, systemSafePaths] {
            for dir in stage {
                if let resolved = probeDirectory(dir) { return resolved }
            }
        }

        for dir in dynamicVersionManagerPaths() {
            if let resolved = probeDirectory(dir) { return resolved }
        }
        if let inheritedPath = ProcessInfo.processInfo.environment["PATH"] {
            for rawDir in inheritedPath.split(separator: ":").map(String.init) {
                if let resolved = probeDirectory(rawDir) { return resolved }
            }
        }
        for dir in legacyFallbackPaths {
            if let resolved = probeDirectory(dir) { return resolved }
        }
        return nil
    }

    static func resolveProviderExecutable(named name: String) -> ResolvedExecutable? {
        #if QUOTA_FIXTURES
        // Never fall back to host tools when a fixture is missing or invalid.
        let directory = URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent()
        let path = directory.appendingPathComponent(name).path
        guard let (executable, parent) = validateExecutableWithParent(path, allowTempForTesting: true) else { return nil }
        return ResolvedExecutable(executablePath: executable, extraSafePathDirs: [parent])
        #else
        return findExecutableResolved(named: name)
        #endif
    }

    static func resolveWithSafeDirs(
        candidate: String,
        allowTempForTesting: Bool = false
    ) -> ResolvedExecutable? {
        guard let (validPath, canonicalResolvedParent) = validateExecutableWithParent(
            candidate,
            allowTempForTesting: allowTempForTesting
        ) else {
            return nil
        }
        let originalParent = URL(fileURLWithPath: candidate).deletingLastPathComponent().path
        var extraDirs: [String] = []
        // Always emit canonicalized paths so symlink TOCTOU cannot enter PATH, while keeping
        // canonicalOriginalParent so nvm/npm-global shims still locate sibling `bin/node`.
        if originalParent == canonicalResolvedParent {
            extraDirs.append(canonicalResolvedParent)
        } else {
            if let canonicalOriginalParent = safeCanonicalDirectory(originalParent, allowTempForTesting: allowTempForTesting) {
                extraDirs.append(canonicalOriginalParent)
            }
            if !extraDirs.contains(canonicalResolvedParent) {
                extraDirs.append(canonicalResolvedParent)
            }
        }
        return ResolvedExecutable(executablePath: validPath, extraSafePathDirs: extraDirs)
    }

    /// Bounded safe discovery of common nvm & fnm Node installation bin directories.
    private static func dynamicVersionManagerPaths(maxEntries: Int = 64) -> [String] {
        let fm = FileManager.default
        let home = NSHomeDirectory()
        var results: [String] = []

        // ~/.nvm/versions/node/<ver>/bin (newest version first)
        let nvmRoot = "\(home)/.nvm/versions/node"
        if isSafeDirectory(nvmRoot),
           let entries = try? fm.contentsOfDirectory(atPath: nvmRoot)
        {
            let sorted = entries.sorted { $0.localizedStandardCompare($1) == .orderedDescending }
            for entry in sorted.prefix(maxEntries) {
                let binDir = "\(nvmRoot)/\(entry)/bin"
                if isSafeDirectory(binDir) {
                    results.append(binDir)
                }
            }
        }

        // ~/.local/share/fnm/node-versions/<ver>/installation/bin
        let fnmRoot = "\(home)/.local/share/fnm/node-versions"
        if isSafeDirectory(fnmRoot),
           let entries = try? fm.contentsOfDirectory(atPath: fnmRoot)
        {
            let sorted = entries.sorted { $0.localizedStandardCompare($1) == .orderedDescending }
            for entry in sorted.prefix(maxEntries) {
                let binDir = "\(fnmRoot)/\(entry)/installation/bin"
                if isSafeDirectory(binDir) {
                    results.append(binDir)
                }
            }
        }

        return results
    }

    private static func isSafeDirectory(_ path: String) -> Bool {
        safeCanonicalDirectory(path) != nil
    }

    /// Shared ownership & writability check: owned by current user or root; not world-writable; group-writable only
    /// for wheel (0) or admin (80, Homebrew `/opt/homebrew/bin` compatibility).
    private static func isSafeOwnerAndMode(
        _ st: stat,
        uid: uid_t,
        allowSystemTempRoot: Bool = false
    ) -> Bool {
        guard st.st_uid == uid || st.st_uid == 0 else { return false }
        if !allowSystemTempRoot {
            if (st.st_mode & S_IWOTH) != 0 { return false }
            if (st.st_mode & S_IWGRP) != 0, st.st_gid != 0 && st.st_gid != 80 { return false }
        }
        return true
    }

    private static func isSystemTempRoot(_ path: String) -> Bool {
        path == "/tmp" || path == "/private/tmp" || path == "/var/tmp" || path == "/private/var/tmp"
    }

    /// Validates every lexical prefix component BEFORE symlink resolution using `lstat`.
    /// Prevents symlinks placed inside untrusted/temp directories (e.g. `/tmp/link -> /opt/homebrew/bin`)
    /// from bypassing `forbiddenTempPrefixes` and ancestor ownership/permission checks.
    private static func validateLexicalPrefixChain(
        _ rawPath: String,
        allowLeafRegularFile: Bool,
        allowTempForTesting: Bool
    ) -> Bool {
        guard rawPath.hasPrefix("/") else { return false }
        // Reject raw `..` traversal components BEFORE `URL.standardized` folds them lexically.
        if rawPath.split(separator: "/").contains("..") {
            return false
        }
        let standardized = URL(fileURLWithPath: rawPath).standardized.path
        if !allowTempForTesting && isInsideForbiddenTemp(standardized) {
            return false
        }

        let uid = getuid()
        var current = URL(fileURLWithPath: standardized)
        var isLeaf = true

        while true {
            let p = current.path
            var st = stat()
            guard lstat(p, &st) == 0 else { return false }

            let fileType = st.st_mode & S_IFMT
            if fileType == S_IFLNK {
                guard st.st_uid == uid || st.st_uid == 0 else { return false }
            } else if fileType == S_IFDIR {
                guard isSafeOwnerAndMode(st, uid: uid, allowSystemTempRoot: allowTempForTesting && isSystemTempRoot(p)) else {
                    return false
                }
            } else if isLeaf && allowLeafRegularFile && fileType == S_IFREG {
                guard isSafeOwnerAndMode(st, uid: uid) else { return false }
            } else {
                return false
            }

            isLeaf = false
            if p == "/" { break }
            let parent = current.deletingLastPathComponent()
            if parent.path == p { break }
            current = parent
        }
        return true
    }

    /// Check the lexical and resolved ancestor chains. Return the checked path without resolving it again.
    static func safeCanonicalDirectory(_ path: String, allowTempForTesting: Bool = false) -> String? {
        guard validateLexicalPrefixChain(path, allowLeafRegularFile: false, allowTempForTesting: allowTempForTesting) else {
            return nil
        }
        let resolved = URL(fileURLWithPath: path).resolvingSymlinksInPath().path

        if !allowTempForTesting && isInsideForbiddenTemp(resolved) {
            return nil
        }

        let uid = getuid()
        var current = URL(fileURLWithPath: resolved)

        while true {
            let p = current.path
            var st = stat()
            guard stat(p, &st) == 0,
                  (st.st_mode & S_IFMT) == S_IFDIR,
                  isSafeOwnerAndMode(st, uid: uid, allowSystemTempRoot: allowTempForTesting && isSystemTempRoot(p))
            else { return nil }
            if p == "/" { break }
            let parent = current.deletingLastPathComponent()
            if parent.path == p { break }
            current = parent
        }
        return resolved
    }

    private static func validateExecutableWithParent(
        _ path: String,
        allowTempForTesting: Bool
    ) -> (executablePath: String, canonicalParent: String)? {
        guard validateLexicalPrefixChain(path, allowLeafRegularFile: true, allowTempForTesting: allowTempForTesting) else {
            return nil
        }
        let resolvedURL = URL(fileURLWithPath: path).resolvingSymlinksInPath()
        let resolved = resolvedURL.path

        let parentDir = resolvedURL.deletingLastPathComponent().path
        guard let canonicalParent = safeCanonicalDirectory(parentDir, allowTempForTesting: allowTempForTesting) else {
            return nil
        }

        var st = stat()
        guard stat(resolved, &st) == 0,
              (st.st_mode & S_IFMT) == S_IFREG,
              isSafeOwnerAndMode(st, uid: getuid()),
              access(resolved, X_OK) == 0
        else { return nil }
        return (resolved, canonicalParent)
    }

    static func isInsideForbiddenTemp(_ resolvedPath: String) -> Bool {
        let lower = resolvedPath.lowercased()
        for prefix in forbiddenTempPrefixes {
            if lower == prefix || lower.hasPrefix(prefix + "/") {
                return true
            }
        }
        return false
    }
}
