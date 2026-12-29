"""Tells Jellyfin to look again at a video whose subtitles changed, and asks it which IMDb number a show has."""
import collections
import json
import re
import urllib.parse
import urllib.request

from service import Service


def path_of(item):
    return (item.get("Path") or "").replace("\\", "/")  # Jellyfin may run on Windows


class Jellyfin(Service):
    def __init__(self, address, key_file):
        super().__init__(address, key_file)
        self.folders = {}  # {server: how Jellyfin names that server's media folder}

    def match(self, videos, folder):
        """(folder, how many of these videos Jellyfin has in it, the path of one of them). An empty folder is found by the names of the files."""
        known = {path_of(item) for item in self.items("Movie,Episode")}
        if not folder:
            ours, places = set(videos), collections.Counter()
            for path in known:
                for top in re.finditer(r"/(?=(?:movies|tv)/)", path):
                    if path[top.end():] in ours:
                        places[path[:top.start()]] += 1
            folder = places.most_common(1)[0][0] if places else ""
        found = sorted(path for path in videos if f"{folder}/{path}" in known) if folder else []
        return folder, len(found), f"{folder}/{found[0]}" if found else ""

    def ask(self, method, path, **query):
        address = f"{self.address}{path}" + ("?" + urllib.parse.urlencode(query) if query else "")
        request = urllib.request.Request(address, method=method, headers={"Authorization": f'MediaBrowser Token="{self.key()}"'})
        with urllib.request.urlopen(request, timeout=60) as answer:
            data = answer.read()
        return json.loads(data) if data[:1] in (b"{", b"[") else None

    def state(self):
        return self.attempt(lambda: self.ask("GET", "/System/Info"))

    def items(self, kinds, fields="Path"):
        return self.ask("GET", "/Items", Recursive="true", IncludeItemTypes=kinds, Fields=fields,
                        EnableImages="false", EnableUserData="false")["Items"]

    def refresh(self, videos):
        """Ask for a new look at these (server, path) videos. Returns the ones that Jellyfin doesn't know yet."""
        wanted = {f"{self.folders[server]}/{path}": (server, path) for server, path in videos if server in self.folders}
        unknown = dict(wanted)
        for item in self.items("Movie,Episode"):
            path = path_of(item)
            if path in wanted:
                self.ask("POST", f"/Items/{item['Id']}/Refresh", metadataRefreshMode="FullRefresh", imageRefreshMode="Default",
                         replaceAllMetadata="false", replaceAllImages="false")
                unknown.pop(path, None)
        return list(unknown.values())

    def watching(self):
        """Whether someone is watching something right now, also if it is paused."""
        return any(session.get("NowPlayingItem") for session in self.ask("GET", "/Sessions") or [])

    def shows(self):
        """{(server, folder): IMDb number} of every show"""
        found = {}
        for item in self.items("Series", "Path,ProviderIds"):
            imdb = (item.get("ProviderIds") or {}).get("Imdb", "")
            for server, folder in self.folders.items():
                if imdb.startswith("tt") and path_of(item).startswith(folder + "/"):
                    found[server, path_of(item)[len(folder) + 1:]] = imdb
        return found
