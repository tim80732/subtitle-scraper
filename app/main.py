"""Starts the app: the web page, the searching, and the work on this server's own library."""
import hmac
import json
import os
import secrets
import signal
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ai import AI
from app import App
from downloads import BIGGEST, Unusable
from engine import Engine
from helper import Agent
from jellyfin import Jellyfin
from plex import Plex
from r3sub import R3sub
from sonarr import Radarr, Sonarr
from subhd import SubHD

CONFIG, MEDIA = os.environ.get("CONFIG", "/config"), os.environ.get("MEDIA", "/media")
SERVER, ADDRESS = os.environ.get("SERVER", ""), os.environ.get("ADDRESS", "").rstrip("/")
HERE = "Library"  # what the library is called in the database, so that SERVER can be changed at any time
PORT = int(os.environ.get("PORT", "7790"))
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "page")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".png": "image/png"}
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "SAMEORIGIN", "Referrer-Policy": "no-referrer",
           "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'"}
SMALL = 1 << 20  # bytes accepted in a request without a file


def secret(name):
    """A random key in the config folder that only this app can read, made on first use."""
    path = os.path.join(CONFIG, name)
    try:
        with open(path, encoding="ascii") as f:
            return f.read().strip()
    except FileNotFoundError:
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii") as f:
            f.write(secrets.token_urlsafe(24))
        return secret(name)


class Wrong(Exception):
    """A request that can't be answered: (status, text)."""


class Elsewhere(str):
    """An address that the browser should open instead."""


class Handler(BaseHTTPRequestHandler):
    protocol_version, server_version, sys_version, timeout = "HTTP/1.1", "ZHanter", "", 90
    app = engine = hook = None

    def log_message(self, *_):
        """Nothing, because the address of an import contains a key."""

    def reply(self, data, kind="application/json", status=200):
        data = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        for name, value in {**HEADERS, "Content-Type": kind, "Content-Length": str(len(data))}.items():
            self.send_header(name, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def body(self, most):
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise Wrong(411, "The request has no length") from None
        if not 0 <= size <= most:
            raise Wrong(413, "That is too big")
        data = self.rfile.read(size)
        self.unread = False
        if len(data) != size:
            raise Wrong(400, "The request was cut off")
        return data

    def answer(self, routes):
        address = urllib.parse.urlsplit(self.path)
        self.query = {name: values[0] for name, values in urllib.parse.parse_qs(address.query).items()}
        self.unread = self.command == "POST"
        try:
            try:
                result = routes(address.path)
            except Wrong:
                raise
            except Unusable as error:
                raise Wrong(400, str(error)[:1].upper() + str(error)[1:]) from None
            except (KeyError, ValueError, TypeError, AttributeError) as error:
                traceback.print_exc()
                raise Wrong(400, f"That request can't be used ({type(error).__name__})") from None
            except OSError:
                traceback.print_exc()
                raise Wrong(500, "Something went wrong on the server") from None
            if isinstance(result, Elsewhere):
                self.send_response(302)
                for name, value in {**HEADERS, "Location": result, "Content-Length": "0"}.items():
                    self.send_header(name, value)
                return self.end_headers()
            self.reply(*result if isinstance(result, tuple) else (result,))
        except Wrong as error:
            self.close_connection = self.close_connection or self.unread  # what wasn't read would look like the next request
            self.reply({"error": error.args[1]}, status=error.args[0])
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    def do_GET(self):
        self.answer(self.get)

    def do_POST(self):
        self.answer(self.post)

    def get(self, path):
        app, query = self.app, self.query
        if path == "/api/state":
            return app.overview()
        if path == "/api/title":
            return app.title_page(int(query["id"]))
        if path == "/api/preview":
            part = (float(query["from"]), float(query["to"])) if "from" in query else None
            return app.preview(int(query["candidate"]), query["path"], int(query.get("turn", 0)), part)
        if path == "/api/checks":
            return app.checks(int(query["candidate"]), query["path"])
        if path == "/api/label":
            return app.look(HERE, query["path"], int(query.get("turn", 0)))
        if path == "/api/history":
            return app.history(self.engine.history())
        if path == "/api/runs":
            return {"runs": app.runs(float(query.get("before", 0)))}
        if path == "/api/pending":
            return app.pending()
        if path == "/api/drop":
            return app.drop_result(int(query["id"]))
        if path == "/api/library":
            return app.library_of(query.get("q", "")[:100])
        if path == "/api/swap":
            return app.swapped(int(query["id"]))
        if path == "/api/works":
            return app.ended([int(ident) for ident in query.get("ids", "").split(",") if ident])
        if path == "/api/titles":
            return app.shelf()
        if path == "/api/steps":
            return app.steps(int(query["id"]), json.loads(query.get("paths", "[]")))
        if path == "/api/trimming":
            return app.trimming({int(ident) for ident in query.get("open", "").split(",") if ident}, query.get("q", "")[:100])
        if path == "/api/timing":
            return app.timing(query.get("q", "")[:100])
        if path == "/api/uploads":
            return app.uploads()
        if path == "/api/links":
            return {"link": f"{ADDRESS}/hook/{self.hook}"}
        if path == "/plex/signin":  # opened in a new tab by the button on the page
            if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                raise Wrong(403, "Only the page of this app can do that")
            try:
                return Elsewhere(app.sign_in())
            except Unusable as error:
                return f"<!doctype html><meta charset=utf-8><title>ZHanter</title><p>{error}. Close this tab and try again.".encode(), TYPES[".html"]
        name = "index.html" if path == "/" else path[1:]
        if name in os.listdir(PAGE):
            with open(os.path.join(PAGE, name), "rb") as f:
                return f.read(), TYPES[os.path.splitext(name)[1]]
        raise Wrong(404, "There is nothing here")

    def post(self, path):
        app = self.app
        if path.startswith("/hook/"):
            if not hmac.compare_digest(path[6:].encode(), self.hook.encode()):
                raise Wrong(403, "The key is wrong")
            app.imported(HERE, json.loads(self.body(SMALL)))
            return {}
        if not self.headers.get("X-Scraper"):  # other websites can't send this, so they can't press buttons here
            raise Wrong(403, "Only this app's own page can do that")
        if path == "/api/drop":
            return {"drop": app.drop(self.query["name"][:200], self.body(BIGGEST))}
        if path == "/api/stage":
            return app.stage(int(self.query["title"]), self.query["name"][:200], self.body(BIGGEST))
        if path == "/api/upload":
            title = int(self.query["title"])
            app.upload(title, self.query["name"][:200], self.body(BIGGEST))
            return {}
        given = json.loads(self.body(SMALL) or b"{}")
        if path == "/api/search":
            app.search([int(i) for i in given["titles"]])
        elif path == "/api/redo":
            app.redo(int(given["title"]))
        elif path == "/api/find":
            app.find_again(int(given["title"]))
        elif path == "/api/clean":
            works = app.clean(int(given["title"]), [str(one) for one in given.get("paths") or []])
            return {"files": len(works), "works": works}
        elif path == "/api/clean/leave":
            app.keep_adverts(int(given["title"]), [str(one) for one in given.get("paths") or []])
        elif path == "/api/hold":
            app.hold(bool(given["on"]))
        elif path == "/api/resume":
            app.resume()
        elif path == "/api/use":
            return {"videos": app.use(int(given["candidate"]), str(given["path"]) if given.get("path") else None, [float(shift) for shift in given.get("shifts") or []])}
        elif path == "/api/assign":
            app.assign(int(given["drop"]), int(given["title"]))
        elif path == "/api/dismiss":
            if "title" in given:
                app.put_aside(int(given["title"]))
            else:
                app.dismiss([int(ident) for ident in given.get("drops", [])])
        elif path == "/api/skip":
            app.skip(int(given["title"]))
        elif path == "/api/label":
            app.send(HERE, "label", given["path"], answers={str(int(n)): str(a) for n, a in given["answers"].items()})
        elif path == "/api/undo":
            app.ask(HERE, "undo", str(given["path"]), label=int(given["label"]))
        elif path == "/api/remove":
            app.take_back(HERE, str(given["path"]), int(given["placed"]))
        elif path == "/api/retry":
            self.engine.retry(str(given["path"]))
        elif path == "/api/ai":
            try:
                app.ai.connect(str(given["address"]), str(given["model"]), str(given["key"]))
            except ValueError as error:
                raise Unusable(str(error)) from None
            self.engine.sweep()
            self.engine.try_now()
            app.ai_changed()
            return app.ai.about()
        elif path == "/api/sonarr":
            try:
                app.use_sonarr(str(given["address"]), str(given.get("key", "")))
            except ValueError as error:
                raise Unusable(str(error)) from None
            return app.sonarr.about()
        elif path == "/api/radarr":
            try:
                app.use_radarr(str(given["address"]), str(given.get("key", "")))
            except ValueError as error:
                raise Unusable(str(error)) from None
            return app.radarr.about()
        elif path == "/api/trim":
            app.plan_trim(int(given["title"]), [str(name) for name in given["gone"]], str(given.get("at") or ""), [str(name) for name in given.get("add") or []])
        elif path == "/api/begin":
            works = app.begin(int(given["title"]), [str(one) for one in given.get("paths") or []], [str(name) for name in given.get("gone") or []], [str(name) for name in given.get("add") or []],
                      str(given.get("at") or ""), bool(given.get("find")), bool(given.get("fix")), float(given.get("shift") or 0), bool(given.get("clean")),
                      {str(path): [int(n) for n in some] for path, some in (given.get("keep") or {}).items()},
                              [(str(one["id"]), str(one["name"])[:200]) for one in given.get("files") or []])
            return {"swap": works} if given.get("files") else {"works": works}
        elif path == "/api/unstage":
            app.unstage(str(given["id"]))
        elif path == "/api/agent":
            try:
                app.use_helper(str(given["name"]), str(given["address"]), str(given.get("key", "")), str(given["prompt"]))
            except ValueError as error:
                raise Unusable(str(error)) from None
            return app.helper.about()
        elif path == "/api/agent/send":
            app.hand_over(int(given["title"]), str(given["link"]))
        elif path == "/api/trim/move":
            app.move_trim(int(given["title"]), str(given.get("at") or ""))
        elif path == "/api/trim/cancel":
            app.cancel_trim(int(given["title"]))
        elif path == "/api/trim/first":
            if given.get("title"):
                return {"videos": app.play_first(int(given["title"]), [str(one) for one in given.get("paths") or []])}
            works = app.play_first_everywhere()
            return {"videos": len(works), "works": works}
        elif path == "/api/timing/check":
            return {"videos": app.check_timing(int(given["title"]) if given.get("title") else None, str(given["path"]) if given.get("path") else None)}
        elif path == "/api/timing/stop":
            app.stop_check()
        elif path == "/api/timing/fix":
            app.fix_timing(HERE, str(given["path"]), [float(shift) for shift in given.get("shifts") or []])
        elif path == "/api/timing/leave":
            app.leave_timing(HERE, str(given["path"]))
        elif path == "/api/timing/fixall":
            works = app.fix_all()
            return {"videos": len(works), "works": works}
        elif path == "/api/delay":
            app.set_delay(HERE, str(given["path"]), float(given["shift"]))
        elif path == "/api/delay/undo":
            app.undo_delay(HERE, str(given["path"]))
        elif path == "/api/uploads/delete":
            return {"files": app.delete_uploads(HERE, str(given["folder"]))}
        elif path == "/api/timing/undo":
            app.undo_timing(HERE, str(given["path"]))
        elif path == "/api/solver":
            try:
                app.use_solver(str(given["address"]))
            except ValueError as error:
                raise Unusable(str(error)) from None
            return app.site.about()
        elif path == "/api/settings":
            app.choose_options(given)
        elif path == "/api/jellyfin":
            now = app.jellyfin_about()
            try:
                app.use_jellyfin(HERE, str(given.get("address", now["address"])), str(given.get("key", "")), str(given.get("folder", now["folder"])))
            except ValueError as error:
                raise Unusable(str(error)) from None
            return app.jellyfin_about()
        elif path == "/api/plex":
            now = app.plex_about()
            try:
                app.use_plex(HERE, str(given.get("address", now["address"])), str(given.get("key", "")), str(given.get("folder", now["folder"])))
            except ValueError as error:
                raise Unusable(str(error)) from None
            return app.plex_about()
        elif path == "/api/plex/cancel":
            app.signing = None
        elif path == "/api/plex/choose":
            app.choose_plex(str(given["id"]))
        elif path == "/api/plex/leave":
            app.leave_plex()
        elif path == "/api/pause":
            app.pause(HERE, bool(given["on"]))
        elif path == "/api/save":
            app.save_missing(HERE)
        elif path == "/api/scan":
            app.send(HERE, "scan")
        else:
            raise Wrong(404, "There is nothing here")
        return {}


class Web(ThreadingHTTPServer):
    daemon_threads, request_queue_size = True, 32

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            traceback.print_exc()


def work(engine, app):
    """Hand the engine's results to the app and new work to the engine, for ever."""
    while True:
        try:
            question = engine.outgoing()
            engine.incoming(app.agent(question))
            time.sleep(0 if question["hold"] else 2)
        except Exception:
            traceback.print_exc()
            time.sleep(30)


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # otherwise stopping the container takes ten seconds
    if not os.access(CONFIG, os.W_OK):
        sys.exit(f"{CONFIG} can't be written to. Its owner on the server must be nobody:users")
    ai = AI(os.path.join(CONFIG, "ai.json"))
    app = App(SERVER, CONFIG, Jellyfin(os.environ.get("JELLYFIN", ""), os.path.join(CONFIG, "jellyfin.key")), R3sub(solver=os.environ.get("FLARESOLVERR", "")), ai,
              Sonarr("", os.path.join(CONFIG, "sonarr.key")), SubHD(), Radarr("", os.path.join(CONFIG, "radarr.key")), Plex("", os.path.join(CONFIG, "plex.key")))
    app.sonarr.address, app.radarr.address = app.store.setting("sonarr", ""), app.store.setting("radarr", "")
    saved = app.store.setting("agent", {})
    app.helper = Agent(os.path.join(CONFIG, "agent.key"), saved.get("name", ""), saved.get("address", ""), saved.get("prompt", ""), saved.get("state", ""))
    app.jellyfin.folders = {HERE: os.environ["JELLYFIN_MEDIA"].rstrip("/")} if os.environ.get("JELLYFIN_MEDIA") else {}
    saved = app.store.setting("jellyfin")
    if saved is not None:
        app.jellyfin.address, app.jellyfin.folders = saved["address"], {HERE: saved["folder"]} if saved["folder"] else {}
    saved = app.store.setting("plex")
    if saved is not None:
        app.plex.address, app.plex.folders, app.plex_name = saved["address"], {HERE: saved["folder"]} if saved["folder"] else {}, saved.get("name", "")
    if app.store.setting("solver") is not None:  # what was saved on the Settings page counts for more
        app.site.solver = app.store.setting("solver")
        app.site.state = "checking" if app.site.solver else "off"
    Handler.app, Handler.hook = app, secret("hook.key")
    engine, web = Engine(HERE, MEDIA, CONFIG, app.file, ai), Web(("", PORT), Handler)
    Handler.engine = engine
    app.tracks, app.stop_trim, app.advert_lines, app.came_from, engine.played = engine.library_tracks, engine.stop, engine.advert_lines, engine.came_from, lambda path: app.is_played(HERE, path)
    app.start()
    engine.start()
    threading.Thread(target=ai.start, daemon=True).start()
    threading.Thread(target=work, args=(engine, app), daemon=True).start()
    print(f"ZHanter is ready on port {PORT}", flush=True)
    web.serve_forever()


if __name__ == "__main__":
    main()
