# -*- coding: utf-8 -*-
"""
WQS 初设编辑器 — 独立入口（与游戏端分离运行）。

自动探测两个空闲端口（编辑器 web 端口 + 复用同一 server 实例的服务端口），
默认从 9090 开始向上找。与 run.py（游戏端，8080）互不干扰。

启动后自动打开浏览器到编辑器页面。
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
    """守护线程回调：服务就绪后打开浏览器（每个进程只开一次）。"""
    global _LATCH
    sleep(delay)
    if _LATCH:
        return
    _LATCH = True
    webbrowser.open(url)


def find_free_port(start: int = 9090, end: int = 9199, exclude: set = None) -> int:
    """从 start 开始向上探测第一个可绑定的端口。

    Args:
        start: 起始端口（含）
        end: 结束端口（含）
        exclude: 需要跳过的端口集合（例如已知被游戏端占用的）
    Returns:
        可用端口号；找不到则抛 RuntimeError。
    """
    exclude = exclude or set()
    for port in range(start, end + 1):
        if port in exclude:
            continue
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

    # 游戏端默认用 8080，编辑器端跳过 8080 避免冲突
    # 探测一个空闲端口作为编辑器服务端口
    try:
        PORT = find_free_port(start=9090, end=9199, exclude={8080})
    except RuntimeError as e:
        print(f"\n  ⚠ {e}")
        sys.exit(1)

    url = f"http://localhost:{PORT}/editor"
    print(f"\n  ========================================")
    print(f"  ✏  WQS 初设编辑器独立运行")
    print(f"  编辑器页面: {url}")
    print(f"  API 服务:   http://localhost:{PORT}/api/...")
    print(f"  （游戏端 run.py 仍用 8080，互不干扰）")
    print(f"  Press Ctrl+C to stop.")
    print(f"  ========================================\n")

    threading.Thread(target=_on_server_ready, args=(url,), daemon=True).start()
    run_server(host=HOST, port=PORT)
