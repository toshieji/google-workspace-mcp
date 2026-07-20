#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""google-workspace MCP の中核 — Drive/Docs/Sheets/Slides API ラッパ（CLI でも動く）。

共有リンク設定・コメント付与・本文/セル/スライドの編集・移動・削除 を提供する。
認証は OAuth（ユーザーアカウント）主。client_secret.json + token.json を**読む**。
token.json が無ければ auth_setup.py を案内（このモジュールは生成しない＝読むだけ）。

提案モード（Suggesting / トラックチェンジ）の**作成は Google Docs API に存在しない**
（読み取り専用 suggestionsViewMode のみ）。よって suggest_as_comments で「提案＋理由」コメントを
アンカー付与して代替する。

CLI 例:
  python gdocs.py whoami
  python gdocs.py create_from_markdown --title "捨てDoc" --md "# test\n本文"
  python gdocs.py update_from_markdown <file_id> --md "# test\n新本文"  # 既存ファイルを丸ごと上書き
  python gdocs.py replace_text  <doc_id> --find AAA --replace BBB
  python gdocs.py add_comment   <file_id> --content "指摘" --quote "対象文字列"
  python gdocs.py set_link_sharing <file_id> --role reader --scope anyone
  python gdocs.py get_permissions  <file_id>
  python gdocs.py drive_move    <file_id> --add <folder_id> --remove <folder_id>
  python gdocs.py drive_trash   <file_id>
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CLIENT_SECRET = os.environ.get("GDOCS_CLIENT_SECRET", os.path.join(HERE, "client_secret.json"))
TOKEN = os.environ.get("GDOCS_TOKEN", os.path.join(HERE, "token.json"))
# リンク共有・編集・削除まで行うため drive(フル)＋documents。
# Slides/Sheets ツールも提供するため presentations/spreadsheets も必須。
# ここが欠けると Slides(gslides_*)・Sheets(gsheets_*)が権限エラーで失敗する
# （Docs は documents で動くため「一部だけ失敗」に見えるので要注意）。
SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/presentations",
    "https://www.googleapis.com/auth/spreadsheets",
]

_drive = None
_docs = None


# ====================================================================
# 認証 / サービス
# ====================================================================
def _credentials():
    """token.json から OAuth 資格情報を得る。無効なら refresh、無ければ親切に停止。"""
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request

    if not os.path.exists(TOKEN):
        raise RuntimeError(
            f"token.json がありません（{TOKEN}）。先に\n"
            f"    {sys.executable} {os.path.join(HERE, 'auth_setup.py')}\n"
            "を実行し、Doc の所有者アカウントで OAuth 同意してください（README §セットアップ参照）。"
        )
    creds = Credentials.from_authorized_user_file(TOKEN, SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            with open(TOKEN, "w", encoding="utf-8") as f:
                f.write(creds.to_json())
        else:
            raise RuntimeError("token.json が無効です。auth_setup.py で再同意してください。")
    return creds


def services():
    """Drive v3 / Docs v1 サービス（遅延初期化）。"""
    global _drive, _docs
    if _drive is None or _docs is None:
        from googleapiclient.discovery import build

        creds = _credentials()
        _drive = build("drive", "v3", credentials=creds, cache_discovery=False)
        _docs = build("docs", "v1", credentials=creds, cache_discovery=False)
    return _drive, _docs


def whoami():
    """認証確認。ログイン中ユーザーと Drive 使用量の一部を返す。"""
    drive, _ = services()
    about = drive.about().get(fields="user(displayName,emailAddress)").execute()
    return about.get("user", {})


# ====================================================================
# 共有 / 権限
# ====================================================================
def get_permissions(file_id):
    """現在の共有状態を列挙。"""
    drive, _ = services()
    res = drive.permissions().list(
        fileId=file_id,
        fields="permissions(id,type,role,emailAddress,domain,displayName,allowFileDiscovery)",
        supportsAllDrives=True,
    ).execute()
    return res.get("permissions", [])


def set_link_sharing(file_id, role="reader", scope="anyone"):
    """共有リンク設定。scope=anyone(リンクを知る全員)/domain(組織内)、role=reader/commenter/writer。
    組織ポリシーで anyone 共有が禁止だと API がエラーを返す → その場合は share_with を使う。"""
    drive, _ = services()
    body = {"type": scope, "role": role}
    if scope == "domain":
        body["allowFileDiscovery"] = False  # リンクを知る人限定（検索に出さない）
    perm = drive.permissions().create(
        fileId=file_id, body=body, supportsAllDrives=True, fields="id,type,role",
    ).execute()
    return {"created": perm, "permissions": get_permissions(file_id)}


def share_with(file_id, email, role="commenter", notify=False):
    """個人/グループへ共有。role=reader/commenter/writer。notify=True で通知メール。"""
    drive, _ = services()
    body = {"type": "user", "role": role, "emailAddress": email}
    perm = drive.permissions().create(
        fileId=file_id, body=body, sendNotificationEmail=notify,
        supportsAllDrives=True, fields="id,type,role,emailAddress",
    ).execute()
    return perm


# ====================================================================
# コメント
# ====================================================================
def _anchor_for_quote(file_id, quote):
    """quote 文字列の位置アンカー（best-effort）。Drive コメントの Docs アンカーは公開仕様が薄く
    不安定なため、本実装では位置アンカーは付けず None を返す（content に引用を埋め込んで代替）。"""
    return None


def add_comment(file_id, content, quote=None):
    """コメント（注釈）付与。quote 指定時は本文に引用を埋め込む。
    ※ Drive コメントの“位置アンカー”は Docs では API 制約が大きいため、引用埋め込みで代替する。"""
    drive, _ = services()
    text = content if not quote else f"〔該当箇所「{quote}」〕\n{content}"
    body = {"content": text}
    anchor = _anchor_for_quote(file_id, quote) if quote else None
    if anchor:
        body["anchor"] = anchor
    return drive.comments().create(
        fileId=file_id, body=body, fields="id,content,anchor,resolved,createdTime",
    ).execute()


def reply_comment(file_id, comment_id, content, resolve=False):
    """コメントへ返信。resolve=True で解決にする。"""
    drive, _ = services()
    body = {"content": content}
    if resolve:
        body["action"] = "resolve"
    return drive.replies().create(
        fileId=file_id, commentId=comment_id, body=body, fields="id,content,action",
    ).execute()


def list_comments(file_id, include_resolved=False):
    """コメント一覧（返信含む）。include_resolved=False なら未解決のみ返す。"""
    drive, _ = services()
    out, token = [], None
    fields = ("nextPageToken,comments(id,content,resolved,createdTime,author(displayName),"
              "quotedFileContent(value),replies(id,content,author(displayName),createdTime))")
    while True:
        res = drive.comments().list(
            fileId=file_id, pageToken=token, pageSize=100, fields=fields,
        ).execute()
        for c in res.get("comments", []):
            if include_resolved or not c.get("resolved"):
                out.append(c)
        token = res.get("nextPageToken")
        if not token:
            break
    return {"count": len(out), "comments": out}


def suggest_as_comments(doc_id, items):
    """提案モードの代替。items=[{quote, suggestion, reason}] を「提案＋理由」コメントとして一括付与。"""
    if isinstance(items, str):
        items = json.loads(items)
    out = []
    for it in items:
        content = f"【提案】{it.get('suggestion', '')}\n【理由】{it.get('reason', '')}"
        com = add_comment(doc_id, content, quote=it.get("quote"))
        out.append({"quote": it.get("quote"), "comment_id": com.get("id")})
    return {"count": len(out), "comments": out}


# ====================================================================
# タブ（Google Docs のドキュメントタブ）
# ====================================================================
def _find_tab(tabs, tab_id):
    for t in tabs:
        if t.get("tabProperties", {}).get("tabId") == tab_id:
            return t
        r = _find_tab(t.get("childTabs", []), tab_id)
        if r:
            return r
    return None


def _get_tab(doc_id, tab_id):
    _, docs = services()
    doc = docs.documents().get(documentId=doc_id, includeTabsContent=True).execute()
    tab = _find_tab(doc.get("tabs", []), tab_id)
    if tab is None:
        raise RuntimeError(f"タブ '{tab_id}' が見つかりません。doc_tabs でタブ一覧を確認してください")
    return tab


def _tab_text(tab):
    buf = []
    for el in tab.get("documentTab", {}).get("body", {}).get("content", []):
        para = el.get("paragraph")
        if not para:
            continue
        for e in para.get("elements", []):
            buf.append(e.get("textRun", {}).get("content", ""))
    return "".join(buf)


def doc_tabs(doc_id):
    """タブ一覧（tabId・タイトル・階層）。タブ未使用の文書では単一タブが返る。"""
    _, docs = services()
    doc = docs.documents().get(documentId=doc_id, includeTabsContent=True).execute()
    out = []

    def walk(tabs, level=0):
        for t in tabs:
            p = t.get("tabProperties", {})
            out.append({"tabId": p.get("tabId"), "title": p.get("title"),
                        "index": p.get("index"), "nestingLevel": level})
            walk(t.get("childTabs", []), level + 1)

    walk(doc.get("tabs", []))
    return {"count": len(out), "tabs": out}


# ====================================================================
# 本文読み取り
# ====================================================================
def doc_read(doc_id, fmt="markdown", tab_id=None):
    """Doc 本文をエクスポートして返す。fmt=markdown|text|html（Drive files.export、上限10MB）。
    Google Doc 以外（.md/.txt 等の通常ファイル）は files.get(alt=media) でそのまま取得する。
    tab_id 指定時はそのタブのみをプレーンテキストで返す（エクスポートは全タブ結合のため）。"""
    if tab_id:
        tab = _get_tab(doc_id, tab_id)
        p = tab.get("tabProperties", {})
        return {"tabId": tab_id, "title": p.get("title"), "format": "text", "content": _tab_text(tab)}
    drive, _ = services()
    meta = drive.files().get(fileId=doc_id, fields="mimeType,name", supportsAllDrives=True).execute()
    mime_map = {"markdown": "text/markdown", "text": "text/plain", "html": "text/html"}
    if meta.get("mimeType", "").startswith("application/vnd.google-apps."):
        data = drive.files().export(fileId=doc_id, mimeType=mime_map.get(fmt, "text/markdown")).execute()
    else:
        data = drive.files().get_media(fileId=doc_id, supportsAllDrives=True).execute()
    text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
    return {"name": meta.get("name"), "mimeType": meta.get("mimeType"), "format": fmt, "content": text}


# ====================================================================
# 本文編集（Docs batchUpdate）
# ====================================================================
def replace_text(doc_id, find, replace, match_case=True, tab_id=None):
    """本文置換（replaceAllText）。tab_id 指定でそのタブのみ、省略時は全タブが対象。"""
    _, docs = services()
    body = {"containsText": {"text": find, "matchCase": match_case}, "replaceText": replace}
    if tab_id:
        body["tabsCriteria"] = {"tabIds": [tab_id]}
    res = docs.documents().batchUpdate(documentId=doc_id, body={"requests": [{"replaceAllText": body}]}).execute()
    n = sum(r.get("replaceAllText", {}).get("occurrencesChanged", 0) for r in res.get("replies", []))
    return {"occurrencesChanged": n}


def _body_content(doc_id, tab_id=None):
    """本文要素リスト。tab_id 指定時はそのタブの body、省略時は既定タブ（先頭）の body。"""
    if tab_id:
        return _get_tab(doc_id, tab_id).get("documentTab", {}).get("body", {}).get("content", [])
    _, docs = services()
    doc = docs.documents().get(documentId=doc_id).execute()
    return doc.get("body", {}).get("content", [])


def _doc_end_index(doc_id, tab_id=None):
    end = 1
    for el in _body_content(doc_id, tab_id):
        if "endIndex" in el:
            end = el["endIndex"]
    return max(1, end - 1)


def _index_after(doc_id, needle, tab_id=None):
    for el in _body_content(doc_id, tab_id):
        para = el.get("paragraph")
        if not para:
            continue
        for pe in para.get("elements", []):
            tr = pe.get("textRun")
            if tr and needle in (tr.get("content") or ""):
                return pe["startIndex"] + (tr["content"].index(needle) + len(needle))
    return None


def insert_text(doc_id, text, index=None, after_text=None, tab_id=None):
    """本文挿入。index 指定 / after_text の直後 / 省略時は末尾。tab_id 指定でそのタブ内に挿入。"""
    _, docs = services()
    if index is None:
        if after_text:
            index = _index_after(doc_id, after_text, tab_id)
            if index is None:
                raise RuntimeError(f"after_text '{after_text}' が本文に見つかりません")
        else:
            index = _doc_end_index(doc_id, tab_id)
    loc = {"index": index}
    if tab_id:
        loc["tabId"] = tab_id
    req = [{"insertText": {"location": loc, "text": text}}]
    docs.documents().batchUpdate(documentId=doc_id, body={"requests": req}).execute()
    return {"insertedAt": index, "tabId": tab_id, "chars": len(text)}


def batch_update(doc_id, requests):
    """生バッチ（上級者向け）。requests は list か JSON 文字列。"""
    _, docs = services()
    if isinstance(requests, str):
        requests = json.loads(requests)
    return docs.documents().batchUpdate(documentId=doc_id, body={"requests": requests}).execute()


# ====================================================================
# 作成 / 移動 / 削除（Drive）
# ====================================================================
def create_from_markdown(title, md, parent_id=None, as_doc=True):
    """Markdown を Google Doc 化（Drive の text/markdown インポートを利用）。
    as_doc=False なら .md ファイルのまま保存。返り値に webViewLink を含む。"""
    from googleapiclient.http import MediaInMemoryUpload

    drive, _ = services()
    meta = {"name": title}
    if parent_id:
        meta["parents"] = [parent_id]
    meta["mimeType"] = "application/vnd.google-apps.document" if as_doc else "text/markdown"
    media = MediaInMemoryUpload(md.encode("utf-8"), mimetype="text/markdown", resumable=False)
    return drive.files().create(
        body=meta, media_body=media, supportsAllDrives=True,
        fields="id,name,mimeType,webViewLink,parents",
    ).execute()


def update_from_markdown(file_id, md):
    """既存ファイルの中身を Markdown で丸ごと上書きする（Drive files.update + media差し替え）。
    対象ファイルの mimeType はそのまま維持される（Google Doc なら Doc として変換取り込みされる、
    .md/.txt 等ならテキストとしてそのまま上書きされる）。create_from_markdown が「新規作成専用」なのに対し、
    こちらは既存 file_id の内容を置き換える（＝Drive ファイルの上書き）ための対となる関数。"""
    from googleapiclient.http import MediaInMemoryUpload

    drive, _ = services()
    media = MediaInMemoryUpload(md.encode("utf-8"), mimetype="text/markdown", resumable=False)
    return drive.files().update(
        fileId=file_id, media_body=media, supportsAllDrives=True,
        fields="id,name,mimeType,webViewLink,modifiedTime",
    ).execute()


def drive_search(query, page_size=20):
    """Drive ファイル検索。query は Drive API の q 構文
    （例: "name contains '議事録' and trashed=false"、"'<folder_id>' in parents"）。"""
    drive, _ = services()
    res = drive.files().list(
        q=query, pageSize=page_size, orderBy="modifiedTime desc",
        fields="files(id,name,mimeType,webViewLink,modifiedTime,parents,trashed)",
        supportsAllDrives=True, includeItemsFromAllDrives=True,
    ).execute()
    files = res.get("files", [])
    return {"count": len(files), "files": files}


def drive_copy(file_id, title=None, parent_id=None):
    """ファイルを複製する。title で新名称、parent_id でコピー先フォルダを指定（省略時は元と同じ）。"""
    drive, _ = services()
    body = {}
    if title:
        body["name"] = title
    if parent_id:
        body["parents"] = [parent_id]
    return drive.files().copy(
        fileId=file_id, body=body, supportsAllDrives=True,
        fields="id,name,mimeType,webViewLink,parents",
    ).execute()


def drive_rename(file_id, name):
    """ファイル名を変更する（中身は変わらない）。"""
    drive, _ = services()
    return drive.files().update(
        fileId=file_id, body={"name": name}, supportsAllDrives=True, fields="id,name,webViewLink",
    ).execute()


def drive_move(file_id, add_parents, remove_parents=None):
    """フォルダ移動（addParents/removeParents）。"""
    drive, _ = services()
    kw = {"fileId": file_id, "addParents": add_parents,
          "supportsAllDrives": True, "fields": "id,parents"}
    if remove_parents:
        kw["removeParents"] = remove_parents
    return drive.files().update(**kw).execute()


def drive_trash(file_id):
    """ゴミ箱へ（復元可能）。"""
    drive, _ = services()
    return drive.files().update(
        fileId=file_id, body={"trashed": True}, supportsAllDrives=True, fields="id,trashed,name",
    ).execute()


def drive_delete(file_id):
    """完全削除（復元不可・要注意）。"""
    drive, _ = services()
    drive.files().delete(fileId=file_id, supportsAllDrives=True).execute()
    return {"deleted": True, "file_id": file_id}


# ====================================================================
# Google Sheets（スプレッドシート）— 共有/移動/削除は drive_* を file_id で流用
# ====================================================================
_sheets = None
_slides = None


def _sheets_svc():
    global _sheets
    if _sheets is None:
        from googleapiclient.discovery import build
        _sheets = build("sheets", "v4", credentials=_credentials(), cache_discovery=False)
    return _sheets


def _slides_svc():
    global _slides
    if _slides is None:
        from googleapiclient.discovery import build
        _slides = build("slides", "v1", credentials=_credentials(), cache_discovery=False)
    return _slides


def sheets_create(title, parent_id=None):
    """空のスプレッドシートを作成。"""
    drive, _ = services()
    meta = {"name": title, "mimeType": "application/vnd.google-apps.spreadsheet"}
    if parent_id:
        meta["parents"] = [parent_id]
    return drive.files().create(body=meta, supportsAllDrives=True, fields="id,name,webViewLink").execute()


def sheets_read(spreadsheet_id, range_a1):
    """範囲(A1記法、例 'シート1!A1:C10')を読み取り values(2次元配列)を返す。"""
    s = _sheets_svc()
    r = s.spreadsheets().values().get(spreadsheetId=spreadsheet_id, range=range_a1).execute()
    return {"range": r.get("range"), "values": r.get("values", [])}


def sheets_write(spreadsheet_id, range_a1, values):
    """範囲に値を上書き。values は2次元配列か JSON文字列。USER_ENTERED 解釈(数式可)。"""
    if isinstance(values, str):
        values = json.loads(values)
    s = _sheets_svc()
    r = s.spreadsheets().values().update(
        spreadsheetId=spreadsheet_id, range=range_a1, valueInputOption="USER_ENTERED",
        body={"values": values}).execute()
    return {"updatedRange": r.get("updatedRange"), "updatedCells": r.get("updatedCells")}


def sheets_append(spreadsheet_id, range_a1, values):
    """範囲の末尾に行を追加。values は2次元配列か JSON文字列。"""
    if isinstance(values, str):
        values = json.loads(values)
    s = _sheets_svc()
    r = s.spreadsheets().values().append(
        spreadsheetId=spreadsheet_id, range=range_a1, valueInputOption="USER_ENTERED",
        insertDataOption="INSERT_ROWS", body={"values": values}).execute()
    return {"updates": r.get("updates")}


# ====================================================================
# Google Slides（スライド）— 共有/移動/削除は drive_* を file_id で流用
# ====================================================================
def slides_create(title, parent_id=None):
    """空のプレゼンテーションを作成。"""
    drive, _ = services()
    meta = {"name": title, "mimeType": "application/vnd.google-apps.presentation"}
    if parent_id:
        meta["parents"] = [parent_id]
    return drive.files().create(body=meta, supportsAllDrives=True, fields="id,name,webViewLink").execute()


def slides_read(presentation_id):
    """各スライドの objectId とテキストを抽出して返す（確認・一次証拠用）。"""
    s = _slides_svc()
    p = s.presentations().get(presentationId=presentation_id).execute()
    out = []
    for sl in p.get("slides", []):
        buf = []
        for el in sl.get("pageElements", []):
            for te in el.get("shape", {}).get("text", {}).get("textElements", []):
                tr = te.get("textRun")
                if tr:
                    buf.append(tr.get("content", ""))
        out.append({"objectId": sl.get("objectId"), "text": "".join(buf).strip()})
    return {"title": p.get("title"), "n": len(out), "slides": out}


def slides_replace_text(presentation_id, find, replace, match_case=True):
    """全スライドのテキストを一括置換（replaceAllText）。"""
    s = _slides_svc()
    req = [{"replaceAllText": {"containsText": {"text": find, "matchCase": match_case}, "replaceText": replace}}]
    r = s.presentations().batchUpdate(presentationId=presentation_id, body={"requests": req}).execute()
    n = sum(x.get("replaceAllText", {}).get("occurrencesChanged", 0) for x in r.get("replies", []))
    return {"occurrencesChanged": n}


def slides_batch_update(presentation_id, requests):
    """生の Slides batchUpdate（上級者向け）。requests は list か JSON文字列。"""
    if isinstance(requests, str):
        requests = json.loads(requests)
    s = _slides_svc()
    return s.presentations().batchUpdate(presentationId=presentation_id, body={"requests": requests}).execute()


# ====================================================================
# CLI（テスト用・MCP は薄いラッパ）
# ====================================================================
def _build_parser():
    p = argparse.ArgumentParser(description="google-docs MCP core (Drive/Docs wrapper, CLI)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("whoami")

    s = sub.add_parser("get_permissions"); s.add_argument("file_id")
    s = sub.add_parser("set_link_sharing"); s.add_argument("file_id")
    s.add_argument("--role", default="reader", choices=["reader", "commenter", "writer"])
    s.add_argument("--scope", default="anyone", choices=["anyone", "domain"])
    s = sub.add_parser("share_with"); s.add_argument("file_id")
    s.add_argument("--email", required=True); s.add_argument("--role", default="commenter")
    s.add_argument("--notify", action="store_true")

    s = sub.add_parser("add_comment"); s.add_argument("file_id")
    s.add_argument("--content", required=True); s.add_argument("--quote")
    s = sub.add_parser("reply_comment"); s.add_argument("file_id")
    s.add_argument("--comment-id", dest="comment_id", required=True)
    s.add_argument("--content", required=True); s.add_argument("--resolve", action="store_true")
    s = sub.add_parser("suggest_as_comments"); s.add_argument("doc_id")
    s.add_argument("--items", required=True, help='JSON配列 [{"quote","suggestion","reason"}]')
    s = sub.add_parser("list_comments"); s.add_argument("file_id")
    s.add_argument("--include-resolved", dest="include_resolved", action="store_true")

    s = sub.add_parser("doc_read"); s.add_argument("doc_id")
    s.add_argument("--format", dest="fmt", default="markdown", choices=["markdown", "text", "html"])
    s.add_argument("--tab", dest="tab_id")
    s = sub.add_parser("doc_tabs"); s.add_argument("doc_id")

    s = sub.add_parser("replace_text"); s.add_argument("doc_id")
    s.add_argument("--find", required=True); s.add_argument("--replace", required=True)
    s.add_argument("--ignore-case", dest="ignore_case", action="store_true")
    s.add_argument("--tab", dest="tab_id")
    s = sub.add_parser("insert_text"); s.add_argument("doc_id")
    s.add_argument("--text", required=True); s.add_argument("--index", type=int)
    s.add_argument("--after-text", dest="after_text"); s.add_argument("--tab", dest="tab_id")
    s = sub.add_parser("batch_update"); s.add_argument("doc_id")
    s.add_argument("--requests", required=True, help="JSON配列")

    s = sub.add_parser("create_from_markdown")
    s.add_argument("--title", required=True)
    s.add_argument("--md"); s.add_argument("--md-file", dest="md_file")
    s.add_argument("--parent"); s.add_argument("--as-md", dest="as_md", action="store_true")

    s = sub.add_parser("update_from_markdown"); s.add_argument("file_id")
    s.add_argument("--md"); s.add_argument("--md-file", dest="md_file")

    s = sub.add_parser("drive_search")
    s.add_argument("--query", required=True, help="Drive API q 構文")
    s.add_argument("--limit", dest="page_size", type=int, default=20)
    s = sub.add_parser("drive_copy"); s.add_argument("file_id")
    s.add_argument("--title"); s.add_argument("--parent")
    s = sub.add_parser("drive_rename"); s.add_argument("file_id")
    s.add_argument("--name", required=True)
    s = sub.add_parser("drive_move"); s.add_argument("file_id")
    s.add_argument("--add", dest="add_parents", required=True)
    s.add_argument("--remove", dest="remove_parents")
    s = sub.add_parser("drive_trash"); s.add_argument("file_id")
    s = sub.add_parser("drive_delete"); s.add_argument("file_id")

    # Sheets
    s = sub.add_parser("sheets_create"); s.add_argument("--title", required=True); s.add_argument("--parent")
    s = sub.add_parser("sheets_read"); s.add_argument("spreadsheet_id"); s.add_argument("--range", dest="range_a1", required=True)
    s = sub.add_parser("sheets_write"); s.add_argument("spreadsheet_id"); s.add_argument("--range", dest="range_a1", required=True); s.add_argument("--values", required=True, help="2次元JSON配列")
    s = sub.add_parser("sheets_append"); s.add_argument("spreadsheet_id"); s.add_argument("--range", dest="range_a1", required=True); s.add_argument("--values", required=True, help="2次元JSON配列")
    # Slides
    s = sub.add_parser("slides_create"); s.add_argument("--title", required=True); s.add_argument("--parent")
    s = sub.add_parser("slides_read"); s.add_argument("presentation_id")
    s = sub.add_parser("slides_replace_text"); s.add_argument("presentation_id"); s.add_argument("--find", required=True); s.add_argument("--replace", required=True)
    s = sub.add_parser("slides_batch_update"); s.add_argument("presentation_id"); s.add_argument("--requests", required=True, help="JSON配列")
    return p


def main(argv=None):
    a = _build_parser().parse_args(argv)
    c = a.cmd
    if c == "whoami":
        r = whoami()
    elif c == "get_permissions":
        r = get_permissions(a.file_id)
    elif c == "set_link_sharing":
        r = set_link_sharing(a.file_id, a.role, a.scope)
    elif c == "share_with":
        r = share_with(a.file_id, a.email, a.role, a.notify)
    elif c == "add_comment":
        r = add_comment(a.file_id, a.content, a.quote)
    elif c == "reply_comment":
        r = reply_comment(a.file_id, a.comment_id, a.content, a.resolve)
    elif c == "suggest_as_comments":
        r = suggest_as_comments(a.doc_id, a.items)
    elif c == "list_comments":
        r = list_comments(a.file_id, a.include_resolved)
    elif c == "doc_read":
        r = doc_read(a.doc_id, a.fmt, a.tab_id)
    elif c == "doc_tabs":
        r = doc_tabs(a.doc_id)
    elif c == "replace_text":
        r = replace_text(a.doc_id, a.find, a.replace, match_case=not a.ignore_case, tab_id=a.tab_id)
    elif c == "insert_text":
        r = insert_text(a.doc_id, a.text, a.index, a.after_text, a.tab_id)
    elif c == "batch_update":
        r = batch_update(a.doc_id, a.requests)
    elif c == "create_from_markdown":
        md = a.md
        if a.md_file:
            with open(a.md_file, encoding="utf-8") as f:
                md = f.read()
        if md is None:
            raise SystemExit("--md か --md-file が必要です")
        r = create_from_markdown(a.title, md, a.parent, as_doc=not a.as_md)
    elif c == "update_from_markdown":
        md = a.md
        if a.md_file:
            with open(a.md_file, encoding="utf-8") as f:
                md = f.read()
        if md is None:
            raise SystemExit("--md か --md-file が必要です")
        r = update_from_markdown(a.file_id, md)
    elif c == "drive_search":
        r = drive_search(a.query, a.page_size)
    elif c == "drive_copy":
        r = drive_copy(a.file_id, a.title, a.parent)
    elif c == "drive_rename":
        r = drive_rename(a.file_id, a.name)
    elif c == "drive_move":
        r = drive_move(a.file_id, a.add_parents, a.remove_parents)
    elif c == "drive_trash":
        r = drive_trash(a.file_id)
    elif c == "drive_delete":
        r = drive_delete(a.file_id)
    elif c == "sheets_create":
        r = sheets_create(a.title, a.parent)
    elif c == "sheets_read":
        r = sheets_read(a.spreadsheet_id, a.range_a1)
    elif c == "sheets_write":
        r = sheets_write(a.spreadsheet_id, a.range_a1, a.values)
    elif c == "sheets_append":
        r = sheets_append(a.spreadsheet_id, a.range_a1, a.values)
    elif c == "slides_create":
        r = slides_create(a.title, a.parent)
    elif c == "slides_read":
        r = slides_read(a.presentation_id)
    elif c == "slides_replace_text":
        r = slides_replace_text(a.presentation_id, a.find, a.replace)
    elif c == "slides_batch_update":
        r = slides_batch_update(a.presentation_id, a.requests)
    else:
        raise SystemExit(f"unknown command: {c}")
    print(json.dumps(r, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
