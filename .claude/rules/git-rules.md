# git ルール

## 基本原則

- git コマンドはリポジトリのルートから実行する
- `cd <path> && git ...`、`git -C`、`--git-dir` は使わない
- 操作前に `git status` で状態を確認する

## 禁止操作

| 操作 | 理由 |
| --- | --- |
| `git rebase` | 履歴が書き換わり PR が無効になる |
| `git push --force` | リモートの作業を上書きする |
| `--no-verify` | フックを回避してルールチェックを迂回する |
| `git -C <path>` / `cd <path> && git ...` | 意図しない場所で操作が実行される |
| `git rm` + `git add` でのファイル移動 | `git mv` を使う |
| main への直接 push・マージ | main へのマージは人が行う |
| `python3 -c "..."` などのインラインスクリプト | スクリプトファイルを作って実行する |

## ブランチ

2段構造:`feature/*` `fix/*` `docs/*` → `sprint/sprint-NNN` → `main`。

| ブランチ | 直接 push | マージ方法 | 許可されるソース |
| --- | --- | --- | --- |
| `main` | 禁止 | 人が手動でマージ | `sprint/sprint-*` の PR のみ |
| `sprint/sprint-*` | 禁止(PR 経由) | PR マージ(squash) | `feature/*` `fix/*` `docs/*` の PR |
| `feature/*` `fix/*` `docs/*` | 自由 | — | — |

- スプリント開始は `scripts/sprint-setup.sh <NNN>`(milestone と `sprint/sprint-NNN` を作る)
- 作業ブランチは sprint ブランチから切る。名前は `feature/<Issue番号>-<要約>` / `fix/<Issue番号>-<要約>` / `docs/<要約>`
- DB の migration と破壊的変更は独立した PR にする

## PR

- 本文は `tmp/pr_body.md` に書いて `--body-file` で渡す(`tmp/` は .gitignore 済み)
- 本文に Issue 番号、元の Plane 作業項目の ID、受入条件の検証結果、検証ログを書く
- 未確認の自動マージはしない

## コミット・プッシュ前

1. `git pull origin <current-branch> --no-rebase`
2. コンフリクトは sprint ブランチを merge して解消する(rebase しない)
