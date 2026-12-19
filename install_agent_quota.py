"""Agent Quota: build a single private CLI/MCP target. Never edit client settings or run an agent."""
import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
import re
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


def plan(target, binary):
    if target == 'hermes':
        return ('Hermes: first check that no other /acc exists. No changes made. / '
                'Hermes：请先确认没有同名 /acc，本次未做任何更改。\nhermes plugins install kooleelee/agent-quota --enable')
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
        build_binary(binary)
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


def build_binary(binary):
    with tempfile.TemporaryDirectory(dir=binary.parent, prefix='.build-') as stage:
        target = Path(stage)/'agent-quota'
        # Say so first: a build takes tens of seconds, and minutes while it fills an empty module cache.
        print('Compiling: 10–20 seconds, 2–3 minutes the first time… / 正在编译：通常十几秒，首次约 2–3 分钟……', file=sys.stderr, flush=True)
        build['compile_swift'](target, binary.parent.parent, timeout=build['PREBUILD_TIMEOUT'])
        check_conflicts(binary)  # Recheck both names after a potentially long compile.
        os.link(target, binary)  # Atomic publication; never replace a racing writer.


MACHO = (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe')  # 64-bit Mach-O, universal binary
MAX_PROGRAM_BYTES = 64 << 20  # Agent Quota is a few MB; never read a large unrelated file into memory.


def _semver(text):
    return tuple(int(part) for part in text.split('.'))


def program_version(path):
    """Agent Quota version of an executable, or None. Never run a file without our marker."""
    with open(path, 'rb') as f:
        data = f.read(MAX_PROGRAM_BYTES + 1)
    if len(data) > MAX_PROGRAM_BYTES or not data.startswith(MACHO) or b'Agent Quota' not in data:
        return None
    try:
        out = subprocess.run([str(path), '--version'], capture_output=True, text=True, timeout=10,
                             env={'PATH': '/usr/bin:/bin', 'HOME': str(Path.home())}, cwd='/').stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.fullmatch(r'Agent Quota ([0-9]+\.[0-9]+\.[0-9]+)', out.strip())
    return match[1] if match else None


def already_built(binary):
    """This version's own program is already in place: reuse it, so a repeated install is not an error."""
    try:
        info = binary.lstat()
    except FileNotFoundError:
        return False
    if os.path.lexists(binary.with_name('acc')) or not stat.S_ISREG(info.st_mode) \
            or info.st_uid != os.getuid() or info.st_mode & 0o022:
        return False
    return program_version(binary) == VERSION


def check_program(path):
    """An existing user-owned program under HOME, outside the versioned installs this script manages."""
    home = Path.home()
    if not home.is_absolute() or home == Path('/') or os.geteuid() == 0:
        raise SystemExit('Use a normal local user account, not root. / 请使用普通本地用户账户。')
    if not path.is_absolute() or '..' in path.parts:
        raise SystemExit('Use an absolute path without .. / 请使用不含 .. 的绝对路径: '+str(path))
    managed = home/'.local'/'share'/'agent-quota'
    if managed in path.parents:
        raise SystemExit('Versioned install: build the new version with --target and switch the client entry. / '
                         '版本目录中的安装请用 --target 编译新版本并切换客户端条目: '+str(path))
    try:
        parts = path.parent.relative_to(home).parts
    except ValueError:
        raise SystemExit('Only programs inside your home folder / 只更新主目录中的程序: '+str(path))
    folder = home
    for segment in parts:
        folder = folder / segment
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise SystemExit('Refusing linked, unowned or shared directory / 拒绝链接或不安全目录: '+str(folder))
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise SystemExit('Not found / 未找到: '+str(path))
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022 \
            or info.st_nlink != 1 or not info.st_mode & 0o100:
        raise SystemExit('Refusing linked, unowned or shared program / 拒绝链接或不安全的程序: '+str(path))
    old = program_version(path)
    if old is None:
        raise SystemExit('Not an Agent Quota program; not changed / 不是 Agent Quota 程序，未更改: '+str(path))
    return old


def update_binary(path, *, dry_run):
    """Replace one existing program in place (a legacy Hermes /acc quick command). Keep a rollback copy."""
    path = Path(os.path.expanduser(str(path)))
    old = check_program(path)
    if _semver(old) >= _semver(VERSION):
        print(f'Already {old}; not changed / 已是 {old}，未更改: {path}', file=sys.stderr)
        return
    backup = path.with_name(f'{path.name}.v{old}')
    if os.path.lexists(backup):
        raise SystemExit('Backup already exists; not changed / 备份已存在，未更改: '+str(backup))
    built = Path.home()/'.local'/'share'/'agent-quota'/'cli'/VERSION/'agent-quota'
    check_destination(built)  # Validates existing folders; creates nothing.
    reuse = already_built(built)  # Same checks as a repeated --target install.
    if not reuse:
        check_conflicts(built)
        build['module_cache'](built.parent.parent)
    if dry_run:
        print(f'Preview only / 仅预览: {path} {old} → {VERSION}; backup / 备份 {backup}', file=sys.stderr)
        return
    if not reuse:
        install(built)
    if program_version(built) != VERSION:
        raise SystemExit('Built program failed its version check / 新程序版本校验失败: '+str(built))
    fd, stage = tempfile.mkstemp(dir=path.parent, prefix='.agent-quota-')
    linked = False
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(built.read_bytes())
        os.chmod(stage, 0o700)
        os.link(path, backup)  # Atomic and never replaces: the old program stays reachable.
        linked = True
        os.replace(stage, path)
    except BaseException:
        with suppress(OSError):
            os.unlink(stage)
        if linked:  # Only our own link: the program keeps a single name and a retry is not blocked.
            with suppress(OSError):
                os.unlink(backup)
        raise
    if program_version(path) != VERSION:
        os.replace(backup, path)
        raise SystemExit('Update failed its check; restored / 更新未通过校验，已恢复: '+str(path))
    print(f'Updated / 已更新 {path}: {old} → {VERSION}', file=sys.stderr)
    print(f'Roll back / 回滚: mv {shlex.quote(str(backup))} {shlex.quote(str(path))}', file=sys.stderr)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog='bash install.command', allow_abbrev=False, description='Agent Quota: select exactly one client / 明确指定一个安装目标。')
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--target',choices=TARGETS,action='append',
                        help='Client to build for / 要安装的客户端')
    choice.add_argument('--update-binary',metavar='PATH',type=Path,
                        help='Update one existing Agent Quota program in place, keeping a backup / 原地更新已有程序并保留备份')
    parser.add_argument('--dry-run',action='store_true',help='Preview only / 仅预览')
    if len(sys.argv) == 1:
        parser.print_help(sys.stderr)
        print('Run in Terminal from the repository directory. / 请在终端进入项目目录，指定目标。\n'
              'Preview example / 预览示例：bash install.command --target cli --dry-run', file=sys.stderr)
        raise SystemExit(2)
    args = parser.parse_args()
    if args.update_binary is not None:
        update_binary(args.update_binary, dry_run=args.dry_run)
        return
    if len(args.target) != 1:
        parser.error('Choose one target / 只允许一个目标')
    target = args.target[0]
    binary = Path.home()/'.local'/'share'/'agent-quota'/target/VERSION/'agent-quota'
    reuse = False
    if target != 'hermes':
        warn_previous(binary)
        check_destination(binary)  # Validates existing folders; creates nothing.
        reuse = already_built(binary)
        if args.dry_run and not reuse:
            check_conflicts(binary)
            build['module_cache'](binary.parent.parent)
    if args.dry_run:
        print('Preview only / 仅预览: '+target, file=sys.stderr)
        if reuse:
            print(f'Already built; would reuse / 已编译，将直接复用: {binary}', file=sys.stderr)
    elif reuse:
        print(f'Already built for {target}; reusing. / 已编译，直接复用: {binary}', file=sys.stderr)
    elif target != 'hermes':
        install(binary)
        print(f'Built for {target}. No client settings changed. / 编译完成，未修改客户端配置。', file=sys.stderr)
    if args.dry_run and target != 'hermes' and not reuse:
        print('After installation only / 以下操作仅适用于正式安装后：', file=sys.stderr)
    if target == 'cli':
        print('Optional shell shortcut for this session only / 可选终端别名（仅当前会话）：', file=sys.stderr)
        print('alias agent-quota=' + shlex.quote(shlex.quote(str(binary))), file=sys.stderr)
    elif target == 'claude-code':
        print('For /acc, prefer the zero-token Claude Code plugin. Run this MCP command only in the target project '
              '(local scope). / 日常查看推荐零 Token 的 Claude Code 插件；此 MCP 命令仅在目标项目目录执行，仅当前用户可用。',
              file=sys.stderr)
    elif target == 'codex':
        print('Review the target and scope before running the command below. / 请核对目标和作用范围，再决定是否执行下方命令。',
              file=sys.stderr)
    elif target != 'hermes':
        print(f'Add only acc to {target}, then verify acc_usage. / 请将下方 acc 条目添加到 {target}，保留已有配置，再验证 acc_usage。', file=sys.stderr)
    print(plan(target,binary))


if __name__ == '__main__':
    try:
        main()
    except (OSError,subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
