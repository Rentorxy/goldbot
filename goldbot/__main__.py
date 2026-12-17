"""Spustenie: `python -m goldbot` (na Windows stačí dvojklik na „Spustit GoldBot.bat“)."""
import os
import socket
import sys
import threading
import webbrowser

from .settings import load_env

load_env()

import uvicorn  # noqa: E402


def _port_busy(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def main():
    host = os.getenv("GOLDBOT_HOST", "127.0.0.1")
    port = int(os.getenv("GOLDBOT_PORT", "8000"))
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}"
    open_browser = os.getenv("GOLDBOT_OPEN_BROWSER", "1") != "0"
    if _port_busy("127.0.0.1", port):
        print(f"\n  GoldBot už beží – otváram {url}\n")
        if open_browser:
            webbrowser.open(url)
        return
    print("\n  ==============================================")
    print(f"   GoldBot beží na {url}")
    print("   Iba DEMO / paper trading – žiadne skutočné peniaze")
    print("   Ukončenie: zatvorte toto okno (alebo Ctrl+C)")
    print("  ==============================================\n")
    if open_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run("goldbot.server:app", host=host, port=port, reload=False, log_level="warning")


if __name__ == "__main__":
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    main()
