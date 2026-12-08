"""プラグインの取得処理を1回実行し、結果をJSON Lines（1行1件）で出力する。

定期実行（cron など）から呼び、出力を保存先に追記する使い方を想定している。
常駐はしないので、実行のたびに起動して終わる。

    amakusa-fetch            設定 AMAKUSA_PLUGINS の全プラグイン
    amakusa-fetch kaikyo     名前を指定したプラグインだけ
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from typing import Any

from .config import ConfigError, Settings
from .plugins import FetchError, Plugin, load_plugins


async def collect(plugins: list[Plugin]) -> tuple[list[dict[str, Any]], list[str]]:
    """全プラグインから取得する。1つが失敗しても残りは続ける。"""
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    records: list[dict[str, Any]] = []
    errors: list[str] = []
    for plugin in plugins:
        try:
            for record in await plugin.fetch():
                records.append(
                    {
                        "plugin": plugin.name,
                        "fetched_at": fetched_at,
                        "republish": plugin.republish,
                        **record,
                    }
                )
        except FetchError as exc:
            errors.append(f"{plugin.name}: {exc}")
        finally:
            await plugin.aclose()
    return records, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="amakusa-fetch", description="観測値を1回取得してJSON Linesで出力する"
    )
    parser.add_argument("plugins", nargs="*", help="プラグイン名（省略時は設定の全プラグイン）")
    parser.add_argument("--env-file", help="設定ファイル（省略時は .env）")
    args = parser.parse_args(argv)
    try:
        plugins = load_plugins(Settings.load(args.env_file), args.plugins or None)
    except ConfigError as exc:
        print(f"amakusa-fetch: {exc}", file=sys.stderr)
        return 2
    records, errors = asyncio.run(collect(plugins))
    for record in records:
        print(json.dumps(record, ensure_ascii=False))
    for error in errors:
        print(f"amakusa-fetch: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
