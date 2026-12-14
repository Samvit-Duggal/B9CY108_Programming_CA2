"""Start the SQLite demonstration, its background worker and the browser."""
import os
import secrets
import subprocess
import sys
import webbrowser
import threading
import urllib.request
from pathlib import Path

from waitress import create_server
from relay.db import Database
from relay.setup import seed
from relay.web import create_app


def main():
    root = Path(__file__).resolve().parent
    os.chdir(root)
    state = root / "instance"
    state.mkdir(exist_ok=True)
    secret_file = state / "demo-secret"
    if not secret_file.exists():
        secret_file.write_text(secrets.token_hex(32), encoding="ascii")
    os.environ["RELAY_SECRET"] = secret_file.read_text(encoding="ascii").strip()
    os.environ["DATABASE_URL"] = "sqlite:///instance/classroom.db"
    db = Database()
    db.initialize()
    seed(db)
    port = int(os.getenv("RELAY_DEMO_PORT", "18077"))
    url = f"http://127.0.0.1:{port}"
    try:
        server = create_server(create_app(db), host="127.0.0.1", port=port)
    except OSError as exc:
        raise SystemExit(f"Could not open port {port}. Close the other server and retry. {exc}")
    worker = subprocess.Popen([sys.executable, "-m", "relay.worker"])
    try:
        print(f"Surplus Relay is running at {url}", flush=True)
        print("Keep this window open. Press Ctrl+C here to stop.", flush=True)
        if "--check" in sys.argv:
            threading.Thread(target=server.run, daemon=True).start()
            with urllib.request.urlopen(url + "/login", timeout=10) as response:
                assert b"Surplus Relay" in response.read()
            print("Startup verified.", flush=True)
            return
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
        worker.terminate()
        worker.wait()


if __name__ == "__main__":
    main()
