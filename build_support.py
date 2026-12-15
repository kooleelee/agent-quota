"""Build metadata shared by the installer, isolated Hermes plugin and tests."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
# Restrict the one supported unquoted manifest field before using it as a path or Swift literal.
_fields = re.findall(r'^version[ \t]*:(.*)$', (ROOT/'plugin.yaml').read_text(encoding='utf-8'), re.M)
if len(_fields) != 1 or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', _fields[0].strip()):
    raise ValueError('Expected one version: X.Y.Z in plugin.yaml')
VERSION = _fields[0].strip()


def generate_version(directory):
    path = Path(directory)/'AgentQuotaVersion.swift'
    with path.open('x', encoding='utf-8') as f:
        f.write(f'enum AgentQuotaVersion {{ static let value = "{VERSION}" }}\n')
    return path


def update_examples(text):
    # Keep migration history unchanged; update the source marker and current paths only.
    text = re.sub(r'`v[0-9]+\.[0-9]+\.[0-9]+` · ', f'`v{VERSION}` · ', text, count=1)
    return re.sub(r'(\.local/share/agent-quota/(?:cli|<目标>|<target>)/)[0-9]+\.[0-9]+\.[0-9]+/agent-quota',
                  lambda m: m[1] + VERSION + '/agent-quota', text)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--update-docs', action='store_true', required=True)
    parser.parse_args()
    for name in ('README.md', 'README.en.md'):
        doc = ROOT/name
        doc.write_text(update_examples(doc.read_text(encoding='utf-8')), encoding='utf-8')
