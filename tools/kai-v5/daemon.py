import fcntl
import json
import os
import socketserver
import sys
import time
from pathlib import Path

os.umask(0o077)
b = Path(__file__).resolve().parent
os.chdir(b)
sock = b / "recall.sock"


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(120)
        try:
            if not (b / "enabled").is_file():
                raise RuntimeError("disabled")
            req = json.loads(self.rfile.readline(16384))
            start = time.monotonic()
            with open(b / "snapshot.lock", "a") as handle:
                fcntl.flock(handle, fcntl.LOCK_SH)
                import runtime

                result = runtime.request(req["query"], req.get("cut"), req["k"])
                response = {
                    "ok": True,
                    "data": result,
                    "seconds": round(time.monotonic() - start, 3),
                    "layout": runtime.native.layout,
                    "version": (b / "payload/index.sqlite").stat().st_mtime,
                }
        except Exception as err:  # noqa: BLE001 - keep private error details out of logs and replies
            response = {
                "ok": False,
                "reason": type(err).__name__,
                "fallback": "memory_search",
            }
            print(type(err).__name__, file=sys.stderr, flush=True)
            if any(x in type(err).__name__ for x in ("Memory", "CUDA")):
                self.server.stopping = True
        self.wfile.write((json.dumps(response, ensure_ascii=False) + "\n").encode())


class Server(socketserver.UnixStreamServer):
    stopping = False

    def handle_timeout(self):
        self.stopping = True


if __name__ == "__main__":
    with open(b / "daemon.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sock.unlink(missing_ok=True)
        try:
            with Server(str(sock), Handler) as srv:
                srv.timeout = 150
                while not srv.stopping and (b / "enabled").exists():
                    srv.handle_request()
        finally:
            sock.unlink(missing_ok=True)
