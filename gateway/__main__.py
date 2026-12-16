import argparse
import json
import os
import sqlite3
import time

from .core import load_config
from .server import serve
from .store import Store
from .worker import step


def main():
    parser = argparse.ArgumentParser(description="Single-host Slack interaction relay lab")
    parser.add_argument("mode", choices=("serve", "worker"))
    parser.add_argument("--config", required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        config = load_config(args.config)
        store = Store(args.db)
    except (ValueError, OSError, sqlite3.Error):
        parser.exit(2, "configuration or spool initialization failed\n")
    if args.mode == "serve":
        with serve(config, store, args.bind, args.port) as server:
            server.serve_forever()
    else:
        while True:
            result = step(store, config)
            if result:
                print(json.dumps(result), flush=True)
            else:
                time.sleep(1)


if __name__ == "__main__":
    main()
