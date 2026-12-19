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
    """`NAME = 20` or `A, B = 20, 4` lines at the top level of build_support.py."""
    values = {}
    for names, numbers in re.findall(r'^([A-Z_]+(?:, *[A-Z_]+)*) = ([0-9]+(?:, *[0-9]+)*)$', _read('build_support.py'), re.M):
        names, numbers = re.split(', *', names), re.split(', *', numbers)
        if len(names) == len(numbers):
            values.update(zip(names, map(float, numbers)))
    for name in ('CODEX_SECONDS', 'CLAUDE_SECONDS', 'AUTH_SECONDS', 'AGY_SECONDS'):
        if name not in values:
            raise ValueError(f'{name} not found in build_support.py')
    return values


VERSION = _version()
_budget = _budgets()
CODEX_SECONDS = _budget['CODEX_SECONDS']
CLAUDE_SECONDS = _budget['CLAUDE_SECONDS']
AUTH_SECONDS = _budget['AUTH_SECONDS']
AGY_SECONDS = _budget['AGY_SECONDS']
