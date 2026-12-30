"""Tells Plex to look again at a video that changed or got a subtitle, and asks it what is being watched."""
import concurrent.futures
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from service import Player

ACCOUNT, PAGE = "https://plex.tv/api/v2", "https://app.plex.tv/auth"


class Plex(Player):
    tested = learned = float("-inf")  # when it was last asked whether it is there, and what it has

    def ask(self, method, place, **query):  # path is one of the things that can be asked
        address = f"{self.address}{place}" + ("?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote) if query else "")
        request = urllib.request.Request(address, method=method, headers={"X-Plex-Token": self.key(), "Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=60) as answer:
            data = answer.read()
        return json.loads(data).get("MediaContainer", {}) if data[:1] == b"{" else {}

    def test(self):
        return self.attempt(self.libraries)

    def libraries(self):
        """[(number, movie or show, its folders)]"""
        return [(one["key"], one["type"], [place["path"].replace("\\", "/").rstrip("/") for place in one.get("Location", [])])
                for one in self.ask("GET", "/library/sections").get("Directory", []) if one["type"] in ("movie", "show")]

    @staticmethod
    def files(item):
        return [part["file"].replace("\\", "/") for media in item.get("Media", []) for part in media.get("Part", []) if part.get("file")]

    def videos(self):
        """(path, item) of every film and episode"""
        for number, kind, _ in self.libraries():
            for item in self.ask("GET", f"/library/sections/{number}/all", type=1 if kind == "movie" else 4).get("Metadata", []):
                for path in self.files(item):
                    yield path, item

    def paths(self):
        return {path for path, _ in self.videos()}

    def refresh(self, videos):
        """Ask for a new look at these (server, path, whether the video itself changed). Returns the (server, path) that Plex doesn't know yet."""
        wanted = {f"{self.folders[server]}/{path}": (server, path, inside) for server, path, inside in videos if server in self.folders}
        libraries, known = self.libraries(), {path: item["ratingKey"] for path, item in self.videos() if path in wanted}
        for folder in sorted({path.rsplit("/", 1)[0] for path in wanted if path not in known or wanted[path][2]}):
            for number in [number for number, _, places in libraries if any(f"{folder}/".startswith(place + "/") for place in places)][:1]:
                self.ask("GET", f"/library/sections/{number}/refresh", path=folder)
        # A video that changed has a new date, so a scan reads its tracks again. Plex's own "analyze" would do that too, but it also looks for intros, credits and
        # more at once, whatever the user has set for that. A scan skips a folder in which only subtitles changed, so those are asked for in another way.
        for path, number in known.items():
            if not wanted[path][2]:
                self.ask("GET", f"/library/metadata/{number}", checkFiles=1)  # what Plex does when somebody opens the page of a film: finds subtitles next to it
        return [(server, path) for full, (server, path, _) in wanted.items() if full not in known]

    def now(self):
        """[(path as Plex knows it, seconds, whether it is paused)] of what is being watched"""
        found = []
        for item in self.ask("GET", "/status/sessions").get("Metadata", []):
            if item.get("type") not in ("movie", "episode"):
                continue
            files = self.files(item) or [path for one in self.ask("GET", f"/library/metadata/{item['ratingKey']}").get("Metadata", []) for path in self.files(one)]
            found += [(path, (item.get("viewOffset") or 0) / 1000, (item.get("Player") or {}).get("state") == "paused") for path in files]
        return found

    def shows(self):
        """{(server, folder): IMDb number} of every show"""
        numbers, found = {}, {}
        for number, kind, _ in self.libraries():
            if kind == "show":
                for item in self.ask("GET", f"/library/sections/{number}/all", type=2, includeGuids=1).get("Metadata", []):
                    imdb = next((one["id"][7:] for one in item.get("Guid", []) if re.fullmatch(r"imdb://tt\d+", one.get("id", ""))), "")
                    if imdb:
                        numbers[item["ratingKey"]] = imdb
        for path, item in self.videos():
            for server, folder in self.folders.items():
                if item.get("grandparentRatingKey") in numbers and path.startswith(folder + "/"):
                    found[server, "/".join(path[len(folder) + 1:].split("/")[:2])] = numbers[item["grandparentRatingKey"]]
        return found


class Found(Plex):
    """A server of an account that isn't used yet, so its token is only kept in memory."""

    def __init__(self, ident, name, address, token):
        super().__init__(address, "")
        self.ident, self.name, self.token, self.media, self.has = ident, name, token, "", 0

    def key(self):
        return self.token


class SignIn:
    """Signing in on Plex's own page, for one try. The app never sees a password."""

    def __init__(self, client):
        """client: what Plex knows this app by, always the same."""
        self.client, self.state, self.why, self.servers = client, "waiting", "", []
        pin = self.ask("POST", "/pins", strong="true")
        self.number, code = pin["id"], pin["code"]
        self.link = f"{PAGE}#?" + urllib.parse.urlencode({"clientID": client, "code": code, "context[device][product]": "Subtitle Scraper"})

    def ask(self, method, place, token="", **query):
        headers = {"Accept": "application/json", "X-Plex-Product": "Subtitle Scraper", "X-Plex-Client-Identifier": self.client, **({"X-Plex-Token": token} if token else {})}
        request = urllib.request.Request(f"{ACCOUNT}{place}" + ("?" + urllib.parse.urlencode(query) if query else ""), method=method, headers=headers)
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.loads(answer.read())

    def token(self):
        """What Plex gives the app once the user allowed it. Empty: not yet. None: too late."""
        try:
            return self.ask("GET", f"/pins/{self.number}").get("authToken") or ""
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise

    def look(self, token):
        """Every server of the account, as a Found. The address is empty if none of them works from here."""
        servers = [one for one in self.ask("GET", "/resources", token, includeHttps=1, includeRelay=1) if "server" in (one.get("provides") or "").split(",")]
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            for one in servers:
                places = self.places(one.get("connections") or [])
                good = [place for place, right in zip(places, pool.map(lambda place: self.is_there(place, one["clientIdentifier"]), places)) if right]
                self.servers.append(Found(one["clientIdentifier"], one.get("name") or "Plex", good[0] if good else "", one.get("accessToken") or token))
        return self.servers

    @staticmethod
    def places(connections):
        """Addresses, best first: at home before over the internet, and only those at home without encryption. Plex's own relay comes last."""
        found = []
        for one in sorted(connections, key=lambda one: (bool(one.get("relay")), not one.get("local"))):
            if one.get("uri", "").startswith("https://"):
                found.append(one["uri"].rstrip("/"))
            if one.get("local") and one.get("address"):
                host = f"[{one['address']}]" if ":" in one["address"] else one["address"]
                found.append(f"http://{host}:{one['port']}")
        return list(dict.fromkeys(found))

    @staticmethod
    def is_there(address, ident):
        """Whether this very server answers there. Asked without the token, because another device may have the same address in this network."""
        try:
            with urllib.request.urlopen(urllib.request.Request(address + "/identity", headers={"Accept": "application/json"}), timeout=6) as answer:
                return json.loads(answer.read(100000))["MediaContainer"]["machineIdentifier"] == ident
        except (OSError, ValueError, KeyError, TypeError):
            return False
