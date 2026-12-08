"""気象庁ホームページの公開データを返すプラグイン。

設定:
    AMAKUSA_JMA_BASE_URL  取得先の起点となるURL
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..areas import MUNICIPALITIES, STATIONS
from ..config import Settings
from ..jma import (
    JmaClient,
    JmaError,
    parse_forecast,
    parse_observation,
    parse_overview,
    parse_warnings,
    resolve_station,
)

BASE_URL_VARIABLE = "AMAKUSA_JMA_BASE_URL"


class JmaPlugin:
    name = "jma"
    republish = True

    def __init__(self, client: JmaClient) -> None:
        self._client = client

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch(self) -> list[dict[str, Any]]:
        """天草地域の全観測所の最新の観測値を返す。"""
        observed_at, data = await self._client.latest_observation()
        return [
            {"kind": "amedas", **parse_observation(observed_at, data, station)}
            for station in STATIONS.values()
        ]

    def register(self, mcp: MCPServer) -> None:
        client = self._client

        @mcp.tool()
        async def list_stations() -> list[dict[str, str]]:
            """天草地域で観測値を取得できるアメダス観測所の一覧を返す。"""
            return [
                {"name": s.name, "municipality": s.municipality, "code": s.code}
                for s in STATIONS.values()
            ]

        @mcp.tool()
        async def get_current_weather(station: str = "本渡") -> dict[str, Any]:
            """天草地域のアメダス観測所の最新の観測値を返す。

            気温、湿度、降水量、風向・風速、日照時間を含む。観測所によって
            観測していない項目は null になる。

            Args:
                station: 観測所名。「本渡」「牛深」「松島」のいずれか。
            """
            try:
                target = resolve_station(station)
                observed_at, data = await client.latest_observation()
                return parse_observation(observed_at, data, target)
            except JmaError as exc:
                raise ToolError(str(exc)) from exc

        @mcp.tool()
        async def get_forecast() -> dict[str, Any]:
            """天草・芦北地方の今日から明後日までの天気予報を返す。

            日ごとの天気・風・波、6時間ごとの降水確率、牛深の最高・最低気温を含む。
            """
            try:
                return parse_forecast(await client.forecast())
            except JmaError as exc:
                raise ToolError(str(exc)) from exc

        @mcp.tool()
        async def get_weather_overview() -> dict[str, Any]:
            """熊本地方気象台が発表する熊本県の天気概況（文章）を返す。"""
            try:
                return parse_overview(await client.overview())
            except JmaError as exc:
                raise ToolError(str(exc)) from exc

        @mcp.tool()
        async def get_warnings(municipality: str | None = None) -> dict[str, Any]:
            """天草地域の市町村に発表されている気象警報・注意報を返す。

            発表中のものは active、解除されたものは cleared に入る。

            Args:
                municipality: 「天草市」「上天草市」「苓北町」のいずれか。省略すると3市町すべて。
            """
            try:
                return parse_warnings(await client.warning(), municipality)
            except JmaError as exc:
                raise ToolError(str(exc)) from exc

        @mcp.resource("amakusa://areas")
        def areas() -> dict[str, Any]:
            """このサーバーが対象とする市町村と観測所。"""
            return {
                "municipalities": list(MUNICIPALITIES),
                "stations": [s.name for s in STATIONS.values()],
            }


def create(settings: Settings) -> JmaPlugin:
    return JmaPlugin(JmaClient(settings.require_url(BASE_URL_VARIABLE)))
