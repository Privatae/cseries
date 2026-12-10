#!/usr/bin/env python3
"""Gate: a backup that holds the Host's other volumes as folders of its apps
tree restores them into the volumes of a Host that has them separately
(server/host_restore._route_volume, unpack).

A platform pod mounts /app/workspace, /app/user-files and /app/secrets as
subPath app-state/<key> of the apps volume, so its backups carry them inside
the apps tree (apps/app-state/<key>/) and hold no files/<key>/. A Host made
from compose.yaml or a cloud machine reads those paths from volumes of their
own. Restored there as they were written, the person's workspace and files
would land in /var/lib/cseries/app-state/, beside volumes the kernel reads,
and the Host would come up with an empty workspace. Pinned here, with real
`age`, the real writer and unpacker, stand-ins for pg_dump/pg_restore/psql,
and temporary folders for the volumes:

  1. this Host's own such backup: each folder is staged in its own volume and
     put back there by the swap; the plan names the volumes; the apps tree
     holds none of them; a folder of app-state/ that is no volume here stays
     in the apps tree;
  2. a backup this Host cannot confirm it made: workspace and user-files are
     routed the same way, and the keys folder is left as it is
     (UNVERIFIED_ROOTS_KEPT), never staged anywhere, not even inside the apps
     tree;
  3. on a Host where the folders ARE the volumes (a platform pod), nothing is
     routed: they come back with the apps tree;
  4. a backup that holds the same file both ways is refused;
  5. a built backup cannot use the routing to write outside the volumes:
     "..", an empty part, a trailing "/" on a file, a hard link, and a member
     below a link are each refused as anywhere else in a backup, and a link
     in a routed volume that leads out of it is left out of an unverified one;
  6. a restore refused part way leaves the live volumes as they were, and the
     clean-up after it (_clear_staging) leaves nothing staged in them.

    python3 scripts/test_restore_volumes_in_apps_tree.py
"""
import asyncio
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from server import age_keys  # noqa: E402
from server import host_backup as hb  # noqa: E402
from server import host_restore as hr  # noqa: E402

FAILED = []


def check(label, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"  [{str(detail)[:600]}]"))
    if not cond:
        FAILED.append(label)


tmp = Path(tempfile.mkdtemp(prefix="hr-vol-in-apps-"))
if not os.path.isfile(hb.AGE):
    hb.AGE = shutil.which("age") or hb.AGE
ident, rec = age_keys.new_pair()

# ── stand-ins: pg_dump, pg_restore, psql ────────────────────────────────────
bin_dir = tmp / "bin"
bin_dir.mkdir()
DUMP = b"PGDMP" + os.urandom(500)
(tmp / "dump.bin").write_bytes(DUMP)
(bin_dir / "pg_dump").write_text(f'#!/bin/sh\nexec cat "{tmp / "dump.bin"}"\n')
(bin_dir / "pg_restore").write_text(
    '#!/bin/sh\nlast=""; list=""; world=""\n'
    'for a in "$@"; do last="$a"; [ "$a" = "-l" ] && list=1; [ "$a" = "--schema" ] && world=1; done\n'
    'if [ -n "$list" ]; then [ -z "$world" ] && echo "6001; 0 16800 TABLE DATA public t1 entity"; exit 0; fi\n'
    'cat >/dev/null 2>&1 || true\n')
(bin_dir / "psql").write_text('#!/bin/sh\ncase "$*" in *"relkind::text"*) echo "r t1";;\n'
                              '  *"rolname = \'host_restore\'"*) echo 1;; esac\nexit 0\n')
for b in bin_dir.iterdir():
    b.chmod(0o755)
os.environ["PATH"] = f"{bin_dir}:{os.environ['PATH']}"
hb.PG_DUMP = str(bin_dir / "pg_dump")
hr._build_own_schema = lambda: None
hr._reconcile_migration_ledger = lambda: None
hr._room = lambda path: hr.Room(1 << 40, 4096, 0, 0, 0)


def put(base: Path, rel: str, data):
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        p.write_bytes(data)
    else:
        p.write_text(data)
    return p


# ── the backup: a platform pod's apps tree, its volumes folders inside it ───
pod = tmp / "pod-apps"
put(pod, "app-state/workspace/proj/main.py", "print('then')\n")
put(pod, "app-state/workspace/proj/.git/config",
    '[core]\n\tbare = false\n[remote "origin"]\n\turl = https://git.example.org/me/proj.git\n')
put(pod, "app-state/workspace/proj/.git/HEAD", "ref: refs/heads/main\n")
(pod / "app-state/workspace/proj/.git/objects").mkdir()
(pod / "app-state/workspace/proj/.git/refs").mkdir()
put(pod, "app-state/user-files/letters/a.txt", "dear\n")
(pod / "app-state/user-files/letters/latest").symlink_to("a.txt")
put(pod, "app-state/secrets/oauth-state.key", b"\x01" * 32).chmod(0o600)
put(pod, "app-state/portal/sources.yaml", "sources: []\n")
put(pod, "notes/today.md", "a note\n")
hb.APPS_EXCLUDES = tuple(p.replace(hb.APPS_ROOT, str(pod)) for p in hb.APPS_EXCLUDES)
hb.LOCAL_DIR = pod / ".host-backups"
hb.WORKDIR = tmp / "work"
hb.DB_CHUNK = 300


class Collect:
    def __init__(self):
        self.buf = bytearray()

    def part(self, view):
        self.buf += bytes(view)


def backup(file_roots=None):
    """A backup as the pod writes it: its volumes are folders of the apps
    tree, so it holds no files/<key>/ (host_backup.plan_file_roots)."""
    c = Collect()
    hb.write_file(upload=c, recips=[rec], eid=7, stamp="20261209T000000Z", kind=hb.KIND_BACKUP,
                  dbname="hostmem", git_dir=None, apps_root=str(pod), file_roots=file_roots)
    return bytes(c.buf)


blob = backup()

# ── the Host restored onto: compose-style, each volume its own folder ───────
live = tmp / "live-apps"
live.mkdir()
vol = {k: tmp / "vol" / k for k in ("secrets", "home", "user-files", "workspace")}
for p in vol.values():
    p.mkdir(parents=True)
put(vol["secrets"], "oauth-state.key", b"\x02" * 32)
put(vol["workspace"], "made-here.txt", "this Host's own\n")
hb.FILE_ROOTS = [(k, str(p)) for k, p in vol.items()]
hr.LIVE = live
hr.RESTORE_DIR = live / ".host-restore"
hr.STAGED = hr.RESTORE_DIR / "apps"
hr.PREVIOUS = hr.RESTORE_DIR / "previous"
hr.PLAN = hr.RESTORE_DIR / "plan.json"
hr.MANIFEST = hr.RESTORE_DIR / "manifest"
hr.APP_DATA = hr.RESTORE_DIR / "app-data"


def clean():
    shutil.rmtree(hr.RESTORE_DIR, ignore_errors=True)
    for k, p in hb.FILE_ROOTS:
        shutil.rmtree(Path(p) / hb.ROOT_RESTORE_DIR, ignore_errors=True)
    hr.RESTORE_DIR.mkdir(parents=True)


def unpack(data, verified=True):
    clean()
    try:
        return hr.unpack(io.BytesIO(data), ident, hr.STAGED, trust_links=verified,
                         stage_app_data=False, roots=hr.restorable_roots(verified))
    except hr.RestoreError as e:
        return str(e)


def staged(key):
    return Path(dict(hb.FILE_ROOTS)[key]) / hb.ROOT_RESTORE_DIR / "staged"


print("== 1. this Host's own backup, its volumes held in the apps tree")
out = unpack(blob)
check("it unpacks", isinstance(out, dict), out)
keys = sorted(r["key"] for r in out["file_roots"]) if isinstance(out, dict) else None
check("the plan names the volumes the backup held in its apps tree", keys == ["secrets", "user-files", "workspace"],
      keys)
check("the workspace is staged in the workspace volume",
      (staged("workspace") / "proj/main.py").read_text() == "print('then')\n")
check("the person's files are staged in theirs, links as links",
      (staged("user-files") / "letters/a.txt").read_text() == "dear\n"
      and os.readlink(staged("user-files") / "letters/latest") == "a.txt")
check("the keys folder is staged in its own volume", (staged("secrets") / "oauth-state.key").read_bytes() == b"\x01" * 32)
check("none of them is staged inside the apps tree, where nothing reads it",
      not (hr.STAGED / "app-state/workspace").exists() and not (hr.STAGED / "app-state/user-files").exists()
      and not (hr.STAGED / "app-state/secrets").exists(), sorted(str(p) for p in hr.STAGED.rglob("*"))[:20])
check("a folder of app-state/ that is no volume here stays with the apps tree",
      (hr.STAGED / "app-state/portal/sources.yaml").read_text() == "sources: []\n"
      and (hr.STAGED / "notes/today.md").read_text() == "a note\n")
check("the home volume, which the backup does not hold, is not touched",
      not staged("home").exists() or not any(staged("home").iterdir()))

hr._write_manifest()
for r in out["file_roots"]:
    fr = hr.FileRoot(r["key"], Path(r["live"]))
    hr._write_manifest(fr.staged, fr.manifest)
hr._write_plan({"state": hr.STAGED_STATE, "taken_at": "2026-12-09T00:00:00+00:00", "file_roots": out["file_roots"]})
hr._databases = lambda: {"hostmem", "hostmem_restore"}
hr._rename_pair = lambda a, b: None
rc = hr.swap("hostmem")
check("the swap at boot succeeds", rc == 0, rc)
check("the workspace is back in the volume the kernel reads",
      (vol["workspace"] / "proj/main.py").read_text() == "print('then')\n"
      and not (vol["workspace"] / "made-here.txt").exists()
      and (vol["workspace"] / ".host-restore/previous/made-here.txt").exists())
check("so are the person's files and the keys",
      (vol["user-files"] / "letters/a.txt").read_text() == "dear\n"
      and (vol["secrets"] / "oauth-state.key").read_bytes() == b"\x01" * 32)
check("the apps tree holds no second copy", not (live / "app-state/workspace").exists()
      and (live / "app-state/portal/sources.yaml").exists())
hr._drop_plan()
# back to the Host as it was
for k, p in vol.items():
    shutil.rmtree(p)
    p.mkdir()
shutil.rmtree(live)
live.mkdir()
put(vol["secrets"], "oauth-state.key", b"\x02" * 32)

print("== 2. a backup this Host cannot confirm it made")
out = unpack(blob, verified=False)
keys = sorted(r["key"] for r in out["file_roots"]) if isinstance(out, dict) else out
check("workspace and user-files are routed to their volumes", keys == ["user-files", "workspace"], keys)
check("the keys folder is left as it is: staged neither in its volume nor in the apps tree",
      not (staged("secrets") / "oauth-state.key").exists() and not (hr.STAGED / "app-state/secrets").exists()
      and (vol["secrets"] / "oauth-state.key").read_bytes() == b"\x02" * 32)
check("the workspace's Git folders come back with their settings reset",
      isinstance(out, dict) and "git.example.org" not in (staged("workspace") / "proj/.git/config").read_text()
      and "files/workspace/proj/.git" in out["git_dirs_reset"], out if not isinstance(out, dict) else
      out.get("git_dirs_reset"))
clean()

print("== 3. a Host whose volumes are folders of its apps tree")
saved = list(hb.FILE_ROOTS)
saved_root = hb.APPS_ROOT
hb.APPS_ROOT = str(live)
for k in ("secrets", "user-files", "workspace"):
    (live / "app-state" / k).mkdir(parents=True, exist_ok=True)
hb.FILE_ROOTS = [(k, str(live / "app-state" / k) if k != "home" else p) for k, p in saved]
try:
    out = unpack(blob)
    keys = sorted(r["key"] for r in out["file_roots"]) if isinstance(out, dict) else out
    check("nothing is routed: the folders come back with the apps tree",
          keys == [] and (hr.STAGED / "app-state/workspace/proj/main.py").read_text() == "print('then')\n"
          and (hr.STAGED / "app-state/secrets/oauth-state.key").exists(), keys)
finally:
    hb.FILE_ROOTS = saved
    hb.APPS_ROOT = saved_root
    shutil.rmtree(live / "app-state", ignore_errors=True)
    clean()

print("== 4. the same file held both ways")
both = tmp / "both-workspace"
put(both, "proj/main.py", "print('other')\n")
out = unpack(backup(file_roots=[("workspace", str(both))]))
check("refused: the backup holds it twice", isinstance(out, str) and "twice" in out, out)
clean()


def built(members):
    """An encrypted backup file holding exactly `members`, in order: (name,
    kind, data or link target), kind one of file, dir, sym, hard. No
    manifest: each of these is refused while the file is read, before it."""
    from compression import zstd
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as t:
        for name, kind, data in members:
            ti = tarfile.TarInfo(name)
            ti.mode = 0o644
            if kind == "file":
                ti.size = len(data)
                t.addfile(ti, io.BytesIO(data))
                continue
            ti.type = {"dir": tarfile.DIRTYPE, "sym": tarfile.SYMTYPE, "hard": tarfile.LNKTYPE}[kind]
            ti.linkname = data or ""
            t.addfile(ti)
    return subprocess.run([hb.AGE, "-r", rec], input=zstd.compress(raw.getvalue()),
                          capture_output=True, check=True).stdout


def untouched():
    """The live volumes hold only what this Host put there."""
    return (sorted(p.name for p in vol["workspace"].iterdir() if p.name != hb.ROOT_RESTORE_DIR)
            == ["made-here.txt"]
            and not any(p.name != hb.ROOT_RESTORE_DIR for p in vol["user-files"].iterdir())
            and (vol["secrets"] / "oauth-state.key").read_bytes() == b"\x02" * 32
            and not (tmp / "outside").exists())


put(vol["workspace"], "made-here.txt", "this Host's own\n")
W = "apps/app-state/workspace"
print("== 5. a built backup cannot route its way out of the volumes")
for label, members, said in (
        ("a '..' below a routed volume", [(f"{W}/../../../outside", "file", b"x")], "unsafe path"),
        ("an empty part below a routed volume", [(f"{W}//outside", "file", b"x")], "unsafe path"),
        ("a file named with a trailing '/'", [(f"{W}/proj/", "file", b"x")], "unsafe path"),
        ("a hard link in a routed volume", [(f"{W}/h", "hard", "apps/notes/today.md")], "hard link"),
        ("a file below a link in a routed volume",
         [(f"{W}/proj", "sym", str(tmp)), (f"{W}/proj/outside", "file", b"x")], "below a file or a link"),
        ("a file below a link the backup holds under files/ for the same volume",
         [("files/workspace/proj", "sym", str(tmp)), (f"{W}/proj/outside", "file", b"x")],
         "below a file or a link")):
    for verified in (True, False):
        out = unpack(built(members), verified=verified)
        check(f"refused ({'own' if verified else 'unverified'}): {label}",
              isinstance(out, str) and said in out and untouched(), out)
clean()

pod2 = tmp / "pod2-apps"
shutil.copytree(pod, pod2, symlinks=True)
(pod2 / "app-state/user-files/up").symlink_to("../secrets/oauth-state.key")
(pod2 / "app-state/user-files/abs").symlink_to(str(vol["secrets"] / "oauth-state.key"))
c = Collect()
hb.write_file(upload=c, recips=[rec], eid=7, stamp="20261209T000000Z", kind=hb.KIND_BACKUP,
              dbname="hostmem", git_dir=None, apps_root=str(pod2), file_roots=None)
out = unpack(bytes(c.buf), verified=False)
check("unverified: a link in a routed volume that leads out of it is left out",
      isinstance(out, dict) and {"files/user-files/up", "files/user-files/abs"} <= set(out["links_refused"])
      and not os.path.lexists(staged("user-files") / "up") and not os.path.lexists(staged("user-files") / "abs")
      and os.readlink(staged("user-files") / "letters/latest") == "a.txt",
      out if not isinstance(out, dict) else out.get("links_refused"))
clean()

print("== 6. a restore refused part way")
out = unpack(built([(f"{W}/proj/main.py", "file", b"print('then')\n"),
                    ("apps/app-state/user-files/a.txt", "file", b"dear\n"),
                    (f"{W}/h", "hard", "apps/notes/today.md")]), verified=False)
check("refused at the hard link", isinstance(out, str) and "hard link" in out, out)
check("what it read so far sits only in the volumes' staging folders",
      (staged("workspace") / "proj/main.py").exists() and untouched())


class _Pool:
    async def execute(self, *_a, **_k):
        return None


asyncio.run(hr._clear_staging(_Pool()))
check("the clean-up after it leaves nothing staged in any volume, and the volumes as they were",
      all(not (Path(p) / hb.ROOT_RESTORE_DIR / "staged").exists() for _k, p in hb.FILE_ROOTS)
      and untouched())

shutil.rmtree(tmp, ignore_errors=True)
print()
if FAILED:
    print(f"FAIL: {len(FAILED)} check(s)")
    sys.exit(1)
print("PASS")
