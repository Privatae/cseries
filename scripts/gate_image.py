"""The database image the real-Postgres gates share, built once per content.

Three gates (test_restore_carry_real_schema.py, test_saved_request_sql_real_db.py,
test_throwaway_server_reap.py) run a throwaway Postgres from
`cseries-postgres-carry:<hash of the files the Dockerfile copies>` and build it
from this tree when the tag is not there. CI jobs share one Docker daemon, so
two jobs on the same content both find the tag missing and both build; the one
that finishes second fails at the tag with

    failed to solve: image "docker.io/library/cseries-postgres-carry:<hash>": already exists

although the image it wanted is there. The tag is the hash of the build's
inputs, so an image that appeared under it while this build ran IS this image.
`ensure_image` takes that: a failed build is a failure only when the tag is
still absent afterwards.

    import gate_image
    ok, how = gate_image.ensure_image(tag, ROOT, FILES)
    if not ok:
        print(f"FAIL: the database image did not build: {how}")
"""
import shutil
import subprocess
import tempfile
from pathlib import Path

# What `how` says on success; tests and gates print it.
PRESENT = "already there"
BUILT = "built from this tree"
BUILT_BESIDE = "built from this tree by a run beside this one"


def _docker(*args, **kw):
    return subprocess.run(["docker", *args], capture_output=True, text=True, **kw)


def have_image(tag: str, docker=_docker) -> bool:
    return docker("image", "inspect", tag).returncode == 0


def ensure_image(tag: str, root: Path, files, dockerfile: str = "Dockerfile.postgres",
                 prefix: str = "gate-pgctx-", docker=_docker) -> tuple[bool, str]:
    """(True, how) when `tag` exists afterwards; (False, why) when it does not.

    `files` are the paths under `root` the Dockerfile copies, and are all that
    the build context holds. `docker` is the runner: called as docker(*args),
    returning an object with returncode, stdout and stderr (a test passes a
    fake)."""
    if have_image(tag, docker):
        return True, PRESENT
    ctx = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        for f in files:
            shutil.copy(Path(root) / f, ctx / f)
        b = docker("build", "-q", "-f", str(ctx / dockerfile), "-t", tag, str(ctx))
    finally:
        shutil.rmtree(ctx, ignore_errors=True)
    if b.returncode == 0:
        return True, BUILT
    # A concurrent run that tagged the same content first makes this build's
    # tag step fail. The build's inputs name the tag, so what is there is this
    # image; anything else (no tag afterwards) is a real failure.
    if have_image(tag, docker):
        return True, BUILT_BESIDE
    return False, (b.stderr or b.stdout or "").strip()[-400:]
