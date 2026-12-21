#!/usr/bin/env python3
"""Gate: the shared database image is built once per content, also when two
runs build it at once.

The real-Postgres gates run a throwaway database from
`cseries-postgres-carry:<content hash>` and build it when the tag is missing
(scripts/gate_image.py). CI jobs share one Docker daemon: two jobs on the same
content both find the tag missing, both build, and the one that tags second is
told

    failed to solve: image "docker.io/library/cseries-postgres-carry:<hash>": already exists

(seen twice on CI; one job lost its pull request's place in the merge queue).
The image that other build tagged is the one this build wanted, since the tag
is the hash of the build's inputs.

What this checks:
  A. the helper over a stand-in docker: a tag that is there is used without a
     build; a build that works tags it and leaves no build context behind; a
     build refused because another run tagged the same name first is a pass;
     a build that fails with no tag afterwards is a failure that says why.
  B. the race itself, over a stand-in daemon that fails the second tag the way
     Docker does: four runs at once all pass through the helper, and the
     pre-fix logic (build, fail on any error) loses at least one of them, so
     the stand-in is a faithful model of the failure.
  C. the three gates that build this image call the helper and no longer carry
     their own `docker build`.
  D. against a real Docker (when one answers): six runs of the helper at once
     on a tiny image all pass and leave one tag. GATE_IMAGE_RACE_BASE=<image
     that has a shell> makes the build slow enough to collide (a RUN step that
     sleeps), which is the measured reproduction: plain `docker build` of the
     same tag from four processes at once fails one of them with "already
     exists" on this daemon's containerd image store.

    python3 scripts/test_gate_image.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import types
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import gate_image  # noqa: E402

FAILED = []


def check(label, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"  [{str(detail)[:400]}]"))
    if not cond:
        FAILED.append(label)


def done(rc, out="", err=""):
    return types.SimpleNamespace(returncode=rc, stdout=out, stderr=err)


class FakeDaemon:
    """The part of docker the helper uses. A build takes `build_time` on the
    barrier (so runs overlap), then tags like Docker's containerd store does:
    the second to tag a name is refused."""

    def __init__(self, tags=(), build_ok=True, parties=1):
        self.tags = set(tags)
        self.lock = threading.Lock()
        self.builds = []
        self.build_ok = build_ok
        self.barrier = threading.Barrier(parties) if parties > 1 else None

    def __call__(self, *args, **kw):
        if args[:2] == ("image", "inspect"):
            with self.lock:
                return done(0 if args[2] in self.tags else 1)
        if args[0] == "build":
            tag = args[args.index("-t") + 1]
            ctx = Path(args[-1])
            dockerfile = Path(args[args.index("-f") + 1])
            with self.lock:
                self.builds.append((tag, sorted(p.name for p in ctx.iterdir()), dockerfile.is_file(), ctx))
            if not self.build_ok:
                return done(1, "", "ERROR: failed to build: the base image is not found")
            if self.barrier:
                self.barrier.wait(timeout=10)
            with self.lock:
                if tag in self.tags:
                    return done(1, "", f'ERROR: failed to build: failed to solve: image "docker.io/library/{tag}": already exists')
                self.tags.add(tag)
            return done(0, "sha256:abc\n")
        return done(2, "", f"unexpected docker call {args}")


def legacy_ensure(tag, root, files, docker):
    """What each gate did before: inspect, build, fail on any build error."""
    if docker("image", "inspect", tag).returncode == 0:
        return True, "present"
    ctx = Path(tempfile.mkdtemp(prefix="legacy-pgctx-"))
    try:
        for f in files:
            shutil.copy(Path(root) / f, ctx / f)
        b = docker("build", "-q", "-f", str(ctx / "Dockerfile.postgres"), "-t", tag, str(ctx))
    finally:
        shutil.rmtree(ctx, ignore_errors=True)
    return (b.returncode == 0), (b.stderr or "")


def run_together(n, fn):
    out = [None] * n

    def one(i):
        try:
            out[i] = fn()
        except Exception as e:     # a thread's failure must show, not vanish
            out[i] = ("raised", repr(e))
    ts = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=60)
    return out


with tempfile.TemporaryDirectory(prefix="gate-image-src-") as src:
    srcdir = Path(src)
    FILES = ("Dockerfile.postgres", "entrypoint-postgres.sh", "LICENSE")
    for f in FILES:
        (srcdir / f).write_text(f"{f}\n")
    TAG = "cseries-postgres-carry:abc123def456"

    # ── A. the helper over a stand-in docker ──────────────────────────────
    d = FakeDaemon(tags={TAG})
    r = gate_image.ensure_image(TAG, srcdir, FILES, docker=d)
    check("A1 a tag that is there is used and nothing is built", r == (True, gate_image.PRESENT) and d.builds == [], (r, d.builds))

    d = FakeDaemon()
    r = gate_image.ensure_image(TAG, srcdir, FILES, docker=d)
    check("A2 a missing tag is built from a context of just the files, and is there after",
          r == (True, gate_image.BUILT) and TAG in d.tags and len(d.builds) == 1
          and d.builds[0][1] == sorted(FILES) and d.builds[0][2], (r, d.builds))
    check("A3 the build context is removed once the build is over", not d.builds[0][3].exists(), d.builds[0][3])

    d = FakeDaemon()
    orig = d.__call__

    def tagged_by_another_run(*args, **kw):
        if args[0] == "build":                   # the other run finishes first
            d.tags.add(TAG)
        return orig(*args, **kw)
    r = gate_image.ensure_image(TAG, srcdir, FILES, docker=tagged_by_another_run)
    check("A4 a build refused because another run tagged the same name is a pass",
          r == (True, gate_image.BUILT_BESIDE), r)

    d = FakeDaemon(build_ok=False)
    r = gate_image.ensure_image(TAG, srcdir, FILES, docker=d)
    check("A5 a build that fails with no tag afterwards is a failure that says why",
          r[0] is False and "base image is not found" in r[1], r)
    check("A6 ...and leaves no build context", not d.builds[0][3].exists())

    # ── B. the race ───────────────────────────────────────────────────────
    N = 4
    d = FakeDaemon(parties=N)
    got = run_together(N, lambda: gate_image.ensure_image(TAG, srcdir, FILES, docker=d))
    hows = sorted(h for ok, h in got if ok)
    check(f"B1 {N} runs building one tag at once all pass through the helper",
          all(ok for ok, _ in got) and TAG in d.tags and len(d.builds) == N,
          (got, len(d.builds)))
    check("B2 exactly one of them built it; the rest took the image that run made",
          hows.count(gate_image.BUILT) == 1 and hows.count(gate_image.BUILT_BESIDE) == N - 1, hows)
    d = FakeDaemon(parties=N)
    got = run_together(N, lambda: legacy_ensure(TAG, srcdir, FILES, d))
    lost = [g for g in got if not g[0]]
    check("B3 the logic before the fix loses all but one of them (the stand-in fails the way Docker does)",
          len(lost) == N - 1 and all("already exists" in g[1] for g in lost), got)

# ── C. the gates that build this image use the helper ──────────────────────
for name in ("test_restore_carry_real_schema.py", "test_saved_request_sql_real_db.py",
             "test_throwaway_server_reap.py"):
    text = (ROOT / "scripts" / name).read_text()
    check(f"C {name} builds the image through gate_image.ensure_image, with no docker build of its own",
          "gate_image.ensure_image(" in text and not re.search(r'"build",\s*"-q"', text))

# ── D. a real Docker ───────────────────────────────────────────────────────
if shutil.which("docker") and subprocess.run(["docker", "version"], capture_output=True).returncode == 0:
    base = os.environ.get("GATE_IMAGE_RACE_BASE", "")
    tag = f"gate-image-test:{uuid.uuid4().hex[:12]}"
    with tempfile.TemporaryDirectory(prefix="gate-image-live-") as live:
        livedir = Path(live)
        (livedir / "payload").write_text(uuid.uuid4().hex)
        if base:
            (livedir / "Dockerfile.postgres").write_text(
                f"FROM {base}\nCOPY payload /tmp/payload\nRUN sleep 3 && echo done > /tmp/done\n")
        else:
            (livedir / "Dockerfile.postgres").write_text("FROM scratch\nCOPY payload /payload\n")
        try:
            got = run_together(6, lambda: gate_image.ensure_image(tag, livedir, ("Dockerfile.postgres", "payload")))
            check("D1 six runs of the helper at once on a real Docker all pass",
                  all(g[0] is True for g in got), got)
            check("D2 ...and the tag is there once", subprocess.run(
                ["docker", "images", "-q", tag], capture_output=True, text=True).stdout.split().__len__() == 1)
            subprocess.run(["docker", "image", "rm", tag], capture_output=True)
            if base:
                ctxd = livedir / "ctx"
                ctxd.mkdir()
                for f in ("Dockerfile.postgres", "payload"):
                    shutil.copy(livedir / f, ctxd / f)
                procs = [subprocess.Popen(["docker", "build", "-q", "-f", str(ctxd / "Dockerfile.postgres"),
                                           "-t", tag, str(ctxd)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          text=True) for _ in range(4)]
                errs = [p.communicate()[1] for p in procs]
                refused = sum("already exists" in e for e in errs)
                print(f"  info plain `docker build` of one tag from 4 processes at once: {refused} refused with 'already exists'")
        finally:
            subprocess.run(["docker", "image", "rm", tag], capture_output=True)
else:
    print("  skip D: docker is not reachable here (A-C ran)")

if FAILED:
    print(f"\n{len(FAILED)} FAILED")
    sys.exit(1)
print("\nPASS gate_image")
