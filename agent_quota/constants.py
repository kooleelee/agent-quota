"""Version and query budgets.

VERSION must equal `version:` in plugin.yaml: change plugin.yaml, then run
`/usr/bin/python3 -B build_support.py --update-docs`, which rewrites this line too.
"""
VERSION = '3.0.0'

# Seconds each provider may take; Claude Code adds AUTH_SECONDS for `claude auth status` after a failure.
CODEX_SECONDS, CLAUDE_SECONDS, AUTH_SECONDS = 20.0, 20.0, 4.0
AGY_SECONDS = 22.0
# What a caller should allow for a whole report (the providers run at the same time).
QUERY_TIMEOUT = max(CODEX_SECONDS, CLAUDE_SECONDS + AUTH_SECONDS, AGY_SECONDS) + 4
