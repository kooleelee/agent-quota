"""Agent Quota: install a single private CLI/MCP target. Never edit client settings or run an agent."""
import argparse, json, os, re, runpy, shlex, shutil, stat, subprocess, sys, tempfile
from contextlib import suppress
from pathlib import Path

build = runpy.run_path(str(Path(__file__).resolve().with_name('build_support.py')))
VERSION, MAX_PROGRAM_BYTES, MACHO = build['VERSION'], 64 << 20, (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf')
TARGETS = ('openmausbot', 'claude-desktop', 'cursor', 'vscode', 'codex', 'claude-code', 'mcp', 'cli', 'hermes')


def _home():
    h = Path.home()
    if not h.is_absolute() or h == Path('/') or os.geteuid() == 0: raise SystemExit('Use a normal local user account, not root. / 请使用普通本地用户账户。')
    return h


def _walk_dirs(target_dir, home, *, create=False, missing_err=None):
    folder, created, info = home, False, None
    for seg in target_dir.relative_to(home).parts:
        folder /= seg
        if create:
            with suppress(FileExistsError): folder.mkdir(mode=0o700); created = folder == target_dir
        try: info = folder.lstat()
        except FileNotFoundError:
            if missing_err: raise SystemExit(missing_err)
            if not create: return None
            raise
        if not stat.S_ISDIR(info.st_mode) or not build['owned'](info): raise SystemExit('Refusing linked, unowned or shared directory / 拒绝链接或不安全目录: ' + str(folder))
    return info if created else None


def plan(target, binary):
    if target == 'hermes': return 'Hermes: first check that no other /acc exists. No changes made. / Hermes：请先确认没有同名 /acc，本次未做任何更改。\nhermes plugins install kooleelee/agent-quota --enable'
    if target == 'cli': return shlex.quote(str(binary))
    entry = {'command': str(binary), 'args': ['--mcp', '--layout', 'monospace'] if target == 'openmausbot' else ['--mcp']}
    if target == 'vscode': return json.dumps({'servers': {'acc': dict(entry, type='stdio')}}, ensure_ascii=False)
    if target in ('codex', 'claude-code'): return shlex.join((['codex', 'mcp', 'add', 'acc'] if target == 'codex' else ['claude', 'mcp', 'add', '--scope', 'local', 'acc']) + ['--', str(binary), '--mcp'])
    return json.dumps({'mcpServers': {'acc': entry}}, ensure_ascii=False)


def warn_previous(binary):
    target, folder = binary.parent.parent, Path.home()
    for seg in target.relative_to(folder).parts:
        folder /= seg
        if folder.is_symlink() or not folder.is_dir(): return
    for ver in sorted(target.iterdir()):
        parts = ver.name.split('.')
        if len(parts) == 3 and all(p.isascii() and p.isdigit() for p in parts) and ver != binary.parent and not ver.is_symlink() and ver.is_dir():
            for name in ('acc', 'agent-quota'):
                if os.path.lexists(ver / name): print('Other version retained; do not register twice / 保留已有版本，请勿重复注册: ' + str(ver / name), file=sys.stderr)


def check_destination(binary, *, create=False): return _walk_dirs(binary.parent.parent, _home(), create=create)


def check_conflicts(binary):
    for p, msg in ((binary.with_name('acc'), 'Existing Agent Quota installation / 已有安装，未更改: '), (binary, 'Already exists; not replaced / 已存在，未覆盖: '),
                   (binary.with_name('agent_quota'), 'Already exists; not replaced / 已存在，未覆盖: ')):
        if os.path.lexists(p): raise SystemExit(msg + str(p))


def install(binary):
    """Copies the program into a private staging folder beside the version folder, then renames it into place."""
    check_destination(binary, create=True); check_conflicts(binary)
    folder = binary.parent
    with suppress(FileNotFoundError, OSError):
        info = folder.lstat()
        if stat.S_ISDIR(info.st_mode) and build['owned'](info) and not any(folder.iterdir()): folder.rmdir()
    if os.path.lexists(folder): raise SystemExit('Already exists; not replaced / 已存在，未覆盖: ' + str(folder))
    stage = Path(tempfile.mkdtemp(dir=folder.parent, prefix='.install-'))
    try:
        build['copy_program'](stage); os.rename(stage, folder)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True); raise


def program_version(path):
    """The version an Agent Quota program prints, or None: a Swift binary (before 3.0) or a Python launcher."""
    with open(path, 'rb') as f: data = f.read(MAX_PROGRAM_BYTES + 1)
    if len(data) > MAX_PROGRAM_BYTES or not (data.startswith(MACHO) or data.startswith(b'#!/usr/bin/python3 ')) or b'Agent Quota' not in data: return None
    try: proc = subprocess.run([str(path), '--version'], capture_output=True, text=True, timeout=10, env={'PATH': '/usr/bin:/bin', 'HOME': str(Path.home())}, cwd='/')
    except (OSError, subprocess.SubprocessError): return None
    m = re.fullmatch(r'Agent Quota ([0-9]+\.[0-9]+\.[0-9]+)', proc.stdout.strip()) if proc.returncode == 0 else None
    return m[1] if m else None


def already_built(binary):
    try: info = binary.lstat()
    except FileNotFoundError: return False
    return not os.path.lexists(binary.with_name('acc')) and stat.S_ISREG(info.st_mode) and build['owned'](info) and program_version(binary) == VERSION


def check_program(path):
    home = _home()
    if not path.is_absolute() or '..' in path.parts: raise SystemExit('Use an absolute path without .. / 请使用不含 .. 的绝对路径: ' + str(path))
    if any(str(p).lower() == str(home / '.local' / 'share' / 'agent-quota').lower() for p in path.parents):
        raise SystemExit('Versioned install: install the new version with --target and switch the client entry. / 版本目录中的安装请用 --target 安装新版本并切换客户端条目: ' + str(path))
    try: path.parent.relative_to(home)
    except ValueError: raise SystemExit('Only programs inside your home folder / 只更新主目录中的程序: ' + str(path))
    _walk_dirs(path.parent, home, missing_err='Not found / 未找到: ' + str(path))
    try: info = path.lstat()
    except FileNotFoundError: raise SystemExit('Not found / 未找到: ' + str(path))
    if not stat.S_ISREG(info.st_mode) or not build['owned'](info) or info.st_nlink != 1 or not (info.st_mode & 0o100): raise SystemExit('Refusing linked, unowned or shared program / 拒绝链接或不安全的程序: ' + str(path))
    old = program_version(path)
    if old is None: raise SystemExit('Not an Agent Quota program; not changed / 不是 Agent Quota 程序，未更改: ' + str(path))
    return old


def update_binary(path, *, dry_run):
    path = Path(os.path.expanduser(str(path))); old = check_program(path)
    if tuple(int(p) for p in old.split('.')) >= tuple(int(p) for p in VERSION.split('.')): print(f'Already {old}; not changed / 已是 {old}，未更改: {path}', file=sys.stderr); return
    backup = path.with_name(f'{path.name}.v{old}')
    if os.path.lexists(backup): raise SystemExit('Backup already exists; not changed / 备份已存在，未更改: ' + str(backup))
    built = Path.home() / '.local' / 'share' / 'agent-quota' / 'cli' / VERSION / 'agent-quota'
    check_destination(built); reuse = already_built(built)
    if not reuse: check_conflicts(built)
    if dry_run: print(f'Preview only / 仅预览: {path} {old} → {VERSION}; backup / 备份 {backup}; program folder / 程序目录 {built.parent}', file=sys.stderr); return
    if not reuse: install(built)
    if program_version(built) != VERSION: raise SystemExit('Installed program failed its version check / 新程序版本校验失败: ' + str(built))
    fd, stage = tempfile.mkstemp(dir=path.parent, prefix='.agent-quota-'); linked = False
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f: f.write(build['PROGRAM'].format(version=VERSION, folder=str(built.parent)))
        os.chmod(stage, 0o700); os.link(path, backup); linked = True; os.replace(stage, path)
    except BaseException:
        with suppress(OSError): os.unlink(stage)
        if linked:
            with suppress(OSError): os.unlink(backup)
        raise
    if program_version(path) != VERSION: os.replace(backup, path); raise SystemExit('Update failed its check; restored / 更新未通过校验，已恢复: ' + str(path))
    print(f'Updated / 已更新 {path}: {old} → {VERSION} (runs {built.parent}; keep that folder / 请保留该目录)\nRoll back / 回滚: mv {shlex.quote(str(backup))} {shlex.quote(str(path))}', file=sys.stderr)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog='bash install.command', allow_abbrev=False, description='Agent Quota: select exactly one client / 明确指定一个安装目标。')
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--target', choices=TARGETS, action='append', help='Client to install for / 要安装的客户端')
    choice.add_argument('--update-binary', metavar='PATH', type=Path, help='Update one existing Agent Quota program in place, keeping a backup / 原地更新已有程序并保留备份')
    parser.add_argument('--dry-run', action='store_true', help='Preview only / 仅预览')
    if len(sys.argv) == 1: parser.print_help(sys.stderr); print('Run in Terminal from the repository directory. / 请在终端进入项目目录，指定目标。\nPreview example / 预览示例：bash install.command --target cli --dry-run', file=sys.stderr); raise SystemExit(2)
    args = parser.parse_args()
    if args.update_binary is not None: update_binary(args.update_binary, dry_run=args.dry_run); return
    if len(args.target) != 1: parser.error('Choose one target / 只允许一个目标')
    target, reuse = args.target[0], False; binary = Path.home() / '.local' / 'share' / 'agent-quota' / target / VERSION / 'agent-quota'
    if target != 'hermes':
        warn_previous(binary); check_destination(binary); reuse = already_built(binary)
        if args.dry_run and not reuse: check_conflicts(binary)
    if args.dry_run: print('Preview only / 仅预览: ' + target, file=sys.stderr); reuse and print(f'Already installed; would reuse / 已安装，将直接复用: {binary}', file=sys.stderr)
    elif reuse: print(f'Already installed for {target}; reusing. / 已安装，直接复用: {binary}', file=sys.stderr)
    elif target != 'hermes': install(binary); print(f'Installed for {target}. No client settings changed. / 安装完成，未修改客户端配置。', file=sys.stderr)
    if args.dry_run and target != 'hermes' and not reuse: print('After installation only / 以下操作仅适用于正式安装后：', file=sys.stderr)
    hints = {'cli': f'Optional shell shortcut for this session only / 可选终端别名（仅当前会话）：\nalias agent-quota={shlex.quote(shlex.quote(str(binary)))}',
             'claude-code': 'For /acc, prefer the zero-token Claude Code plugin. Run this MCP command only in the target project (local scope). / 日常查看推荐零 Token 的 Claude Code 插件；此 MCP 命令仅在目标项目目录执行，仅当前用户可用。',
             'codex': 'Review the target and scope before running the command below. / 请核对目标和作用范围，再决定是否执行下方命令。'}
    if target in hints: print(hints[target], file=sys.stderr)
    elif target != 'hermes': print(f'Add only acc to {target}, then verify acc_usage. / 请将下方 acc 条目添加到 {target}，保留已有配置，再验证 acc_usage。', file=sys.stderr)
    print(plan(target, binary))


if __name__ == '__main__':
    try: main()
    except (OSError, subprocess.SubprocessError) as exc: sys.exit(str(exc))
