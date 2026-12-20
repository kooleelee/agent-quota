"""Version (synced from plugin.yaml via build_support.py --update-docs) and query budgets."""
VERSION = '3.1.0'
CODEX_SECONDS, CLAUDE_SECONDS, AUTH_SECONDS, AGY_SECONDS = 20.0, 20.0, 4.0, 22.0
QUERY_TIMEOUT = max(CODEX_SECONDS, CLAUDE_SECONDS + AUTH_SECONDS, AGY_SECONDS) + 4
