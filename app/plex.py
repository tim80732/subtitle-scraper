"""Tells Plex to look again at a video that changed or got a subtitle, and asks it what is being watched."""
import json
import re
import urllib.parse
import urllib.request

from service import Player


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
        for folder in sorted({path.rsplit("/", 1)[0] for path in wanted}):  # finds new videos and new subtitles
            for number in [number for number, _, places in libraries if any(f"{folder}/".startswith(place + "/") for place in places)][:1]:
                self.ask("GET", f"/library/sections/{number}/refresh", path=folder)
        for path, (_, _, inside) in wanted.items():
            if inside and path in known:  # a scan alone keeps the old list of tracks
                self.ask("PUT", f"/library/metadata/{known[path]}/analyze")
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
