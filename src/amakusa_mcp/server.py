"""天草地域の公開データを提供するMCPサーバー。

データの取得はプラグイン（amakusa_mcp.plugins）が受け持つ。ここでは
設定で選ばれたプラグインのうち、再公開してよい出典のツールだけを登録する。
"""

from __future__ import annotations

import sys

from mcp.server.mcpserver import MCPServer

from .config import ConfigError, Settings
from .plugins import Plugin, load_plugins

INSTRUCTIONS = (
    "熊本県天草地域（天草市・上天草市・苓北町）の公開データを返します。"
    "回答に使うときは、各ツールの結果にある出典（source）を添えてください。"
)


def build_server(plugins: list[Plugin]) -> MCPServer:
    """再公開してよい出典のツールを登録したサーバーを作る。"""
    mcp = MCPServer("amakusa", instructions=INSTRUCTIONS)
    for plugin in plugins:
        if plugin.republish:
            plugin.register(mcp)
    return mcp


def main() -> None:
    try:
        plugins = load_plugins(Settings.load())
    except ConfigError as exc:
        sys.exit(f"amakusa-mcp: {exc}")
    build_server(plugins).run()


if __name__ == "__main__":
    main()
