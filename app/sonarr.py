"""Asks Sonarr for the page of every show, for a link, and Sonarr and Radarr for the language that something was made in. Nothing is ever changed or downloaded there."""
import json
import urllib.request

from service import Service
from trim import by_name


class Sonarr(Service):
    ask, top = "series", "tv"

    def __init__(self, address, key_file):
        super().__init__(address, key_file)
        self.origins = {}  # {folder in the library: language}
        self.pages, self.state = {}, "checking" if address else "no key"

    def test(self):
        self.state = self.attempt(self.learn)
        if self.state == "no key":
            self.pages = {}

    def learn(self):
        request = urllib.request.Request(f"{self.address}/api/v3/{self.ask}", headers={"X-Api-Key": self.key()})
        with urllib.request.urlopen(request, timeout=30) as answer:
            shows = json.loads(answer.read())
        # Sonarr may name the media folder in another way, so only the last part of the path counts
        self.pages = {self.name(show): show["titleSlug"] for show in shows}
        self.origins = {f"{self.top}/{self.name(show)}": language for show in shows for language in [by_name((show.get("originalLanguage") or {}).get("name"))] if language}

    @staticmethod
    def name(show):
        return show["path"].replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]

    def link(self, folder):
        """The page of a show, or Sonarr itself if that isn't known. folder: tv/Banshee (2013)"""
        page = self.pages.get(folder.rsplit("/", 1)[-1])
        return f"{self.address}/series/{page}" if self.address and page else self.address

    def about(self):
        return {"address": self.address, "key": bool(self.key()), "state": self.state, "shows": len(self.pages)}


class Radarr(Sonarr):
    ask, top = "movie", "movies"
