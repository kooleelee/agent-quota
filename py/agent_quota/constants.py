"""Version and query budgets, read from the repository files the Swift build uses.

build_support.py stays the single source of truth until the cutover. It is read as text rather
than imported: importing it (and importlib.util) costs Python 3.9 about 0.3 s at every start.
Tests/test_parity.py checks these values against the imported module.
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read(name):
    with open(os.path.join(ROOT, name), encoding='utf-8') as f:
        return f.read()


def _version():
    # The same rule as build_support.py: exactly one `version: X.Y.Z` line in plugin.yaml.
    fields = re.findall(r'^version[ \t]*:(.*)$', _read('plugin.yaml'), re.M)
    if len(fields) != 1 or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', fields[0].strip()):
        raise ValueError('Expected one version: X.Y.Z in plugin.yaml')
    return fields[0].strip()


def _budgets():
    source = _read('build_support.py')
    values = {}
    for name in ('CODEX_SECONDS', 'CLAUDE_SECONDS', 'AUTH_SECONDS', 'AGY_SECONDS'):
        match = re.search(r'^%s = ([0-9]+)$' % name, source, re.M)
        if match is None:
            raise ValueError(f'{name} not found in build_support.py')
        values[name] = float(match.group(1))
    return values


VERSION = _version()
_budget = _budgets()
CODEX_SECONDS = _budget['CODEX_SECONDS']
CLAUDE_SECONDS = _budget['CLAUDE_SECONDS']
AUTH_SECONDS = _budget['AUTH_SECONDS']
AGY_SECONDS = _budget['AGY_SECONDS']
