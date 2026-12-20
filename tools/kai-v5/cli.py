#!/usr/bin/python3
import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

os.umask(0o077)
B = Path(__file__).resolve().parent


def invoke(s, cut, k):
    for attempt in range(2):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(150)
            try:
                sock.connect(str(B / "recall.sock"))
            except (FileNotFoundError, ConnectionRefusedError):
                if attempt:
                    raise
                subprocess.run(
                    ["systemctl", "--user", "start", "kai-v5.service"],
                    check=True,
                    timeout=12,
                )
                for _ in range(60):
                    time.sleep(0.1)
                    if (B / "recall.sock").exists():
                        break
                continue
            sock.sendall(
                (
                    json.dumps({"query": s, "cut": cut, "k": k}, ensure_ascii=False)
                    + "\n"
                ).encode()
            )
            return json.loads(sock.makefile().readline())


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["status", "search", "takeout"])
    p.add_argument("text", nargs="?")
    p.add_argument("--before")
    p.add_argument("-k", type=int, default=5, choices=range(1, 11))
    p.add_argument("--summary", action="store_true")
    p.add_argument("--full", action="store_true")
    args = p.parse_args()
    active = (B / "enabled").is_file()
    if args.action == "status":
        return {
            "enabled": active,
            "hot": (B / "recall.sock").exists(),
            "fallback": "memory_search",
            "snapshot": (B / "payload/index.sqlite").stat().st_mtime
            if (B / "payload/index.sqlite").exists()
            else None,
        }
    if not active:
        raise RuntimeError("disabled")
    if not args.text:
        raise ValueError()
    if args.action == "takeout":
        import takeout

        return {"ok": True, "verified_file": takeout.retrieve(args.text, True)}
    info = invoke(args.text, args.before, args.k)
    if not info.get("ok"):
        return info
    data = info["data"]
    pilot = data["pilot"]
    if args.summary:
        return {
            "ok": True,
            "seconds": info["seconds"],
            "primary": len(data["hits"]),
            "cards": len(pilot["cards"]),
            "images": len(pilot.get("images", [])),
            "route": pilot["route"],
            "layout": info["layout"],
        }
    if args.full:
        return info
    cards = []
    for c in pilot["cards"]:
        if "doc" in c:
            d = c["doc"]
            out = {
                key: d[key]
                for key in (
                    "path",
                    "date",
                    "kind",
                    "line_start",
                    "line_end",
                    "key",
                    "asset",
                )
                if key in d
            }
            out["excerpt"] = d["text"][:210]
        else:
            out = {key: c[key] for key in ("person", "path", "anchor")}
            out["anchor"]["body"] = out["anchor"]["body"][:210]
        if c.get("adjacent"):
            out["neighbors"] = [m["id"] for m in c["adjacent"]]
        if "possible_reply" in c:
            out["possible_reply"] = c["possible_reply"]
        cards.append(out)
    return {
        "ok": True,
        "seconds": info["seconds"],
        "route": pilot["route"],
        "cards": cards,
        "images": pilot.get("images", []),
        "images_unavailable": pilot.get("images_unavailable", False),
    }


if __name__ == "__main__":
    try:
        result = main()
    except Exception as e:  # noqa: BLE001 - keep private error details out of logs and replies
        result = {"ok": False, "reason": type(e).__name__, "fallback": "memory_search"}
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result.get("ok", True) else 2)
