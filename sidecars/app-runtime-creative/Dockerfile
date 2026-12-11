# cseries-app-runtime-creative — the second process-app TOOLCHAIN image: the
# python toolchain (sidecars/app-runtime-python/Dockerfile) plus the creative
# programs a Host operates headless.
#
# WHY THIS EXISTS. Hosts get Blender and the ArtCraft apps (PhotoCraft,
# FilmCraft) for detailed UI and wallpaper work, in this shape: ONE
# platform-built image that carries the programs, pinned
# by sha256 here, so a store app stays a small python recipe that declares
# `runtime.image: creative` (the store distributes recipes, not
# executables). It is also the only shape that fits Blender: it is
# 1.2 GB unpacked, and a store bundle is capped at 200 MB unpacked
# (server/routes/applications.py _BUNDLE_UNPACKED_MAX). The rest of the
# ArtCraft set is included too, so a person can make everything they need.
#
# What it adds to the python toolchain, all measured in a container
# with no network, no GPU, uid 1000, read-only root:
#   blender     5.2.2 (download.blender.org, GPL-2.0-or-later). Needs the
#               X11/GL libraries below even with -b (ldd: libX11, libXrender,
#               libXfixes, libXi, libxkbcommon, libSM, libICE, libXext,
#               libGL); Mesa gives EEVEE a software OpenGL. Cycles CPU
#               rendered a 1920x1080 glass-and-metal scene at 64 samples in
#               150 s on 2 CPUs, 309 s on 1.
#   the ArtCraft programs, one per line of crafts.txt (github.com/storytold,
#               MIT or Apache-2.0; their bundled fonts are SIL OFL, and each
#               program's licence and font notices are kept in
#               /opt/craft/<name>/doc). Each `<name>-cli mcp` serves the
#               program's own MCP tools on stdio, and each links only libc,
#               libm and libgcc_s.
# Only the headless command-line programs are copied, never the desktop GUIs:
# a process app is reached over HTTP and has no display.
#
# CONTRACT. Identical to the python image's, because the operator renders the
# same three containers from whichever family the manifest names
# (the operator's APP_RUNTIME_IMAGES): python3 at
# /opt/app-runtime/{fetch,run,egress}.py, bash, curl, uid 1000, workdir
# /app-src, no ENTRYPOINT. The egress wall runs from THIS image for a creative
# app, so egress.py must be the same file the python image ships: build both
# images from the same cseries commit. scripts/test_app_runtime_creative_image.py
# holds the two Dockerfiles to the same base and the same runtime files.
#
# BUMPING a program: change its version (Blender: URL) and sha256 together
# (the checksum is the publisher's own: blender-<v>.sha256 on
# download.blender.org, the release asset digest on GitHub), rebuild, and
# re-run the proof in the ship runbook. A new Blender sha256 is a new name in
# the third-party cache, so the first release after a bump fetches it from
# blender.org and fills the cache for the ones after it.

# ── Fetch and verify the programs (this stage is thrown away) ─────────────
FROM python:3.14-slim-bookworm@sha256:5127143f679a1bcf59e6b9ea1a95e6cef8b8d0905bf1ca459a7f0141398ddc4f AS programs
# The base image's pip 26.2.1 vendors certifi 2026.6.17, whose emSign roots
# have compromised intermediate keys (GHSA-6q48-6c7w-9gw2, CRITICAL). pip
# 26.2.2 vendors the fixed 2026.10.19.
RUN printf '%s\n' 'pip==26.2.2 --hash=sha256:fd7f4dfa8190e014013b9f08f3e973f4e4c26ffd179a204895533a7254813a70' > /tmp/pip.txt \
 && python -m pip install --no-cache-dir --require-hashes -r /tmp/pip.txt \
 && rm /tmp/pip.txt

ARG BLENDER_URL=https://download.blender.org/release/Blender5.2/blender-5.2.2-linux-x64.tar.xz
ARG BLENDER_SHA256=84098912789dc450e95697c4184fb8a90acbe5111c2ba4aede3fecb57806a168
# Where Blender is fetched from, in order: the copy on this repository's
# third-party-cache release (named <sha256>-<archive name>; the release
# workflow puts it there after it fetches the archive from blender.org), then
# download.blender.org, then mirror.blender.org (Blender's own mirror
# redirector, the link blender.org's download page gives, at the same path).
# On the v0.1.16 release download.blender.org answered 403 to GitHub's runner.
# Every source is held to BLENDER_SHA256 (fetch-pinned.sh), so the cache can
# never change what ships, and a build with no GitHub access falls through to
# blender.org. An empty THIRD_PARTY_CACHE leaves the cache out.
ARG THIRD_PARTY_CACHE=https://github.com/Privatae/cseries/releases/download/third-party-cache

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates xz-utils \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /dl
COPY sidecars/app-runtime-creative/crafts.txt /dl/crafts.txt
COPY sidecars/app-runtime-creative/fetch-pinned.sh /dl/fetch-pinned.sh
# The archive is checked again here, after fetch-pinned.sh, so the pin is
# enforced by this file whatever the script does.
RUN set -eu \
 && sh /dl/fetch-pinned.sh blender.tar.xz "$BLENDER_SHA256" \
      "${THIRD_PARTY_CACHE:+$THIRD_PARTY_CACHE/$BLENDER_SHA256-${BLENDER_URL##*/}}" \
      "$BLENDER_URL" \
      "https://mirror.blender.org/${BLENDER_URL#https://download.blender.org/}" \
 && printf '%s  %s\n' "$BLENDER_SHA256" blender.tar.xz | sha256sum -c - \
 && mkdir -p /opt/blender \
 && tar -xJf blender.tar.xz -C /opt/blender --strip-components=1 \
 && rm blender.tar.xz
# Blender 5.2.2's own Python carries certifi 2025.4.26, whose CA bundle has the
# emSign root behind the compromised intermediates (GHSA-6q48-6c7w-9gw2,
# CRITICAL). It is replaced with 2026.10.19, pinned by hash; the old package
# and its metadata go first, so nothing is left of it. Drop this once a Blender
# release ships 2026.10.19 or later.
RUN set -eu \
 && sp=$(echo /opt/blender/*/python/lib/python3*/site-packages) \
 && test -d "$sp" && test -d "$sp/certifi" \
 && rm -rf "$sp/certifi" "$sp"/certifi-*.dist-info \
 && printf '%s\n' 'certifi==2026.10.19 --hash=sha256:42d35340cc5b9ba78e818ddbff0c5b1c2b779de448a340fd1b989f5fa8670e1b' > /tmp/certifi.txt \
 && python -m pip install --no-cache-dir --no-deps --require-hashes --only-binary=:all: --target "$sp" -r /tmp/certifi.txt \
 && rm /tmp/certifi.txt \
 && test "$(ls -d "$sp"/certifi-*.dist-info)" = "$sp/certifi-2026.10.19.dist-info"
# Blender 5.2.2's own Python also carries pip 26.0.1, twice: installed in its
# site-packages, and as the wheel its ensurepip/_bundled seeds a venv from.
# That pip vendors certifi 2026.1.4, which the release scan fails
# (CVE-2026-144304, CRITICAL, fixed in certifi 2026.10.18). Both become the
# hash-checked pip 26.2.2 (certifi 2026.10.19) the toolchain image below pins:
# Blender's own interpreter installs the checked wheel, and the bundled wheel
# is swapped for it the same way the toolchain swaps the stdlib's, with
# ensurepip's version set to match and checked. Nothing in this image runs
# Blender's pip; this keeps what it ships current. Drop it once a Blender
# release ships pip 26.2.2 or later.
RUN set -eu \
 && py=$(echo /opt/blender/*/python/bin/python3.*[0-9]) \
 && test -x "$py" \
 && printf '%s\n' 'pip==26.2.2 --hash=sha256:fd7f4dfa8190e014013b9f08f3e973f4e4c26ffd179a204895533a7254813a70' > /tmp/pip.txt \
 && python -m pip download --no-cache-dir --no-deps --require-hashes -r /tmp/pip.txt -d /tmp/pip-wheel \
 && "$py" -I -m pip install --no-cache-dir --disable-pip-version-check --no-index --no-deps /tmp/pip-wheel/pip-26.2.2-py3-none-any.whl \
 && "$py" -I -c 'import ensurepip, json, pathlib, shutil, sys; d = pathlib.Path(ensurepip.__file__).parent; old = ensurepip._PIP_VERSION; i = d / "__init__.py"; s = i.read_text(); line = "_PIP_VERSION = " + json.dumps(old); assert s.count(line) == 1, line; (d / "_bundled" / f"pip-{old}-py3-none-any.whl").unlink(); shutil.copy2(sys.argv[1], d / "_bundled"); i.write_text(s.replace(line, "_PIP_VERSION = " + json.dumps("26.2.2")))' /tmp/pip-wheel/pip-26.2.2-py3-none-any.whl \
 && test "$("$py" -I -c 'import ensurepip; print(ensurepip.version())')" = 26.2.2 \
 && test "$("$py" -I -c 'import pip; print(pip.__version__)')" = 26.2.2 \
 && rm -rf /tmp/pip.txt /tmp/pip-wheel
# Each ArtCraft program: fetched, checked against its pinned sha256, and only
# then unpacked; the command-line program and its licence notices are kept.
# Every step in the loop ends in `|| exit 1`: inside a loop that is part of an
# && list, sh ignores `set -e`, so a checksum that failed would otherwise go on
# to unpack the archive it just refused.
RUN set -eu \
 && grep -Ev '^[[:space:]]*(#|$)' crafts.txt > pins \
 && while read -r name ver sum; do \
      f="$name-$ver-linux-x86_64.tar.gz"; \
      curl -fsSL -o "$f" "https://github.com/storytold/$name/releases/download/v$ver/$f" || exit 1; \
      printf '%s  %s\n' "$sum" "$f" | sha256sum -c - || exit 1; \
      mkdir -p "/x/$name" "/opt/craft/$name/bin" || exit 1; \
      tar -xzf "$f" -C "/x/$name" --strip-components=1 || exit 1; \
      cp "/x/$name/bin/$name-cli" "/opt/craft/$name/bin/" || exit 1; \
      cp -r "/x/$name/share/doc/$name" "/opt/craft/$name/doc" || exit 1; \
      rm -rf "$f" "/x/$name" || exit 1; \
    done < pins \
 && test "$(ls /opt/craft | wc -l)" -eq "$(wc -l < pins)"
# Each program's NOTICE and attribution files from its source at the same tag
# (its release archive leaves them out), checked the same way.
COPY sidecars/app-runtime-creative/craft-notices.txt /dl/craft-notices.txt
RUN set -eu \
 && grep -Ev '^[[:space:]]*(#|$)' craft-notices.txt > notices \
 && while read -r name ver file sum; do \
      curl -fsSL -o "/opt/craft/$name/doc/$file" "https://raw.githubusercontent.com/storytold/$name/v$ver/$file" || exit 1; \
      printf '%s  %s\n' "$sum" "/opt/craft/$name/doc/$file" | sha256sum -c - || exit 1; \
    done < notices \
 && for d in /opt/craft/*; do test -f "$d/doc/NOTICE" || { echo "no NOTICE for $d"; exit 1; }; done

# ── The toolchain image ───────────────────────────────────────────────────
# The python toolchain, step for step (see that Dockerfile for why each line
# is there), plus the libraries Blender loads.
FROM python:3.14-slim-bookworm@sha256:5127143f679a1bcf59e6b9ea1a95e6cef8b8d0905bf1ca459a7f0141398ddc4f

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

# pip 26.2.1, the one the base image carries, vendors certifi 2026.6.17, whose
# CA bundle trusts the emSign root behind eight intermediates with compromised
# keys (GHSA-6q48-6c7w-9gw2, CRITICAL). pip 26.2.2 vendors the fixed 2026.10.19.
# Pinned by hash. Its wheel stays in /opt/app-runtime/wheels: run.py installs it
# into every app venv, so `pip` in an app's command is this one.
# The stdlib keeps its own copy of the old pip as the wheel `python -m venv`
# seeds every new venv from (ensurepip/_bundled; scanners do not look inside
# wheels). It is swapped for the same hash-checked 26.2.2 wheel, so a venv made
# in this image gets the fixed pip and `python -m venv` keeps working.
RUN printf '%s\n' 'pip==26.2.2 --hash=sha256:fd7f4dfa8190e014013b9f08f3e973f4e4c26ffd179a204895533a7254813a70' > /tmp/pip.txt \
 && python -m pip download --no-cache-dir --no-deps --require-hashes -r /tmp/pip.txt -d /opt/app-runtime/wheels \
 && python -m pip install --no-cache-dir --no-index --no-deps /opt/app-runtime/wheels/pip-26.2.2-py3-none-any.whl \
 && python -c 'import ensurepip, json, pathlib, shutil; d = pathlib.Path(ensurepip.__file__).parent; old = ensurepip._PIP_VERSION; i = d / "__init__.py"; s = i.read_text(); line = "_PIP_VERSION = " + json.dumps(old); assert s.count(line) == 1, line; (d / "_bundled" / f"pip-{old}-py3-none-any.whl").unlink(); shutil.copy2("/opt/app-runtime/wheels/pip-26.2.2-py3-none-any.whl", d / "_bundled"); i.write_text(s.replace(line, "_PIP_VERSION = " + json.dumps("26.2.2")))' \
 && test "$(python -c 'import ensurepip; print(ensurepip.version())')" = 26.2.2 \
 && rm /tmp/pip.txt

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        build-essential git curl ca-certificates \
        libffi-dev libssl-dev python3-dev pkg-config \
        libx11-6 libxrender1 libxfixes3 libxi6 libxkbcommon0 libsm6 libice6 libxext6 \
        libgl1 libegl1 libgl1-mesa-dri libegl-mesa0 libglx-mesa0 \
 && rm -rf /var/lib/apt/lists/*

RUN groupadd -g 1000 privatae && useradd -u 1000 -g 1000 -m -s /bin/bash privatae \
 && mkdir -p /opt/app-runtime /app-src /var/lib/cseries/appdata \
 && chown -R 1000:1000 /app-src /var/lib/cseries/appdata

COPY --from=programs /opt/blender /opt/blender
COPY --from=programs /opt/craft /opt/craft
RUN ln -s /opt/blender/blender /usr/local/bin/blender \
 && for b in /opt/craft/*/bin/*-cli; do ln -s "$b" /usr/local/bin/; done

COPY --chown=1000:1000 sidecars/app-runtime-python/fetch.py /opt/app-runtime/fetch.py
COPY --chown=1000:1000 sidecars/app-runtime-python/run.py /opt/app-runtime/run.py
COPY --chown=1000:1000 sidecars/app-egress/egress.py /opt/app-runtime/egress.py
# The MCP server a creative store app runs for its own Host: the app's command
# is `python3 /opt/app-runtime/creative_mcp.py <program>`, so the app itself is
# a recipe with no code (see the file's own header).
COPY --chown=1000:1000 sidecars/app-runtime-creative/creative_mcp.py /opt/app-runtime/creative_mcp.py

USER 1000
WORKDIR /app-src
