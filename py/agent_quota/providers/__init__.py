"""One module per provider, so different agents can port and own them independently.

`default_providers()` keeps the Swift order (`ProviderRegistry` in Models.swift): Codex, Claude Code, Antigravity.
Each provider has `provider` (models.Provider) and `fetch()` → ProviderSnapshot, raising ProviderError.
"""


def default_providers():
    from .antigravity import AntigravityProvider
    from .claude_code import ClaudeCodeProvider
    from .codex import CodexProvider
    return [CodexProvider(), ClaudeCodeProvider(), AntigravityProvider()]
