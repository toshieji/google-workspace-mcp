# google-workspace-mcp

Google **Drive / Docs / Sheets / Slides** を操作する MCP サーバ（stdio 方式）。共有リンク設定・個別共有・コメント付与・本文/セル/スライドの編集・移動・ゴミ箱/削除など **計21ツール**を提供します。認証は OAuth（ユーザーアカウント）。中核の `gdocs.py` は MCP を介さず **CLI でも実行**できます。

> ⚠ **提案モード（Suggesting / トラックチェンジ）の“作成”は Google Docs API に存在しません**（読み取り専用）。本サーバは `gdocs_suggest_as_comments`（提案＋理由をコメントで一括付与）で代替します。

## ツール（21）

| 分類 | ツール |
|---|---|
| 共有 | `gdocs_get_permissions` / `gdocs_set_link_sharing` / `gdocs_share_with` |
| コメント | `gdocs_add_comment` / `gdocs_reply_comment` / `gdocs_suggest_as_comments` |
| Docs 本文 | `gdocs_replace_text` / `gdocs_insert_text` / `gdocs_batch_update` / `gdocs_create_from_markdown` |
| Drive | `drive_move` / `drive_trash` / `drive_delete` |
| Sheets | `gsheets_create` / `gsheets_read` / `gsheets_write` / `gsheets_append` |
| Slides | `gslides_create` / `gslides_read` / `gslides_replace_text` / `gslides_batch_update` |

> 共有・コメント・移動・削除は Sheets/Slides ファイルにも `file_id` でそのまま効きます（Drive 共通）。

## セットアップ

### 1. Google Cloud（一度だけ）
1. GCP プロジェクトで **Drive API / Google Docs API / Google Sheets API / Google Slides API** を有効化。
2. **OAuth クライアントID（アプリの種類＝デスクトップ）** を作成し、`client_secret.json` をこのディレクトリに置く。
3. スコープは `drive` ＋ `documents`（Sheets/Slides も `drive` でカバーされます）。
   - OAuth 同意画面が「外部」かつ「テスト」の場合は、テストユーザーに自分のアカウントを追加してください。

### 2. 仮想環境 + 依存
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 3. OAuth 同意（一度だけ）
```bash
.venv/bin/python auth_setup.py
```
ブラウザが開くので、**操作対象ファイルの所有者アカウント**でログイン＆同意 → `token.json` が生成されます。

> 既存ファイルの共有/編集/削除は、その**所有者本人の資格情報**でないと制限される場合があります（サービスアカウントは別人格のため anyone 共有や所有権操作が不可）。

### 4. MCP クライアントに登録（例: `.mcp.json`）
```json
{
  "mcpServers": {
    "google-workspace": {
      "command": "/ABSOLUTE/PATH/TO/.venv/bin/python",
      "args": ["/ABSOLUTE/PATH/TO/server.py"]
    }
  }
}
```
`/ABSOLUTE/PATH/TO/` は各自の環境の絶対パスに置き換えてください。登録後、MCP クライアント（Claude Code 等）を再起動すると 21 ツールが使えます。

## CLI で試す（`gdocs.py` 単体・使い捨てファイルで）
```bash
.venv/bin/python gdocs.py whoami
DOC=$(.venv/bin/python gdocs.py create_from_markdown --title "捨てDoc" --md $'# test\n本文AAA' | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
.venv/bin/python gdocs.py replace_text  "$DOC" --find AAA --replace BBB
.venv/bin/python gdocs.py add_comment   "$DOC" --content "確認" --quote "BBB"
.venv/bin/python gdocs.py set_link_sharing "$DOC" --role commenter --scope anyone
.venv/bin/python gdocs.py drive_trash   "$DOC"
# Sheets
SH=$(.venv/bin/python gdocs.py sheets_create --title "捨てSheet" | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
.venv/bin/python gdocs.py sheets_write "$SH" --range 'A1:B2' --values '[["名前","点数"],["山田","85"]]'
.venv/bin/python gdocs.py sheets_read  "$SH" --range 'A1:B2'
```

## 秘密情報（コミットしない）
`client_secret.json` / `token.json` / `.venv/` は `.gitignore` 済みです。**絶対にコミットしないでください**。

## 制約・注意
- **提案モードの作成は不可**（Google Docs API 非対応）→ `gdocs_suggest_as_comments` で代替。
- コメントの**位置アンカー**は Docs では API 制約が大きいため、`quote` を本文に引用して代替します。
- 組織（Google Workspace）ポリシーで「リンクを知る全員」共有が禁止の場合、`gdocs_set_link_sharing(scope=anyone)` はエラーになります → `gdocs_share_with` で個別共有してください。
- `delete` / `move` / 共有変更は**実データに影響します**。まず使い捨てファイルで挙動を確認してください。

## ライセンス
MIT License（`LICENSE` 参照）。
