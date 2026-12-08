"""設定の読み込み、プラグインの仕組み、海況観測プラグインのテスト。

外部には接続しない。取得先の応答は stubs/routes.py のスタブが返す。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from amakusa_mcp.config import ConfigError, Settings
from amakusa_mcp.fetch import collect, main as fetch_main
from amakusa_mcp.jma import JmaClient
from amakusa_mcp.plugins import FetchError, Plugin, load_plugins
from amakusa_mcp.plugins.jma import JmaPlugin
from amakusa_mcp.plugins.kaikyo import KaikyoClient, KaikyoPlugin, parse_current
from amakusa_mcp.server import build_server
from stubs import routes

STUB = "http://stub.invalid"
ENV = {
    "AMAKUSA_JMA_BASE_URL": f"{STUB}/jma",
    "AMAKUSA_KAIKYO_ENTRY_URL": f"{STUB}/kaikyo/entry",
    "AMAKUSA_KAIKYO_CURRENT_URL": f"{STUB}/kaikyo/current",
    "AMAKUSA_KAIKYO_STATIONS": "S0001:スタブ局A, S0002:スタブ局B",
    "AMAKUSA_KAIKYO_SOURCE": "スタブ",
}


def kaikyo_plugin(stations: dict[str, str] | None = None) -> KaikyoPlugin:
    client = KaikyoClient(
        ENV["AMAKUSA_KAIKYO_ENTRY_URL"],
        ENV["AMAKUSA_KAIKYO_CURRENT_URL"],
        transport=routes.transport(),
    )
    return KaikyoPlugin(
        client, stations or {"S0001": "スタブ局A", "S0002": "スタブ局B"}, "スタブ"
    )


def jma_plugin() -> JmaPlugin:
    return JmaPlugin(JmaClient(ENV["AMAKUSA_JMA_BASE_URL"], transport=routes.transport()))


# --- 設定 -------------------------------------------------------------------


def test_settings_reads_env_file_and_environment_wins(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("AMAKUSA_A=file\nAMAKUSA_B=file\n", encoding="utf-8")
    monkeypatch.setenv("AMAKUSA_B", "environment")
    settings = Settings.load(env_file)
    assert settings.get("AMAKUSA_A") == "file"
    assert settings.get("AMAKUSA_B") == "environment"


def test_settings_missing_value_names_the_variable():
    with pytest.raises(ConfigError, match="AMAKUSA_JMA_BASE_URL"):
        Settings({}).require_url("AMAKUSA_JMA_BASE_URL")


def test_settings_rejects_non_url_and_bad_pairs():
    settings = Settings({"U": "example.com", "P": "S0001"})
    with pytest.raises(ConfigError, match="URL"):
        settings.require_url("U")
    with pytest.raises(ConfigError, match="識別子:名前"):
        settings.pairs("P")


def test_settings_missing_explicit_env_file_raises(tmp_path):
    with pytest.raises(ConfigError, match="見つかりません"):
        Settings.load(tmp_path / "nothing.env")


# --- プラグインの読み込み ---------------------------------------------------


def test_load_plugins_defaults_to_jma_and_needs_its_setting():
    plugins = load_plugins(Settings(ENV))
    assert [p.name for p in plugins] == ["jma"]
    asyncio.run(plugins[0].aclose())
    with pytest.raises(ConfigError, match="AMAKUSA_JMA_BASE_URL"):
        load_plugins(Settings({}))


def test_load_plugins_by_setting_and_by_module_path():
    settings = Settings({**ENV, "AMAKUSA_PLUGINS": "jma, amakusa_mcp.plugins.kaikyo:create"})
    plugins = load_plugins(settings)
    assert [p.name for p in plugins] == ["jma", "kaikyo"]
    assert all(isinstance(p, Plugin) for p in plugins)
    for plugin in plugins:
        asyncio.run(plugin.aclose())


def test_load_plugins_unknown_name_lists_available():
    with pytest.raises(ConfigError, match="jma"):
        load_plugins(Settings({**ENV, "AMAKUSA_PLUGINS": "nothing"}))


def test_server_registers_only_republishable_plugins():
    jma, kaikyo = jma_plugin(), kaikyo_plugin()
    server = build_server([jma, kaikyo])  # kaikyo.register は呼ばれると例外になる

    async def names():
        tools = await server.list_tools()
        await jma.aclose()
        await kaikyo.aclose()
        return {tool.name for tool in tools}

    assert asyncio.run(names()) == {
        "list_stations",
        "get_current_weather",
        "get_forecast",
        "get_weather_overview",
        "get_warnings",
    }


# --- 海況観測 ---------------------------------------------------------------


def test_parse_current_reads_all_items_and_ignores_daily_average():
    page = (routes.DATA / "kaikyo" / "current_full.html").read_text(encoding="utf-8")
    assert parse_current(page) == {
        "observed_at": "2026-12-09T00:00:00+09:00",
        "water_temperature_c": 17.75,  # 後半の日平均水温（17.98）ではない
        "density_sigma_t": 15.7,
        "salinity_permil": 22.41,
        "chlorophyll_ug_l": 4.4,
    }


def test_parse_current_item_not_measured_is_none():
    page = (routes.DATA / "kaikyo" / "current_temperature_only.html").read_text(
        encoding="utf-8"
    )
    result = parse_current(page)
    assert result["water_temperature_c"] == 17.36
    assert result["salinity_permil"] is None
    assert result["chlorophyll_ug_l"] is None


def test_parse_current_without_time_raises():
    with pytest.raises(FetchError, match="観測時刻"):
        parse_current("<html><body>エラー</body></html>")


def test_kaikyo_fetch_enters_once_and_decodes_shift_jis():
    plugin = kaikyo_plugin()

    async def run():
        try:
            return await plugin.fetch()
        finally:
            await plugin.aclose()

    records = asyncio.run(run())
    assert [r["station"] for r in records] == ["スタブ局A", "スタブ局B"]
    assert records[0]["chlorophyll_ug_l"] == 4.4  # 半角カナの項目名を読めている
    assert records[1]["water_temperature_c"] == 17.36
    assert all(r["republish"] is False and r["source"] == "スタブ" for r in records)


def test_kaikyo_unknown_station_raises_fetch_error():
    plugin = kaikyo_plugin({"S9999": "存在しない局"})

    async def run():
        try:
            await plugin.fetch()
        finally:
            await plugin.aclose()

    with pytest.raises(FetchError, match="S9999"):
        asyncio.run(run())


def test_stub_refuses_page_without_session():
    assert routes.respond("GET", "/kaikyo/current", "StationIDList=S0001").status == 500


# --- 取得コマンド -----------------------------------------------------------


def test_collect_continues_after_one_plugin_fails():
    records, errors = asyncio.run(
        collect([kaikyo_plugin({"S9999": "存在しない局"}), jma_plugin()])
    )
    assert len(errors) == 1 and errors[0].startswith("kaikyo:")
    assert {r["station"] for r in records} == {"本渡", "牛深", "松島"}
    assert all(r["plugin"] == "jma" and r["republish"] is True for r in records)
    assert all("fetched_at" in r for r in records)


def test_fetch_command_reports_missing_setting(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("AMAKUSA_PLUGINS", raising=False)
    assert fetch_main([]) == 2
    assert "AMAKUSA_JMA_BASE_URL" in capsys.readouterr().err
