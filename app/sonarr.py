"""Asks Sonarr for the address of the page of every show, for a link. Nothing is ever changed or downloaded there."""
import json
import urllib.request

from service import Service


class Sonarr(Service):
    def __init__(self, address, key_file):
        super().__init__(address, key_file)
        self.pages, self.state = {}, "checking" if address else "no key"

    def test(self):
        self.state = self.attempt(self.learn)
        if self.state == "no key":
            self.pages = {}

    def learn(self):
        request = urllib.request.Request(self.address + "/api/v3/series", headers={"X-Api-Key": self.key()})
        with urllib.request.urlopen(request, timeout=30) as answer:
            shows = json.loads(answer.read())
        # Sonarr may name the media folder in another way, so only the last part of the path counts
        self.pages = {show["path"].replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]: show["titleSlug"] for show in shows}

    def link(self, folder):
        """The page of a show, or Sonarr itself if that isn't known. folder: tv/Banshee (2013)"""
        page = self.pages.get(folder.rsplit("/", 1)[-1])
        return f"{self.address}/series/{page}" if self.address and page else self.address

    def about(self):
        return {"address": self.address, "key": bool(self.key()), "state": self.state, "shows": len(self.pages)}
