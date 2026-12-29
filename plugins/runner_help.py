import asyncio
import csv
import html
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import sysconfig
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple

from pyrogram import Client, enums, filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from config import Config
from info import ADMINS, COMMAND_PREFIXES
from utils import safe_edit_message
from plugins.core_utils import (
    log_action,
    make_link_preview_options,
    safe_answer_callback,
    safe_reply_text,
    styled_button,
    to_smallcaps,
)

_RUNNER_PREFS: Dict[int, Dict[str, Any]] = {}
_HTML_PREVIEWS: Dict[str, Tuple[str, float]] = {}
_MAX_PREVIEWS = 120
_PREVIEW_TTL_S = 1800.0

_FENCE_RE = re.compile(r"```([A-Za-z0-9_+-]*)\s*\n([\s\S]*?)```", re.MULTILINE)

_SAFE_ENV_KEYS = (
    "PATH",
    "LD_LIBRARY_PATH",
    "DYLD_LIBRARY_PATH",
    "PYTHONHOME",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TZ",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "NODE_PATH",
    "GOPATH",
    "GOROOT",
    "CARGO_HOME",
    "RUSTUP_HOME",
    "JAVA_HOME",
)

_EXT_TO_LANG = {
    ".py": "py",
    ".pyw": "py",
    ".html": "html",
    ".htm": "html",
    ".css": "html",
    ".md": "md",
    ".markdown": "md",
    ".js": "js",
    ".mjs": "js",
    ".cjs": "js",
    ".ts": "ts",
    ".mts": "ts",
    ".sh": "sh",
    ".bash": "sh",
    ".json": "json",
    ".xml": "xml",
    ".csv": "csv",
    ".sql": "sql",
    ".c": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".go": "go",
    ".rs": "rs",
    ".java": "java",
    ".php": "php",
    ".rb": "rb",
    ".pl": "pl",
    ".lua": "lua",
}

_LANG_ALIASES = {
    "python": "py",
    "python3": "py",
    "py3": "py",
    "py": "py",
    "html": "html",
    "htm": "html",
    "web": "html",
    "css": "html",
    "md": "md",
    "markdown": "md",
    "javascript": "js",
    "node": "js",
    "nodejs": "js",
    "js": "js",
    "typescript": "ts",
    "ts": "ts",
    "bash": "sh",
    "shell": "sh",
    "sh": "sh",
    "json": "json",
    "xml": "xml",
    "csv": "csv",
    "sql": "sql",
    "sqlite": "sql",
    "sqlite3": "sql",
    "c": "c",
    "cpp": "cpp",
    "c++": "cpp",
    "go": "go",
    "golang": "go",
    "rust": "rs",
    "rs": "rs",
    "java": "java",
    "php": "php",
    "ruby": "rb",
    "rb": "rb",
    "perl": "pl",
    "pl": "pl",
    "lua": "lua",
}


class _HTMLTextExtractor(HTMLParser):
    _SKIP_TAGS = {"script", "style", "noscript", "template"}
    _BLOCK_TAGS = {
        "p", "div", "br", "hr", "li", "tr", "td", "th",
        "h1", "h2", "h3", "h4", "h5", "h6", "section",
        "article", "header", "footer", "main", "aside", "blockquote", "pre",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: List[str] = []
        self.text_parts: List[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
        elif t == "title":
            self._in_title = True
        elif t in self._BLOCK_TAGS and self._skip_depth == 0:
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False
        elif t in self._BLOCK_TAGS and self._skip_depth == 0:
            self.text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip_depth == 0:
            self.text_parts.append(data)

    def get_title(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.title_parts)).strip()

    def get_visible_text(self) -> str:
        raw = "".join(self.text_parts)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.splitlines()]
        cleaned = [ln for ln in lines if ln]
        return "\n".join(cleaned)


def _extract_html_text(doc: str) -> Tuple[str, str]:
    parser = _HTMLTextExtractor()
    try:
        parser.feed(doc)
        parser.close()
    except Exception:
        return "", ""
    return parser.get_title(), parser.get_visible_text()


def _markdown_to_simple_html(md_text: str) -> str:
    lines = (md_text or "").splitlines()
    out: List[str] = []
    in_code = False
    for raw in lines:
        if raw.strip().startswith("```"):
            if not in_code:
                in_code = True
                out.append("<pre><code>")
            else:
                in_code = False
                out.append("</code></pre>")
            continue
        if in_code:
            out.append(html.escape(raw))
            continue
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("### "):
            out.append(f"<h3>{html.escape(stripped[4:])}</h3>")
        elif stripped.startswith("## "):
            out.append(f"<h2>{html.escape(stripped[3:])}</h2>")
        elif stripped.startswith("# "):
            out.append(f"<h1>{html.escape(stripped[2:])}</h1>")
        elif stripped.startswith(("- ", "* ")):
            out.append(f"<li>{html.escape(stripped[2:])}</li>")
        else:
            out.append(f"<p>{html.escape(stripped)}</p>")
    if in_code:
        out.append("</code></pre>")
    body = "\n".join(out)
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Markdown Preview</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:860px;margin:32px auto;padding:0 20px;"
        "background:#0f172a;color:#e2e8f0;line-height:1.6}pre{background:#1e293b;padding:14px;"
        "border-radius:10px;overflow:auto}h1,h2,h3{color:#38bdf8}</style></head>"
        f"<body>{body}</body></html>"
    )


def _is_bot_admin(user_id: int) -> bool:
    uid = int(user_id or 0)
    if not uid:
        return False
    return uid in ADMINS or uid in getattr(Config, "ADMINS", []) or uid == int(getattr(Config, "OWNER_ID", 0) or 0)


def get_runner_prefs(user_id: int) -> Dict[str, Any]:
    uid = int(user_id or 0)
    prefs = _RUNNER_PREFS.get(uid)
    if prefs is None:
        prefs = {
            "auto_run": False,
            "timeout": 15,
            "show_stderr": True,
            "html_preview": True,
        }
        if len(_RUNNER_PREFS) > 2000:
            oldest = next(iter(_RUNNER_PREFS))
            _RUNNER_PREFS.pop(oldest, None)
        _RUNNER_PREFS[uid] = prefs
    return prefs


def store_html_preview(html_code: str) -> str:
    now = time.time()
    expired = [k for k, (_, ts) in list(_HTML_PREVIEWS.items()) if (now - ts) > _PREVIEW_TTL_S]
    for k in expired:
        _HTML_PREVIEWS.pop(k, None)
    while len(_HTML_PREVIEWS) >= _MAX_PREVIEWS:
        oldest = next(iter(_HTML_PREVIEWS))
        _HTML_PREVIEWS.pop(oldest, None)
    token = uuid.uuid4().hex[:10]
    _HTML_PREVIEWS[token] = (html_code, now)
    return token


def get_html_preview(token: str) -> Optional[str]:
    item = _HTML_PREVIEWS.get(str(token or "").strip())
    if not item:
        return None
    content, ts = item
    if (time.time() - ts) > _PREVIEW_TTL_S:
        _HTML_PREVIEWS.pop(token, None)
        return None
    return content


def _is_runner_allowed(user_id: int) -> bool:
    if _is_bot_admin(user_id):
        return True
    return bool(getattr(Config, "CODE_RUNNER_PUBLIC", True))


def _detect_language(code: str, hint: str = "") -> str:
    h = _LANG_ALIASES.get(str(hint or "").strip().lower())
    if h:
        return h
    low = (code or "").strip().lower()
    if low.startswith(("<!doctype html", "<html", "<head", "<body", "<div", "<style", "<script", "<h1", "<p", "<section", "<main")):
        return "html"
    if low.startswith("<?php"):
        return "php"
    if low.startswith("<?xml"):
        return "xml"
    if (low.startswith("{") and low.endswith("}")) or (low.startswith("[") and low.endswith("]")):
        try:
            json.loads(code)
            return "json"
        except Exception:
            pass
    if "package main" in low and "func main(" in low:
        return "go"
    if "fn main(" in low and ("println!" in low or "let " in low):
        return "rs"
    if "public static void main" in low:
        return "java"
    if any(k in low for k in ("#include <iostream>", "std::cout")):
        return "cpp"
    if "#include <stdio.h>" in low:
        return "c"
    if any(k in low for k in ("console.log(", "function ", "const ", "let ", "=>")):
        if "def " not in low and "import " not in low:
            return "js"
    if any(low.startswith(k) for k in ("select ", "create table", "insert into", "with ")):
        return "sql"
    return "py"


def _build_preview_url(token: str) -> str:
    base = str(
        getattr(Config, "BASE_URL", "")
        or getattr(Config, "URL", "")
        or getattr(Config, "WEB_URL", "")
        or ""
    ).strip().rstrip("/")
    if not base:
        return ""
    if not base.startswith(("http://", "https://")):
        base = "https://" + base
    return f"{base}/preview/{token}"


def _build_safe_subprocess_env(cwd: str, runtime_bin: str = "") -> Dict[str, str]:
    env: Dict[str, str] = {}
    for key in _SAFE_ENV_KEYS:
        val = os.environ.get(key)
        if val:
            env[key] = val

    if "PATH" not in env:
        env["PATH"] = "/usr/local/bin:/usr/bin:/bin"

    lib_candidates: List[str] = []
    for cfg_key in ("LIBDIR", "LIBPL"):
        cfg_val = sysconfig.get_config_var(cfg_key)
        if cfg_val:
            lib_candidates.append(str(cfg_val))

    for binary in (sys.executable, runtime_bin):
        if binary:
            resolved = os.path.realpath(binary)
            prefix = os.path.dirname(os.path.dirname(resolved))
            lib_candidates.append(os.path.join(prefix, "lib"))
            raw_prefix = os.path.dirname(os.path.dirname(binary))
            lib_candidates.append(os.path.join(raw_prefix, "lib"))

    lib_candidates.append("/workspace/.heroku/python/lib")

    existing_ld = [p for p in env.get("LD_LIBRARY_PATH", "").split(":") if p]
    merged_ld: List[str] = []
    for path in lib_candidates + existing_ld:
        if path and path not in merged_ld and os.path.isdir(path):
            merged_ld.append(path)
    if merged_ld:
        env["LD_LIBRARY_PATH"] = ":".join(merged_ld)

    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["LANG"] = env.get("LANG", "C.UTF-8")
    env["HOME"] = cwd
    env["TMPDIR"] = cwd
    env["GOCACHE"] = os.path.join(cwd, ".gocache")
    return env


def _resolve_python_binary() -> str:
    if sys.executable and os.path.isfile(sys.executable):
        return sys.executable
    return shutil.which("python3") or shutil.which("python") or "python3"


def _resolve_node_binary() -> Optional[str]:
    node_bin = shutil.which("node") or shutil.which("nodejs")
    if node_bin and os.path.isfile(node_bin):
        return node_bin
    try:
        import nodejs_wheel
        pkg_dir = os.path.dirname(nodejs_wheel.__file__)
        for rel in (("bin", "node"), ("node.exe",), ("bin", "node.exe")):
            cand = os.path.join(pkg_dir, *rel)
            if os.path.isfile(cand):
                return cand
    except Exception:
        pass
    for fallback in ("/usr/local/bin/node", "/usr/bin/node", "/workspace/.heroku/node/bin/node"):
        if os.path.isfile(fallback):
            return fallback
    return None


def _run_js_with_quickjs(code: str) -> Optional[Tuple[int, str, str]]:
    try:
        import quickjs
    except Exception:
        return None
    ctx = quickjs.Context()
    wrapper = (
        "var __mmw_out = [];\n"
        "var console = {\n"
        "  log: function(){ __mmw_out.push(Array.prototype.slice.call(arguments).map(function(x){ return typeof x === 'object' ? JSON.stringify(x) : String(x); }).join(' ')); },\n"
        "  error: function(){ __mmw_out.push('[ERR] ' + Array.prototype.slice.call(arguments).join(' ')); },\n"
        "  warn: function(){ __mmw_out.push('[WARN] ' + Array.prototype.slice.call(arguments).join(' ')); }\n"
        "};\n"
        + code
        + "\n__mmw_out.join('\\n');"
    )
    try:
        res = ctx.eval(wrapper)
        return 0, str(res or ""), ""
    except Exception as exc:
        return 1, "", str(exc)


async def _exec_subprocess(cmd: list, cwd: str, timeout_s: int) -> Tuple[int, str, str, float]:
    t0 = time.monotonic()
    runtime_bin = str(cmd[0]) if cmd else ""
    safe_env = _build_safe_subprocess_env(cwd, runtime_bin=runtime_bin)
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=safe_env,
    )
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=max(2, int(timeout_s)))
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        return 124, "", f"Execution timed out after {timeout_s}s.", round(time.monotonic() - t0, 3)
    elapsed = round(time.monotonic() - t0, 3)
    out = out_b.decode("utf-8", errors="replace") if out_b else ""
    err = err_b.decode("utf-8", errors="replace") if err_b else ""
    return int(proc.returncode or 0), out, err, elapsed


async def execute_code_snippet(lang: str, code: str, user_id: int, timeout_s: int = 15, html_preview: bool = True) -> Dict[str, Any]:
    lang = _detect_language(code, lang)
    t0 = time.monotonic()

    if lang == "sh" and not _is_bot_admin(user_id):
        return {
            "lang": "sh",
            "ok": False,
            "code": 403,
            "stdout": "",
            "stderr": "Shell execution is restricted to bot ADMINS only.",
            "elapsed": 0.0,
            "preview_url": "",
        }

    if lang == "json":
        try:
            parsed = json.loads(code)
            pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
            return {
                "lang": "json",
                "ok": True,
                "code": 0,
                "stdout": f"Valid JSON ({type(parsed).__name__})\n{pretty}",
                "stderr": "",
                "elapsed": round(time.monotonic() - t0, 3),
                "preview_url": "",
            }
        except Exception as exc:
            return {
                "lang": "json",
                "ok": False,
                "code": 1,
                "stdout": "",
                "stderr": f"JSONDecodeError: {exc}",
                "elapsed": round(time.monotonic() - t0, 3),
                "preview_url": "",
            }

    if lang == "xml":
        try:
            root = ET.fromstring(code.strip())
            if hasattr(ET, "indent"):
                ET.indent(root, space="  ")
            formatted = ET.tostring(root, encoding="unicode")
            return {
                "lang": "xml",
                "ok": True,
                "code": 0,
                "stdout": f"Valid XML (root: <{root.tag}>)\n{formatted}",
                "stderr": "",
                "elapsed": round(time.monotonic() - t0, 3),
                "preview_url": "",
            }
        except Exception as exc:
            return {
                "lang": "xml",
                "ok": False,
                "code": 1,
                "stdout": "",
                "stderr": f"XMLParseError: {exc}",
                "elapsed": round(time.monotonic() - t0, 3),
                "preview_url": "",
            }

    if lang == "csv":
        try:
            rows = list(csv.reader(io.StringIO(code.strip())))
            if not rows:
                return {"lang": "csv", "ok": True, "code": 0, "stdout": "Empty CSV (0 rows).", "stderr": "", "elapsed": round(time.monotonic() - t0, 3), "preview_url": ""}
            lines = [" | ".join(r) for r in rows[:40]]
            return {
                "lang": "csv",
                "ok": True,
                "code": 0,
                "stdout": f"Valid CSV ({len(rows)} rows)\n" + "\n".join(lines),
                "stderr": "",
                "elapsed": round(time.monotonic() - t0, 3),
                "preview_url": "",
            }
        except Exception as exc:
            return {
                "lang": "csv",
                "ok": False,
                "code": 1,
                "stdout": "",
                "stderr": f"CSVError: {exc}",
                "elapsed": round(time.monotonic() - t0, 3),
                "preview_url": "",
            }

    if lang == "sql":
        try:
            conn = sqlite3.connect(":memory:")
            cur = conn.cursor()
            outputs = []
            stmts = [s.strip() for s in code.split(";") if s.strip()]
            for st in stmts:
                cur.execute(st)
                rows = cur.fetchall()
                if rows:
                    cols = [d[0] for d in (cur.description or [])]
                    if cols:
                        outputs.append(" | ".join(cols))
                        outputs.append("-" * max(10, len(outputs[-1])))
                    for r in rows[:50]:
                        outputs.append(" | ".join(str(x) for x in r))
            conn.commit()
            conn.close()
            return {
                "lang": "sql",
                "ok": True,
                "code": 0,
                "stdout": "\n".join(outputs) or "SQL executed successfully (0 rows returned).",
                "stderr": "",
                "elapsed": round(time.monotonic() - t0, 3),
                "preview_url": "",
            }
        except Exception as exc:
            return {
                "lang": "sql",
                "ok": False,
                "code": 1,
                "stdout": "",
                "stderr": f"SQLiteError: {exc}",
                "elapsed": round(time.monotonic() - t0, 3),
                "preview_url": "",
            }

    if lang == "md":
        doc = _markdown_to_simple_html(code)
        preview_url = ""
        if html_preview:
            token = store_html_preview(doc)
            preview_url = _build_preview_url(token)
        _, visible_text = _extract_html_text(doc)
        return {
            "lang": "md",
            "ok": True,
            "code": 0,
            "stdout": visible_text or code.strip(),
            "stderr": "",
            "elapsed": round(time.monotonic() - t0, 3),
            "preview_url": preview_url,
        }

    if lang == "html":
        doc = code.strip()
        if "<html" not in doc.lower():
            doc = (
                "<!DOCTYPE html><html><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                "</head><body>" + doc + "</body></html>"
            )
        preview_url = ""
        if html_preview:
            token = store_html_preview(doc)
            preview_url = _build_preview_url(token)

        title, visible_text = _extract_html_text(doc)
        tag_count = len(re.findall(r"<[a-zA-Z][^>]*>", doc))
        script_count = len(re.findall(r"<script\b", doc, re.I))
        style_count = len(re.findall(r"<style\b", doc, re.I))

        out_lines: List[str] = []
        if title:
            out_lines.append(f"Title: {title}")
        if visible_text:
            out_lines.append(visible_text)
        else:
            out_lines.append("(Rendered visual HTML element with no plain text content)")
        out_lines.append("")
        out_lines.append(
            f"HTML Info: {len(doc)} bytes | Tags: {tag_count} | Styles: {style_count} | Scripts: {script_count}"
        )

        return {
            "lang": "html",
            "ok": True,
            "code": 0,
            "stdout": "\n".join(out_lines),
            "stderr": "",
            "elapsed": round(time.monotonic() - t0, 3),
            "preview_url": preview_url,
        }

    tmpdir = tempfile.mkdtemp(prefix="mmw_run_")
    try:
        if lang == "py":
            fpath = os.path.join(tmpdir, "main.py")
            def _w_src(_p=fpath, _c=code):

                with open(_p, "w", encoding="utf-8") as _fh:

                    _fh.write(_c)

            await asyncio.to_thread(_w_src)
            py_bin = _resolve_python_binary()
            rc, out, err, elapsed = await _exec_subprocess([py_bin, "-I", fpath], tmpdir, timeout_s)
            if rc == 127 and "libpython" in err.lower():
                alt_py = shutil.which("python3") or py_bin
                rc, out, err, elapsed = await _exec_subprocess([alt_py, fpath], tmpdir, timeout_s)

        elif lang == "js":
            node_bin = _resolve_node_binary()
            if node_bin:
                fpath = os.path.join(tmpdir, "main.js")
                def _w_src(_p=fpath, _c=code):

                    with open(_p, "w", encoding="utf-8") as _fh:

                        _fh.write(_c)

                await asyncio.to_thread(_w_src)
                rc, out, err, elapsed = await _exec_subprocess([node_bin, fpath], tmpdir, timeout_s)
            else:
                qjs_res = _run_js_with_quickjs(code)
                if qjs_res is not None:
                    rc, out, err = qjs_res
                    elapsed = round(time.monotonic() - t0, 3)
                else:
                    return {
                        "lang": "js",
                        "ok": False,
                        "code": 127,
                        "stdout": "",
                        "stderr": "Node.js runtime is not installed. Add 'nodejs-wheel-binaries' to requirements.txt or 'nodejs' to Dockerfile.",
                        "elapsed": 0.0,
                        "preview_url": "",
                    }

        elif lang == "ts":
            fpath = os.path.join(tmpdir, "main.ts")
            def _w_src(_p=fpath, _c=code):

                with open(_p, "w", encoding="utf-8") as _fh:

                    _fh.write(_c)

            await asyncio.to_thread(_w_src)
            tsx_bin = shutil.which("tsx") or shutil.which("ts-node")
            deno_bin = shutil.which("deno")
            bun_bin = shutil.which("bun")
            node_bin = _resolve_node_binary()
            if tsx_bin:
                rc, out, err, elapsed = await _exec_subprocess([tsx_bin, fpath], tmpdir, timeout_s)
            elif bun_bin:
                rc, out, err, elapsed = await _exec_subprocess([bun_bin, "run", fpath], tmpdir, timeout_s)
            elif deno_bin:
                rc, out, err, elapsed = await _exec_subprocess([deno_bin, "run", fpath], tmpdir, timeout_s)
            elif node_bin:
                rc, out, err, elapsed = await _exec_subprocess([node_bin, "--experimental-strip-types", fpath], tmpdir, timeout_s)
            else:
                return {"lang": "ts", "ok": False, "code": 127, "stdout": "", "stderr": "TypeScript runtime (Node 22+ / tsx / bun / deno) is not installed on this server.", "elapsed": 0.0, "preview_url": ""}

        elif lang == "sh":
            bash_bin = shutil.which("bash") or "/bin/sh"
            fpath = os.path.join(tmpdir, "main.sh")
            def _w_src(_p=fpath, _c=code):

                with open(_p, "w", encoding="utf-8") as _fh:

                    _fh.write(_c)

            await asyncio.to_thread(_w_src)
            rc, out, err, elapsed = await _exec_subprocess([bash_bin, fpath], tmpdir, timeout_s)

        elif lang in ("c", "cpp"):
            comp = shutil.which("g++" if lang == "cpp" else "gcc") or shutil.which("clang++" if lang == "cpp" else "clang")
            if not comp:
                return {"lang": lang, "ok": False, "code": 127, "stdout": "", "stderr": f"Compiler ({'g++' if lang == 'cpp' else 'gcc'}) is not installed on this server.", "elapsed": 0.0, "preview_url": ""}
            src_f = os.path.join(tmpdir, f"main.{lang}")
            bin_f = os.path.join(tmpdir, "main.out")
            def _w_src(_p=src_f, _c=code):

                with open(_p, "w", encoding="utf-8") as _fh:

                    _fh.write(_c)

            await asyncio.to_thread(_w_src)
            crc, _, cerr, c_el = await _exec_subprocess([comp, src_f, "-O2", "-o", bin_f], tmpdir, timeout_s)
            if crc != 0:
                return {"lang": lang, "ok": False, "code": crc, "stdout": "", "stderr": cerr or "Compilation failed.", "elapsed": c_el, "preview_url": ""}
            rc, out, err, r_el = await _exec_subprocess([bin_f], tmpdir, timeout_s)
            elapsed = round(c_el + r_el, 3)

        elif lang == "go":
            go_bin = shutil.which("go")
            if not go_bin:
                return {"lang": "go", "ok": False, "code": 127, "stdout": "", "stderr": "Go runtime is not installed on this server.", "elapsed": 0.0, "preview_url": ""}
            fpath = os.path.join(tmpdir, "main.go")
            def _w_src(_p=fpath, _c=code):

                with open(_p, "w", encoding="utf-8") as _fh:

                    _fh.write(_c)

            await asyncio.to_thread(_w_src)
            rc, out, err, elapsed = await _exec_subprocess([go_bin, "run", fpath], tmpdir, timeout_s)

        elif lang == "rs":
            rustc_bin = shutil.which("rustc")
            if not rustc_bin:
                return {"lang": "rs", "ok": False, "code": 127, "stdout": "", "stderr": "Rust compiler (rustc) is not installed on this server.", "elapsed": 0.0, "preview_url": ""}
            src_f = os.path.join(tmpdir, "main.rs")
            bin_f = os.path.join(tmpdir, "main.out")
            def _w_src(_p=src_f, _c=code):

                with open(_p, "w", encoding="utf-8") as _fh:

                    _fh.write(_c)

            await asyncio.to_thread(_w_src)
            crc, _, cerr, c_el = await _exec_subprocess([rustc_bin, src_f, "-o", bin_f], tmpdir, timeout_s)
            if crc != 0:
                return {"lang": "rs", "ok": False, "code": crc, "stdout": "", "stderr": cerr or "Rust compilation failed.", "elapsed": c_el, "preview_url": ""}
            rc, out, err, r_el = await _exec_subprocess([bin_f], tmpdir, timeout_s)
            elapsed = round(c_el + r_el, 3)

        elif lang == "java":
            javac_bin = shutil.which("javac")
            java_bin = shutil.which("java")
            if not javac_bin or not java_bin:
                return {"lang": "java", "ok": False, "code": 127, "stdout": "", "stderr": "Java JDK (javac/java) is not installed on this server.", "elapsed": 0.0, "preview_url": ""}
            cls_match = re.search(r"public\s+class\s+([A-Za-z_][A-Za-z0-9_]*)", code)
            cls_name = cls_match.group(1) if cls_match else "Main"
            src_f = os.path.join(tmpdir, f"{cls_name}.java")
            def _w_src(_p=src_f, _c=code):

                with open(_p, "w", encoding="utf-8") as _fh:

                    _fh.write(_c)

            await asyncio.to_thread(_w_src)
            crc, _, cerr, c_el = await _exec_subprocess([javac_bin, src_f], tmpdir, timeout_s)
            if crc != 0:
                return {"lang": "java", "ok": False, "code": crc, "stdout": "", "stderr": cerr or "Java compilation failed.", "elapsed": c_el, "preview_url": ""}
            rc, out, err, r_el = await _exec_subprocess([java_bin, "-cp", tmpdir, cls_name], tmpdir, timeout_s)
            elapsed = round(c_el + r_el, 3)

        elif lang == "php":
            php_bin = shutil.which("php")
            if not php_bin:
                return {"lang": "php", "ok": False, "code": 127, "stdout": "", "stderr": "PHP runtime is not installed on this server.", "elapsed": 0.0, "preview_url": ""}
            fpath = os.path.join(tmpdir, "main.php")
            src = code if "<?php" in code.lower() else f"<?php\n{code}\n"
            def _w_src(_p=fpath, _c=src):

                with open(_p, "w", encoding="utf-8") as _fh:

                    _fh.write(_c)

            await asyncio.to_thread(_w_src)
            rc, out, err, elapsed = await _exec_subprocess([php_bin, fpath], tmpdir, timeout_s)

        elif lang == "rb":
            rb_bin = shutil.which("ruby")
            if not rb_bin:
                return {"lang": "rb", "ok": False, "code": 127, "stdout": "", "stderr": "Ruby runtime is not installed on this server.", "elapsed": 0.0, "preview_url": ""}
            fpath = os.path.join(tmpdir, "main.rb")
            def _w_src(_p=fpath, _c=code):

                with open(_p, "w", encoding="utf-8") as _fh:

                    _fh.write(_c)

            await asyncio.to_thread(_w_src)
            rc, out, err, elapsed = await _exec_subprocess([rb_bin, fpath], tmpdir, timeout_s)

        elif lang == "pl":
            pl_bin = shutil.which("perl")
            if not pl_bin:
                return {"lang": "pl", "ok": False, "code": 127, "stdout": "", "stderr": "Perl runtime is not installed on this server.", "elapsed": 0.0, "preview_url": ""}
            fpath = os.path.join(tmpdir, "main.pl")
            def _w_src(_p=fpath, _c=code):

                with open(_p, "w", encoding="utf-8") as _fh:

                    _fh.write(_c)

            await asyncio.to_thread(_w_src)
            rc, out, err, elapsed = await _exec_subprocess([pl_bin, fpath], tmpdir, timeout_s)

        elif lang == "lua":
            lua_bin = shutil.which("lua") or shutil.which("luajit")
            if not lua_bin:
                return {"lang": "lua", "ok": False, "code": 127, "stdout": "", "stderr": "Lua runtime is not installed on this server.", "elapsed": 0.0, "preview_url": ""}
            fpath = os.path.join(tmpdir, "main.lua")
            def _w_src(_p=fpath, _c=code):

                with open(_p, "w", encoding="utf-8") as _fh:

                    _fh.write(_c)

            await asyncio.to_thread(_w_src)
            rc, out, err, elapsed = await _exec_subprocess([lua_bin, fpath], tmpdir, timeout_s)

        else:
            return {"lang": lang, "ok": False, "code": 2, "stdout": "", "stderr": f"Unsupported language: {lang}", "elapsed": 0.0, "preview_url": ""}

        return {
            "lang": lang,
            "ok": rc == 0,
            "code": rc,
            "stdout": out,
            "stderr": err,
            "elapsed": elapsed,
            "preview_url": "",
        }
    finally:
        await asyncio.to_thread(shutil.rmtree, tmpdir, True)


def build_runner_hub_view(user_id: int) -> Tuple[str, InlineKeyboardMarkup]:
    prefs = get_runner_prefs(user_id)
    auto_badge = "🟢 ᴏɴ" if prefs["auto_run"] else "🔴 ᴏꜰꜰ"
    err_badge = "🟢 ᴏɴ" if prefs["show_stderr"] else "🔴 ᴏꜰꜰ"
    html_badge = "🟢 ᴏɴ" if prefs["html_preview"] else "🔴 ᴏꜰꜰ"
    tout = prefs["timeout"]

    text = (
        f"💻 <b>{to_smallcaps('pro code runner hub')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚡ <b>{to_smallcaps('run code & get instant output or errors')}</b>\n"
        f"• 🐍 <code>/run py print('Hello MMW!')</code>\n"
        f"• 🌐 <code>/run html &lt;h1&gt;Hello&lt;/h1&gt;</code>\n"
        f"• 📜 <code>/run js console.log(2+2)</code>\n"
        f"• 🗄️ <code>/run sql SELECT 1+1 AS res;</code>\n"
        f"• 📁 {to_smallcaps('reply to any code file or text with')} <code>/run</code>\n\n"
        f"🎛️ <b>{to_smallcaps('your runner settings')}:</b>\n"
        f"• 🤖 <b>{to_smallcaps('auto-run mode')}:</b> {auto_badge}\n"
        f"• ⏱️ <b>{to_smallcaps('timeout')}:</b> <code>{tout}s</code>\n"
        f"• ⚠️ <b>{to_smallcaps('show stderr')}:</b> {err_badge}\n"
        f"• 🌐 <b>{to_smallcaps('html web viewer')}:</b> {html_badge}\n"
        f"• 📦 <b>{to_smallcaps('active previews')}:</b> <code>{len(_HTML_PREVIEWS)}</code>"
    )
    kb = InlineKeyboardMarkup([
        [
            styled_button(f"🤖 {to_smallcaps('auto-run')}: {'ᴏɴ' if prefs['auto_run'] else 'ᴏꜰꜰ'}", callback_data="runner|toggle_auto", style="success" if prefs["auto_run"] else "danger"),
            styled_button(f"⏱️ {to_smallcaps('timeout')}: {tout}s", callback_data="runner|cycle_timeout", style="primary"),
        ],
        [
            styled_button(f"⚠️ {to_smallcaps('stderr')}: {'ᴏɴ' if prefs['show_stderr'] else 'ᴏꜰꜰ'}", callback_data="runner|toggle_stderr", style="success" if prefs["show_stderr"] else "danger"),
            styled_button(f"🌐 {to_smallcaps('web viewer')}: {'ᴏɴ' if prefs['html_preview'] else 'ᴏꜰꜰ'}", callback_data="runner|toggle_html", style="success" if prefs["html_preview"] else "danger"),
        ],
        [
            styled_button(f"🐍 {to_smallcaps('test python')}", callback_data="runner|demo_py", style="success"),
            styled_button(f"🌐 {to_smallcaps('test html')}", callback_data="runner|demo_html", style="primary"),
            styled_button(f"📜 {to_smallcaps('test js')}", callback_data="runner|demo_js", style="primary"),
        ],
        [
            styled_button(f"📚 {to_smallcaps('languages & guide')}", callback_data="runner|langs", style="primary"),
            styled_button(f"🧹 {to_smallcaps('clear previews')}", callback_data="runner|clear_cache", style="danger"),
        ],
        [
            styled_button(f"🏠 {to_smallcaps('home')}", callback_data="nav_home", style="primary"),
            styled_button(f"❌ {to_smallcaps('close')}", callback_data="close_data", style="danger"),
        ],
    ])
    return text, kb


async def _send_execution_result(client: Client, target_msg: Message, res: Dict[str, Any], show_stderr: bool = True) -> None:
    status_hdr = f"✅ <b>{to_smallcaps('execution success')}</b>" if res["ok"] else f"❌ <b>{to_smallcaps('execution error')}</b>"
    stdout = (res.get("stdout") or "").strip()
    stderr = (res.get("stderr") or "").strip() if show_stderr else ""
    preview_url = res.get("preview_url") or ""

    parts = [
        f"{status_hdr} │ <code>{res['lang'].upper()}</code> │ <code>exit={res['code']}</code> │ ⏱️ <code>{res['elapsed']}s</code>",
    ]
    if stdout:
        parts.append(f"\n📤 <b>{to_smallcaps('output')}:</b>\n<pre>{html.escape(stdout[:2800])}</pre>")
    if stderr:
        parts.append(f"\n⚠️ <b>{to_smallcaps('error / stderr')}:</b>\n<pre>{html.escape(stderr[:1000])}</pre>")
    if not stdout and not stderr:
        parts.append(f"\n<i>({to_smallcaps('no output produced')})</i>")

    if res.get("ok"):
        parts.append(f"\n✨ <b>{to_smallcaps('code is correct and ready to execute')}</b>")
    if preview_url:
        safe_url = html.escape(preview_url, quote=True)
        parts.append(f"🌐 <b>{to_smallcaps('web viewer')}:</b> <a href=\"{safe_url}\">{safe_url}</a>")

    rows = []
    if preview_url:
        rows.append([styled_button(f"🌐 {to_smallcaps('open web viewer')}", url=preview_url, style="success")])
    rows.append([
        styled_button(f"💻 {to_smallcaps('runner hub')}", callback_data="runner|home", style="primary"),
        styled_button(f"❌ {to_smallcaps('close')}", callback_data="close_data", style="danger"),
    ])
    kb = InlineKeyboardMarkup(rows)

    final_text = "\n".join(parts)
    if len(stdout) > 2800 or len(stderr) > 1000:
        full_dump = f"LANG: {res['lang']}\nEXIT: {res['code']}\nTIME: {res['elapsed']}s\n\n=== STDOUT ===\n{stdout}\n\n=== STDERR ===\n{stderr}\n"
        bio = io.BytesIO(full_dump.encode("utf-8", errors="replace"))
        bio.name = f"runner_output_{res['lang']}.txt"
        await client.send_document(
            chat_id=target_msg.chat.id,
            document=bio,
            caption=final_text[:980],
            reply_markup=kb,
            parse_mode=enums.ParseMode.HTML,
        )
        return

    await safe_reply_text(
        target_msg,
        final_text,
        reply_markup=kb,
        parse_mode=enums.ParseMode.HTML,
        link_preview_options=make_link_preview_options(True),
    )


async def _extract_code_from_message(client: Client, message: Message) -> Tuple[str, str]:
    raw_text = message.text or message.caption or ""
    cmd_parts = raw_text.split(None, 1)
    cmd_name = (message.command[0].lower() if getattr(message, "command", None) else "")
    inline_hint = _LANG_ALIASES.get(cmd_name, "")
    arg_body = cmd_parts[1].strip() if len(cmd_parts) > 1 else ""

    if arg_body:
        m = _FENCE_RE.search(arg_body)
        if m:
            return (m.group(1) or inline_hint), m.group(2)
        first_tok = arg_body.split(None, 1)
        if len(first_tok) == 2 and first_tok[0].lower() in _LANG_ALIASES:
            return _LANG_ALIASES[first_tok[0].lower()], first_tok[1]
        return inline_hint, arg_body

    rep = message.reply_to_message
    if rep:
        if rep.document:
            fname = rep.document.file_name or ""
            ext = os.path.splitext(fname)[1].lower()
            if (rep.document.file_size or 0) <= 512 * 1024:
                data = await client.download_media(rep, in_memory=True)
                if data is not None:
                    raw_b = data.getvalue() if hasattr(data, "getvalue") else bytes(data)
                    return (_EXT_TO_LANG.get(ext, inline_hint)), raw_b.decode("utf-8", errors="replace")
        rep_txt = rep.text or rep.caption or ""
        if rep_txt:
            m = _FENCE_RE.search(rep_txt)
            if m:
                return (m.group(1) or inline_hint), m.group(2)
            return inline_hint, rep_txt
    return "", ""


@Client.on_message(filters.command(["runner", "coderunner", "runnerhelp"], prefixes=COMMAND_PREFIXES))
async def runner_hub_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not _is_runner_allowed(uid):
        return await safe_reply_text(message, f"🚫 <b>{to_smallcaps('code runner is currently admin-only.')}</b>", parse_mode=enums.ParseMode.HTML)
    text, kb = build_runner_hub_view(uid)
    await safe_reply_text(message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["run", "exec", "py", "html", "js", "ts", "sql", "json", "xml", "csv", "md", "go", "php", "rb", "lua", "java", "cpp"], prefixes=COMMAND_PREFIXES))
async def run_code_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not _is_runner_allowed(uid):
        return await safe_reply_text(message, f"🚫 <b>{to_smallcaps('code runner is currently admin-only.')}</b>", parse_mode=enums.ParseMode.HTML)

    lang, code = await _extract_code_from_message(client, message)
    if not code.strip():
        if message.command and message.command[0].lower() == "json" and message.reply_to_message:
            from plugins.misc import message_json_cmd
            return await message_json_cmd(client, message)
        text, kb = build_runner_hub_view(uid)
        return await safe_reply_text(message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    prefs = get_runner_prefs(uid)
    status_msg = await safe_reply_text(message, f"⚡ <b>{to_smallcaps('running code...')}</b>", parse_mode=enums.ParseMode.HTML)
    res = await execute_code_snippet(lang, code, uid, timeout_s=prefs["timeout"], html_preview=prefs["html_preview"])
    log_action("code_runner", user_id=uid, chat_id=message.chat.id if message.chat else 0, status="ok" if res["ok"] else "error", detail=f"lang={res['lang']} rc={res['code']} t={res['elapsed']}s")
    if status_msg:
        try:
            await status_msg.delete()
        except Exception:
            pass
    await _send_execution_result(client, message, res, show_stderr=prefs["show_stderr"])


@Client.on_message(filters.private & (filters.text | filters.document) & ~filters.regex(r"^[/.!]"), group=6)
async def auto_runner_listener(client: Client, message: Message):
    from plugins.core_utils import is_torrent_message as _is_tor_msg
    if _is_tor_msg(message):
        return
    uid = message.from_user.id if message.from_user else 0
    if not uid or not _is_runner_allowed(uid):
        return
    prefs = _RUNNER_PREFS.get(uid)
    if not prefs or not prefs.get("auto_run"):
        return

    lang = ""
    code = ""
    if message.document:
        fname = message.document.file_name or ""
        ext = os.path.splitext(fname)[1].lower()
        if ext not in _EXT_TO_LANG or (message.document.file_size or 0) > 512 * 1024:
            return
        data = await client.download_media(message, in_memory=True)
        if data is None:
            return
        raw_b = data.getvalue() if hasattr(data, "getvalue") else bytes(data)
        lang = _EXT_TO_LANG[ext]
        code = raw_b.decode("utf-8", errors="replace")
    elif message.text:
        txt = message.text.strip()
        if txt.startswith(("/", ".", "!")):
            return
        m = _FENCE_RE.search(txt)
        if m:
            lang = m.group(1) or ""
            code = m.group(2)
        elif txt.lower().startswith(("<!doctype html", "<html", "def ", "import ", "print(", "console.log(")):
            code = txt
        else:
            return

    if not code.strip():
        return
    res = await execute_code_snippet(lang, code, uid, timeout_s=prefs["timeout"], html_preview=prefs["html_preview"])
    await _send_execution_result(client, message, res, show_stderr=prefs["show_stderr"])


@Client.on_callback_query(filters.regex(r"^runner\|"))
async def runner_callback_router(client: Client, query: CallbackQuery):
    uid = query.from_user.id if query.from_user else 0
    if not _is_runner_allowed(uid):
        return await safe_answer_callback(query, "🚫 Code Runner is currently admin-only!", show_alert=True)

    action = query.data.split("|", 1)[1]
    prefs = get_runner_prefs(uid)

    if action == "home":
        await safe_answer_callback(query, "💻 Code Runner Hub", show_alert=True)
        text, kb = build_runner_hub_view(uid)
        return await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    if action == "toggle_auto":
        prefs["auto_run"] = not prefs["auto_run"]
        await safe_answer_callback(query, f"🤖 Auto-Run Mode: {'ON' if prefs['auto_run'] else 'OFF'}", show_alert=True)
        text, kb = build_runner_hub_view(uid)
        return await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    if action == "cycle_timeout":
        order = [5, 15, 30]
        cur = prefs.get("timeout", 15)
        prefs["timeout"] = order[(order.index(cur) + 1) % len(order)] if cur in order else 15
        await safe_answer_callback(query, f"⏱️ Timeout set to {prefs['timeout']}s", show_alert=True)
        text, kb = build_runner_hub_view(uid)
        return await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    if action == "toggle_stderr":
        prefs["show_stderr"] = not prefs["show_stderr"]
        await safe_answer_callback(query, f"⚠️ Show Stderr: {'ON' if prefs['show_stderr'] else 'OFF'}", show_alert=True)
        text, kb = build_runner_hub_view(uid)
        return await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    if action == "toggle_html":
        prefs["html_preview"] = not prefs["html_preview"]
        await safe_answer_callback(query, f"🌐 HTML Web Viewer: {'ON' if prefs['html_preview'] else 'OFF'}", show_alert=True)
        text, kb = build_runner_hub_view(uid)
        return await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    if action == "clear_cache":
        cnt = len(_HTML_PREVIEWS)
        _HTML_PREVIEWS.clear()
        await safe_answer_callback(query, f"🧹 Cleared {cnt} HTML preview(s)!", show_alert=True)
        text, kb = build_runner_hub_view(uid)
        return await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    if action == "langs":
        await safe_answer_callback(query, "📚 Supported Languages", show_alert=True)
        txt = (
            f"📚 <b>{to_smallcaps('supported languages & usage')}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• 🐍 <b>Python 3:</b> <code>/run py print('Hi')</code> or <code>.py</code>\n"
            f"• 🌐 <b>HTML/CSS/Markdown:</b> <code>/run html</code>, <code>/run md</code> (live Web Viewer!)\n"
            f"• 📜 <b>JavaScript / TypeScript:</b> <code>/run js</code>, <code>/run ts</code>\n"
            f"• 🗄️ <b>SQL / JSON / XML / CSV:</b> <code>/run sql</code>, <code>/run json</code>, <code>/run xml</code>, <code>/run csv</code>\n"
            f"• ⚙️ <b>Compiled:</b> <code>C</code>, <code>C++</code>, <code>Go</code>, <code>Rust</code>, <code>Java</code>\n"
            f"• 🔧 <b>Scripting:</b> <code>PHP</code>, <code>Ruby</code>, <code>Perl</code>, <code>Lua</code>\n"
            f"• 🖥️ <b>Bash/Shell:</b> <code>/run sh ls -la</code> (ADMINS only)\n\n"
            f"💡 {to_smallcaps('enable auto-run mode to send any code file or fenced code block directly!')}"
        )
        kb = InlineKeyboardMarkup([[
            styled_button(f"🔙 {to_smallcaps('back to runner')}", callback_data="runner|home", style="primary"),
            styled_button(f"🏠 {to_smallcaps('home')}", callback_data="nav_home", style="primary"),
        ]])
        return await safe_edit_message(query.message, txt, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    if action == "demo_py":
        await safe_answer_callback(query, "🐍 Running Python demo...", show_alert=True)
        res = await execute_code_snippet("py", "import math, platform\nprint('MMW Pro Runner Active!')\nprint('Python:', platform.python_version())\nprint('Pi =', math.pi)", uid, timeout_s=prefs["timeout"])
        return await _send_execution_result(client, query.message, res, show_stderr=prefs["show_stderr"])

    if action == "demo_js":
        await safe_answer_callback(query, "📜 Running JS demo...", show_alert=True)
        res = await execute_code_snippet("js", "console.log('MMW JS Runner Active!', [1,2,3].map(x => x * 10));", uid, timeout_s=prefs["timeout"])
        return await _send_execution_result(client, query.message, res, show_stderr=prefs["show_stderr"])

    if action == "demo_html":
        await safe_answer_callback(query, "🌐 Generating HTML Web Viewer...", show_alert=True)
        demo_html = "<div style='font-family:sans-serif;padding:32px;background:#0f172a;color:#f8fafc;border-radius:16px'><h1>🚀 MMW BOTZ Live HTML Runner</h1><p>Instant live preview rendered directly from your bot server.</p></div>"
        res = await execute_code_snippet("html", demo_html, uid, timeout_s=prefs["timeout"], html_preview=True)
        return await _send_execution_result(client, query.message, res, show_stderr=prefs["show_stderr"])
