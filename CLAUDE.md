# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

An MCP server (stdio, optionally streamable-http/sse) exposing 28 tools for Google Drive / Docs / Sheets / Slides: search, read, sharing, comments, body/cell/slide editing (incl. Docs document tabs), create/overwrite from Markdown, copy, rename, move, trash, delete. Python, no build step, no test suite.

## Architecture

Three files, one direction of dependency:

- `gdocs.py` — the core. All Google API logic lives here (auth, Drive/Docs/Sheets/Slides service wrappers). Also a standalone CLI (`python gdocs.py <subcommand>`), which is the primary way to test changes without an MCP client.
- `server.py` — thin FastMCP wrapper. Each `@mcp.tool()` is a 1–3 line delegation to a `gdocs.*` function. Tool docstrings (Japanese) are the tool descriptions shown to MCP clients.
- `auth_setup.py` — one-time OAuth consent flow; writes `token.json`. `gdocs.py` only *reads* `token.json` (refreshes if expired, never initiates consent).

**Adding a tool requires touching three places**: the function in `gdocs.py`, a CLI subcommand in `_build_parser()` + dispatch in `main()` (same file), and an `@mcp.tool()` wrapper in `server.py`. Also bump the tool count and table in `README.md` (it appears in both the English and Japanese halves).

**SCOPES must stay identical** in `gdocs.py` and `auth_setup.py` (drive + documents + presentations + spreadsheets). A mismatch causes partial failures that look confusing (Docs works, Sheets/Slides get permission errors). Changing scopes requires re-running `auth_setup.py`.

Google API services are lazily built and cached in module-level globals (`_drive`, `_docs`, `_sheets`, `_slides`).

## The deployed sibling copy (important)

A **fork of this code lives in another repo and is what actually serves the public connector**: `~/projects/a4u20260509/waca-certification/plugins/google-docs/mcp/` (branch `feat/senior-moodle-grading`), deployed on a GCP VM (`gdocs-mcp`, us-west1-b, project `databeatwaca210204`) behind `https://gdocs.ejtter.uk/mcp` via a cloudflared tunnel + systemd (`gdocs-mcp`, `gdocs-tunnel`).

That copy has features this repo does not — do **not** blindly overwrite it:
- `oauth_provider.py` (OAuth 2.1 authorization server + password gate + **per-user Google auth**: each connector user consents with their own Google account; `CREDS_HOOK`/`_svc` per-user service cache in its `gdocs.py`)
- `read_text` in `gdocs.py`, plus `gdocs_read_text` / `gdocs_summarize` tools in its `server.py`

Porting flow used so far: copy this repo's `gdocs.py` over, re-insert its extra blocks (`read_text`, `CREDS_HOOK`/`_svc`/`services()` rewrite), apply wrapper edits to its `server.py`, run its boot tests (stdio mode: hook **not** injected; `MCP_OAUTH=1` + dummy web client: hook injected), then `gcloud compute scp --project=databeatwaca210204 --zone=us-west1-b ... gdocs-mcp:~/gdocs-mcp/` and `sudo systemctl restart gdocs-mcp`. Always pass `--project` explicitly — other sessions change the global gcloud default.

### 障害メモ: claude.ai で「502 CLIENT_HTTP_NOT_IMPLEMENTED」(2026-12-19〜)

- 切り分けは `curl -sS -o /dev/null -w '%{http_code}' https://gdocs.ejtter.uk/mcp`。**530 で本文が `1033`** なら Cloudflare Tunnel のコネクタ不在 = VM か `gdocs-tunnel` が止まっている(コードや claude.ai 側の問題ではない)。2026-12-20 はこの状態だった。401/405 等が返るならサーバーは生きており、claude.ai のコネクタを切ってつなぎ直す。
- 戻し方: `gcloud compute instances describe gdocs-mcp --project=databeatwaca210204 --zone=us-west1-b --format='value(status)'` → `TERMINATED` なら `gcloud compute instances start ...`(同じ引数)。`RUNNING` なら `gcloud compute ssh gdocs-mcp --project=databeatwaca210204 --zone=us-west1-b -- 'sudo systemctl status gdocs-mcp gdocs-tunnel --no-pager; sudo journalctl -u gdocs-tunnel -n 50 --no-pager'` を見て `sudo systemctl restart gdocs-mcp gdocs-tunnel`。
- 両ユニットは `systemctl is-enabled` が `enabled` であること(VM 再起動で自動復帰させるため)。ディスク満杯(`df -h`)も疑う。
- 復旧の確認は curl が 530 以外になること → claude.ai から tools/list と読み取り1回。

## Commands

Requires Python ≥3.10 (`mcp` package floor). On this machine the system `python3` is 3.9 — use `/opt/homebrew/bin/python3.12` to create the venv.

```bash
/opt/homebrew/bin/python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt

# One-time auth (needs client_secret.json in repo root; opens browser)
.venv/bin/python auth_setup.py

# Smoke-test without credentials: verify all tools register
.venv/bin/python -c "import server, asyncio; print(len(asyncio.run(server.mcp.list_tools())))"

# Test real behavior via CLI on throwaway files (needs token.json)
.venv/bin/python gdocs.py whoami
.venv/bin/python gdocs.py create_from_markdown --title scratch --md '# t'
.venv/bin/python gdocs.py doc_tabs <doc_id>
.venv/bin/python gdocs.py replace_text <doc_id> --find A --replace B --tab <tab_id>
.venv/bin/python gdocs.py drive_trash <file_id>

# Run the MCP server (stdio; MCP_TRANSPORT=streamable-http for HTTP + MCP_BEARER_TOKENS)
.venv/bin/python server.py
```

## Constraints worth knowing

- Google Docs API cannot *create* Suggesting (tracked-changes) mode — `gdocs_suggest_as_comments` substitutes comments. Don't try to "fix" this; it's an API limitation.
- Drive comment positional anchors are effectively unusable for Docs — `_anchor_for_quote` intentionally returns `None` and the quote is embedded in the comment text.
- `create_from_markdown` creates new files; `update_from_markdown` overwrites an existing file's content (`files().update` with `media_body`) — the mimeType of the target is preserved. **It destroys Docs tab structure** (whole-file replace); on tabbed docs use tab-scoped `replace_text`/`insert_text` instead.
- Docs tabs: `doc_tabs` lists tabId/title (the `tab=t.0` URL param is the tabId). `replace_text` uses `tabsCriteria` (omitted = all tabs), `insert_text` uses `location.tabId`, reads use `includeTabsContent=true`. Markdown→formatted import into a *single tab* is impossible via the API (file-level only) — don't attempt a `update_tab_from_markdown` with formatting.
- stdout is the JSON-RPC channel in stdio mode — log only to stderr (already configured in `server.py`).
- `client_secret.json` / `token.json` / `.venv/` are git-ignored secrets.
- If a claude.ai connector user reports "missing tools", the server is rarely at fault — check the connector's per-tool enable settings / stale registration on the claude.ai side first (list what the server actually registers with the smoke-test above).
