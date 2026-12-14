#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
export PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/Applications/Hermes Agent.app/Contents/Resources/agent-payload/bin"
if [[ "${1:-}" == --mcp ]]; then
  dir="$HOME/.local/share/hermes-acc"
  mkdir -p "$dir"
  stage=$(mktemp -d "$dir/.build.XXXXXXXX")
  trap 'rm -rf "$stage"' EXIT
  xcrun swiftc -swift-version 6 Core/*.swift Format.swift MCP.swift ACC.swift -o "$stage/acc"
  mv -f "$stage/acc" "$dir/acc"
  /usr/bin/python3 -c 'import json,sys;print(json.dumps({"mcpServers":{"acc":{"command":sys.argv[1],"args":["--mcp"]}}},ensure_ascii=False))' "$dir/acc"
  exit 0
fi
command -v hermes >/dev/null || { echo '请先安装 Hermes'; exit 1; }
root="${HERMES_HOME:-$HOME/.hermes}"
[[ "$root" == /* ]] || exit 1
bin="$root/bin/hermes-acc"
if hermes config get quick_commands.acc >/dev/null 2>&1 || [[ -e "$bin" || -L "$bin" ]]; then
  echo '已有 /acc 或同名程序，未覆盖。请先查看 README.md。'; exit 1
fi
mkdir -p "$root/bin"
stage=$(mktemp -d "$root/bin/.acc.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
xcrun swiftc -swift-version 6 Core/*.swift Format.swift MCP.swift ACC.swift -o "$stage/hermes-acc"
entry=$(/usr/bin/python3 -c 'import json,shlex,sys;print(json.dumps(dict(type="exec",command=shlex.quote(sys.argv[1]),description="Codex / Claude Code / Antigravity 剩余额度"),ensure_ascii=False))' "$bin")
ln "$stage/hermes-acc" "$bin"
if ! hermes config set quick_commands.acc "$entry"; then
  rm -f "$bin"; exit 1
fi
hermes config get quick_commands.acc
echo '已注册 /acc。若桌面命令列表未更新，请重开 Hermes。'
echo 'WhatsApp：在网关所在 Mac 的同一配置中安装。待任务结束后，由管理员发送 /restart，重连后再发 /acc。'
echo '若无法使用 /restart，请让管理员在网关主机运行 hermes gateway restart --detach。'
