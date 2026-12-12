#!/usr/bin/env python3
"""The Host's database has no network at all: the guest's unit runs it with
Network=none, as compose.yaml does with network_mode: none, and nothing the
Host or its tools run reaches it except through its unix socket.

PostgreSQL already listens on no address (listen_addresses = '' in
entrypoint-postgres.sh), so no client could reach it over TCP. What the
network still gave it was a way out: a process in that container could open
connections to the internet. With no network it cannot, and it needs none:
it is reached through the socket volume, and podman pulls its image itself.

  1. cseries-postgres.container, read with every drop-in the guest and the
     cloud overlay ship for it, ends with Network=none and publishes no port.
  2. compose.yaml's postgres service has network_mode: none and no ports.
  3. entrypoint-postgres.sh still writes listen_addresses = ''.
  4. Every PostgreSQL address in the code the Host and its tools run names a
     unix socket directory (host=/...), never a host name or an address; and
     every psql, pg_dump and pg_restore call that names a host names the
     socket.

Container-free: python3 scripts/test_guest_postgres_no_network.py
"""
import os
import re
import sys

ROOT = os.environ.get("APP_ROOT") or os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
UNIT = os.path.join(ROOT, "vm/wsl/rootfs/etc/containers/systemd/cseries-postgres.container")
DROPIN_DIRS = [os.path.join(ROOT, "vm/wsl/rootfs/etc/containers/systemd/cseries-postgres.container.d"),
               os.path.join(ROOT, "vm/cloud/overlay/etc/containers/systemd/cseries-postgres.container.d")]
COMPOSE = os.path.join(ROOT, "compose.yaml")
PG_ENTRY = os.path.join(ROOT, "entrypoint-postgres.sh")
# The code the Host, its database and its tools run, and the guest's.
RUNTIME = ["server", "brain", "cli", "system-apps", "sidecars", "vm", "entrypoint.sh",
           "entrypoint-postgres.sh", "compose.yaml", "compose.remote.yaml"]
SKIP_DIRS = {"node_modules", "test", "tests", "__pycache__", ".git"}
EXTS = (".py", ".sh", ".js", ".mjs", ".ts", ".yaml", ".yml", ".conf", ".container", ".in", ".toml")

failed = 0


def check(cond, what, detail=""):
    global failed
    if cond:
        print(f"OK    {what}")
    else:
        failed = 1
        print(f"FAIL  {what} {detail}")


def read(path):
    with open(path) as f:
        return f.read()


def unit_values(text, section, key):
    out, cur = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            cur = line[1:-1]
            continue
        k, _, v = line.partition("=")
        if cur == section and k.strip() == key:
            out.append(v.strip())
    return out


# 1. the guest's unit, with its drop-ins in name order, as Quadlet reads it
texts = [read(UNIT)]
for d in DROPIN_DIRS:
    if os.path.isdir(d):
        texts += [read(os.path.join(d, fn)) for fn in sorted(os.listdir(d)) if fn.endswith(".conf")]
networks = [v for t in texts for v in unit_values(t, "Container", "Network")]
check(networks[-1:] == ["none"], "the guest runs the database with Network=none", networks)
ports = [v for t in texts for v in unit_values(t, "Container", "PublishPort")]
check(not ports, "the guest publishes no port of the database", ports)

# 2. compose.yaml, which the guest's unit follows
compose = read(COMPOSE)
svc = re.search(r"^  postgres:\n((?:    .*\n|\s*\n)+)", compose, re.M)
body = svc.group(1) if svc else ""
check(re.search(r"^    network_mode: (\"none\"|'none'|none)\s*$", body, re.M) is not None,
      "compose.yaml runs the database with network_mode: none", body[:300])
check(not re.search(r"^    (ports|networks):", body, re.M),
      "compose.yaml gives the database no ports and no networks")

# 3. the server listens on no address
check(re.search(r"^listen_addresses = ''$", read(PG_ENTRY), re.M) is not None,
      "PostgreSQL listens on no address (listen_addresses = '')")

# 4. every client names the socket
URL = re.compile(r"postgres(?:ql)?://[^\s\"'`]*")
PG_TOOL = re.compile(r"\b(psql|pg_dump|pg_dumpall|pg_restore|pg_isready|createdb)\b")
# The value after -h or --host, in a shell line or a Python argv list.
HOST_ARG = re.compile(r"""(?:^|[\s\[,(])["']?(?:-h|--host)["']?(?:=|,\s*|\s+)["']?([^\s"',\])]+)""")


def files(top):
    base = os.path.join(ROOT, top)
    if os.path.isfile(base):
        yield base
        return
    for dp, dns, fns in os.walk(base):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            if fn.endswith(EXTS):
                yield os.path.join(dp, fn)


urls, hosts = [], []
for top in RUNTIME:
    for p in files(top):
        try:
            text = read(p)
        except (OSError, UnicodeDecodeError):
            continue
        rel = os.path.relpath(p, ROOT)
        for n, line in enumerate(text.splitlines(), 1):
            for m in URL.finditer(line):
                urls.append((f"{rel}:{n}", m.group(0)))
            if PG_TOOL.search(line):
                for m in HOST_ARG.finditer(line):
                    hosts.append((f"{rel}:{n}", m.group(1)))


def socket_url(u):
    # postgresql://user@/db?host=/a/dir or ?host=$PG_SOCKET: no host before
    # the path, and the host parameter a directory or the socket's variable.
    m = re.match(r"postgres(?:ql)?://([^/@]*@)?([^/?]*)", u)
    q = re.search(r"[?&]host=([^&]+)", u)
    return bool(m) and m.group(2) == "" and bool(q) and re.match(r"(/|\$\{?PG_SOCK)", q.group(1)) is not None


# Placeholders in comments that explain redaction, not connections.
EXAMPLE = {"postgresql://user:pass@host/db", "postgresql://u:p@h/db"}
bad = [(where, u) for where, u in urls if u not in EXAMPLE and not socket_url(u)]
check(urls and not bad, f"every PostgreSQL address the Host's code names is its unix socket ({len(urls)} found)", bad)
# A socket directory: a path, or a variable or constant holding one.
SOCKET_ARG = re.compile(r"(/|\$\{?_?sock\b|\$\{?PG_(BOOTSTRAP_)?SOCKET\b|(hb\.)?PG_SOCKET$|sock$)")
bad_h = [(where, h) for where, h in hosts if not SOCKET_ARG.match(h)]
check(not bad_h, f"every psql, pg_dump and pg_restore that names a host names the socket ({len(hosts)} found)", bad_h)

sys.exit(failed)
