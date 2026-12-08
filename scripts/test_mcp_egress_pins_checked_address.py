#!/usr/bin/env python3
"""
Gate — an MCP server's name is checked and dialled ONCE: no DNS-rebinding
window between the public-address check and the egress gate's dial.

The MCP client and the MCP sign-in check that a server's name resolves only to
public addresses (mcp_connections.public_host_refusal), then hand the request
to the kernel's loopback egress gate, which resolved the name AGAIN where the
traffic left. A name that answered a public address to the check and this
machine (or, through a bastion, the person's own network) to the gate's lookup
was dialled there. Now every CONNECT they send asks the gate to hold it to
public addresses (nac_egress.PUBLIC_ONLY_HEADER): the gate resolves once,
refuses a name with any address that is not on the internet, and sends the
tunnel to the address it checked, on every way out.

Real sockets: the real EgressProxy on loopback, the real mcp_oauth._http and
mcp_client.request, a TLS stand-in for a public server and a plain listener
standing for something private on this machine. Name lookups are stand-ins:
the client's check is told every name is public, the event loop's resolver
(what the gate and any direct dial use) answers the rebinding name with ::1.

  APP_ROOT=<repo> python3 scripts/test_mcp_egress_pins_checked_address.py
Container-free: loopback only.
"""
from __future__ import annotations

import asyncio
import datetime
import os
import socket
import ssl
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

_ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "brain")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

_failures = 0


def check(label, cond, detail=""):
    global _failures
    if cond:
        print(f"OK    {label}")
    else:
        _failures += 1
        print(f"FAIL  {label}" + (f" — {detail}" if detail else ""))


GOOD, REBIND = "mcp-good.invented.test", "mcp-rebind.invented.test"
CLAIMED_PUBLIC = "203.0.114.9"   # what the client's own lookup is told: a global address

# ── TLS for the stand-in public server, trusted through SSL_CERT_FILE ───────
_scratch = os.environ.get("GATE_SCRATCH") or None
TMP = Path(tempfile.mkdtemp(prefix="mcp-pin-", dir=_scratch))
_now = datetime.datetime.now(datetime.timezone.utc)
_ca_key = ec.generate_private_key(ec.SECP256R1())
_ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Invented Test CA")])
_ca = (x509.CertificateBuilder().subject_name(_ca_name).issuer_name(_ca_name)
       .public_key(_ca_key.public_key()).serial_number(x509.random_serial_number())
       .not_valid_before(_now - datetime.timedelta(minutes=5))
       .not_valid_after(_now + datetime.timedelta(days=1))
       .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
       .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                    key_encipherment=False, data_encipherment=False,
                                    key_agreement=False, key_cert_sign=True, crl_sign=True,
                                    encipher_only=False, decipher_only=False), critical=True)
       .add_extension(x509.SubjectKeyIdentifier.from_public_key(_ca_key.public_key()), critical=False)
       .sign(_ca_key, hashes.SHA256()))
_key = ec.generate_private_key(ec.SECP256R1())
_cert = (x509.CertificateBuilder()
         .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, GOOD)]))
         .issuer_name(_ca_name).public_key(_key.public_key())
         .serial_number(x509.random_serial_number())
         .not_valid_before(_now - datetime.timedelta(minutes=5))
         .not_valid_after(_now + datetime.timedelta(days=1))
         .add_extension(x509.SubjectAlternativeName([x509.DNSName(GOOD), x509.DNSName(REBIND)]),
                        critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(_ca_key.public_key()),
                        critical=False)
         .sign(_ca_key, hashes.SHA256()))
CA_PEM, CERT_PEM, KEY_PEM = TMP / "ca.pem", TMP / "cert.pem", TMP / "key.pem"
CA_PEM.write_bytes(_ca.public_bytes(serialization.Encoding.PEM))
CERT_PEM.write_bytes(_cert.public_bytes(serialization.Encoding.PEM))
KEY_PEM.write_bytes(_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
os.environ["SSL_CERT_FILE"] = str(CA_PEM)
for _v in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy",
           "GITEA_URL", "PLATFORM_DIRECT_HOSTS"):
    os.environ.pop(_v, None)
# The stand-in public server lives on 127.0.0.1: count it as outside, as a test
# machine does. ::1, where the private listener is, stays this machine.
os.environ["CSERIES_EGRESS_TEST_NETS"] = "127.0.0.1/32"


def _port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


GATE_PORT = _port()
os.environ["NAC_EGRESS_PORT"] = str(GATE_PORT)

from aiohttp import web  # noqa: E402

from server import mcp_client, mcp_connections, mcp_oauth  # noqa: E402
from server.network import egress_relay, nac_egress  # noqa: E402

# ── name lookups ─────────────────────────────────────────────────────────────


async def _client_lookup(host):
    """The client's own check (public_host_refusal): every invented name looks public."""
    return [CLAIMED_PUBLIC]

mcp_connections._resolve_addrs = _client_lookup

_real_gai = asyncio.base_events.BaseEventLoop.getaddrinfo
GATE_LOOKUPS: list[str] = []


async def _loop_gai(self, host, port, *, family=0, type=0, proto=0, flags=0):
    """The event loop's resolver, which the gate (and any direct dial) uses: the
    rebinding name now answers this machine."""
    h = host.decode() if isinstance(host, bytes) else host
    if h == GOOD:
        GATE_LOOKUPS.append(h)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", int(port)))]
    if h == REBIND:
        GATE_LOOKUPS.append(h)
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", int(port), 0, 0))]
    return await _real_gai(self, host, port, family=family, type=type, proto=proto, flags=flags)

asyncio.base_events.BaseEventLoop.getaddrinfo = _loop_gai

# ── the gate: default-open rules, no bastion connected ───────────────────────
egress_relay.get_egress_relay = lambda: SimpleNamespace(worker_count=lambda: 0)

PRIVATE_HITS: list = []


async def _private(reader, writer):
    PRIVATE_HITS.append(writer.get_extra_info("peername"))
    writer.close()


async def _public(request: web.Request):
    if request.method == "POST":
        body = await request.json()
        return web.json_response({"jsonrpc": "2.0", "id": body.get("id"),
                                  "result": {"tools": [{"name": "invented_tool",
                                                        "inputSchema": {"type": "object"}}]}})
    return web.json_response({"issuer": f"https://{GOOD}", "invented": True})


async def main():
    gate = nac_egress.EgressProxy(pool=None, entity_id=1, verify_pubkey=None, app_lane=False)

    async def _no_rules():
        return []
    gate._rules_now = _no_rules
    gate_srv = await asyncio.start_server(gate._handle, "127.0.0.1", GATE_PORT)

    priv_srv = await asyncio.start_server(_private, "::1", 0)
    priv_port = priv_srv.sockets[0].getsockname()[1]

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", _public)
    runner = web.AppRunner(app)
    await runner.setup()
    sctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    sctx.load_cert_chain(str(CERT_PEM), str(KEY_PEM))
    site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=sctx)
    await site.start()
    pub_port = site._server.sockets[0].getsockname()[1]

    try:
        # OAuth discovery / token requests (mcp_oauth._http)
        status, body = await mcp_oauth._http(
            "GET", f"https://{GOOD}:{pub_port}/.well-known/oauth-authorization-server",
            what="the sign-in metadata", timeout_s=10)
        check("sign-in: a name that resolves public is still reached through the gate",
              status == 200 and (body or {}).get("invented") is True, f"{status} {body}")

        PRIVATE_HITS.clear()
        try:
            await mcp_oauth._http(
                "GET", f"https://{REBIND}:{priv_port}/.well-known/oauth-authorization-server",
                what="the sign-in metadata", timeout_s=10)
            refused, why = False, "answered"
        except mcp_oauth.OAuthError as e:
            refused, why = True, str(e)
        check("sign-in: a name that answers public to the check and ::1 to the gate is refused",
              refused and "403" in why, why)
        check("sign-in: nothing on this machine was reached", not PRIVATE_HITS, str(PRIVATE_HITS))

        # MCP requests (mcp_client.request, what mcp_connections._use sends)
        ex = await mcp_client.request(f"https://{GOOD}:{pub_port}/mcp", "tools/list", {},
                                      headers={}, timeout=10)
        tools = (ex.result or {}).get("tools") or []
        check("MCP: a public server is still reached through the gate",
              [t.get("name") for t in tools] == ["invented_tool"], str(ex.result)[:200])

        PRIVATE_HITS.clear()
        try:
            await mcp_client.request(f"https://{REBIND}:{priv_port}/mcp", "tools/list", {},
                                     headers={}, timeout=10)
            refused, why = False, "answered"
        except mcp_client.McpError as e:
            refused, why = True, f"{e} http_status={getattr(e, 'http_status', None)}"
        check("MCP: the rebinding name is refused by the gate (403)",
              refused and "403" in why, why)
        check("MCP: nothing on this machine was reached", not PRIVATE_HITS, str(PRIVATE_HITS))

        # Every way out gets the checked address, never the name: a bastion
        # worker (the default exit when one is connected) is handed CONNECT
        # <address>, and the routing hint never leaves the gate.
        sent: list[bytes] = []

        async def _dispatch(head, reader, writer, timeout=None, bastion_token_id=None):
            sent.append(head)
            writer.close()
            return True
        egress_relay.get_egress_relay = lambda: SimpleNamespace(worker_count=lambda: 1,
                                                                dispatch=_dispatch)
        try:
            for name, port in ((GOOD, pub_port), (REBIND, priv_port)):
                r, w = await asyncio.open_connection("127.0.0.1", GATE_PORT)
                w.write(f"CONNECT {name}:{port} HTTP/1.1\r\nHost: {name}:{port}\r\n"
                        f"X-Cseries-Egress-Public-Only: 1\r\n\r\n".encode())
                await w.drain()
                answer = await asyncio.wait_for(r.read(), 10)
                w.close()
                if name == REBIND:
                    check("bastion exit: the rebinding name is refused before any worker sees it",
                          answer.startswith(b"HTTP/1.1 403") and len(sent) == 1, answer[:60])
            first = sent[0] if sent else b""
            check("bastion exit: the worker is asked for the checked address, not the name",
                  first.startswith(f"CONNECT 127.0.0.1:{pub_port} HTTP/1.1\r\n".encode())
                  and GOOD.encode() not in first.split(b"\r\n", 1)[0], first[:80])
            check("bastion exit: the public-only hint is not forwarded",
                  b"public-only" not in first.lower(), first)
        finally:
            egress_relay.get_egress_relay = lambda: SimpleNamespace(worker_count=lambda: 0)

        check("the gate looked each name up itself (one lookup, checked and dialled)",
              GOOD in GATE_LOOKUPS and REBIND in GATE_LOOKUPS, str(GATE_LOOKUPS))
    finally:
        await runner.cleanup()
        for s in (gate_srv, priv_srv):
            s.close()


asyncio.run(main())

# ── the header itself ────────────────────────────────────────────────────────
h = b"CONNECT a.example:443 HTTP/1.1\r\nX-Cseries-Egress-Public-Only: 1\r\nHost: a\r\n\r\nrest"
check("the hint is read", nac_egress.wants_public_only(h) is True)
check("the hint is stripped, the body bytes untouched",
      nac_egress.strip_public_only_header(h) == b"CONNECT a.example:443 HTTP/1.1\r\nHost: a\r\n\r\nrest")
check("no hint, no floor", nac_egress.wants_public_only(b"CONNECT a:443 HTTP/1.1\r\n\r\n") is False)

# ── the floor's address test, on the forms Python's is_global calls global ───
# An IPv4-compatible IPv6 address (::a.b.c.d, the deprecated ::/96) carries an
# IPv4 address the floor never looked at; fec0::/10 is the deprecated
# site-local range, still routed inside some networks; a multicast group is
# no server. Each is answered "global" by ipaddress, so the floor names them.
for a in ("::127.0.0.1", "::10.0.0.1", "::8.8.8.8", "fec0::1", "fec0:1:2::3",
          "224.0.0.1", "239.1.2.3", "ff02::1", "ff0e::1"):
    check(f"the floor refuses {a}", nac_egress._outside(a) is False)
for a in ("8.8.8.8", "2606:4700::1111", "::ffff:8.8.8.8", "64:ff9b::808:808"):
    check(f"the floor still admits {a}", nac_egress._outside(a) is True)

print()
if _failures:
    print(f"FAIL  {_failures} check(s) failed")
    sys.exit(1)
print("PASS  MCP and sign-in requests are held to the address the gate checked")
