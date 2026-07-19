# -*- coding: utf-8 -*-
"""
Wargame Platform — One-click entry point.
Pre-flights a port-exclusive lock, then starts the REST API server
and opens the browser once at http://localhost:8080
"""
import socket
import sys
import threading
import webbrowser
from time import sleep

if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

from server.app import run_server

# ── 浏览器单例锁 ──
_LATCH = False


def _on_server_ready(url: str, delay: float = 1.5) -> None:
    """Daemon callback: opens browser exactly once per process."""
    global _LATCH
    sleep(delay)
    if _LATCH:
        return
    _LATCH = True
    webbrowser.open(url)


def find_free_port(start: int = 8080, end: int = 8180) -> int:
    """探测从 start 到 end 的第一个可用端口。"""
    for port in range(start, end + 1):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("0.0.0.0", port))
            sock.close()
            return port
        except OSError:
            sock.close()
            continue
    raise RuntimeError(f"在 {start}-{end} 范围内未找到可用端口")


if __name__ == "__main__":
    HOST = "0.0.0.0"
    
    try:
        PORT = find_free_port(start=8080, end=8180)
    except RuntimeError as e:
        print(f"\n  ⚠ {e}")
        sys.exit(1)

    url = f"http://localhost:{PORT}"
    print(f"\n  ========================================")
    print(f"  ⚔  Wargame 游戏端启动中")
    print(f"  页面地址: {url}")
    print(f"  Press Ctrl+C to stop.")
    print(f"  ========================================\n")

    threading.Thread(target=_on_server_ready, args=(url,), daemon=True).start()
    run_server(host=HOST, port=PORT)
