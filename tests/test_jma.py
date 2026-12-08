"""整形関数と取得クライアントのテスト。

データは stubs/data/jma にある。2026-12-04 に気象庁ホームページから取得した
実データを、天草地域の分だけに絞ったもの。ネットワークには接続しない。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from amakusa_mcp.areas import STATIONS
from amakusa_mcp.jma import (
    JmaClient,
    JmaError,
    parse_forecast,
    parse_observation,
    parse_overview,
    parse_warnings,
    resolve_station,
)

FIXTURES = Path(__file__).parent.parent / "stubs" / "data" / "jma"
BASE_URL = "http://stub.invalid/jma"


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# --- 観測値 -----------------------------------------------------------------


def test_observation_converts_units_and_wind_direction():
    result = parse_observation(
        "2026-12-04T10:40:00+09:00", load("amedas_map.json"), STATIONS["本渡"]
    )
    assert result["station"] == "本渡"
    assert result["municipality"] == "天草市"
    assert result["temperature_c"] == 17.7
    assert result["humidity_percent"] == 82
    assert result["precipitation_24h_mm"] == 1.5
    assert result["wind_speed_ms"] == 2.5
    assert result["wind_direction"] == "南東"  # 16方位の6番目


def test_observation_item_not_measured_is_none():
    # 本渡は気圧を観測していない。牛深は観測している。
    data = load("amedas_map.json")
    assert parse_observation("t", data, STATIONS["本渡"])["pressure_hpa"] is None
    assert parse_observation("t", data, STATIONS["牛深"])["pressure_hpa"] == 1022.1


def test_observation_drops_value_with_bad_quality_flag():
    data = {"86316": {"temp": [17.7, 4], "humidity": [None, 0]}}
    result = parse_observation("t", data, STATIONS["本渡"])
    assert result["temperature_c"] is None
    assert result["humidity_percent"] is None


def test_observation_missing_station_raises():
    with pytest.raises(JmaError):
        parse_observation("t", {}, STATIONS["本渡"])


def test_resolve_station_rejects_unknown_name():
    assert resolve_station(" 牛深 ").code == "86491"
    with pytest.raises(JmaError, match="本渡、牛深、松島"):
        resolve_station("熊本")


# --- 予報 -------------------------------------------------------------------


def test_forecast_picks_amakusa_area():
    result = parse_forecast(load("forecast.json"))
    assert result["area"] == "天草・芦北地方"
    assert result["office"] == "熊本地方気象台"
    assert [d["date"] for d in result["days"]] == [
        "2026-12-04",
        "2026-12-05",
        "2026-12-06",
    ]
    assert result["days"][0]["weather"] == "晴れ"
    # 全角空白の区切りは半角1つに詰める
    assert result["days"][1]["weather"] == "晴れ 昼過ぎ から くもり 所により 夜 雨"
    assert result["days"][0]["wave"].startswith("１メートル")


def test_forecast_rain_probability_and_temperatures():
    result = parse_forecast(load("forecast.json"))
    assert result["rain_probability_6h"][0] == {
        "from": "2026-12-04T12:00:00+09:00",
        "probability_percent": 0,
    }
    assert result["rain_probability_6h"][-1]["probability_percent"] == 30
    assert result["temperature_point"] == "牛深"
    assert {"date": "2026-12-05", "kind": "最低", "temperature_c": 14} in result[
        "temperatures"
    ]
    assert {"date": "2026-12-05", "kind": "最高", "temperature_c": 22} in result[
        "temperatures"
    ]


def test_forecast_unexpected_shape_raises():
    with pytest.raises(JmaError):
        parse_forecast([])


# --- 概況・警報 -------------------------------------------------------------


def test_overview_joins_paragraphs():
    result = parse_overview(load("overview.json"))
    assert result["office"] == "熊本地方気象台"
    assert result["text"].startswith("熊本県は、高気圧に覆われて")
    assert "　" not in result["text"]


def test_warnings_merges_reports_and_separates_cleared():
    result = parse_warnings(load("warning.json"))
    by_name = {m["municipality"]: m for m in result["municipalities"]}
    assert list(by_name) == ["天草市", "上天草市", "苓北町"]
    # 発表中のものはなく、複数の報に分かれた解除済みの注意報がまとまる
    assert all(m["active"] == [] for m in by_name.values())
    assert set(by_name["天草市"]["cleared"]) == {
        "コード29（名称未登録）",
        "強風注意報",
        "波浪注意報",
        "濃霧注意報",
    }
    assert by_name["上天草市"]["cleared"] == ["コード29（名称未登録）", "濃霧注意報"]
    # 見出しと発表時刻は最新の報のもの
    assert result["reported_at"] == "2026-12-04T10:22:00+09:00"
    assert result["headline"].startswith("熊本地方では、濃霧")


def test_warnings_active_and_no_duplicates():
    data = [
        {
            "reportDatetime": "2026-12-04T10:00:00+09:00",
            "warning": {
                "class20Items": [
                    {
                        "areaCode": "4321500",
                        "kinds": [
                            {"code": "03", "status": "発表"},
                            {"code": "14", "status": "継続"},
                        ],
                    },
                    {"areaCode": "4310000", "kinds": [{"code": "05", "status": "発表"}]},
                ]
            },
        },
        {
            "reportDatetime": "2026-12-04T09:00:00+09:00",
            "warning": {
                "class20Items": [
                    {"areaCode": "4321500", "kinds": [{"code": "14", "status": "継続"}]},
                    {"areaCode": "4321200", "kinds": [{"status": "発表警報・注意報はなし"}]},
                ]
            },
        },
    ]
    result = parse_warnings(data, "天草市")
    assert result["municipalities"] == [
        {"municipality": "天草市", "active": ["大雨警報", "雷注意報"], "cleared": []}
    ]


def test_warnings_rejects_old_format():
    with pytest.raises(JmaError, match="形式"):
        parse_warnings({"areaTypes": []})


def test_warnings_rejects_unknown_municipality():
    with pytest.raises(JmaError, match="天草市、上天草市、苓北町"):
        parse_warnings(load("warning.json"), "熊本市")


# --- 取得クライアント -------------------------------------------------------


def test_client_fetches_latest_observation_and_caches():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("latest_time.txt"):
            return httpx.Response(200, text="2026-12-04T10:40:00+09:00\n")
        if request.url.path.endswith("/amedas/data/map/20261204104000.json"):
            return httpx.Response(200, json=load("amedas_map.json"))
        return httpx.Response(404)

    async def run():
        client = JmaClient(BASE_URL, transport=httpx.MockTransport(handler))
        try:
            first = await client.latest_observation()
            second = await client.latest_observation()
        finally:
            await client.aclose()
        return first, second

    (observed_at, data), second = asyncio.run(run())
    assert observed_at == "2026-12-04T10:40:00+09:00"
    assert "86316" in data
    assert second[0] == observed_at
    assert len(calls) == 2  # 2回目はキャッシュから返す


def test_client_wraps_http_error():
    async def run():
        client = JmaClient(
            BASE_URL,
            transport=httpx.MockTransport(lambda request: httpx.Response(503)),
        )
        try:
            await client.forecast()
        finally:
            await client.aclose()

    with pytest.raises(JmaError, match="取得できませんでした"):
        asyncio.run(run())
