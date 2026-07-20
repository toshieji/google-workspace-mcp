#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""google-workspace MCP サーバ（stdio）。

Google Drive / Docs / Sheets / Slides を操作する MCP。共有リンク設定・個別共有・コメント付与・
本文/セル/スライドの編集・移動・ゴミ箱/削除を公開する。中核は gdocs.py（CLI でも動く）。本 server は薄いラッパ。
認証は OAuth（token.json）。

提案モード（Suggesting）の自動作成は Google Docs API に無いため、
gdocs_suggest_as_comments（提案＋理由をコメントで一括付与）で代替する。

起動: .venv/bin/python server.py   （.mcp.json から stdio 起動）
"""
import logging
import os
import sys

from mcp.server.fastmcp import FastMCP

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gdocs  # 同ディレクトリの中核ラッパ

logging.basicConfig(
    level=os.environ.get("GDOCS_LOG_LEVEL", "INFO").upper(),
    stream=sys.stderr,  # stdout は JSON-RPC のため汚さない
    format="%(asctime)s google-docs %(levelname)s %(message)s",
)
log = logging.getLogger("google-docs")


# ---------- 認証（Bearer / TokenVerifier）----------
def _auth_kwargs() -> dict:
    """MCP_BEARER_TOKENS が設定されていれば FastMCP に token_verifier/auth を渡す（HTTP公開時に有効）。
    静的トークン検証（OAuth 認可サーバ不要の Resource Server）。claude.ai の一般公開コネクタには
    別途 OAuth 2.1 認可サーバが要る。"""
    raw = os.environ.get("MCP_BEARER_TOKENS", "").strip()
    if not raw:
        return {}
    from mcp.server.auth.provider import TokenVerifier, AccessToken
    from mcp.server.auth.settings import AuthSettings

    tokens = {t.strip() for t in raw.split(",") if t.strip()}
    scopes = ["mcp"]

    class _StaticVerifier(TokenVerifier):
        async def verify_token(self, token: str):
            if token in tokens:
                return AccessToken(token=token, client_id="static", scopes=scopes, expires_at=None)
            return None

    issuer = os.environ.get("MCP_ISSUER_URL", "http://localhost:8000")
    resource = os.environ.get("MCP_RESOURCE_SERVER_URL", issuer)
    return {
        "token_verifier": _StaticVerifier(),
        "auth": AuthSettings(issuer_url=issuer, resource_server_url=resource, required_scopes=scopes),
    }


def _server_kwargs() -> dict:
    kw: dict = {}
    host = os.environ.get("MCP_HOST")
    port = os.environ.get("MCP_PORT")
    if host:
        kw["host"] = host
    if port:
        kw["port"] = int(port)
    # リバースプロキシ/トンネル経由(別Host)で使う場合の DNS-rebinding 保護設定。
    #   MCP_ALLOWED_HOSTS="*"            → 保護を無効化(Bearer 認証で守る。最小実証/開発向け)
    #   MCP_ALLOWED_HOSTS="h1,h2"        → 許可ホストを限定(本番推奨)
    ah = os.environ.get("MCP_ALLOWED_HOSTS", "").strip()
    if ah:
        from mcp.server.transport_security import TransportSecuritySettings
        if ah == "*":
            kw["transport_security"] = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        else:
            hosts = [h.strip() for h in ah.split(",") if h.strip()]
            kw["transport_security"] = TransportSecuritySettings(
                allowed_hosts=hosts, allowed_origins=[f"https://{h}" for h in hosts])
    kw.update(_auth_kwargs())
    return kw


mcp = FastMCP("google-docs", **_server_kwargs())


# ---------- 共有 / 権限 ----------
@mcp.tool()
def gdocs_get_permissions(file_id: str) -> list:
    """ファイル/Doc の現在の共有状態（権限）を列挙する。"""
    return gdocs.get_permissions(file_id)


@mcp.tool()
def gdocs_set_link_sharing(file_id: str, role: str = "reader", scope: str = "anyone") -> dict:
    """共有リンクを設定する。role=reader|commenter|writer、scope=anyone(リンクを知る全員)|domain(組織内)。
    組織ポリシーで anyone 共有が禁止だとエラー → gdocs_share_with を使う。"""
    return gdocs.set_link_sharing(file_id, role, scope)


@mcp.tool()
def gdocs_share_with(file_id: str, email: str, role: str = "commenter", notify: bool = False) -> dict:
    """個人/グループのメールへ共有する。role=reader|commenter|writer。notify=True で通知メール。"""
    return gdocs.share_with(file_id, email, role, notify)


# ---------- コメント ----------
@mcp.tool()
def gdocs_add_comment(file_id: str, content: str, quote: str = "") -> dict:
    """コメント（注釈）を付与する。quote 指定時は該当箇所を引用して付ける。"""
    return gdocs.add_comment(file_id, content, quote or None)


@mcp.tool()
def gdocs_reply_comment(file_id: str, comment_id: str, content: str, resolve: bool = False) -> dict:
    """コメントへ返信する。resolve=True で解決にする。"""
    return gdocs.reply_comment(file_id, comment_id, content, resolve)


@mcp.tool()
def gdocs_list_comments(file_id: str, include_resolved: bool = False) -> dict:
    """コメント一覧を返す（返信含む）。既定では未解決コメントのみ。include_resolved=True で解決済みも含む。"""
    return gdocs.list_comments(file_id, include_resolved)


@mcp.tool()
def gdocs_suggest_as_comments(doc_id: str, items_json: str) -> dict:
    """[提案モード代替] items_json=[{quote,suggestion,reason}] を「提案＋理由」コメントとして一括付与する。
    Google Docs API は提案(Suggesting)の作成に非対応のため、コメントで代替する。"""
    return gdocs.suggest_as_comments(doc_id, items_json)


# ---------- 本文読み取り / タブ ----------
@mcp.tool()
def gdocs_tabs(doc_id: str) -> dict:
    """文書のタブ一覧（tabId・タイトル・階層）を返す。タブ指定の読み取り/置換/挿入の前に使う。"""
    return gdocs.doc_tabs(doc_id)


@mcp.tool()
def gdocs_read(doc_id: str, fmt: str = "markdown", tab_id: str = "") -> dict:
    """Doc の本文を読み取る。fmt=markdown|text|html。Google Doc はエクスポート変換、
    通常ファイル（.md/.txt 等）は中身をそのまま返す。tab_id 指定でそのタブのみ（テキスト形式）。"""
    return gdocs.doc_read(doc_id, fmt, tab_id or None)


# ---------- 本文編集 ----------
@mcp.tool()
def gdocs_replace_text(doc_id: str, find: str, replace: str, match_case: bool = True,
                       tab_id: str = "") -> dict:
    """本文を置換する（replaceAllText）。occurrencesChanged を返す。
    tab_id 指定でそのタブのみ、省略時は全タブが対象（tabId は gdocs_tabs で取得）。"""
    return gdocs.replace_text(doc_id, find, replace, match_case, tab_id or None)


@mcp.tool()
def gdocs_insert_text(doc_id: str, text: str, index: int = 0, after_text: str = "",
                      tab_id: str = "") -> dict:
    """本文へ挿入する。index>0 でその位置、after_text 指定でその直後、どちらも無ければ末尾。
    tab_id 指定でそのタブ内に挿入（tabId は gdocs_tabs で取得）。"""
    return gdocs.insert_text(doc_id, text, index or None, after_text or None, tab_id or None)


@mcp.tool()
def gdocs_batch_update(doc_id: str, requests_json: str) -> dict:
    """生の Docs batchUpdate を実行する（上級者向け）。requests_json は JSON 配列文字列。"""
    return gdocs.batch_update(doc_id, requests_json)


# ---------- 作成 / 移動 / 削除 ----------
@mcp.tool()
def gdocs_create_from_markdown(title: str, md: str, parent_id: str = "", as_doc: bool = True) -> dict:
    """Markdown を Google Doc 化して作成する。webViewLink を返す。as_doc=False で .md のまま保存。"""
    return gdocs.create_from_markdown(title, md, parent_id or None, as_doc)


@mcp.tool()
def gdocs_update_from_markdown(file_id: str, md: str) -> dict:
    """既存ファイルの中身を Markdown で丸ごと上書きする（Drive の上書き）。create_from_markdown が
    新規作成専用なのに対し、こちらは既存 file_id の内容を置き換える。対象が Google Doc なら
    Doc として変換取り込みされ、.md/.txt 等ならテキストとしてそのまま上書きされる。"""
    return gdocs.update_from_markdown(file_id, md)


@mcp.tool()
def drive_search(query: str, page_size: int = 20) -> dict:
    """Drive のファイルを検索する。query は Drive API の q 構文
    （例 "name contains '議事録' and trashed=false"、"'<folder_id>' in parents"）。更新日時降順。"""
    return gdocs.drive_search(query, page_size)


@mcp.tool()
def drive_copy(file_id: str, title: str = "", parent_id: str = "") -> dict:
    """ファイルを複製する。title で新名称、parent_id でコピー先フォルダを指定（省略時は元と同じ）。"""
    return gdocs.drive_copy(file_id, title or None, parent_id or None)


@mcp.tool()
def drive_rename(file_id: str, name: str) -> dict:
    """ファイル名を変更する（中身は変わらない）。"""
    return gdocs.drive_rename(file_id, name)


@mcp.tool()
def drive_move(file_id: str, add_parents: str, remove_parents: str = "") -> dict:
    """ファイルを別フォルダへ移動する（add_parents/remove_parents はフォルダID）。"""
    return gdocs.drive_move(file_id, add_parents, remove_parents or None)


@mcp.tool()
def drive_trash(file_id: str) -> dict:
    """ファイルをゴミ箱へ移す（復元可能）。"""
    return gdocs.drive_trash(file_id)


@mcp.tool()
def drive_delete(file_id: str) -> dict:
    """ファイルを完全削除する（復元不可・要注意）。本番データに効くため慎重に。"""
    return gdocs.drive_delete(file_id)


# ---------- Google Sheets ----------
@mcp.tool()
def gsheets_create(title: str, parent_id: str = "") -> dict:
    """空のスプレッドシートを作成する。webViewLink を返す。共有/移動/削除は drive_* を file_id で使う。"""
    return gdocs.sheets_create(title, parent_id or None)


@mcp.tool()
def gsheets_read(spreadsheet_id: str, range_a1: str) -> dict:
    """範囲（A1記法・例 'シート1!A1:C10'）を読み取り values（2次元配列）を返す。"""
    return gdocs.sheets_read(spreadsheet_id, range_a1)


@mcp.tool()
def gsheets_write(spreadsheet_id: str, range_a1: str, values_json: str) -> dict:
    """範囲に値を上書きする。values_json は2次元配列のJSON（例 '[["名前","点数"],["山田","85"]]'）。"""
    return gdocs.sheets_write(spreadsheet_id, range_a1, values_json)


@mcp.tool()
def gsheets_append(spreadsheet_id: str, range_a1: str, values_json: str) -> dict:
    """範囲の末尾へ行を追加する。values_json は2次元配列のJSON。"""
    return gdocs.sheets_append(spreadsheet_id, range_a1, values_json)


# ---------- Google Slides ----------
@mcp.tool()
def gslides_create(title: str, parent_id: str = "") -> dict:
    """空のプレゼンテーションを作成する。webViewLink を返す。共有/移動/削除は drive_* を file_id で使う。"""
    return gdocs.slides_create(title, parent_id or None)


@mcp.tool()
def gslides_read(presentation_id: str) -> dict:
    """各スライドの objectId とテキストを抽出して返す（確認・一次証拠用）。"""
    return gdocs.slides_read(presentation_id)


@mcp.tool()
def gslides_replace_text(presentation_id: str, find: str, replace: str, match_case: bool = True) -> dict:
    """全スライドのテキストを一括置換する（replaceAllText）。"""
    return gdocs.slides_replace_text(presentation_id, find, replace, match_case)


@mcp.tool()
def gslides_batch_update(presentation_id: str, requests_json: str) -> dict:
    """生の Slides batchUpdate を実行する（上級者向け）。requests_json は JSON 配列。"""
    return gdocs.slides_batch_update(presentation_id, requests_json)


def main():
    """MCP_TRANSPORT=stdio(既定) | streamable-http | sse で待受方式を選ぶ。"""
    transport = os.environ.get("MCP_TRANSPORT", "stdio").lower()
    authed = bool(os.environ.get("MCP_BEARER_TOKENS", "").strip())
    log.info("google-docs MCP start: transport=%s auth=%s token=%s",
             transport, authed, "present" if os.path.exists(gdocs.TOKEN) else "MISSING (run auth_setup.py)")
    if transport in ("streamable-http", "http", "streamable_http"):
        if not authed:
            log.warning("HTTP transport without MCP_BEARER_TOKENS — 認証なし公開は誰でも実行可能。設定推奨")
        mcp.run(transport="streamable-http")
    elif transport == "sse":
        mcp.run(transport="sse")
    else:
        mcp.run()


if __name__ == "__main__":
    main()
