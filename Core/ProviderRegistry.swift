import Foundation

public enum ProviderRegistry {
    public static func makeDefaultProviders(version: String) -> [any UsageProvider] {
        #if QUOTA_FIXTURES
        // Only test builds resolve siblings of the test executable, never the host CLIs.
        let directory = URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent()
        return [CodexProvider(testExecutablePath: directory.appendingPathComponent("codex").path, clientVersion: version),
                ClaudeCodeProvider(testExecutablePath: directory.appendingPathComponent("claude").path),
                AntigravityProvider(testExecutablePath: directory.appendingPathComponent("agy").path)]
        #else
        return [CodexProvider(timeoutSeconds: 20, clientVersion: version),
                ClaudeCodeProvider(), AntigravityProvider(timeoutSeconds: 22)]
        #endif
    }
}
