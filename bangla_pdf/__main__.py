"""Start the editor: uv run python -m bangla_pdf"""

import argparse
import logging
import secrets
import socket
import threading
import webbrowser
from pathlib import Path

import uvicorn

from .server import create_app

FONTS_FOLDER = Path(__file__).parent.parent / "fonts"


def main() -> None:
    parser = argparse.ArgumentParser(description="Bangla PDF line editor")
    parser.add_argument("--no-browser", action="store_true", help="only print the link")
    options = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port, token = listener.getsockname()[1], secrets.token_urlsafe(32)
    # After "#", the token stays in the browser and is never sent in a web address.
    link = f"http://127.0.0.1:{port}/#{token}"
    print(f"Bangla PDF editor: {link}\nPress Ctrl+C to stop.", flush=True)
    if not options.no_browser:
        threading.Timer(0.8, webbrowser.open, [link]).start()
    server = uvicorn.Server(uvicorn.Config(create_app(token, port, FONTS_FOLDER), log_level="warning"))
    server.run(sockets=[listener])


if __name__ == "__main__":
    main()
