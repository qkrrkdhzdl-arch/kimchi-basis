"""Local dashboard: one page, one JSON endpoint, one chat box.

It binds to loopback, keeps no credentials, and every number it shows came out of
the store the engine wrote to. Nothing on this page can be posted to a public URL
by the agent.
"""

from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import chat, config
from .config import Limits
from .engine import Engine
from .store import Store


def build_state(engine: Engine, store: Store, now: float | None = None) -> dict:
    state = engine.state()
    now = now if now is not None else time.time()
    history: dict[str, list] = {}
    for row in store.observations_since(now - 3600):
        history.setdefault(row["symbol"], []).append({
            "ts": row["ts"], "gross": row["gross_bps"], "net": row["net_bps"],
            "mid": row["dex_mid_usd"], "fair": row["fair_usd"],
        })
    state["history"] = history
    state["decisions"] = store.recent_decisions(30)
    state["events"] = store.events(25)
    state["equity"] = store.equity_since(now - 86400)
    state["meta"] = {
        "chain_id": config.HSK_MAINNET["chain_id"],
        "rpc": config.HSK_MAINNET["rpc"],
        "explorer": config.HSK_MAINNET["explorer"],
        "router": config.HSK_MAINNET["router"],
        "quoter": config.HSK_MAINNET["quoter"],
        "factory": config.HSK_MAINNET["factory"],
        "mode": "paper",
        "server_time": now,
    }
    return state


def apply_patch(engine: Engine, patch: dict) -> dict:
    clean = {k: v for k, v in patch.items() if k in Limits.__dataclass_fields__}
    if "allowed_assets" in clean:
        clean["allowed_assets"] = [a for a in clean["allowed_assets"] if a in config.ASSETS] or ["BTC"]
    if clean.pop("_reset_halt", None):
        engine.risk.reset_halt()
    limits = engine.update_settings(clean)
    return limits.to_dict()


def make_handler(engine: Engine, store: Store, html_path: str | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "kimchi-basis/0.1"

        def log_message(self, *args):  # keep the terminal readable during a demo
            pass

        def _json(self, payload: dict, code: int = 200) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _html(self) -> None:
            path = html_path or os.path.join(os.path.dirname(__file__), "..", "web", "index.html")
            try:
                with open(path, "rb") as handle:
                    body = handle.read()
            except OSError:
                body = b"<h1>kimchi-basis</h1><p>dashboard file missing</p>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/", "/index.html"):
                return self._html()
            if self.path.startswith("/api/state"):
                return self._json(build_state(engine, store))
            if self.path.startswith("/api/health"):
                return self._json({"ok": True, "ts": time.time()})
            self._json({"error": "not found"}, 404)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._json({"error": "bad json"}, 400)
            if self.path.startswith("/api/chat"):
                reply = chat.parse(payload.get("text", ""), engine.settings, build_state(engine, store))
                if reply.patch:
                    apply_patch(engine, reply.patch)
                return self._json({"reply": reply.text, "patch": reply.patch,
                                   "limits": engine.settings.to_dict()})
            if self.path.startswith("/api/settings"):
                limits = apply_patch(engine, payload)
                store.event("settings", f"limits updated: {sorted(payload.keys())}", level="info")
                return self._json({"limits": limits})
            if self.path.startswith("/api/kill"):
                apply_patch(engine, {"killed": True})
                store.event("risk", "kill switch on", level="warn")
                return self._json({"killed": True})
            if self.path.startswith("/api/resume"):
                apply_patch(engine, {"killed": False, "_reset_halt": True})
                store.event("risk", "kill switch off", level="info")
                return self._json({"killed": False})
            if self.path.startswith("/api/run"):
                cycle = engine.run_once()
                return self._json(cycle.to_dict())
            self._json({"error": "not found"}, 404)

    return Handler


class Loop(threading.Thread):
    def __init__(self, engine: Engine, interval: float = 15.0):
        super().__init__(daemon=True)
        self.engine = engine
        self.interval = interval
        self.stop_event = threading.Event()

    def run(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.engine.run_once()
            except Exception as exc:  # a dead loop is worse than a logged error
                self.engine.store.event("engine", f"cycle raised: {exc}", level="error")
            self.stop_event.wait(self.interval)


def serve(engine: Engine, store: Store, host: str = "127.0.0.1", port: int = 8787,
          interval: float | None = 15.0, html_path: str | None = None) -> None:
    loop = None
    if interval:
        loop = Loop(engine, interval)
        loop.start()
    server = ThreadingHTTPServer((host, port), make_handler(engine, store, html_path))
    print(f"dashboard on http://{host}:{port}  (paper mode, chain {config.HSK_MAINNET['chain_id']})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if loop:
            loop.stop_event.set()
        server.server_close()
