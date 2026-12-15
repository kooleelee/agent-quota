enum ProviderRegistry {
    static func makeDefaultProviders(version: String) -> [any UsageProvider] {
        [CodexProvider(clientVersion: version), ClaudeCodeProvider(), AntigravityProvider()]
    }
}
