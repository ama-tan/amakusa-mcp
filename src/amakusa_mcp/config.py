"""設定の読み込み。

取得先のURLや観測局の識別子は、コードに書かず環境変数で渡す。
環境変数は `.env` ファイルにも書ける（`.env.example` を参照）。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from dotenv import dotenv_values

ENV_FILE_VARIABLE = "AMAKUSA_ENV_FILE"
DEFAULT_ENV_FILE = ".env"


class ConfigError(RuntimeError):
    """必要な設定がない、または値が正しくない。"""


class Settings:
    """環境変数から読んだ設定。値の検証は使う側（各プラグイン）が行う。"""

    def __init__(self, values: Mapping[str, str | None]) -> None:
        self._values = {k: v.strip() for k, v in values.items() if v and v.strip()}

    @classmethod
    def load(cls, env_file: str | Path | None = None) -> "Settings":
        """`.env` と環境変数を読む。同じ名前があれば環境変数を優先する。"""
        path = Path(env_file or os.environ.get(ENV_FILE_VARIABLE) or DEFAULT_ENV_FILE)
        values: dict[str, str | None] = {}
        if path.is_file():
            values.update(dotenv_values(path))
        elif env_file or os.environ.get(ENV_FILE_VARIABLE):
            raise ConfigError(f"設定ファイルが見つかりません: {path}")
        values.update(os.environ)
        return cls(values)

    def get(self, name: str, default: str | None = None) -> str | None:
        return self._values.get(name, default)

    def require(self, name: str) -> str:
        value = self._values.get(name)
        if value is None:
            raise ConfigError(
                f"設定 {name} がありません。.env か環境変数で指定してください"
                "（.env.example を参照）。"
            )
        return value

    def require_url(self, name: str) -> str:
        value = self.require(name)
        if not value.startswith(("http://", "https://")):
            raise ConfigError(f"設定 {name} はURLで指定してください: {value!r}")
        return value.rstrip("/")

    def names(self, name: str, default: str = "") -> list[str]:
        """カンマ区切りの値を、空要素を除いた一覧にする。"""
        raw = self._values.get(name, default)
        return [item.strip() for item in raw.split(",") if item.strip()]

    def pairs(self, name: str) -> dict[str, str]:
        """`識別子:表示名` をカンマで並べた値を辞書にする。"""
        result: dict[str, str] = {}
        for item in self.names(name):
            key, sep, label = item.partition(":")
            if not sep or not key.strip() or not label.strip():
                raise ConfigError(
                    f"設定 {name} は「識別子:名前」をカンマ区切りで指定してください: {item!r}"
                )
            result[key.strip()] = label.strip()
        if not result:
            raise ConfigError(f"設定 {name} がありません。")
        return result
