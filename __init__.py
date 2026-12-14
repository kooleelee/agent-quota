"""Hermes ACC: no model tools, network clients or background jobs."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def quota(raw_args=""):
    lang = (raw_args or "").strip().lower() or "zh"
    if lang not in ("zh", "en"):
        return "用法 / Usage: /acc [zh|en]"
    if sys.platform != "darwin":
        return "ACC requires macOS and Swift 6." if lang == "en" else "ACC 需要 macOS 和 Swift 6。"
    from hermes_constants import get_hermes_home
    root = Path(__file__).resolve().parent
    sources = sorted((root / "Core").glob("*.swift")) + [root / "Format.swift", root / "MCP.swift", root / "ACC.swift"]
    try:
        allowed = {"HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "PATH", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"}
        env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
        cache = Path(get_hermes_home()) / "cache" / "hermes-acc"
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = hashlib.sha256(b"".join(p.read_bytes() for p in sources)).hexdigest()
        binary = cache / key
        if not binary.exists():
            with tempfile.TemporaryDirectory(dir=cache) as temp:
                target = Path(temp) / "acc"
                subprocess.run(["/usr/bin/xcrun", "swiftc", "-swift-version", "6", *sources, "-o", target],
                               env=env, cwd=root, capture_output=True, check=True, timeout=90)
                os.replace(target, binary)
        return subprocess.run([binary, lang], env=env, cwd=root, capture_output=True, text=True,
                              timeout=28, check=True).stdout.strip()
    except subprocess.TimeoutExpired:
        return "ACC timed out. Try again later." if lang == "en" else "ACC 超时，请稍后重试。"
    except (OSError, subprocess.CalledProcessError):
        return "Check macOS and the Swift 6 toolchain." if lang == "en" else "ACC 无法编译或运行，请检查 macOS 和 Swift 6 工具链。"


def register(ctx):
    ctx.register_command("acc", quota, description="剩余额度 / Remaining quota", args_hint="[zh|en]")
    ctx.register_command("accen", lambda raw_args="": quota("en"), description="Remaining quota in English")
    ctx.register_command("acczh", lambda raw_args="": quota("zh"), description="中文剩余额度")