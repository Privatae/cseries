#!/usr/bin/env python3
"""Gate: read_url and research read a linked PDF (and the other documents an
upload is read as), instead of refusing every one.

read_url refused any declared type outside html / xml / text / json with
"<url> is application/pdf, not a web page", and research fetches each source
through the same reader, so every linked PDF was refused and had to be
downloaded and uploaded by hand, where the Host's own file readers
(server/readers/docread.py) read it at once. An Office type fared worse: its
name carries "xml" (application/vnd.openxmlformats-...), so its zip bytes were
decoded as text and fed to the html extractor.

What this pins, against a real local server (no network beyond it):
  1. a PDF link comes back as its text, read by the upload's reader
     (document: pdf), titled with its file name; research's whole-page fetch
     gets the same text
  2. a long PDF pages by offset like a page, and reading on does not download
     it again
  3. a .docx link is read by the docx reader, not the html extractor
  4. a PDF served as application/octet-stream is recognised by its signature
  5. a PDF with no text layer says so; a PDF over the document bound is
     refused with its size, never read cut; a picture is still refused, by
     its type
  6. the curl_cffi fetcher keeps a document's bytes under the document bound
     and decodes a page as before
"""
import asyncio
import io
import os
import sys
import types
import zipfile
import zlib

APP_ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)
sys.path.insert(0, os.path.join(APP_ROOT, "brain"))
for _v in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY",
           "no_proxy", "NO_PROXY"):
    os.environ.pop(_v, None)

from mastercode.runtime import url_reader as ur  # noqa: E402

FAILS: list = []


def check(label, cond, detail=""):
    print(f"  {'ok  ' if cond else 'FAIL'} {label}" + ("" if cond else f"  [{str(detail)[:400]}]"))
    if not cond:
        FAILS.append(label)


def _pdf(content: bytes) -> bytes:
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Count 1 /Kids [4 0 R] >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>"]
    raw = zlib.compress(content)
    out = b"%PDF-1.4\n"
    for i, o in enumerate(objs, 1):
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    return out + (b"5 0 obj\n<< /Filter /FlateDecode /Length %d >>\nstream\n" % len(raw)
                  + raw + b"\nendstream\nendobj\ntrailer << /Root 1 0 R >>\n%%EOF\n")


def _lines(*words: str) -> bytes:
    ops = b"BT /F1 12 Tf 72 700 Td 14 TL "
    for w in words:
        ops += b"(" + w.encode() + b") Tj T* "
    return ops + b"ET"


def _docx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        z.writestr("word/document.xml",
                   '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
                   'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>' + text
                   + '</w:t></w:r></w:p></w:body></w:document>')
    return buf.getvalue()


DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
LONG_WORDS = [f"Line {i} of the pump maintenance schedule for the north yard" for i in range(60)]
FILES = {
    "/papers/yield-study.pdf": ("application/pdf", _pdf(_lines("Yield study for the spring trial"))),
    "/papers/long.pdf": ("application/pdf", _pdf(_lines(*LONG_WORDS))),
    "/papers/scan.pdf": ("application/pdf", _pdf(b"q 100 0 0 100 0 0 cm Q")),
    "/papers/handbook.docx": (DOCX, _docx("Handbook for the loading dock")),
    "/papers/blank.docx": (DOCX, _docx("   ")),
    "/download": ("application/octet-stream", _pdf(_lines("Served as a plain download"))),
    "/blob": ("application/octet-stream", b"\x00\x01 not a document at all"),
    "/photo.png": ("image/png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64),
    "/page": ("text/html", b"<html><body><p>an ordinary page</p></body></html>"),
}
HITS: list = []


async def _serve():
    from aiohttp import web

    async def handler(request):
        HITS.append(request.path)
        ctype, body = FILES.get(request.path, ("text/plain", b"missing"))
        return web.Response(body=body, headers={"Content-Type": ctype})

    app = web.Application()
    app.router.add_route("GET", "/{tail:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, site._server.sockets[0].getsockname()[1]


_real_normalize = ur.normalize_url


def _allow_test_server(raw):
    # The test server is on loopback, which normalize_url rightly refuses.
    if raw.startswith("http://127.0.0.1:"):
        return raw, ""
    return _real_normalize(raw)


def _no_curl(url):
    raise ImportError("curl_cffi stood down for this gate: the local server is read by aiohttp")


async def _no_wait(host):
    return None


def _res(out) -> dict:
    res = out.get("result") if isinstance(out, dict) else None
    return res if isinstance(res, dict) else {}


async def _reads():
    runner, port = await _serve()
    base = f"http://127.0.0.1:{port}"
    saved = (ur.normalize_url, ur._fetch_curl_cffi_sync, ur._be_polite,
             getattr(ur, "_MAX_DOC_BYTES", None))
    ur.normalize_url, ur._fetch_curl_cffi_sync, ur._be_polite = _allow_test_server, _no_curl, _no_wait
    try:
        print("\n1. a PDF link is read as its text")
        out = await ur.read(base + "/papers/yield-study.pdf")
        res = out.get("result")
        check("status ok", out.get("status") == "ok", out)
        res = res if isinstance(res, dict) else {}
        check("the PDF's words come back", "Yield study for the spring trial" in str(res.get("content")), res)
        check("read by the upload's pdf reader", res.get("document") == "pdf", res)
        check("titled with its file name", res.get("title") == "yield-study.pdf", res.get("title"))
        check("not flagged thin as if it were a script-rendered page", not res.get("thin"), res)

        from mastercode.runtime import tools_research
        whole = await tools_research._research_fetch_whole(base + "/papers/yield-study.pdf")
        check("research's whole-page fetch reads the same PDF",
              "Yield study for the spring trial" in str(whole.get("text")) and whole.get("whole") is True
              and not whole.get("error"), whole)

        print("\n2. a long PDF pages by offset, from one download")
        HITS.clear()
        first = _res(await ur.read(base + "/papers/long.pdf", max_chars=1000))
        check("the first page carries the start and says where the next begins",
              "Line 0 of the pump" in str(first.get("content")) and first.get("next_offset") == 1000
              and first.get("total_chars", 0) > 2000, first)
        nxt = _res(await ur.read(base + "/papers/long.pdf", max_chars=1000,
                                 offset=first.get("next_offset")))
        check("reading on returns the next range", nxt.get("offset") == 1000
              and nxt.get("content") and nxt.get("content") != first.get("content"), nxt)
        check("…without downloading it again", HITS == ["/papers/long.pdf"], HITS)

        print("\n3. a .docx link is read by the docx reader")
        out = await ur.read(base + "/papers/handbook.docx")
        res = out.get("result") if isinstance(out.get("result"), dict) else {}
        check("its words come back, read as docx",
              out.get("status") == "ok" and "Handbook for the loading dock" in str(res.get("content"))
              and res.get("document") == "docx", out)

        print("\n4. a PDF sent as application/octet-stream")
        out = await ur.read(base + "/download")
        res = out.get("result") if isinstance(out.get("result"), dict) else {}
        check("recognised by its signature and read",
              out.get("status") == "ok" and "Served as a plain download" in str(res.get("content")), out)
        out = await ur.read(base + "/blob")
        check("an octet-stream that is not a document is refused by its type",
              out.get("status") == "error" and "application/octet-stream" in str(out.get("result")), out)

        print("\n5. what is still not read, and why")
        out = await ur.read(base + "/papers/scan.pdf")
        check("a PDF with no text layer says it has none",
              out.get("status") == "error" and "no text layer" in str(out.get("result")), out)
        out = await ur.read(base + "/papers/blank.docx")
        check("a document that reads to no text says it holds none, never an empty ok",
              out.get("status") == "error" and "holds no text" in str(out.get("result")), out)
        blank = await tools_research._research_fetch_whole(base + "/papers/blank.docx")
        check("...and research records it as unread, not as a whole empty page",
              "holds no text" in str(blank.get("error")) and not blank.get("whole"), blank)
        ur._MAX_DOC_BYTES = 600
        out = await ur.read(base + "/papers/long.pdf?again=1")
        check("a PDF over the document bound is refused with the bound, never read cut",
              out.get("status") == "error" and "larger than" in str(out.get("result")), out)
        ur._MAX_DOC_BYTES = saved[3]
        out = await ur.read(base + "/photo.png")
        check("a picture is still refused, by its type",
              out.get("status") == "error" and "image/png" in str(out.get("result")), out)
        out = await ur.read(base + "/page")
        check("an html page is unchanged by any of this (reaches the html extractor)",
              out.get("status") == "ok" or "trafilatura" in str(out.get("result")), out)
    finally:
        ur.normalize_url, ur._fetch_curl_cffi_sync, ur._be_polite, ur._MAX_DOC_BYTES = saved
        await runner.cleanup()


asyncio.new_event_loop().run_until_complete(_reads())

# ── 6. the curl_cffi fetcher keeps a document's bytes ────────────────────────
print("\n6. _fetch_curl_cffi_sync keeps a document's bytes, under the document bound")
SCRIPT: dict = {}


class _Resp:
    def __init__(self, url, status, headers, body):
        self.url, self.status_code, self.headers = url, status, headers
        self._body, self.encoding = body, "utf-8"

    def iter_content(self):
        for i in range(0, len(self._body), 4096):
            yield self._body[i:i + 4096]

    def close(self):
        pass


class _Session:
    def __init__(self, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def request(self, method, url, **kw):
        status, headers, body = SCRIPT[url]
        return _Resp(url, status, headers, body)


_fake = types.ModuleType("curl_cffi")
_fake.requests = types.SimpleNamespace(Session=_Session)
_fake.CurlOpt = types.SimpleNamespace(RESOLVE=10203)
_saved_mods = {k: sys.modules.get(k) for k in ("curl_cffi", "curl_cffi.requests")}
sys.modules["curl_cffi"], sys.modules["curl_cffi.requests"] = _fake, _fake.requests
_real_resolve = ur._resolve_addrs
ur._resolve_addrs = lambda host, port: ["198.51.100.7"]
os.environ["CSERIES_EGRESS_TEST_NETS"] = "198.51.100.0/24"
big = _pdf(_lines(*LONG_WORDS)) + b"%" + b"x" * (ur._MAX_HTML_BYTES + 1024) + b"\n"
try:
    SCRIPT["https://docs.example/big.pdf"] = (200, {"Content-Type": "application/pdf"}, big)
    SCRIPT["https://docs.example/page"] = (200, {"Content-Type": "text/html; charset=utf-8"},
                                           b"<html><body>caf\xc3\xa9</body></html>")
    out = ur._fetch_curl_cffi_sync("https://docs.example/big.pdf")
    check("a PDF past the page bound is kept whole, as bytes",
          out.get("raw") == big and not out.get("source_cut") and out.get("body") == "",
          {k: (len(v) if isinstance(v, (bytes, str)) else v) for k, v in out.items()})
    out = ur._fetch_curl_cffi_sync("https://docs.example/page")
    check("a page is decoded text as before, with no bytes kept",
          out.get("body") == "<html><body>café</body></html>" and "raw" not in out, out)
finally:
    ur._resolve_addrs = _real_resolve
    os.environ.pop("CSERIES_EGRESS_TEST_NETS", None)
    for k, v in _saved_mods.items():
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v

print(f"\n{'PASS' if not FAILS else 'FAIL'} — {len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
