#!/bin/bash
set -eu
umask 077
cd "$(dirname "$0")"
exec /usr/bin/python3 -I -B -X utf8 ./install_agent_quota.py "$@"
