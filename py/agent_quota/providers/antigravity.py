"""NOT PORTED YET: Sources/Core/AntigravityProvider.swift. See py/README.md, "Status".

Until then this keeps the Swift check that comes before the query, so a missing CLI reads the
same, and reports everything else as not ported.
"""
from .. import environment
from ..models import ANTIGRAVITY, CLI_NOT_FOUND, NOT_PORTED, ProviderError


class AntigravityProvider:
    provider = ANTIGRAVITY

    def fetch(self):
        resolved = environment.resolve_provider_executable(ANTIGRAVITY.cli_name)
        if resolved is None:
            raise ProviderError(CLI_NOT_FOUND)
        environment.provider_environment(ANTIGRAVITY, resolved.extra_safe_path_dirs)
        raise ProviderError(NOT_PORTED)
