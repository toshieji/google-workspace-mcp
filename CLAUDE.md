# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

An MCP server (stdio, optionally streamable-http/sse) exposing 27 tools for Google Drive / Docs / Sheets / Slides: search, read, sharing, comments, body/cell/slide editing, create/overwrite from Markdown, copy, rename, move, trash, delete. Python, no build step, no test suite.

## Architecture

Three files, one direction of dependency:

- `gdocs.py` — the core. All Google API logic lives here (auth, Drive/Docs/Sheets/Slides service wrappers). Also a standalone CLI (`python gdocs.py <subcommand>`), which is the primary way to test changes without an MCP client.
- `server.py` — thin FastMCP wrapper. Each `@mcp.tool()` is a 1–3 line delegation to a `gdocs.*` function. Tool docstrings (Japanese) are the tool descriptions shown to MCP clients.
- `auth_setup.py` — one-time OAuth consent flow; writes `token.json`. `gdocs.py` only *reads* `token.json` (refreshes if expired, never initiates consent).

**Adding a tool requires touching three places**: the function in `gdocs.py`, a CLI subcommand in `_build_parser()` + dispatch in `main()` (same file), and an `@mcp.tool()` wrapper in `server.py`. Also bump the tool count and table in `README.md` (it appears in both the English and Japanese halves).

**SCOPES must stay identical** in `gdocs.py` and `auth_setup.py` (drive + documents + presentations + spreadsheets). A mismatch causes partial failures that look confusing (Docs works, Sheets/Slides get permission errors). Changing scopes requires re-running `auth_setup.py`.

Google API services are lazily built and cached in module-level globals (`_drive`, `_docs`, `_sheets`, `_slides`).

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
.venv/bin/python gdocs.py drive_trash <file_id>

# Run the MCP server (stdio; MCP_TRANSPORT=streamable-http for HTTP + MCP_BEARER_TOKENS)
.venv/bin/python server.py
```

## Constraints worth knowing

- Google Docs API cannot *create* Suggesting (tracked-changes) mode — `gdocs_suggest_as_comments` substitutes comments. Don't try to "fix" this; it's an API limitation.
- Drive comment positional anchors are effectively unusable for Docs — `_anchor_for_quote` intentionally returns `None` and the quote is embedded in the comment text.
- `create_from_markdown` creates new files; `update_from_markdown` overwrites an existing file's content (`files().update` with `media_body`) — the mimeType of the target is preserved.
- stdout is the JSON-RPC channel in stdio mode — log only to stderr (already configured in `server.py`).
- `client_secret.json` / `token.json` / `.venv/` are git-ignored secrets.
