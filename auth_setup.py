#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一度きりの OAuth 同意 → token.json 生成。

前提: 同ディレクトリに client_secret.json（GCP のデスクトップアプリ用 OAuth クライアント）。
実行:
    .venv/bin/python auth_setup.py
  → ブラウザが開く。**Drive 上の Doc を作成した所有者アカウント**でログイン＆同意。
  → token.json（refresh token 込み）を保存。以後 gdocs.py / server.py が使う。

scope は Drive/Docs に加え Slides(presentations)/Sheets(spreadsheets)。
gdocs.py の SCOPES と必ず一致させる（ずれると Slides/Sheets が権限エラーになる）。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CLIENT_SECRET = os.environ.get("GDOCS_CLIENT_SECRET", os.path.join(HERE, "client_secret.json"))
TOKEN = os.environ.get("GDOCS_TOKEN", os.path.join(HERE, "token.json"))
# ⚠ gdocs.py の SCOPES と必ず一致させること（ずれると Slides/Sheets が権限エラー）。
SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/presentations",
    "https://www.googleapis.com/auth/spreadsheets",
]


def main():
    if not os.path.exists(CLIENT_SECRET):
        sys.exit(
            f"client_secret.json がありません（{CLIENT_SECRET}）。\n"
            "GCP コンソールで OAuth クライアントID（デスクトップアプリ）を作成し、ダウンロードした\n"
            "JSON をこのパスに置いてください（README §セットアップ 参照）。"
        )
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRET, SCOPES)
    # ローカルサーバを立ててブラウザ同意。prompt=consent で refresh_token を確実に取得。
    creds = flow.run_local_server(port=0, prompt="consent")
    with open(TOKEN, "w", encoding="utf-8") as f:
        f.write(creds.to_json())
    print(f"OK: token.json を保存しました → {TOKEN}")
    print("これで gdocs.py / server.py が Drive/Docs を操作できます。")


if __name__ == "__main__":
    main()
