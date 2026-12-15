#!/bin/bash
set -eu
umask 077
cd "$(dirname "$0")"
exec /usr/bin/python3 -I -B ./install_agent_quota.py "$@"
