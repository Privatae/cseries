#!/usr/bin/env python3
"""Gate: on a Host with no egress proxy, the credential broker never sends a
request to a device on the owner's network, and it dials the address it checked.

The broker (server/vault/authz.py, http_call) takes its URL from the caller:
the Host's model through keys_manage, an app through POST
/api/vault/secrets/{name}/use. It refused only this Host itself
(server/vault/destination.py) and left the internal ranges to the node proxy,
which refuses them. A C-Series Host has no such proxy (nothing sets
HTTPS_PROXY in its container), so the broker dialled any name or literal
itself, from a machine whose wall lets it reach the owner's network, and read
the answer back to the caller.

What this pins, with no network beyond a local test server:
  1. with no proxy, a name resolving to a private address, a private literal
     and a shared-address-space literal (100.64.0.0/10) are refused, and nothing
     is dialled;
  2. a name that answers a public address to the hop check and a private one
     to the connection is refused at the connection: the address checked is
     the address dialled;
  3. a redirect from a public name to a private one is refused at that hop,
     and so is a redirect to a private literal, IPv4-mapped IPv6 included.
     aiohttp never asks the resolver about a literal, so the hop check is
     the only thing that refuses one: a check run on the first URL alone
     would still pass the redirect to a name (the connection refuses that)
     and let these through;
  4. a name resolving to a public address (a documentation range counted as
     outside by CSERIES_EGRESS_TEST_NETS, as the egress gate's own test does)
     is reached;
  5. with a proxy in the environment (a platform pod), the call goes to the
     proxy and nothing new is refused;
  6. a proxy setting aiohttp does not use (ALL_PROXY alone, or an https://
     proxy URL, which it skips with a warning) leaves the call direct, so it
     is held as with no proxy at all;
  7. the floor is decided for each request, by the proxy aiohttp picks for
     that URL: with only https_proxy set an http:// call is direct, with only
     http_proxy set an https:// call is direct, a host NO_PROXY lists is
     direct, and each is held, at the hop check, at the connect and on a
     redirect hop of the other scheme. A proxy whose own name answers a
     private address (a pod's proxy on its node) is still used;
  8. a reach-out http_call channel (server/reachout) fires through this
     broker, so a channel pinned to the owner's network is refused at the
     fire, and it is not built in the first place, before the user's code is
     asked for.

The dial is made observable at aiohttp's one connect call
(aiohappyeyeballs.start_connection): the address aiohttp chose is recorded and
the socket is pointed at the local server, so "the request reached a private
address" shows up as a request the server answered.

Container-free: python3 scripts/test_vault_broker_internal_names.py
"""
import asyncio
import os
import socket
import sys

APP_ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)
sys.path.insert(0, os.path.join(APP_ROOT, "brain"))

for _v in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY",
           "no_proxy", "NO_PROXY"):
    os.environ.pop(_v, None)
os.environ["CSERIES_EGRESS_TEST_NETS"] = "198.51.100.0/24"

FAILS: list = []


def check(label, cond, detail=""):
    print(f"  {'ok  ' if cond else 'FAIL'} {label}" + ("" if cond else f"  [{str(detail)[:300]}]"))
    if not cond:
        FAILS.append(label)


# Every name below resolves through this table. socket.getaddrinfo is what
# the broker's hop check and aiohttp's threaded resolver both call.
NAMES = {
    "lan.example.test": [["192.168.1.1"]],
    "public.example.test": [["198.51.100.7"]],
    # The first lookup answers a public address, every later one 192.168.1.1.
    "rebind.example.test": [["198.51.100.7"], ["192.168.1.1"]],
    # A proxy named by a name on a private address, as a pod's node proxy is.
    "proxy.example.test": [["10.0.0.5"]],
}
LOOKUPS: list = []
_real_gai = socket.getaddrinfo


def fake_gai(host, port, family=0, type=0, proto=0, flags=0):
    h = host.decode() if isinstance(host, bytes) else host
    if h in NAMES:
        LOOKUPS.append(h)
        seq = NAMES[h]
        addrs = seq[min(LOOKUPS.count(h), len(seq)) - 1]
        out = []
        for a in addrs:
            fam = socket.AF_INET6 if ":" in a else socket.AF_INET
            sa = (a, int(port or 0), 0, 0) if fam == socket.AF_INET6 else (a, int(port or 0))
            out.append((fam, socket.SOCK_STREAM, 6, "", sa))
        return out
    try:
        import ipaddress
        ipaddress.ip_address(h)
    except ValueError:
        raise socket.gaierror(socket.EAI_NONAME, f"{h}: not a name this test knows")
    return _real_gai(host, port, family, type, proto, flags)


socket.getaddrinfo = fake_gai

import aiohttp  # noqa: E402
import aiohttp.connector  # noqa: E402
from aiohttp import web  # noqa: E402

if aiohttp.connector.DefaultResolver is not aiohttp.ThreadedResolver:
    print("FAIL — aiohttp's default resolver is not the threaded one here (aiodns installed?); "
          "this gate's name table would not be read")
    sys.exit(1)

# ── the one connect call aiohttp makes: record the address, reach the server ─
DIALS: list = []
SERVER = {"port": 0}
_real_start = aiohttp.connector.aiohappyeyeballs.start_connection


async def _recording_start(addr_infos, *args, **kwargs):
    for info in addr_infos:
        DIALS.append(info[4][0])
    here = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", SERVER["port"]))]
    return await _real_start(here, *args, **kwargs)


aiohttp.connector.aiohappyeyeballs.start_connection = _recording_start

HITS: list = []


async def _serve():
    async def handler(request):
        HITS.append(request.path_qs)
        if request.path == "/hop-lan":
            raise web.HTTPFound(f"http://lan.example.test:{SERVER['port']}/secret")
        if request.path == "/hop-literal":
            raise web.HTTPFound(f"http://10.1.2.3:{SERVER['port']}/secret")
        if request.path == "/hop-mapped":
            raise web.HTTPFound(f"http://[::ffff:192.168.1.1]:{SERVER['port']}/secret")
        if request.path == "/hop-https-lan":
            raise web.HTTPFound(f"https://lan.example.test:{SERVER['port']}/secret")
        return web.Response(text="the owner's router admin page", content_type="text/plain")

    app = web.Application()
    app.router.add_route("GET", "/{tail:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    SERVER["port"] = site._server.sockets[0].getsockname()[1]
    return runner


from server.vault import authz  # noqa: E402


async def _call(url):
    """(result, error text) of one brokered GET."""
    try:
        return await authz._do_http_call(b"the-owners-key", {"url": url, "method": "GET",
                                                            "timeout": 10}), None
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


def _reset():
    DIALS.clear()
    HITS.clear()
    LOOKUPS.clear()


async def _with_env(env, coro):
    os.environ.update(env)
    try:
        return await coro
    finally:
        for k in env:
            os.environ.pop(k, None)


async def main():
    runner = await _serve()
    port = SERVER["port"]
    try:
        print("1. no proxy: an internal name or literal is refused and never dialled")
        for label, url in (("a name resolving to 192.168.1.1", f"http://lan.example.test:{port}/"),
                           ("the literal 10.1.2.3", f"http://10.1.2.3:{port}/"),
                           ("the literal 100.64.1.1 (shared address space)",
                            f"http://100.64.1.1:{port}/")):
            _reset()
            res, err = await _call(url)
            check(f"{label} is refused", res is None and err and "refused" in err
                  and "private network" in err, err or res)
            check(f"{label} is never dialled", not DIALS and not HITS, (DIALS, HITS))

        print("2. no proxy: the address checked is the address dialled")
        _reset()
        res, err = await _call(f"http://rebind.example.test:{port}/")
        check("a name that answers public to the check and private to the dial is refused",
              res is None and err and "192.168.1.1" in err, err or res)
        check("192.168.1.1 is never dialled", "192.168.1.1" not in DIALS and not HITS, (DIALS, HITS))

        print("3. no proxy: a redirect to an internal name is refused at that hop")
        _reset()
        res, err = await _call(f"http://public.example.test:{port}/hop-lan")
        check("the redirect hop to lan.example.test is refused",
              res is None and err and "lan.example.test" in err, err or res)
        check("only the first hop was requested", HITS == ["/hop-lan"], HITS)
        check("192.168.1.1 is never dialled", "192.168.1.1" not in DIALS, DIALS)
        for path, literal in (("/hop-literal", "10.1.2.3"), ("/hop-mapped", "::ffff:192.168.1.1")):
            _reset()
            res, err = await _call(f"http://public.example.test:{port}{path}")
            check(f"the redirect hop to the literal {literal} is refused",
                  res is None and err and "refused" in err and "private network" in err, err or res)
            check(f"only the first hop was requested ({path})", HITS == [path], HITS)
            check(f"{literal} is never dialled", literal not in DIALS, DIALS)

        print("4. no proxy: a public name is reached")
        _reset()
        res, err = await _call(f"http://public.example.test:{port}/page")
        check("the public name answers", err is None and res and res.get("status") == 200,
              err or res)
        check("it was dialled at its checked address", DIALS == ["198.51.100.7"], DIALS)

        print("5. with a proxy (a platform pod): the call goes to the proxy, as before")
        _reset()
        os.environ["HTTP_PROXY"] = os.environ["http_proxy"] = f"http://127.0.0.1:{port}"
        try:
            res, err = await _call(f"http://lan.example.test:{port}/via-proxy")
        finally:
            os.environ.pop("HTTP_PROXY", None)
            os.environ.pop("http_proxy", None)
        check("the request reached the proxy", err is None and res and res.get("status") == 200
              and any("via-proxy" in h for h in HITS), err or (res, HITS))
        check("nothing but the proxy was dialled", DIALS == ["127.0.0.1"], DIALS)

        print("6. a proxy setting aiohttp ignores: the call is direct, so it is held as with none")
        for label, env in (("ALL_PROXY alone", {"ALL_PROXY": f"http://127.0.0.1:{port}",
                                                "all_proxy": f"http://127.0.0.1:{port}"}),
                           ("an https:// proxy URL", {"HTTP_PROXY": f"https://127.0.0.1:{port}",
                                                      "http_proxy": f"https://127.0.0.1:{port}"})):
            _reset()
            os.environ.update(env)
            try:
                res, err = await _call(f"http://lan.example.test:{port}/ignored-proxy")
            finally:
                for k in env:
                    os.environ.pop(k, None)
            check(f"with {label}, a name resolving to 192.168.1.1 is refused",
                  res is None and err and "private network" in err, err or res)
            check(f"with {label}, 192.168.1.1 is never dialled", "192.168.1.1" not in DIALS and not HITS,
                  (DIALS, HITS))

        print("7. the floor follows the proxy aiohttp picks for each request")
        proxy = f"http://127.0.0.1:{port}"
        only_https = {"HTTPS_PROXY": proxy, "https_proxy": proxy}
        only_http = {"HTTP_PROXY": proxy, "http_proxy": proxy}
        no_proxy_lan = {**only_http, **only_https,
                        "NO_PROXY": "lan.example.test", "no_proxy": "lan.example.test"}
        for label, env, url in (
                ("only https_proxy set, an http:// call", only_https, f"http://lan.example.test:{port}/"),
                ("only http_proxy set, an https:// call", only_http, f"https://lan.example.test:{port}/"),
                ("both set and NO_PROXY naming the host", no_proxy_lan,
                 f"http://lan.example.test:{port}/")):
            _reset()
            res, err = await _with_env(env, _call(url))
            check(f"{label}: a name resolving to 192.168.1.1 is refused",
                  res is None and err and "refused" in err and "private network" in err, err or res)
            check(f"{label}: 192.168.1.1 is never dialled", "192.168.1.1" not in DIALS and not HITS,
                  (DIALS, HITS))
        _reset()
        res, err = await _with_env(only_https, _call(f"http://rebind.example.test:{port}/"))
        check("only https_proxy set: a name answering 192.168.1.1 to the http:// connect is refused there",
              res is None and err and "192.168.1.1" in err and "private network" in err, err or res)
        check("only https_proxy set: the rebinding name is never dialled at 192.168.1.1",
              "192.168.1.1" not in DIALS and not HITS, (DIALS, HITS))
        _reset()
        res, err = await _with_env(only_http, _call(f"http://public.example.test:{port}/hop-https-lan"))
        check("only http_proxy set: a proxied http:// hop redirecting to an internal https:// name "
              "is refused at that hop",
              res is None and err and "lan.example.test" in err and "private network" in err, err or res)
        check("...the first hop went to the proxy, and only it was requested",
              DIALS == ["127.0.0.1"] and len(HITS) == 1 and HITS[0].endswith("/hop-https-lan"),
              (DIALS, HITS))
        _reset()
        named = {"HTTP_PROXY": f"http://proxy.example.test:{port}",
                 "http_proxy": f"http://proxy.example.test:{port}"}
        res, err = await _with_env(named, _call(f"http://lan.example.test:{port}/via-named-proxy"))
        check("a proxy whose own name answers a private address is still the one the call goes to",
              err is None and res and res.get("status") == 200
              and any("via-named-proxy" in h for h in HITS), err or (res, HITS))
        check("...and only the proxy was dialled", DIALS == ["10.0.0.5"], DIALS)

        print("8. a reach-out channel is never built, or fired, at the owner's network")
        from server.network import nac_stepup
        from server.reachout import service as ro
        from server.reachout import transports as rt

        _real_verify = nac_stepup.verify_stepup
        CODES: list = []

        async def _no_code(pool, code):
            CODES.append(code)
            return False
        nac_stepup.verify_stepup = _no_code

        async def _add(url):
            try:
                return await ro.add_channel(None, 1, name="pager", kind="webhook",
                                            action={"type": "http_call", "cred_name": "pager-key",
                                                    "url": url},
                                            stepup_code="123456"), None
            except ro.ReachoutError as e:
                return None, str(e)
        try:
            for label, env, url in (
                    ("with no proxy, the literal 10.1.2.3", {}, "https://10.1.2.3/send"),
                    ("with no proxy, a name resolving to 192.168.1.1", {},
                     "https://lan.example.test/send"),
                    ("with only http_proxy set, a name resolving to 192.168.1.1", only_http,
                     "https://lan.example.test/send")):
                CODES.clear()
                _reset()
                res, err = await _with_env(env, _add(url))
                check(f"building a channel {label}: refused", res is None and err
                      and "private network" in err, err or res)
                check(f"...before the user's code is asked for ({label})", CODES == [], CODES)
            for label, env, url in (
                    ("a public name with no proxy", {}, "https://public.example.test/send"),
                    ("an internal name with https_proxy set (a platform pod)", only_https,
                     "https://lan.example.test/send")):
                CODES.clear()
                _reset()
                res, err = await _with_env(env, _add(url))
                check(f"building a channel to {label}: reaches the code check, as before",
                      res is None and err and "authenticator code" in err and CODES == ["123456"],
                      (err or res, CODES))
        finally:
            nac_stepup.verify_stepup = _real_verify

        _real_open, _real_audit = authz.vault_api.open_secret, authz._audit_use
        AUDIT: list = []

        async def _open(pool, **kw):
            return b"the-owners-key"

        async def _audit(pool, **kw):
            AUDIT.append(kw.get("detail"))
        authz.vault_api.open_secret, authz._audit_use = _open, _audit
        origin = f"https://lan.example.test:{port}"
        ctx = {"pool": None, "entity_id": 1, "render": lambda s: s,
               "action": {"type": "http_call", "cred_name": "pager-key", "url": f"{origin}/send",
                          "pinned_origin": origin, "pinned_host": f"lan.example.test:{port}"}}
        try:
            for label, env in (("no proxy", {}), ("only http_proxy set", only_http)):
                _reset()
                AUDIT.clear()
                try:
                    out, err = await _with_env(env, rt._send_http_call(ctx)), None
                except Exception as e:  # noqa: BLE001
                    out, err = None, f"{type(e).__name__}: {e}"
                check(f"{label}: a channel pinned to a name resolving to 192.168.1.1 is refused at the fire",
                      out is None and err and "refused" in err and "private network" in err, err or out)
                check(f"{label}: the channel's key is never sent to 192.168.1.1",
                      "192.168.1.1" not in DIALS and not HITS and len(AUDIT) == 1, (DIALS, HITS, AUDIT))
        finally:
            authz.vault_api.open_secret, authz._audit_use = _real_open, _real_audit
    finally:
        await runner.cleanup()


asyncio.new_event_loop().run_until_complete(main())
if FAILS:
    print(f"FAIL — {len(FAILS)} failure(s)")
    sys.exit(1)
print("PASS")
