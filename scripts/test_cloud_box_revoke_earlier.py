#!/usr/bin/env python3
# gate-reads: vm/cloud/overlay/usr/local/lib/cseries-cloud/cseries_cloud.py — validate_earlier_certs, revoke_earlier, AcmeRevoker, revocation_report
# gate-reads: vm/cloud/overlay/usr/local/sbin/cseries-cert — the revocation pass after lego succeeds
# gate-reads: vm/cloud/overlay/usr/local/sbin/cseries-cloud-bootstrap — earlier-certs.json and the result's revocations
"""A reinstalled cloud box revokes the earlier install's certificates.

A reinstall leaves the earlier install's certificates valid until they
expire, and whoever held that install may hold their keys. The provisioner
names them in bootstrap.json (earlier_certs); once the new install has its own
certificate, its own ACME account (which has just shown control of the same
names) asks Let's Encrypt to revoke each one (RFC 8555 section 7.6,
cessationOfOperation).

Against an in-process fake ACME server that checks every request the way a CA
does (the JWS signature against the account's key, kid, a fresh nonce, the
URL, the reason), this proves:

  1. bootstrap.json's earlier_certs: a list of base64 DER certificates, none
     by default, refused when it is not a list, not base64, not DER or too
     long; repeats dropped. Bootstrap writes earlier-certs.json (0600) when
     it names some and removes a stale one when it names none.
  2. Each listed certificate is revoked once, signed by this machine's own
     account (kid = its account URI, ES256), reason 5; a second run sends
     nothing. The CA's alreadyRevoked counts as done.
  3. Never revoked, and nothing sent: an expired certificate, the
     certificate this machine serves (same DER or same key), one naming a
     name this machine's own certificate does not cover, one that is not a
     certificate.
  4. A refusal (unauthorized) or an unreachable CA is kept as failed and tried
     again at the next run; a badNonce is retried with a new nonce at once.
     An unreachable, rate-limiting or failing CA, or a run whose time for
     revocations is spent, stops the run's requests: the rest stay failed.
  5. cseries-cert: the pass runs only after lego succeeded, its outcome never
     changes the job's exit, and a box (or the door image) with no list
     sends nothing.
  6. Bootstrap's result: revocations, one per listed certificate in order,
     "pending" for one not tried yet.

Container-free: python3 scripts/test_cloud_box_revoke_earlier.py (needs cryptography).
"""
import base64
import datetime
import hashlib
import importlib.util
import json
import os
import stat
import sys
import tempfile
from importlib.machinery import SourceFileLoader

ROOT = os.environ.get("APP_ROOT") or os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OVERLAY = os.path.join(ROOT, "vm/cloud/overlay")
sys.path.insert(0, os.path.join(OVERLAY, "usr/local/lib/cseries-cloud"))
import cseries_cloud as cc  # noqa: E402
from cryptography import x509  # noqa: E402
from cryptography.exceptions import InvalidSignature  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402


def load(name, rel):
    loader = SourceFileLoader(name, os.path.join(OVERLAY, rel))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


cert_job = load("cseries_cert_under_test", "usr/local/sbin/cseries-cert")
boot = load("cseries_bootstrap_under_test", "usr/local/sbin/cseries-cloud-bootstrap")

failed = 0


def check(cond, what, detail=""):
    global failed
    if cond:
        print(f"OK    {what}")
    else:
        failed = 1
        print(f"FAIL  {what} {detail}")


ACME = "https://acme.example.test/directory"
LABEL = "info@example.test"
ACCOUNT_URI = "https://acme.example.test/acme/acct/4242"
ZONE_HOST = "k7mxq2.cloud.example.test"
CFG = {"name": "testbox", "address_id": "k7mxq2", "zone": "cloud.example.test",
       "acme_server": ACME, "acme_email": LABEL}
NOW = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)

CA_KEY = ec.generate_private_key(ec.SECP256R1())


def make_cert(names, key=None, days=(-10, 80)):
    key = key or ec.generate_private_key(ec.SECP256R1())
    b = (x509.CertificateBuilder()
         .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0] if names else "x")]))
         .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")]))
         .public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(NOW + datetime.timedelta(days=days[0]))
         .not_valid_after(NOW + datetime.timedelta(days=days[1])))
    if names:
        b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), critical=False)
    return b.sign(CA_KEY, hashes.SHA256()), key


def der(cert):
    return cert.public_bytes(serialization.Encoding.DER)


def b64(cert):
    return base64.b64encode(der(cert)).decode()


def sha(cert):
    return hashlib.sha256(der(cert)).hexdigest()


def unb64url(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class FakeAcme:
    """An ACME server's directory, newNonce and revokeCert, checking each
    request as a CA would."""

    def __init__(self, account_pub, base="https://acme.example.test"):
        self.base = base
        self.pub = account_pub
        self.nonces = set()
        self.n = 0
        self.revoked = set()
        self.posts = []
        self.errors = []
        self.refuse = {}          # sha256 -> problem type to answer with
        self.bad_nonce_once = False
        self.down = False

    def nonce(self):
        self.n += 1
        n = f"nonce-{self.n}"
        self.nonces.add(n)
        return n

    def send(self, method, url, body=None, headers=None):
        if self.down:
            raise OSError("connection refused")
        if method == "GET" and url == ACME:
            return 200, {}, json.dumps({"newNonce": self.base + "/acme/new-nonce",
                                        "revokeCert": self.base + "/acme/revoke-cert"}).encode()
        if method == "HEAD" and url == self.base + "/acme/new-nonce":
            return 200, {"Replay-Nonce": self.nonce()}, b""
        if method == "POST" and url == self.base + "/acme/revoke-cert":
            return self.revoke(body, headers or {})
        return 404, {}, b""

    def problem(self, status, kind, detail=""):
        return status, {"Replay-Nonce": self.nonce(), "Content-Type": "application/problem+json"}, \
            json.dumps({"type": "urn:ietf:params:acme:error:" + kind, "detail": detail}).encode()

    def revoke(self, body, headers):
        jws = json.loads(body)
        prot = json.loads(unb64url(jws["protected"]))
        payload = json.loads(unb64url(jws["payload"]))
        self.posts.append((prot, payload))
        sig = unb64url(jws["signature"])
        try:
            self.pub.verify(encode_dss_signature(int.from_bytes(sig[:32], "big"),
                                                 int.from_bytes(sig[32:], "big")),
                            f"{jws['protected']}.{jws['payload']}".encode(), ec.ECDSA(hashes.SHA256()))
        except InvalidSignature:
            self.errors.append("bad signature")
            return self.problem(400, "malformed", "bad signature")
        if headers.get("Content-Type") != "application/jose+json":
            self.errors.append("content type")
        if prot.get("alg") != "ES256" or prot.get("kid") != ACCOUNT_URI or "jwk" in prot \
                or prot.get("url") != self.base + "/acme/revoke-cert":
            self.errors.append(f"protected header {prot}")
            return self.problem(400, "malformed")
        if prot.get("nonce") not in self.nonces:
            self.errors.append("unknown nonce")
            return self.problem(400, "badNonce")
        self.nonces.discard(prot["nonce"])
        if self.bad_nonce_once:
            self.bad_nonce_once = False
            return self.problem(400, "badNonce", "JWS has an invalid anti-replay nonce")
        if payload.get("reason") != 5:
            self.errors.append(f"reason {payload.get('reason')}")
        h = hashlib.sha256(unb64url(payload["certificate"])).hexdigest()
        if h in self.refuse:
            return self.problem(403, self.refuse[h], "requester does not control all identifiers")
        if h in self.revoked:
            return self.problem(400, "alreadyRevoked", "Certificate already revoked")
        self.revoked.add(h)
        return 200, {"Replay-Nonce": self.nonce()}, b""


def setup_box(tmp, own_cert, own_key, account_key, listed):
    """A box after lego's first certificate: lego's folder with its account
    and certificate, and bootstrap's earlier-certs.json."""
    paths = cc.Paths(tmp)
    lego_dir = os.path.join(paths.state, "lego")
    host = "acme.example.test"
    acct = os.path.join(lego_dir, "accounts", host, LABEL)
    os.makedirs(os.path.join(acct, "keys"), exist_ok=True)
    with open(os.path.join(acct, "account.json"), "w") as f:
        json.dump({"email": LABEL, "registration": {"uri": ACCOUNT_URI, "body": {"status": "valid"}}}, f)
    with open(os.path.join(acct, "keys", LABEL + ".key"), "wb") as f:
        f.write(account_key.private_bytes(serialization.Encoding.PEM,
                                          serialization.PrivateFormat.TraditionalOpenSSL,
                                          serialization.NoEncryption()))
    crt, key = cert_job.lego_files(lego_dir, ZONE_HOST)
    os.makedirs(os.path.dirname(crt), exist_ok=True)
    with open(crt, "wb") as f:
        f.write(own_cert.public_bytes(serialization.Encoding.PEM)
                + make_cert(["Test CA"])[0].public_bytes(serialization.Encoding.PEM))
    with open(key, "wb") as f:
        f.write(own_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
    if listed is not None:
        cc.write_json(paths.earlier_certs(), {"certs": listed}, 0o600)
    return paths, lego_dir, crt


# ── 1. bootstrap.json's earlier_certs ───────────────────────────────────────

BASE = {"name": "testbox", "address_id": "k7mxq2", "machine_id": "0b9e5f4c-3a21-4d6e-9f87-1c2d3e4f5a6b"}
old1, _ = make_cert(["*." + ZONE_HOST])
check(cc.validate_bootstrap(dict(BASE))["earlier_certs"] == [], "earlier_certs is empty by default")
got = cc.validate_bootstrap(dict(BASE, earlier_certs=[b64(old1), b64(old1)]))["earlier_certs"]
check(got == [b64(old1)], "earlier_certs keeps each certificate once, as given")
for bad, why in (("x", "not a list"), ([1], "not a string"), (["!!!"], "not base64"),
                 ([base64.b64encode(b"hello").decode()], "not DER"),
                 ([base64.b64encode(b"\x30" + b"\0" * cc.EARLIER_CERT_MAX_BYTES).decode()], "too large"),
                 ([b64(old1)] * 1 + [b64(make_cert(["*." + ZONE_HOST])[0]) for _ in range(cc.EARLIER_CERTS_MAX)],
                  "more than the most it takes")):
    try:
        cc.validate_bootstrap(dict(BASE, earlier_certs=bad))
        check(False, f"earlier_certs {why} is refused")
    except cc.CloudError:
        check(True, f"earlier_certs {why} is refused")

with tempfile.TemporaryDirectory() as tmp:
    paths = cc.Paths(tmp)
    cfg = cc.validate_bootstrap(dict(BASE, earlier_certs=[b64(old1)]))
    boot.write_config(paths, cfg, {"cseries": os.getgid()})
    st = os.stat(paths.earlier_certs())
    check(stat.S_IMODE(st.st_mode) == 0o600, "bootstrap writes earlier-certs.json 0600")
    check(cc.read_json(paths.earlier_certs()) == {"certs": [b64(old1)]}, "earlier-certs.json holds the list")
    check("earlier_certs" not in cc.read_json(paths.cloud_json()), "cloud.json does not carry the list")
    boot.write_config(paths, cc.validate_bootstrap(dict(BASE)), {"cseries": os.getgid()})
    check(not os.path.exists(paths.earlier_certs()), "a bootstrap.json naming none removes a stale list")

# ── 2-4. revoke_earlier against the fake CA ─────────────────────────────────

account_key = ec.generate_private_key(ec.SECP256R1())
own_key = ec.generate_private_key(ec.SECP256R1())
own, _ = make_cert(["*." + ZONE_HOST], key=own_key)
old2, _ = make_cert(["*." + ZONE_HOST])
expired, _ = make_cert(["*." + ZONE_HOST], days=(-100, -10))
same_key, _ = make_cert(["*." + ZONE_HOST], key=own_key)
wider, _ = make_cert(["*." + ZONE_HOST, "other.example.test"])
refused, _ = make_cert(["*." + ZONE_HOST])
garbage = base64.b64encode(b"\x30\x03\x02\x01\x00").decode()
now = NOW.timestamp()

with tempfile.TemporaryDirectory() as tmp:
    listed = [b64(old1), b64(old2), b64(expired), b64(own), b64(same_key), b64(wider), b64(refused), garbage]
    paths, lego_dir, crt = setup_box(tmp, own, own_key, account_key, listed)
    report = cc.revocation_report(paths)
    check([r["outcome"] for r in report] == ["pending"] * len(listed), "before a run every one is pending",
          str(report))
    ca = FakeAcme(account_key.public_key())
    ca.refuse[sha(refused)] = "unauthorized"
    ca.revoked.add(sha(old2))
    lines = []
    rec = cc.revoke_earlier(paths, CFG, lego_dir, crt, send=ca.send, now=now, log=lines.append)
    out = {h: r["outcome"] for h, r in rec.items()}
    check(out.get(sha(old1)) == "revoked" and sha(old1) in ca.revoked, "an earlier certificate is revoked")
    check(out.get(sha(old2)) == "already_revoked", "the CA's alreadyRevoked counts as done")
    check(out.get(sha(expired)) == "expired", "an expired one is not sent")
    check(out.get(sha(own)) == "current", "this machine's own certificate is never revoked")
    check(out.get(sha(same_key)) == "current", "nor one with this machine's own key")
    check(out.get(sha(wider)) == "not_covered" and "other.example.test" in rec[sha(wider)]["detail"],
          "one naming a name this machine's certificate does not cover is not sent")
    check(out.get(sha(refused)) == "failed" and "unauthorized" in rec[sha(refused)]["detail"],
          "a refusal is kept as failed with the CA's words", str(rec.get(sha(refused))))
    check(out.get(hashlib.sha256(base64.b64decode(garbage)).hexdigest()) == "unreadable",
          "one that is not a certificate is unreadable")
    sent = [hashlib.sha256(unb64url(p["certificate"])).hexdigest() for _prot, p in ca.posts]
    check(sorted(sent) == sorted([sha(old1), sha(old2), sha(refused)]),
          "only the three it may revoke were sent", str(sent))
    check(not ca.errors, "every request signed by the account key, kid, fresh nonce, reason 5",
          str(ca.errors))
    check(all(p["reason"] == cc.REVOKE_REASON == 5 for _prot, p in ca.posts), "reason is cessationOfOperation")
    check(stat.S_IMODE(os.stat(paths.revocations()).st_mode) == 0o600, "revocations.json is 0600")
    check(any("revoked" in ln for ln in lines), "each outcome is logged")

    # A second run sends only the failed one; the CA now accepts it.
    del ca.refuse[sha(refused)]
    before = len(ca.posts)
    rec = cc.revoke_earlier(paths, CFG, lego_dir, crt, send=ca.send, now=now)
    check(len(ca.posts) == before + 1 and rec[sha(refused)]["outcome"] == "revoked",
          "the next run tries the failed one again, and only it")
    before = len(ca.posts)
    cc.revoke_earlier(paths, CFG, lego_dir, crt, send=ca.send, now=now)
    check(len(ca.posts) == before, "with every outcome settled a run sends nothing")
    report = cc.revocation_report(paths)
    check([r["sha256"] for r in report] == [sha(old1), sha(old2), sha(expired), sha(own), sha(same_key),
                                            sha(wider), sha(refused),
                                            hashlib.sha256(base64.b64decode(garbage)).hexdigest()],
          "bootstrap's report has one entry per listed certificate, in order")
    check(report[0] == {"sha256": sha(old1), "outcome": "revoked", "detail": None}, "an entry's shape",
          str(report[0]))

with tempfile.TemporaryDirectory() as tmp:
    paths, lego_dir, crt = setup_box(tmp, own, own_key, account_key, [b64(old1)])
    ca = FakeAcme(account_key.public_key())
    ca.bad_nonce_once = True
    rec = cc.revoke_earlier(paths, CFG, lego_dir, crt, send=ca.send, now=now)
    check(rec[sha(old1)]["outcome"] == "revoked" and len(ca.posts) == 2 and not ca.errors,
          "a badNonce is retried with a new nonce at once")

with tempfile.TemporaryDirectory() as tmp:
    paths, lego_dir, crt = setup_box(tmp, own, own_key, account_key, [b64(old1)])
    ca = FakeAcme(account_key.public_key())
    ca.down = True
    rec = cc.revoke_earlier(paths, CFG, lego_dir, crt, send=ca.send, now=now)
    check(rec[sha(old1)]["outcome"] == "failed" and "connection refused" in rec[sha(old1)]["detail"],
          "an unreachable CA is kept as failed")
    ca.down = False
    rec = cc.revoke_earlier(paths, CFG, lego_dir, crt, send=ca.send, now=now)
    check(rec[sha(old1)]["outcome"] == "revoked", "and tried again at the next run")

with tempfile.TemporaryDirectory() as tmp:
    paths, lego_dir, crt = setup_box(tmp, own, own_key, account_key, [b64(old1)])
    rec = cc.revoke_earlier(paths, dict(CFG, acme_email="someone-else@example.test"), lego_dir, crt,
                            send=FakeAcme(account_key.public_key()).send, now=now)
    check(rec[sha(old1)]["outcome"] == "failed" and "no ACME account" in rec[sha(old1)]["detail"],
          "no account in lego's folder is a failure, not a crash")

# A CA that does not answer, or answers rate limited or with a server error,
# costs one request a run, not one per listed certificate: a run with fifty
# would otherwise outlast bootstrap's 900 s for cseries-cert (30 s each).
many = [make_cert(["*." + ZONE_HOST])[0] for _ in range(4)]
for why, prob in (("unreachable", None), ("rate limited", (429, "rateLimited")),
                  ("a server error", (503, "serverInternal"))):
    with tempfile.TemporaryDirectory() as tmp:
        paths, lego_dir, crt = setup_box(tmp, own, own_key, account_key, [b64(c) for c in many])
        ca = FakeAcme(account_key.public_key())
        calls = []

        def counting(method, url, body=None, headers=None, ca=ca, prob=prob):
            calls.append((method, url))
            if prob is not None and method == "POST":
                return ca.problem(prob[0], prob[1], "try later")
            return ca.send(method, url, body, headers)
        ca.down = prob is None
        rec = cc.revoke_earlier(paths, CFG, lego_dir, crt, send=counting, now=now)
        posts = [c for c in calls if c[0] == "POST"]
        check(len(calls) <= 3 and len(posts) <= 1,
              f"{why}: one attempt for the run, not one per certificate", str(calls))
        check([rec[sha(c)]["outcome"] for c in many] == ["failed"] * 4
              and all("not tried" in rec[sha(c)]["detail"] for c in many[1:]),
              f"{why}: every certificate stays failed, to be tried at the next run", str(rec))

with tempfile.TemporaryDirectory() as tmp:
    paths, lego_dir, crt = setup_box(tmp, own, own_key, account_key, [b64(c) for c in many])
    ca = FakeAcme(account_key.public_key())
    t = [0.0]

    def slow(method, url, body=None, headers=None):
        t[0] += cc.REVOKE_BUDGET_S / 2 + 1
        return ca.send(method, url, body, headers)
    rec = cc.revoke_earlier(paths, CFG, lego_dir, crt, send=slow, now=now, clock=lambda: t[0])
    outs = [rec[sha(c)]["outcome"] for c in many]
    check(outs[0] == "revoked" and outs[1:] == ["failed"] * 3
          and all("not tried" in rec[sha(c)]["detail"] for c in many[1:]),
          "a run stops asking once its time for revocations is spent", str(outs))
    check(len(ca.posts) == 1, "and sends nothing after", str(len(ca.posts)))

# ── 5. cseries-cert ─────────────────────────────────────────────────────────


def fake_lego(tmp, stage, rc):
    """A lego that copies `stage` (a lego folder) into its --path and exits rc."""
    path = os.path.join(tmp, "fake-lego")
    with open(path, "w") as f:
        f.write(f"#!{sys.executable}\n"
                "import shutil, sys\n"
                "a = sys.argv\n"
                f"if {rc} == 0:\n"
                f"    shutil.copytree({stage!r}, a[a.index('--path') + 1], dirs_exist_ok=True)\n"
                f"sys.exit({rc})\n")
    os.chmod(path, 0o755)
    return path


def run_job(tmp, rc, listed):
    """cseries-cert's main() on a box under tmp, its lego faked, the CA
    faked. (exit, CA)."""
    stage_root = os.path.join(tmp, "stage")
    _p, stage, _c = setup_box(stage_root, own, own_key, account_key, None)
    box = os.path.join(tmp, "box")
    paths = cc.Paths(box)
    cc.write_json(paths.cloud_json(), dict(CFG, machine_id=BASE["machine_id"]))
    cc.write_json(paths.acme_dns_json(), {ZONE_HOST: {}}, 0o600)
    cc.write_json(os.path.join(paths.etc, "acme-dns-api.json"), {"api_base": "https://acme-dns.example.test"})
    if listed is not None:
        cc.write_json(paths.earlier_certs(), {"certs": listed}, 0o600)
    ca = FakeAcme(account_key.public_key())
    saved = (cc.Paths, cc._urllib_send, cert_job.LEGO, cert_job.TLS_GROUP, cert_job.RELOAD)
    cc.Paths = lambda root="/": saved[0](box)
    cc._urllib_send = ca.send
    cert_job.LEGO, cert_job.TLS_GROUP, cert_job.RELOAD = fake_lego(tmp, stage, rc), None, None
    try:
        code = cert_job.main()
    finally:
        cc.Paths, cc._urllib_send, cert_job.LEGO, cert_job.TLS_GROUP, cert_job.RELOAD = saved
    return code, ca, paths


with tempfile.TemporaryDirectory() as tmp:
    code, ca, paths = run_job(tmp, 0, [b64(old1)])
    check(code == 0 and sha(old1) in ca.revoked, "cseries-cert revokes after lego succeeded")
    check(os.path.exists(os.path.join(paths.tls, "cert.pem")), "and installs its own certificate first")

with tempfile.TemporaryDirectory() as tmp:
    code, ca, paths = run_job(tmp, 1, [b64(old1)])
    check(code == 1 and not ca.posts, "a failed lego run revokes nothing")

with tempfile.TemporaryDirectory() as tmp:
    old_send = FakeAcme.send

    def broken(self, *a, **k):
        raise RuntimeError("something unexpected")
    FakeAcme.send = broken
    try:
        code, ca, paths = run_job(tmp, 0, [b64(old1)])
    finally:
        FakeAcme.send = old_send
    check(code == 0 and os.path.exists(os.path.join(paths.tls, "cert.pem")),
          "an unexpected error in the revocation pass never changes the job's exit")

with tempfile.TemporaryDirectory() as tmp:
    code, ca, paths = run_job(tmp, 0, None)
    check(code == 0 and not ca.posts and not os.path.exists(paths.revocations()),
          "a box with no list (and the door image) sends nothing")
    check(cc.revocation_report(paths) is None, "and bootstrap's result carries no revocations")

# ── 6. bootstrap's result ───────────────────────────────────────────────────

src = open(os.path.join(OVERLAY, "usr/local/sbin/cseries-cloud-bootstrap")).read()
i_cert, i_rep = src.find("cert, account = first_cert(paths, cfg)"), src.find("cc.revocation_report(paths)")
check(0 < i_cert < i_rep, "bootstrap reports revocations after its first certificate was asked for")

print("FAILED" if failed else "all passed")
sys.exit(failed)
