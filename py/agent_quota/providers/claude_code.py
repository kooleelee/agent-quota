"""NOT PORTED YET: Sources/Core/ClaudeCodeProvider.swift. See py/README.md, "Status".

Until then this keeps the Swift checks that come before the query, so a missing CLI or an
unsafe CLAUDE_CONFIG_DIR reads the same, and reports everything else as not ported.
"""
from .. import environment
from ..models import CLAUDE_CODE, CLI_NOT_FOUND, NOT_PORTED, ProviderError


class ClaudeCodeProvider:
    provider = CLAUDE_CODE

    def fetch(self):
        resolved = environment.resolve_provider_executable(CLAUDE_CODE.cli_name)
        if resolved is None:
            raise ProviderError(CLI_NOT_FOUND)
        environment.provider_environment(CLAUDE_CODE, resolved.extra_safe_path_dirs)
        raise ProviderError(NOT_PORTED)
