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
command -v hermes >/dev/null || { echo '请先安装 Hermes / Install Hermes first'; exit 1; }
root="${HERMES_HOME:-$HOME/.hermes}"
[[ "$root" == /* ]] || exit 1
bin="$root/bin/hermes-acc"
for key in acc accen acczh; do
  if hermes config get "quick_commands.$key" >/dev/null 2>&1 || [[ -e "$bin" || -L "$bin" ]]; then
    echo "已有命令或程序，未覆盖 / Existing command or executable; see README."; exit 1
  fi
done
mkdir -p "$root/bin"
stage=$(mktemp -d "$root/bin/.acc.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
xcrun swiftc -swift-version 6 Core/*.swift Format.swift MCP.swift ACC.swift -o "$stage/hermes-acc"
ln "$stage/hermes-acc" "$bin"
created=()
for key in acc accen acczh; do
  entry=$(/usr/bin/python3 -c 'import json,shlex,sys; lang="en" if sys.argv[2]=="accen" else "zh";print(json.dumps(dict(type="exec",command=shlex.quote(sys.argv[1])+" "+lang,description="Remaining quota" if lang=="en" else "剩余额度"),ensure_ascii=False))' "$bin" "$key")
  if ! hermes config set "quick_commands.$key" "$entry"; then
    for previous in "${created[@]:-}"; do
      if [[ -n "$previous" ]]; then hermes config unset "quick_commands.$previous"; fi
    done
    rm -f "$bin"; exit 1
  fi
  created+=("$key")
done
echo '中文 /acc 或 /acczh · English /accen'
echo 'WhatsApp：待任务结束后重启网关。Restart the gateway when idle: /restart or hermes gateway restart --detach'
