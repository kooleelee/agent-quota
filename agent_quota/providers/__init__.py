"""Provider registry in Swift 2.x display order: Codex, Claude Code, Antigravity."""


def default_providers():
    from .antigravity import AntigravityProvider
    from .claude_code import ClaudeCodeProvider
    from .codex import CodexProvider
    return [CodexProvider(), ClaudeCodeProvider(), AntigravityProvider()]
