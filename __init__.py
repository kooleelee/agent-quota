"""Agent Quota · Hermes adapter: no model tools, network clients or background jobs."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def quota(raw_args=""):
    from hermes_cli.config import load_config
    lang = str((load_config().get("display") or {}).get("language") or "").strip().lower()
    chinese = (lang or os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANGUAGE") or os.environ.get("LANG", "")).lower().startswith("zh")
    if sys.platform != "darwin":
        return "Agent Quota requires macOS and Swift 6." if not chinese else "Agent Quota 需要 macOS 和 Swift 6。"
    from hermes_constants import get_hermes_home
    root = Path(__file__).resolve().parent
    sources = sorted((root / "Core").glob("*.swift")) + [root / "Format.swift", root / "MCP.swift", root / "ACC.swift"]
    try:
        allowed = {"HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "LC_MESSAGES", "LANGUAGE", "PATH", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"}
        env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
        cache = Path(get_hermes_home()) / "cache" / "agent-quota"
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
        return "Agent Quota timed out. Try again later." if not chinese else "Agent Quota 超时，请稍后重试。"
    except (OSError, subprocess.CalledProcessError):
        return "Agent Quota could not build or run. Check macOS and the Swift 6 toolchain." if not chinese else "Agent Quota 无法编译或运行，请检查 macOS 和 Swift 6 工具链。"


def register(ctx):
    from hermes_cli.config import load_config
    from hermes_constants import get_hermes_home
    import logging
    existing = load_config().get("quick_commands") or {}
    if any(str(name).lower().lstrip("/") == "acc" for name in existing) or (Path(get_hermes_home()) / "plugins" / "hermes-acc").exists():
        logging.getLogger(__name__).warning("Agent Quota: /acc or legacy installation detected; skipping registration. No migration performed.")
        return
    ctx.register_command("acc", quota, description="剩余额度 / Remaining quota")