"""Launch a single loopback editor. aiohttp handles Ctrl+C and SIGTERM."""
import argparse
import asyncio
import os
import webbrowser

from aiohttp import web
import server

parser = argparse.ArgumentParser(description="FrameFlow editor")
parser.add_argument("--port", type=int, default=8791)
parser.add_argument("--no-browser", action="store_true")
args = parser.parse_args()
if not 1 <= args.port <= 65535:
    parser.error("Choose a port between 1 and 65535.")
url = f"http://127.0.0.1:{args.port}/"


def ready(_):
    print("FrameFlow", url, flush=True)
    if not args.no_browser and (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        asyncio.get_event_loop().run_in_executor(None, webbrowser.open, url)


web.run_app(server.create_app(), host="127.0.0.1", port=args.port, print=ready)
