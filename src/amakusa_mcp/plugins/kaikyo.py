"""自動海況観測（水温・塩分など）の最新値を取得するプラグイン。

観測局ごとの「最新データ」のページ（HTML、Shift_JIS）を読む。閲覧の前に
入口のページへ一度アクセスしてセッションを得る必要がある。

出典の利用規程が転載・配布を制限しているため、このプラグインは
republish = False とし、MCPのツールは公開しない。取得と蓄積だけに使う。

設定（すべて必須。値はコードに書かない）:
    AMAKUSA_KAIKYO_ENTRY_URL    閲覧を始める入口のURL（POST先）
    AMAKUSA_KAIKYO_CURRENT_URL  観測局ごとの最新値のページのURL
    AMAKUSA_KAIKYO_STATIONS     「局の識別子:名前」をカンマ区切りで並べたもの
    AMAKUSA_KAIKYO_SOURCE       出典の表示名
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer

from .. import __version__
from ..config import Settings
from . import FetchError

ENTRY_URL_VARIABLE = "AMAKUSA_KAIKYO_ENTRY_URL"
CURRENT_URL_VARIABLE = "AMAKUSA_KAIKYO_CURRENT_URL"
STATIONS_VARIABLE = "AMAKUSA_KAIKYO_STATIONS"
SOURCE_VARIABLE = "AMAKUSA_KAIKYO_SOURCE"

ENCODING = "cp932"
JST = timezone(timedelta(hours=9))

# ページ上の項目名 → 返す項目名。項目名は半角カナで表示されることがある。
_ITEMS: dict[str, str] = {
    "水温": "water_temperature_c",
    "比重": "density_sigma_t",
    "塩分": "salinity_permil",
    "ｸﾛﾛﾌｨﾙ": "chlorophyll_ug_l",
    "クロロフィル": "chlorophyll_ug_l",
}

_TAG = re.compile(r"<[^>]+>")
_OBSERVED_AT = re.compile(r"日時\s*(\d{4}/\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2})")
_NUMBER = r"\s*(-?\d+(?:\.\d+)?)"


def parse_current(page: str) -> dict[str, Any]:
    """「最新データ」のページから、観測時刻と各項目の値を取り出す。

    ページの後半にある日平均水温の表は対象にしない。観測していない項目、
    値が数字でない項目は None になる。
    """
    text = html.unescape(_TAG.sub(" ", page))
    latest = text.split("平均水温", 1)[0]
    matched = _OBSERVED_AT.search(latest)
    if matched is None:
        raise FetchError("最新データのページから観測時刻を読み取れませんでした。")
    try:
        observed_at = datetime.strptime(
            re.sub(r"\s+", " ", matched.group(1)), "%Y/%m/%d %H:%M"
        ).replace(tzinfo=JST)
    except ValueError as exc:
        raise FetchError(f"観測時刻を解釈できませんでした: {matched.group(1)!r}") from exc

    values: dict[str, Any] = {key: None for key in dict.fromkeys(_ITEMS.values())}
    for label, key in _ITEMS.items():
        found = re.search(re.escape(label) + _NUMBER, latest)
        if found:
            values[key] = float(found.group(1))
    return {"observed_at": observed_at.isoformat(), **values}


class KaikyoClient:
    """入口でセッションを得てから、観測局ごとの最新値のページを取得する。"""

    def __init__(
        self,
        entry_url: str,
        current_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._entry_url = entry_url
        self._current_url = current_url
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=20.0,
            headers={"User-Agent": f"amakusa-mcp/{__version__}"},
        )
        self._entered = False

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _enter(self) -> None:
        try:
            response = await self._http.post(self._entry_url, data={"ACTION": "LOGIN"})
            # 入口は観測画面へ転送する。転送先は読まないので、転送も成功として扱う。
            if response.status_code >= 400:
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise FetchError(f"海況観測の入口にアクセスできませんでした ({exc})") from exc
        self._entered = True

    async def current(self, station_id: str) -> str:
        """観測局の最新値のページを文字列で返す。"""
        if not self._entered:
            await self._enter()
        params = {"StationIDList": station_id, "SensorIDList": "0"}
        try:
            response = await self._http.get(self._current_url, params=params)
            if response.status_code >= 500:
                # セッションが切れると500になる。入り直して1回だけやり直す。
                await self._enter()
                response = await self._http.get(self._current_url, params=params)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise FetchError(
                f"海況観測の最新値を取得できませんでした: {station_id} ({exc})"
            ) from exc
        return response.content.decode(ENCODING, errors="replace")


class KaikyoPlugin:
    name = "kaikyo"
    republish = False

    def __init__(self, client: KaikyoClient, stations: dict[str, str], source: str) -> None:
        self._client = client
        self._stations = stations
        self._source = source

    async def aclose(self) -> None:
        await self._client.aclose()

    def register(self, mcp: MCPServer) -> None:
        raise RuntimeError("再公開できない出典なので、MCPのツールは公開しません。")

    async def fetch(self) -> list[dict[str, Any]]:
        """設定された全観測局の最新値を返す。"""
        records = []
        for station_id, name in self._stations.items():
            parsed = parse_current(await self._client.current(station_id))
            records.append(
                {
                    "kind": "kaikyo",
                    "station_id": station_id,
                    "station": name,
                    **parsed,
                    "source": self._source,
                    "republish": False,
                }
            )
        return records


def create(settings: Settings) -> KaikyoPlugin:
    return KaikyoPlugin(
        KaikyoClient(
            settings.require_url(ENTRY_URL_VARIABLE),
            settings.require_url(CURRENT_URL_VARIABLE),
        ),
        settings.pairs(STATIONS_VARIABLE),
        settings.require(SOURCE_VARIABLE),
    )
