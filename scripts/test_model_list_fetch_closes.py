#!/usr/bin/env python3
"""A failed OpenRouter model-list fetch closes its connection when the call
returns, not when a garbage-collection cycle happens to run.

server/routes/inference._build_model_catalog tries the models endpoint three
times. It kept the last failure as the exception itself. A urllib HTTPError
holds the response, and with it the socket, and its traceback holds the
function's frame, which held the exception: a reference cycle. The socket
stayed open until the cyclic collector ran, one lingering connection (in a
pod, to the bastion proxy) per failed fetch.

The check: a local server answers every request with a 500 that has a
Content-Length (so the client could keep the connection), and then waits for
the client to hang up. The collector is switched off. After the catalog build
returns, every connection the server accepted must have seen the client hang
up.

Container-free: a loopback server in this process; no DB, no pod, no
outside network.
"""

import gc
import importlib
import os
import socket
import sys
import threading
import time

APP_ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)
sys.path.insert(0, os.path.join(APP_ROOT, "brain"))

FAILS: list[str] = []


def check(name, cond, extra=""):
    if cond:
        print(f"  ok    {name}")
    else:
        FAILS.append(name)
        print(f"[model-list-closes] FAIL {name} {extra}")


class Server:
    """Accepts connections; answers each request with a 500 carrying a
    Content-Length; records, per connection, whether the client hung up."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.conns: list[dict] = []
        self.lock = threading.Lock()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            rec = {"hung_up": threading.Event()}
            with self.lock:
                self.conns.append(rec)
            threading.Thread(target=self._serve, args=(c, rec), daemon=True).start()

    def _serve(self, c, rec):
        with c:
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = c.recv(4096)
                if not chunk:
                    rec["hung_up"].set()
                    return
                buf += chunk
            body = b'{"error": "upstream down"}'
            c.sendall(b"HTTP/1.1 500 Internal Server Error\r\n"
                      b"Content-Type: application/json\r\n"
                      b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
            c.settimeout(30)
            try:
                while c.recv(4096):
                    pass
            except OSError:
                return
            rec["hung_up"].set()


def main() -> int:
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        os.environ.pop(k, None)
    srv = Server()
    os.environ["OPENROUTER_BASE_URL"] = f"http://127.0.0.1:{srv.port}/api/v1"
    import mastercode.inference_config as IC
    importlib.reload(IC)
    from server.routes import inference as INF
    importlib.reload(INF)

    gc.collect()
    gc.disable()
    try:
        out = INF._build_model_catalog()
        returned = time.monotonic()
        with srv.lock:
            conns = list(srv.conns)
        check("1 the fetch tried three times, each on its own connection",
              len(conns) == 3, len(conns))
        check("1b ...and returned an empty list, not a partial one",
              out.get("openrouter_models") == [], out.get("total_openrouter"))
        # The client side closes inside the call; a short wait covers the
        # server thread noticing.
        open_after = [i for i, r in enumerate(conns) if not r["hung_up"].wait(2.0)]
        check("2 every failed attempt's connection is closed when the call returns "
              "(the cyclic collector is off)",
              not open_after, f"still open: attempt(s) {[i + 1 for i in open_after]} "
                              f"{time.monotonic() - returned:.1f}s after return")
    finally:
        gc.enable()
        srv.sock.close()

    if FAILS:
        print(f"\n{len(FAILS)} FAIL")
        return 1
    print("\nall pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
