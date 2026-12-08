# cseries-harness-cursor — confined OCI sidecar for the Cursor CLI (cursor-agent).
#
# G3 (2026-05-29): vendor coding harness as an ephemeral, metered, own-container,
# confined workload. Cursor ships a whole dist-package/ tree (the cursor-agent
# launcher + its bundled node runtime + native .node addons + rg + sandbox + its
# bundled runtimes);
# the launcher cannot run without its siblings, so the WHOLE tree is baked.
# downloads.cursor.com 403s the default urllib User-Agent → browser UA at build.
#
# Build context = the cseries repo root:
#   docker build -f sidecars/harness-cursor/Dockerfile -t cseries-harness-cursor:dev .

FROM python:3.14-slim-bookworm@sha256:5127143f679a1bcf59e6b9ea1a95e6cef8b8d0905bf1ca459a7f0141398ddc4f
# The base image's pip 26.2.1 vendors certifi 2026.6.17, whose emSign roots
# have compromised intermediate keys (GHSA-6q48-6c7w-9gw2, CRITICAL). pip
# 26.2.2 vendors the fixed 2026.10.19.
# The stdlib keeps its own copy of the old pip as the wheel `python -m venv`
# seeds every new venv from (ensurepip/_bundled; scanners do not look inside
# wheels). It is swapped for the same hash-checked 26.2.2 wheel, so a venv made
# in this image gets the fixed pip and `python -m venv` keeps working.
RUN printf '%s\n' 'pip==26.2.2 --hash=sha256:fd7f4dfa8190e014013b9f08f3e973f4e4c26ffd179a204895533a7254813a70' > /tmp/pip.txt \
 && python -m pip download --no-cache-dir --no-deps --require-hashes -r /tmp/pip.txt -d /tmp/pip \
 && python -m pip install --no-cache-dir --no-index --no-deps /tmp/pip/pip-26.2.2-py3-none-any.whl \
 && python -c 'import ensurepip, json, pathlib, shutil; d = pathlib.Path(ensurepip.__file__).parent; old = ensurepip._PIP_VERSION; i = d / "__init__.py"; s = i.read_text(); line = "_PIP_VERSION = " + json.dumps(old); assert s.count(line) == 1, line; (d / "_bundled" / f"pip-{old}-py3-none-any.whl").unlink(); shutil.copy2("/tmp/pip/pip-26.2.2-py3-none-any.whl", d / "_bundled"); i.write_text(s.replace(line, "_PIP_VERSION = " + json.dumps("26.2.2")))' \
 && test "$(python -c 'import ensurepip; print(ensurepip.version())')" = 26.2.2 \
 && rm -rf /tmp/pip.txt /tmp/pip

# 2026.05.28-a70ca7c → 2026.10.01-e373342 (2026-10-06, the version
# https://cursor.com/install points at). Checked on the new package: every
# flag _cursor_argv / STREAM_FLAGS pass (-p, --force, --output-format
# text|stream-json, --stream-partial-output, --model, --list-models) is in its
# --help with the same meaning; CURSOR_API_KEY is still read; the stream-json
# writer (headless.ts) emits the same frame types (one new system subtype,
# background_shell_timeout, only behind a flag the platform does not pass).
# The package is ~3x larger (557M extracted vs 178M; image ~1.86G).
ARG CURSOR_RELEASE_TAG=2026.10.22-27dcf5f
# sha256 of agent-cli-package.tar.gz for that tag. Cursor publishes no checksum (none
# beside the package, none in cursor.com/install; checked 2026-10-06), so this is the
# hash of the download recorded when the pin moved; a re-download that differs fails here.
ARG CURSOR_SHA256=85296944e4600a83c4b764f578d1502bf9c416db200d33a593e8f3ecabfdc294
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8841 \
    # Harness image: cli/cseries_sidecar.py serves /workspace/load, /workspace/export,
    # /session/export and /run/progress only when this is set (the Host image
    # never sets it, so an in-container sidecar has no such routes).
    CSERIES_SIDECAR_ROLE=harness \
    PYTHONPATH=/app/lib \
    CURSOR_RELEASE_TAG=${CURSOR_RELEASE_TAG}

RUN apt-get update && apt-get install -y --no-install-recommends \
        git ca-certificates curl tini \
    && rm -rf /var/lib/apt/lists/*

# Bake the FULL cursor dist-package at build into the path bin/main.py expects
# (CURSOR_BIN=/var/lib/cseries/apps/cursor/bin/dist-package/cursor-agent), so
# _bootstrap_binary() sees {launcher present + executable} and no-ops at runtime.
RUN mkdir -p /var/lib/cseries/apps/cursor/bin \
    && curl -fsSL -A "Mozilla/5.0 (X11; Linux x86_64)" \
        "https://downloads.cursor.com/lab/${CURSOR_RELEASE_TAG}/linux/x64/agent-cli-package.tar.gz" \
        -o /tmp/cursor.tgz \
    && echo "${CURSOR_SHA256}  /tmp/cursor.tgz" | sha256sum -c - \
    && tar -xzf /tmp/cursor.tgz -C /var/lib/cseries/apps/cursor/bin \
    && test -f /var/lib/cseries/apps/cursor/bin/dist-package/cursor-agent \
    && chmod -R 0755 /var/lib/cseries/apps/cursor/bin/dist-package \
    && rm -f /tmp/cursor.tgz

COPY cli/cseries_sidecar.py /app/lib/cseries_sidecar.py
COPY system-apps/_harness_runtime/ /app/lib/_harness_runtime/

RUN useradd -m -u 10002 -s /usr/sbin/nologin harness \
    && mkdir -p /var/lib/cseries/projects \
    && chown -R harness:harness /app /var/lib/cseries/apps/cursor /var/lib/cseries/projects
USER harness
WORKDIR /var/lib/cseries/projects
EXPOSE 8841
# Control-socket mode (bastion coder runs, no TCP port): check over the socket.
HEALTHCHECK --interval=15s --timeout=4s --start-period=10s --retries=3 \
    CMD S="${PRIVATAE_SIDECAR_CONTROL_SOCK:-$CSERIES_SIDECAR_CONTROL_SOCK}"; if [ -n "$S" ]; \
        then curl -fsS --unix-socket "$S" "http://localhost/health"; \
        else curl -fsS "http://127.0.0.1:8841/health"; fi || exit 1
ENTRYPOINT ["/usr/bin/tini", "--", "python3", "-m", "_harness_runtime", "cursor"]
