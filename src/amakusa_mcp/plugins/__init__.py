"""データ取得プラグインの共通部分。

出典ごとの取得処理は、ここで決めた形（Plugin）を満たすプラグインとして
追加する。このパッケージの外で作ったプラグインも、エントリーポイント
`amakusa_mcp.plugins` に登録するか、`パッケージ.モジュール:関数` の形で
設定 AMAKUSA_PLUGINS に書けば読み込まれる。

プラグインの実体は「Settings を受け取って Plugin を返す関数」。
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from importlib.metadata import entry_points
from typing import Any, Protocol, runtime_checkable

from mcp.server.mcpserver import MCPServer

from ..config import ConfigError, Settings

ENTRY_POINT_GROUP = "amakusa_mcp.plugins"
PLUGINS_VARIABLE = "AMAKUSA_PLUGINS"
DEFAULT_PLUGINS = "jma"


class FetchError(RuntimeError):
    """外部のデータを取得または解釈できなかった。"""


@runtime_checkable
class Plugin(Protocol):
    """1つの出典からデータを取得するプラグイン。"""

    #: 設定やコマンドで指定する短い名前
    name: str
    #: 取得した値を第三者に再公開してよい出典か。False のプラグインは
    #: MCPのツールを公開せず、fetch() による取得（蓄積用）だけに使う。
    republish: bool

    def register(self, mcp: MCPServer) -> None:
        """MCPのツールを登録する。republish が False なら呼ばれない。"""

    async def fetch(self) -> list[dict[str, Any]]:
        """いま取得できる観測値を、蓄積しやすい1件1辞書の形で返す。"""

    async def aclose(self) -> None:
        """通信の後始末をする。"""


PluginFactory = Callable[[Settings], Plugin]


def _resolve(name: str) -> PluginFactory:
    if ":" in name:
        module_name, _, attribute = name.partition(":")
        try:
            return getattr(importlib.import_module(module_name), attribute)
        except (ImportError, AttributeError) as exc:
            raise ConfigError(f"プラグイン {name} を読み込めません: {exc}") from exc
    matches = entry_points(group=ENTRY_POINT_GROUP, name=name)
    if not matches:
        available = sorted(ep.name for ep in entry_points(group=ENTRY_POINT_GROUP))
        raise ConfigError(
            f"プラグイン {name} が見つかりません。使えるのは {'、'.join(available) or 'なし'} です。"
        )
    return next(iter(matches)).load()


def load_plugins(settings: Settings, names: list[str] | None = None) -> list[Plugin]:
    """設定 AMAKUSA_PLUGINS（または names）に書かれたプラグインを作る。"""
    selected = names or settings.names(PLUGINS_VARIABLE, DEFAULT_PLUGINS)
    plugins: list[Plugin] = []
    for name in selected:
        plugin = _resolve(name)(settings)
        if not isinstance(plugin, Plugin):
            raise ConfigError(f"プラグイン {name} は Plugin の形を満たしていません。")
        plugins.append(plugin)
    return plugins
