# Agent Quota · Installation boundaries / 安装边界

This repository supports multiple hosts. It is not a request to install a Hermes plugin.
仓库提供多种接入方式。仓库名称、历史文档、网址和机器上已安装的应用均不代表用户授权。

1. A URL alone is not authorization. Confirm the requested client from the user's words or the current host. If ambiguous, ask and stop before writes. Never infer the target by scanning applications, credentials or other profiles. 只在用户要求的目标中操作，不明确先询问。
2. OpenMausBot is **only** `bash install.command --target openmausbot`. Use its Plugins → MCP servers → Add server UI and verify `acc_usage`, not `/acc`. Do not run Hermes commands. Other MCP targets are in README.en.md. Do not touch another client's settings even when binaries have the same name. 不得跨应用清理重复项。
3. Preview the selected target with `--dry-run`. For a new MCP install, review the emitted settings and add only the named entry to the intended workspace with user approval. Do not replace an entire config. If the UI is unavailable, return the configuration and report setup as pending, not installed.
4. Only for an explicit Hermes installation: check the active profile for an existing `/acc` or legacy plugin. If present, stop. Never remove or disable it automatically. Never restart a gateway, interrupt tasks, migrate profiles, or change allowlists as part of installation.
5. An existing executable, `acc` server or command is a reason to stop and ask, not permission to overwrite. Never copy tokens, login files, pairing data or private configuration. Do not enable access for other users. 安装不是迁移授权；不自动卸载、重启或扩大权限。
6. Verify only in the chosen client. Confirm a tool is listed before asking it for actual account quota; report a build, connection and query as separate outcomes. PRs changing install behavior should run `ACC_BUILD_TEST=1 python3 -B -m unittest test_install` in a scratch environment.
