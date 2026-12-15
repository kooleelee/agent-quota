"""Build a single private CLI/MCP target. Never edit client settings or run an agent."""
import argparse
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import tempfile

VERSION = '2.0.1'
TARGETS = ('openmausbot','claude-desktop','cursor','vscode','codex','claude-code','mcp','cli','hermes')
ROOT = Path(__file__).resolve().parent


def plan(target, binary):
    if target == 'hermes':
        return 'Hermes only / 仅 Hermes: check /acc for conflicts first. No changes made.\nhermes plugins install kooleelee/agent-quota --enable'
    if target == 'cli':
        return shlex.quote(str(binary))
    entry = {'command':str(binary), 'args':['--mcp']}
    if target == 'vscode':
        return json.dumps({'servers':{'acc':dict(entry,type='stdio')}},ensure_ascii=False)
    if target in ('codex','claude-code'):
        cmd = ['codex','mcp','add','acc'] if target == 'codex' else ['claude','mcp','add','--scope','user','acc']
        return shlex.join(cmd + ['--',str(binary),'--mcp'])
    return json.dumps({'mcpServers':{'acc':entry}},ensure_ascii=False)


def install(binary):
    home = Path.home()
    if not home.is_absolute() or home == Path('/') or os.geteuid() == 0:
        raise SystemExit('Use a normal local user account, not root. / 请使用普通本地用户账户。')
    folder = home
    for segment in binary.parent.relative_to(home).parts:
        folder = folder / segment
        folder.mkdir(mode=0o700, exist_ok=True)
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise SystemExit('Refusing linked, unowned or shared directory / 拒绝链接或不安全目录: '+str(folder))
    if os.path.lexists(binary):
        raise SystemExit('Already exists; not replaced / 已存在，未覆盖: '+str(binary))
    with tempfile.TemporaryDirectory(dir=binary.parent, prefix='.build-') as stage:
        tmp = Path(stage)
        sources = sorted((ROOT/'Core').glob('*.swift')) + [ROOT/name for name in ('Format.swift','MCP.swift','ACC.swift')]
        env = {'PATH':'/usr/bin:/bin','HOME':str(home),'TMPDIR':stage,'CLANG_MODULE_CACHE_PATH':str(tmp/'modules')}
        subprocess.run(['/usr/bin/xcrun','swiftc','-swift-version','6','-module-cache-path',tmp/'modules',*sources,'-o',tmp/'acc'],
                       check=True, cwd=ROOT, env=env, timeout=150)
        (tmp/'acc').chmod(0o700)
        os.link(tmp/'acc',binary)  # atomic publication, never replace a racing writer


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(allow_abbrev=False,description='Agent Quota: select exactly one client / 明确指定一个安装目标。')
    parser.add_argument('--target',required=True,choices=TARGETS,action='append')
    parser.add_argument('--dry-run',action='store_true',help='Preview only / 仅预览')
    args = parser.parse_args()
    if len(args.target) != 1:
        parser.error('Choose one target / 只允许一个目标')
    target = args.target[0]
    binary = Path.home()/'.local'/'share'/'agent-quota'/target/VERSION/'acc'
    if args.dry_run:
        print('Preview only / 仅预览: '+target, file=sys.stderr)
    elif target != 'hermes':
        install(binary)
        print(f'Built for {target}. No client settings changed. / 编译完成，未修改客户端配置。', file=sys.stderr)
    if args.dry_run and target != 'hermes':
        print('After installation only / 以下操作仅适用于正式安装后：', file=sys.stderr)
    if target == 'cli':
        print('Optional shell shortcut / 可选终端别名（仅当前会话）：', file=sys.stderr)
        print('alias acc=' + shlex.quote(shlex.quote(str(binary))), file=sys.stderr)
    elif target in ('codex', 'claude-code'):
        print(f'Review before running in {target}. / 请核对目标和作用范围，再决定是否执行下方命令。', file=sys.stderr)
    elif target != 'hermes':
        print(f'Add only acc to {target}, then verify acc_usage. / 请将下方 acc 条目添加到 {target}，保留已有配置，再验证 acc_usage。', file=sys.stderr)
    print(plan(target,binary))


if __name__ == '__main__':
    try:
        main()
    except (OSError,subprocess.SubprocessError) as exc:
        sys.exit(str(exc))