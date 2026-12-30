"""Tells Jellyfin to look again at a video whose subtitles changed, and asks it which IMDb number a show has."""
import json
import urllib.parse
import urllib.request

from service import Player


def path_of(item):
    return (item.get("Path") or "").replace("\\", "/")  # Jellyfin may run on Windows


class Jellyfin(Player):
    def paths(self):
        return {path_of(item) for item in self.items("Movie,Episode")}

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

    def now(self):
        """[(path as Jellyfin knows it, seconds, whether it is paused)] of what is being watched"""
        return [(path_of(session["NowPlayingItem"]), ((session.get("PlayState") or {}).get("PositionTicks") or 0) / 1e7, bool((session.get("PlayState") or {}).get("IsPaused")))
                for session in self.ask("GET", "/Sessions") or [] if session.get("NowPlayingItem")]

    def shows(self):
        """{(server, folder): IMDb number} of every show"""
        found = {}
        for item in self.items("Series", "Path,ProviderIds"):
            imdb = (item.get("ProviderIds") or {}).get("Imdb", "")
            for server, folder in self.folders.items():
                if imdb.startswith("tt") and path_of(item).startswith(folder + "/"):
                    found[server, path_of(item)[len(folder) + 1:]] = imdb
        return found
