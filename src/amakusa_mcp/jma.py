"""気象庁ホームページの公開データの取得と整形。

取得（JmaClient）と整形（parse_* 関数）を分けている。整形は取得済みの
JSONだけを受け取る純粋な関数なので、ネットワークなしでテストできる。
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any

import httpx

from . import __version__
from .plugins import FetchError
from .areas import (
    FORECAST_AREA_CODE,
    FORECAST_TEMP_STATION,
    MUNICIPALITIES,
    OFFICE_CODE,
    STATIONS,
    WARNING_NAMES,
    WIND_DIRECTIONS,
    Station,
)

SOURCE = "気象庁ホームページ"

# 気象庁のサーバーに負荷をかけないよう、同じデータは一定時間使い回す。
DEFAULT_TTL_SECONDS = 300.0

# アメダスの品質フラグ。0が正常値で、それ以外は欠測や疑問値を含む。
_AQC_NORMAL = 0


class JmaError(FetchError):
    """気象庁のデータを取得または解釈できなかった。"""


class JmaClient:
    """気象庁の公開JSONを取得する。結果は短時間キャッシュする。

    base_url は取得先の起点（設定 AMAKUSA_JMA_BASE_URL）。コードには書かない。
    """

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url,
            transport=transport,
            timeout=15.0,
            headers={"User-Agent": f"amakusa-mcp/{__version__}"},
        )
        self._ttl = ttl_seconds
        self._cache: dict[str, tuple[float, Any]] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, *, as_text: bool = False) -> Any:
        cached = self._cache.get(path)
        now = time.monotonic()
        if cached and now - cached[0] < self._ttl:
            return cached[1]
        try:
            response = await self._http.get(path)
            response.raise_for_status()
            data = response.text.strip() if as_text else response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise JmaError(f"気象庁のデータを取得できませんでした: {path} ({exc})") from exc
        self._cache[path] = (now, data)
        return data

    async def forecast(self) -> list[dict[str, Any]]:
        return await self._get(f"/forecast/data/forecast/{OFFICE_CODE}.json")

    async def overview(self) -> dict[str, Any]:
        return await self._get(f"/forecast/data/overview_forecast/{OFFICE_CODE}.json")

    async def warning(self) -> list[dict[str, Any]]:
        # 2026年5月の防災気象情報の改定後の形式（r8）。改定前の
        # /warning/data/warning/ は更新が止まっているので使わない。
        return await self._get(f"/warning/data/r8/{OFFICE_CODE}.json")

    async def latest_observation(self) -> tuple[str, dict[str, Any]]:
        """最新の観測時刻と、その時刻の全国の観測値を返す。"""
        latest = await self._get("/amedas/data/latest_time.txt", as_text=True)
        try:
            stamp = datetime.fromisoformat(latest).strftime("%Y%m%d%H%M%S")
        except ValueError as exc:
            raise JmaError(f"観測時刻を解釈できませんでした: {latest!r}") from exc
        data = await self._get(f"/amedas/data/map/{stamp}.json")
        return latest, data


def resolve_station(name: str) -> Station:
    """観測所名から観測所を引く。「本渡」「牛深」「松島」を受け付ける。"""
    station = STATIONS.get(name.strip())
    if station is None:
        raise JmaError(
            f"観測所「{name}」は対象外です。指定できるのは {'、'.join(STATIONS)} です。"
        )
    return station


def _value(record: dict[str, Any], key: str) -> float | None:
    """アメダスの [値, 品質フラグ] から、正常値だけを取り出す。"""
    pair = record.get(key)
    if not pair or pair[0] is None or pair[1] != _AQC_NORMAL:
        return None
    return pair[0]


def parse_observation(
    observed_at: str, data: dict[str, Any], station: Station
) -> dict[str, Any]:
    """アメダスの観測値を、単位つきの項目に整形する。"""
    record = data.get(station.code)
    if record is None:
        raise JmaError(f"観測所「{station.name}」の観測値がありません。")

    direction = _value(record, "windDirection")
    return {
        "station": station.name,
        "municipality": station.municipality,
        "observed_at": observed_at,
        "temperature_c": _value(record, "temp"),
        "humidity_percent": _value(record, "humidity"),
        "precipitation_1h_mm": _value(record, "precipitation1h"),
        "precipitation_24h_mm": _value(record, "precipitation24h"),
        "wind_speed_ms": _value(record, "wind"),
        "wind_direction": (
            WIND_DIRECTIONS[int(direction)]
            if direction is not None and 0 <= int(direction) < len(WIND_DIRECTIONS)
            else None
        ),
        "sunshine_1h_hours": _value(record, "sun1h"),
        "pressure_hpa": _value(record, "pressure"),
        "source": SOURCE,
    }


def _clean(text: str) -> str:
    """予報文に含まれる全角空白の区切りを、読みやすい形に詰める。"""
    return re.sub(r"[\s　]+", " ", text).strip()


def _find_area(areas: list[dict[str, Any]], code: str) -> dict[str, Any] | None:
    return next((a for a in areas if a["area"]["code"] == code), None)


def parse_forecast(data: list[dict[str, Any]]) -> dict[str, Any]:
    """府県天気予報から、天草・芦北地方の短期予報を取り出す。"""
    try:
        short = data[0]
        series = short["timeSeries"]
        weather_series, pop_series, temp_series = series[0], series[1], series[2]
    except (IndexError, KeyError, TypeError) as exc:
        raise JmaError("天気予報の形式が想定と異なります。") from exc

    weather = _find_area(weather_series["areas"], FORECAST_AREA_CODE)
    pops = _find_area(pop_series["areas"], FORECAST_AREA_CODE)
    temps = _find_area(temp_series["areas"], FORECAST_TEMP_STATION)
    if weather is None:
        raise JmaError("天草・芦北地方の予報が見つかりません。")

    days = [
        {
            "date": day[:10],
            "weather": _clean(weather["weathers"][i]),
            "wind": _clean(weather["winds"][i]),
            "wave": _clean(weather["waves"][i]) if "waves" in weather else None,
        }
        for i, day in enumerate(weather_series["timeDefines"])
    ]

    rain = (
        [
            {"from": start, "probability_percent": int(value)}
            for start, value in zip(pop_series["timeDefines"], pops["pops"])
            if value != ""
        ]
        if pops
        else []
    )

    # 気温は 0時の値が最低、9時の値が最高を表す。当日分は発表時刻によって
    # 同じ値が並ぶことがあるので、加工せずに時刻と種別をそのまま返す。
    temperatures = (
        [
            {
                "date": at[:10],
                "kind": "最低" if at[11:13] == "00" else "最高",
                "temperature_c": int(value),
            }
            for at, value in zip(temp_series["timeDefines"], temps["temps"])
            if value != ""
        ]
        if temps
        else []
    )

    return {
        "area": weather["area"]["name"],
        "office": short["publishingOffice"],
        "reported_at": short["reportDatetime"],
        "days": days,
        "rain_probability_6h": rain,
        "temperatures": temperatures,
        "temperature_point": temps["area"]["name"] if temps else None,
        "source": SOURCE,
    }


def parse_overview(data: dict[str, Any]) -> dict[str, Any]:
    """天気概況の文章を整形する。"""
    return {
        "office": data.get("publishingOffice"),
        "reported_at": data.get("reportDatetime"),
        "headline": _clean(data.get("headlineText", "")) or None,
        "text": "\n".join(
            line for line in (_clean(p) for p in data.get("text", "").split("\n")) if line
        ),
        "source": SOURCE,
    }


def parse_warnings(
    data: list[dict[str, Any]], municipality: str | None = None
) -> dict[str, Any]:
    """天草地域の市町村に出ている警報・注意報を取り出す。

    気象庁は警報・注意報を種類のまとまりごとに別々の報として発表する。
    ここでは全ての報を市町村ごとにまとめる。解除済みのものは active から
    除き、cleared に分けて返す。
    """
    if municipality is not None and municipality not in MUNICIPALITIES:
        raise JmaError(
            f"市町村「{municipality}」は対象外です。"
            f"指定できるのは {'、'.join(MUNICIPALITIES)} です。"
        )
    if not isinstance(data, list):
        raise JmaError("警報・注意報の形式が想定と異なります。")
    targets = (
        {municipality: MUNICIPALITIES[municipality]} if municipality else MUNICIPALITIES
    )
    names = {code: name for name, code in targets.items()}

    active: dict[str, list[str]] = {name: [] for name in targets}
    cleared: dict[str, list[str]] = {name: [] for name in targets}
    for report in data:
        for area in report.get("warning", {}).get("class20Items", []):
            name = names.get(area.get("areaCode"))
            if name is None:
                continue
            for kind in area.get("kinds", []):
                code = kind.get("code")
                if not code:  # 「発表警報・注意報はなし」は code を持たない
                    continue
                label = WARNING_NAMES.get(code, f"コード{code}（名称未登録）")
                bucket = cleared if kind.get("status") == "解除" else active
                if label not in bucket[name]:
                    bucket[name].append(label)

    # 最新の報の見出しを代表として返す
    latest = max(data, key=lambda r: r.get("reportDatetime", ""), default={})
    return {
        "office": latest.get("publishingOffice"),
        "reported_at": latest.get("reportDatetime"),
        "headline": _clean(latest.get("headlineText") or "") or None,
        "municipalities": [
            {"municipality": name, "active": active[name], "cleared": cleared[name]}
            for name in targets
        ],
        "source": SOURCE,
    }
