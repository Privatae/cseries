#!/usr/bin/env python3
"""
Gate — a member passport is refused on the Host's in-pod mTLS doors.

The :8443 front door (server/mtls_frontdoor.py) and the :8444 peer server
(server/peer/peer_server.py) trust the bare CEIGAS root. A member passport is
issued by the Network Members Intermediate under that same root, so it
completes either handshake, and its CN was then all that decided who it was:
a passport (or a forgery made with the members key) carrying the router's CN
was forwarded to the kernel as the router; one carrying `domain-<id>-` was
served as peer <id>. Both doors now refuse a member-issued certificate before
they read its CN (server/member_issuer.py), and still serve the certificates
the Entity Intermediate issues.

Real sockets, real TLS, real listeners, an invented three-tier PKI:
  invented root -> Entity Intermediate      -> server, router, peer leaves
               -> Members Intermediate      -> passport leaves (same CNs)
The members intermediate carries the network's real name, because that name
is what the doors match.

  APP_ROOT=<repo> python3 scripts/test_member_passport_refused_on_pod_doors.py
Container-free: loopback only.
"""
from __future__ import annotations

import asyncio
import datetime
import ipaddress
import json
import logging
import os
import socket
import ssl
import sys
import tempfile
import types
from pathlib import Path

_ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "brain")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID  # noqa: E402

_failures = 0


def check(label, cond, detail=""):
    global _failures
    if cond:
        print(f"OK    {label}")
    else:
        _failures += 1
        print(f"FAIL  {label}" + (f" — {detail}" if detail else ""))


_scratch = os.environ.get("GATE_SCRATCH") or None
TMP = Path(tempfile.mkdtemp(prefix="member-door-", dir=_scratch))
NOW = datetime.datetime.now(datetime.timezone.utc)


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _ca(cn, issuer=None, issuer_key=None, pathlen=None):
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder()
            .subject_name(_name(cn))
            .issuer_name(issuer.subject if issuer else _name(cn))
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(NOW - datetime.timedelta(minutes=5))
            .not_valid_after(NOW + datetime.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=pathlen), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                         key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, key_cert_sign=True, crl_sign=True,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
                (issuer_key or key).public_key()), critical=False)
            .sign(issuer_key or key, hashes.SHA256()))
    return cert, key


def _pem(c):
    return c.public_bytes(serialization.Encoding.PEM)


def _leaf(cn, ca, ca_key, usage, stem, san=None):
    key = ec.generate_private_key(ec.SECP256R1())
    b = (x509.CertificateBuilder()
         .subject_name(_name(cn)).issuer_name(ca.subject)
         .public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(NOW - datetime.timedelta(minutes=5))
         .not_valid_after(NOW + datetime.timedelta(days=1))
         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
         .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                        critical=False))
    if san:
        b = b.add_extension(san, critical=False)
    cert = b.sign(ca_key, hashes.SHA256())
    c, k = TMP / f"{stem}.crt", TMP / f"{stem}.key"
    c.write_bytes(_pem(cert) + _pem(ca))          # leaf then its intermediate
    k.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    return str(c), str(k)


root, root_key = _ca("Invented Test Root CA")
entity_ca, entity_key = _ca("Invented Entity Intermediate", root, root_key, pathlen=0)
members_ca, members_key = _ca("CEIGAS Network Members Intermediate", root, root_key, pathlen=0)
CA_PEM = TMP / "root.crt"
CA_PEM.write_bytes(_pem(root))

SERVER = _leaf("pod.invented.test", entity_ca, entity_key, ExtendedKeyUsageOID.SERVER_AUTH, "server",
               x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]))
ROUTER_CN = "router.invented.test"
PEER_CN = "domain-77-invented"
ROUTER = _leaf(ROUTER_CN, entity_ca, entity_key, ExtendedKeyUsageOID.CLIENT_AUTH, "router")
PEER = _leaf(PEER_CN, entity_ca, entity_key, ExtendedKeyUsageOID.CLIENT_AUTH, "peer")
# Passports from the members intermediate: one with a member's own CN, and two
# with CNs they must never be believed under.
PASSPORT = _leaf("member:00000000-0000-4000-8000-0000000000aa", members_ca, members_key,
                 ExtendedKeyUsageOID.CLIENT_AUTH, "passport")
PASSPORT_ROUTER = _leaf(ROUTER_CN, members_ca, members_key, ExtendedKeyUsageOID.CLIENT_AUTH,
                        "passport-router")
PASSPORT_PEER = _leaf(PEER_CN, members_ca, members_key, ExtendedKeyUsageOID.CLIENT_AUTH,
                      "passport-peer")


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


UP_PORT, DOOR_PORT, PEER_PORT = _free_port(), _free_port(), _free_port()
os.environ.update({
    "MTLS_SERVER_CERT": SERVER[0], "MTLS_SERVER_KEY": SERVER[1], "MTLS_CA_BUNDLE": str(CA_PEM),
    "MTLS_PORT": str(DOOR_PORT), "MTLS_BIND_HOST": "127.0.0.1",
    "FRONTDOOR_UPSTREAM_HOST": "127.0.0.1", "FRONTDOOR_UPSTREAM_PORT": str(UP_PORT),
    "PEER_PORT": str(PEER_PORT), "PEER_BIND_HOST": "127.0.0.1",
})
logging.basicConfig(level=logging.CRITICAL)

_stub_main = types.ModuleType("server.main")
_stub_main.app = None
sys.modules.setdefault("server.main", _stub_main)

from server import mtls_frontdoor as fd  # noqa: E402
from server.peer.peer_server import PeerServer  # noqa: E402

# ── what reaches the kernel behind the front door ────────────────────────────
upstream_cns: list[str | None] = []


async def _upstream(reader, writer):
    try:
        head = await reader.readuntil(b"\r\n\r\n")
        cn = None
        for ln in head.split(b"\r\n")[1:]:
            k, _, v = ln.partition(b":")
            if k.strip().lower() == b"x-client-cert-cn":
                cn = v.strip().decode()
        upstream_cns.append(cn)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        await writer.drain()
    finally:
        writer.close()


# ── what the peer server serves ──────────────────────────────────────────────
served_peers: list = []


async def _fake_serve(peer_id, req):
    served_peers.append(peer_id)
    return {"ok": True, "data": {"served": peer_id}}


def _client_ctx(chain):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.load_verify_locations(str(CA_PEM))
    ctx.load_cert_chain(*chain)
    return ctx


async def door_get(chain) -> tuple[int, int]:
    """(HTTP status or 0 for no answer, upstream hits it caused)."""
    before = len(upstream_cns)
    try:
        r, w = await asyncio.wait_for(
            asyncio.open_connection("127.0.0.1", DOOR_PORT, ssl=_client_ctx(chain)), 5)
        w.write(b"GET /probe HTTP/1.1\r\nHost: pod.invented.test\r\nConnection: close\r\n\r\n")
        await w.drain()
        data = await asyncio.wait_for(r.read(), 5)
        w.close()
    except (ssl.SSLError, ConnectionError, asyncio.TimeoutError, OSError):
        data = b""
    try:
        status = int(data.split(b" ", 2)[1]) if data.startswith(b"HTTP/") else 0
    except (IndexError, ValueError):
        status = 0
    await asyncio.sleep(0.05)
    return status, len(upstream_cns) - before


async def peer_call(chain) -> tuple[dict | None, int]:
    before = len(served_peers)
    resp = None
    try:
        r, w = await asyncio.wait_for(
            asyncio.open_connection("127.0.0.1", PEER_PORT, ssl=_client_ctx(chain)), 5)
        w.write((json.dumps({"op": "inbox.deliver", "slip": None, "params": {}}) + "\n").encode())
        await w.drain()
        line = await asyncio.wait_for(r.readline(), 5)
        w.close()
        resp = json.loads(line) if line else None
    except (ssl.SSLError, ConnectionError, asyncio.TimeoutError, OSError, ValueError):
        resp = None
    await asyncio.sleep(0.05)
    return resp, len(served_peers) - before


async def main():
    up = await asyncio.start_server(_upstream, "127.0.0.1", UP_PORT)
    door = await asyncio.start_server(fd.handle_client, "127.0.0.1", DOOR_PORT,
                                      ssl=fd._build_ssl_context(), limit=fd.STREAM_LIMIT)
    ps = PeerServer(trust=None, handlers={}, my_entity_id=4242)
    ps._serve = _fake_serve
    await ps.start()
    try:
        # front door
        st, hits = await door_get(ROUTER)
        check("front door: the router's cert (Entity Intermediate) is still forwarded with its CN",
              st == 200 and hits == 1 and upstream_cns[-1] == ROUTER_CN,
              f"status={st} hits={hits} cn={upstream_cns[-1:]}")
        for label, chain in (("a member's own passport", PASSPORT),
                             ("a passport carrying the router's CN", PASSPORT_ROUTER)):
            st, hits = await door_get(chain)
            check(f"front door: {label} is refused, nothing reaches the kernel",
                  hits == 0 and st in (0, 403), f"status={st} hits={hits} cns={upstream_cns}")

        # peer server
        resp, n = await peer_call(PEER)
        check("peer lane: an entity peer cert is still served as its peer",
              n == 1 and served_peers[-1] == 77 and (resp or {}).get("ok") is True,
              f"resp={resp} served={served_peers}")
        for label, chain in (("a member's own passport", PASSPORT),
                             ("a passport carrying a domain-77- CN", PASSPORT_PEER)):
            resp, n = await peer_call(chain)
            check(f"peer lane: {label} is refused before it is served",
                  n == 0 and not (resp or {}).get("ok"), f"resp={resp} served={served_peers}")
    finally:
        for s in (up, door, ps._server):
            s.close()


asyncio.run(main())

# ── the rule itself, without sockets ─────────────────────────────────────────
from server import member_issuer  # noqa: E402

check("the members intermediate's name is the one the bridge refuses",
      member_issuer.MEMBER_ISSUER_CNS == frozenset({"CEIGAS Network Members Intermediate"}))
check("no TLS object is not member-issued (the door's own no-cert path decides)",
      member_issuer.member_issued(None) is False)

print()
if _failures:
    print(f"FAIL  {_failures} check(s) failed")
    sys.exit(1)
print("PASS  member passports are refused on the :8443 and :8444 doors")
