"""Agent Quota: build a single private CLI/MCP target. Never edit client settings or run an agent."""
import argparse
import json
import os
from pathlib import Path
import shlex
import runpy
import stat
import subprocess
import sys
import tempfile

# Python -I omits the script directory. Load the exact sibling, not an ambient module.
build = runpy.run_path(str(Path(__file__).resolve().with_name('build_support.py')))
VERSION = build['VERSION']
TARGETS = ('openmausbot','claude-desktop','cursor','vscode','codex','claude-code','mcp','cli','hermes')
ROOT = Path(__file__).resolve().parent


def plan(target, binary):
    if target == 'hermes':
        return 'Hermes only / 仅 Hermes: check /acc for conflicts first. No changes made.\nhermes plugins install kooleelee/agent-quota --enable'
    if target == 'cli':
        return shlex.quote(str(binary))
    args = ['--mcp', '--layout', 'monospace'] if target == 'openmausbot' else ['--mcp']
    entry = {'command':str(binary), 'args':args}
    if target == 'vscode':
        return json.dumps({'servers':{'acc':dict(entry,type='stdio')}},ensure_ascii=False)
    if target in ('codex','claude-code'):
        cmd = ['codex','mcp','add','acc'] if target == 'codex' else ['claude','mcp','add','--scope','local','acc']
        return shlex.join(cmd + ['--',str(binary),'--mcp'])
    return json.dumps({'mcpServers':{'acc':entry}},ensure_ascii=False)


def warn_previous(binary):
    # Only inspect this target's versioned installs. Never follow directory links.
    target = binary.parent.parent
    folder = Path.home()
    for segment in target.relative_to(folder).parts:
        folder = folder / segment
        if folder.is_symlink() or not folder.is_dir():
            return
    for version in sorted(target.iterdir()):
        parts = version.name.split('.')
        if len(parts) != 3 or not all(p.isascii() and p.isdigit() for p in parts):
            continue
        if version == binary.parent or version.is_symlink() or not version.is_dir():
            continue
        for name in ('acc', 'agent-quota'):
            old = version / name
            if os.path.lexists(old):
                print('Other version retained; do not register twice / 保留已有版本，请勿重复注册: '+str(old),
                      file=sys.stderr)


def check_destination(binary, *, create=False):
    """Validate existing ancestors without following links. Only installation may mkdir."""
    home = Path.home()
    if not home.is_absolute() or home == Path('/') or os.geteuid() == 0:
        raise SystemExit('Use a normal local user account, not root. / 请使用普通本地用户账户。')
    folder = home
    created = False
    for segment in binary.parent.relative_to(home).parts:
        folder = folder / segment
        if create:
            try:
                folder.mkdir(mode=0o700)
                created = folder == binary.parent
            except FileExistsError:
                pass
        try:
            info = folder.lstat()
        except FileNotFoundError:
            if not create:
                return None  # The destination cannot exist; preview must not create it.
            raise
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise SystemExit('Refusing linked, unowned or shared directory / 拒绝链接或不安全目录: '+str(folder))
    return info if created else None


def install(binary):
    created = check_destination(binary, create=True)
    try:
        check_conflicts(binary)
        build_binary(binary, Path.home())
    except BaseException:
        if created:
            try:
                if os.path.samestat(created, binary.parent.lstat()):
                    binary.parent.rmdir()  # Never remove a populated, preexisting or replaced version.
            except OSError:
                pass
        raise


def check_conflicts(binary):
    # Do not add a second executable beside an existing installation of this version.
    previous = binary.with_name('acc')
    if os.path.lexists(previous):
        raise SystemExit('Existing Agent Quota installation / 已有安装，未更改: '+str(previous))
    if os.path.lexists(binary):
        raise SystemExit('Already exists; not replaced / 已存在，未覆盖: '+str(binary))


def build_binary(binary, home):
    with tempfile.TemporaryDirectory(dir=binary.parent, prefix='.build-') as stage:
        tmp = Path(stage)
        sources = sorted((ROOT/'Core').glob('*.swift')) + [ROOT/name for name in ('Format.swift','MCP.swift','AgentQuota.swift')]
        sources.append(build['generate_version'](tmp))
        env = {'PATH':'/usr/bin:/bin','HOME':str(home),'TMPDIR':stage,'CLANG_MODULE_CACHE_PATH':str(tmp/'modules')}
        subprocess.run(['/usr/bin/xcrun','swiftc','-swift-version','6','-module-cache-path',tmp/'modules',*sources,'-o',tmp/'agent-quota'],
                       check=True, cwd=ROOT, env=env, timeout=150)
        (tmp/'agent-quota').chmod(0o700)
        os.link(tmp/'agent-quota',binary)  # atomic publication, never replace a racing writer


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog='bash install.command', allow_abbrev=False, description='Agent Quota: select exactly one client / 明确指定一个安装目标。')
    parser.add_argument('--target',required=True,choices=TARGETS,action='append')
    parser.add_argument('--dry-run',action='store_true',help='Preview only / 仅预览')
    if len(sys.argv) == 1:
        parser.print_help(sys.stderr)
        print('Run in Terminal from the repository directory. / 请在终端进入项目目录，指定目标。\n'
              'Preview example / 预览示例：bash install.command --target cli --dry-run', file=sys.stderr)
        raise SystemExit(2)
    args = parser.parse_args()
    if len(args.target) != 1:
        parser.error('Choose one target / 只允许一个目标')
    target = args.target[0]
    binary = Path.home()/'.local'/'share'/'agent-quota'/target/VERSION/'agent-quota'
    if target != 'hermes':
        warn_previous(binary)
        if args.dry_run:
            check_destination(binary)
            check_conflicts(binary)
    if args.dry_run:
        print('Preview only / 仅预览: '+target, file=sys.stderr)
    elif target != 'hermes':
        install(binary)
        print(f'Built for {target}. No client settings changed. / 编译完成，未修改客户端配置。', file=sys.stderr)
    if args.dry_run and target != 'hermes':
        print('After installation only / 以下操作仅适用于正式安装后：', file=sys.stderr)
    if target == 'cli':
        print('Optional shell shortcut / 可选终端别名（仅当前会话）：', file=sys.stderr)
        print('alias agent-quota=' + shlex.quote(shlex.quote(str(binary))), file=sys.stderr)
    elif target == 'claude-code':
        print('Run only in the target project (local scope). / 仅在目标项目目录执行，仅当前用户可用。', file=sys.stderr)
    elif target == 'codex':
        print(f'Review before running in {target}. / 请核对目标和作用范围，再决定是否执行下方命令。', file=sys.stderr)
    elif target != 'hermes':
        print(f'Add only acc to {target}, then verify acc_usage. / 请将下方 acc 条目添加到 {target}，保留已有配置，再验证 acc_usage。', file=sys.stderr)
    print(plan(target,binary))


if __name__ == '__main__':
    try:
        main()
    except (OSError,subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
