"""Another app on the network that is reached with an address and a key."""
import collections
import os
import re
import urllib.error
import urllib.parse


class Service:
    def __init__(self, address, key_file):
        self.address, self.key_file = address.rstrip("/"), key_file

    def key(self):
        try:
            with open(self.key_file, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    def set_key(self, key):
        """Kept in a file that only this app can read. It is never shown or logged."""
        part = self.key_file + ".part"
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(key.strip())
        os.replace(part, self.key_file)

    def connect(self, address, key):
        """Use another address or key. An empty key keeps the old one, but never for another address."""
        address = re.sub(r"/web(/.*)?$", "", address.strip().rstrip("/"))
        parts = urllib.parse.urlsplit(address)
        if address and (parts.scheme not in ("http", "https") or not parts.hostname):
            raise ValueError("the address has to start with http:// or https://")
        if key.strip() or address != self.address:
            self.set_key(key)
        self.address = address

    def attempt(self, ask):
        """connected, no key, key refused or not reachable"""
        if not self.key() or not self.address:
            return "no key"
        try:
            ask()
            return "connected"
        except urllib.error.HTTPError as error:
            return "key refused" if error.code in (401, 403) else "not reachable"
        except (OSError, ValueError, KeyError, TypeError):
            return "not reachable"


class Player(Service):
    """An app that plays the videos: Jellyfin or Plex."""

    def __init__(self, address, key_file):
        super().__init__(address, key_file)
        self.folders = {}  # {server: how the other app names that server's media folder}

    def paths(self):
        """The path of every film and episode, as the other app knows it."""
        raise NotImplementedError

    def match(self, videos, folder):
        """(folder, how many of these videos the other app has in it, the path of one of them). An empty folder is found by the names of the files."""
        known = self.paths()
        if not folder:
            ours, places = set(videos), collections.Counter()
            for path in known:
                for top in re.finditer(r"/(?=(?:movies|tv)/)", path):
                    if path[top.end():] in ours:
                        places[path[:top.start()]] += 1
            folder = places.most_common(1)[0][0] if places else ""
        found = sorted(path for path in videos if f"{folder}/{path}" in known) if folder else []
        return folder, len(found), f"{folder}/{found[0]}" if found else ""
