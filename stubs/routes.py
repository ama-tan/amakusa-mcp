"""外部の取得先の代わりに応答するスタブの中身。

テスト（httpx の MockTransport 経由）と、手元で動かすスタブサーバー
（stubs/server.py）が同じ応答を使う。外部連携を足すときは、ここに
その取得先の応答を足す。

    /jma/...     気象庁の公開JSONの代わり（stubs/data/jma）
    /kaikyo/...  自動海況観測の代わり（stubs/data/kaikyo）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs

import httpx

DATA = Path(__file__).parent / "data"

# 気象庁スタブが返す観測時刻。観測値のファイル名はこの時刻から決まる。
JMA_LATEST_TIME = "2026-12-04T10:40:00+09:00"
JMA_FILES = {
    "/jma/forecast/data/forecast/430000.json": "forecast.json",
    "/jma/forecast/data/overview_forecast/430000.json": "overview.json",
    "/jma/warning/data/r8/430000.json": "warning.json",
    "/jma/amedas/data/map/20261204104000.json": "amedas_map.json",
}

# 海況観測スタブ。入口でクッキーを受け取っていない閲覧は、本物と同じく500を返す。
KAIKYO_COOKIE = "ASPSESSIONIDSTUB=stub"
KAIKYO_ENCODING = "cp932"
KAIKYO_PAGES = {
    "S0001": "current_full.html",
    "S0002": "current_temperature_only.html",
}


@dataclass
class StubResponse:
    status: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)


def _json(name: str) -> StubResponse:
    return StubResponse(
        body=(DATA / "jma" / name).read_bytes(),
        headers={"Content-Type": "application/json"},
    )


def respond(method: str, path: str, query: str = "", cookie: str = "") -> StubResponse:
    """メソッドとパスに対する応答を返す。知らないパスは404。"""
    if path == "/jma/amedas/data/latest_time.txt":
        return StubResponse(body=JMA_LATEST_TIME.encode() + b"\n")
    if path in JMA_FILES:
        return _json(JMA_FILES[path])

    if path == "/kaikyo/entry" and method == "POST":
        return StubResponse(
            status=302,
            headers={"Set-Cookie": f"{KAIKYO_COOKIE}; path=/", "Location": "/kaikyo/main"},
        )
    if path == "/kaikyo/current":
        if KAIKYO_COOKIE not in cookie:
            return StubResponse(status=500, body=b"session required")
        station = parse_qs(query).get("StationIDList", [""])[0]
        page = KAIKYO_PAGES.get(station)
        if page is None:
            return StubResponse(status=500, body=b"unknown station")
        text = (DATA / "kaikyo" / page).read_text(encoding="utf-8")
        return StubResponse(
            body=text.encode(KAIKYO_ENCODING), headers={"Content-Type": "text/html"}
        )

    return StubResponse(status=404, body=b"not found")


def transport() -> httpx.MockTransport:
    """スタブの応答を返す httpx のトランスポート。テストで使う。"""

    def handler(request: httpx.Request) -> httpx.Response:
        result = respond(
            request.method,
            request.url.path,
            request.url.query.decode(),
            request.headers.get("cookie", ""),
        )
        return httpx.Response(result.status, content=result.body, headers=result.headers)

    return httpx.MockTransport(handler)
