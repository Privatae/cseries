#!/usr/bin/env python3
"""No image ships the stdlib's old pip wheel, and the release scan looks inside wheels.

Every python image pins pip by hash, because the base image's pip vendors a
certifi whose CA bundle trusts a root with compromised intermediates. The
stdlib keeps a second copy of that pip, as the wheel `python -m venv` seeds
each new venv from (ensurepip/_bundled), and the upgrade leaves it: a venv
made in the image got the old pip and its CA bundle. trivy's image scan reads
installed packages and never opens a wheel, so the release gate passed it.

  1. Every Dockerfile whose shipped (last) stage is a python image either
     removes ensurepip/_bundled, or swaps the bundled wheel for the
     hash-checked one it installs and checks ensurepip.version() is that
     pinned version. The other Pythons an image ships are held to the same
     rule: the door removes Alpine python3's wheel and fails on any wheel
     left, and the creative image moves Blender's pip and its bundled wheel
     to the pinned version and checks both. Reads the Dockerfiles only.
  2. .github/scripts/release.py bundled-wheels, run on OCI layouts built
     here: it lists each wheel left in the image's final filesystem with the
     packages it vendors (and every loose vendor.txt), honours whiteouts and
     opaque directories, so a wheel a later layer removed is not listed.
  3. Both release scan steps run bundled-wheels on the archive they scan and
     hold its output to the same trivy severity gate.

Container-free, no network: APP_ROOT=<repo> python3 scripts/test_image_bundled_pip.py
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(os.environ.get("APP_ROOT") or Path(__file__).resolve().parents[1])
RELEASE_PY = ROOT / ".github" / "scripts" / "release.py"
RELEASE_YML = ROOT / ".github" / "workflows" / "release.yml"

failures: list[str] = []


def check(ok: bool, what: str) -> None:
    print(("PASS " if ok else "FAIL ") + what)
    if not ok:
        failures.append(what)


# ── 1. Dockerfiles ───────────────────────────────────────────────────────────

FROM_RE = re.compile(r"^FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", re.I | re.M)
PIN_RE = re.compile(r"pip==([0-9][^\s']*)\s+--hash=sha256:[0-9a-f]{64}")


def stages(text: str) -> list[tuple[str, str | None, str]]:
    """(image, alias, body) per stage, continuation lines joined."""
    joined = re.sub(r"\\\n", " ", text)
    marks = list(FROM_RE.finditer(joined))
    out = []
    for n, m in enumerate(marks):
        end = marks[n + 1].start() if n + 1 < len(marks) else len(joined)
        out.append((m.group(1), m.group(2), joined[m.end():end]))
    return out


def shipped_python_stage(text: str) -> str | None:
    """The body of the last stage when its base resolves to a python image."""
    st = stages(text)
    if not st:
        return None
    by_alias = {a.lower(): (img, body) for img, a, body in st if a}
    img, _, body = st[-1]
    bodies = [body]
    while img.lower() in by_alias:
        img, parent = by_alias[img.lower()]
        bodies.append(parent)
    if not re.match(r"^(docker\.io/)?(library/)?python:", img):
        return None
    return "\n".join(reversed(bodies))


def bundled_pip_problem(body: str) -> str | None:
    """None when the stage removes or replaces the bundled pip wheel."""
    if re.search(r"rm -rf /usr/local/lib/python3\.\d+/ensurepip/_bundled\b", body):
        return None
    pins = PIN_RE.findall(body)
    if not pins:
        return "pins no pip by hash and keeps ensurepip/_bundled"
    want = pins[-1]
    if "ensurepip._PIP_VERSION" not in body or f'json.dumps("{want}")' not in body:
        return f"keeps the base image's ensurepip/_bundled pip wheel (pins pip {want})"
    if f"print(ensurepip.version())')\" = {want}" not in body:
        return f"swaps the bundled wheel but never checks ensurepip.version() is {want}"
    return None


def dockerfiles() -> list[Path]:
    try:
        names = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True,
                               text=True, check=True).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        names = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if p.is_file()]
    return sorted(ROOT / n for n in names
                  if re.match(r"^Dockerfile(\..+)?$", Path(n).name) and "node_modules" not in n)


def section_dockerfiles() -> None:
    old = """FROM python:3.14-slim-bookworm@sha256:""" + "0" * 64 + """
RUN printf '%s\\n' 'pip==26.2.2 --hash=sha256:""" + "a" * 64 + """' > /tmp/pip.txt \\
 && python -m pip install --no-cache-dir --require-hashes -r /tmp/pip.txt \\
 && rm /tmp/pip.txt
"""
    check(bundled_pip_problem(shipped_python_stage(old) or "") is not None,
          "self-test: an upgrade that leaves ensurepip/_bundled is refused")
    staged = "FROM python:3.14-slim AS base\nRUN true\nFROM base\nRUN rm -rf /usr/local/lib/python3.14/ensurepip/_bundled\n"
    check(bundled_pip_problem(shipped_python_stage(staged) or "x") is None,
          "self-test: a last stage built FROM a python stage alias is followed")
    seen = 0
    for path in dockerfiles():
        body = shipped_python_stage(path.read_text(encoding="utf-8", errors="replace"))
        if body is None:
            continue
        seen += 1
        why = bundled_pip_problem(body)
        check(why is None, f"{path.relative_to(ROOT)}: " + (why or "no old bundled pip wheel"))
    check(seen >= 10, f"found the python images ({seen} Dockerfiles ship a python stage)")
    section_other_pythons()


def section_other_pythons() -> None:
    """The Pythons an image ships that are not its python base: the same rule.

    The door's Alpine python3 and Blender's own Python each keep an
    ensurepip/_bundled pip wheel, and Blender's also an installed pip; the
    check above only reads stages built on a python image."""
    door = re.sub(r"\\\n", " ", (ROOT / "sidecars/remote-door/Dockerfile").read_text(encoding="utf-8"))
    check(bool(re.search(r"rm -rf /usr/lib/python3\.\*/ensurepip/_bundled\s*&&", door)),
          "sidecars/remote-door/Dockerfile: Alpine python3's ensurepip/_bundled is removed")
    check("test -z \"$(find / -xdev -name '*.whl' -print -quit)\"" in door,
          "sidecars/remote-door/Dockerfile: the build fails if any wheel is left")
    st = stages((ROOT / "sidecars/app-runtime-creative/Dockerfile").read_text(encoding="utf-8"))
    body = next((b for _, a, b in st if (a or "").lower() == "programs"), "")
    pins = PIN_RE.findall(body)
    want = pins[-1] if pins else "?"
    blender = re.search(r'py=\$\(echo /opt/blender/\*/python/bin/python3\.\*\[0-9\]\).*?(?=\nRUN |\Z)',
                        body, re.S)
    run = blender.group(0) if blender else ""
    check(bool(run) and f"pip=={want} --hash=sha256:" in run and "--require-hashes" in run,
          f"app-runtime-creative: Blender's pip is pinned by hash to {want}")
    check('"$py" -I -m pip install' in run and "--no-index" in run,
          "app-runtime-creative: Blender's own interpreter installs the checked wheel, offline")
    check("ensurepip._PIP_VERSION" in run and f'json.dumps("{want}")' in run
          and f"print(ensurepip.version())')\" = {want}" in run,
          f"app-runtime-creative: Blender's bundled wheel is swapped and checked to be {want}")
    check(f"print(pip.__version__)')\" = {want}" in run,
          f"app-runtime-creative: Blender's installed pip is checked to be {want}")


# ── 2. release.py bundled-wheels ─────────────────────────────────────────────

def wheel(vendored: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("pip/_vendor/vendor.txt", f"# pins\nrequests==2.34.2\n{vendored}  # CA bundle\n")
        z.writestr("pip/__init__.py", "")
    return buf.getvalue()


def layer(files: dict[str, bytes]) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(raw.getvalue(), mtime=0)


def layout(dirpath: Path, layers: list[bytes]) -> None:
    blobs = dirpath / "blobs" / "sha256"
    blobs.mkdir(parents=True)

    def put(data: bytes) -> str:
        h = hashlib.sha256(data).hexdigest()
        (blobs / h).write_bytes(data)
        return "sha256:" + h

    diff_ids = ["sha256:" + hashlib.sha256(gzip.decompress(l)).hexdigest() for l in layers]
    config = json.dumps({"os": "linux", "architecture": "amd64",
                         "rootfs": {"type": "layers", "diff_ids": diff_ids}}).encode()
    manifest = json.dumps({
        "schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "config": {"mediaType": "application/vnd.oci.image.config.v1+json",
                   "digest": put(config), "size": len(config)},
        "layers": [{"mediaType": "application/vnd.oci.image.layer.v1.tar+gzip",
                    "digest": put(l), "size": len(l)} for l in layers]}).encode()
    (dirpath / "index.json").write_text(json.dumps({"schemaVersion": 2, "manifests": [
        {"mediaType": "application/vnd.oci.image.manifest.v1+json",
         "digest": put(manifest), "size": len(manifest)}]}))


def listed(dirpath: Path) -> str:
    out = dirpath / "out"
    r = subprocess.run([sys.executable, str(RELEASE_PY), "bundled-wheels", str(dirpath), "amd64", str(out)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return "EXIT %d %s" % (r.returncode, r.stderr.strip())
    return "".join(p.read_text() for p in sorted(out.glob("*/requirements.txt")))


def section_release_py() -> None:
    bundled = "usr/local/lib/python3.14/ensurepip/_bundled/"
    site = "usr/local/lib/python3.14/site-packages/pip/_vendor/vendor.txt"
    base = layer({
        "./" + bundled + "pip-26.2.1-py3-none-any.whl": wheel("certifi==2026.6.17"),
        site: b"certifi==2026.6.17\n",
        "opt/old/tool-1.0-py3-none-any.whl": wheel("idna==3.1"),
    })
    fixed = layer({
        bundled + ".wh.pip-26.2.1-py3-none-any.whl": b"",
        bundled + "pip-26.2.2-py3-none-any.whl": wheel("certifi==2026.10.19"),
        site: b"certifi==2026.10.19\n",
        "opt/old/tool-2.0-py3-none-any.whl": wheel("idna==3.9"),
        "opt/old/.wh..wh..opq": b"",
    })
    with tempfile.TemporaryDirectory() as tmp:
        one, two = Path(tmp, "one"), Path(tmp, "two")
        layout(one, [base])
        layout(two, [base, fixed])
        a, b = listed(one), listed(two)
    check(a.count("certifi==2026.6.17") == 2 and "pip==26.2.1" in a,
          "the old pip wheel's vendored certifi and the loose vendor.txt are both listed")
    check("tool==1.0" in a and "idna==3.1" in a, "any other wheel is listed with what it vendors")
    check("# /" + bundled + "pip-26.2.1-py3-none-any.whl" in a, "each list names the file it came from")
    check("2026.6.17" not in b and "pip==26.2.1" not in b,
          "a wheel and a vendor.txt a later layer replaced or whited out are not listed")
    check("pip==26.2.2" in b and b.count("certifi==2026.10.19") == 2, "what the last layer holds is listed")
    check("tool==1.0" not in b, "an opaque directory hides what the layers below kept in it")
    check("tool==2.0" in b and "idna==3.9" in b,
          "an opaque directory keeps what its own layer adds, listed before the marker or after")
    check("requests==2.34.2" in b and "# pins" not in b.replace("# /", ""),
          "vendor.txt comments are dropped, pins kept")


# ── 3. release.yml ───────────────────────────────────────────────────────────

def section_workflow() -> None:
    import yaml
    wf = yaml.safe_load(RELEASE_YML.read_text(encoding="utf-8"))
    scans = [(job, st.get("run") or "") for job, spec in (wf.get("jobs") or {}).items()
             for st in spec.get("steps") or [] if st.get("name") == "Scan for secrets and vulnerabilities"]
    check(len(scans) >= 2, f"the workflow has its image scan steps ({len(scans)})")
    for job, run in scans:
        flat = re.sub(r"[ \t]*\\\n\s*", " ", run)
        m = re.search(r'release\.py bundled-wheels "\$RUNNER_TEMP/oci/[^"]+" "\$ARCH" "([^"]+)"', flat)
        check(bool(m), f"{job}: the scan lists what the image keeps inside its wheels")
        if m:
            check(bool(re.search(r'trivy fs --skip-db-update --scanners vuln --severity "\$VULN_FAIL_SEVERITY"'
                                 r' --ignore-unfixed --exit-code 1 "' + re.escape(m.group(1)) + '"', flat)),
                  f"{job}: that list is held to the release's failing severity")


def main() -> int:
    section_dockerfiles()
    section_release_py()
    section_workflow()
    if failures:
        print(f"\nFAIL image_bundled_pip: {len(failures)} check(s)")
        return 1
    print("\nPASS image_bundled_pip")
    return 0


if __name__ == "__main__":
    sys.exit(main())
