"""Tells Jellyfin to look again at a video whose subtitles changed, and asks it which IMDb number a show has."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request


class Jellyfin:
    def __init__(self, address, key_file):
        self.address, self.key_file = address.rstrip("/"), key_file
        self.folders = {}  # {server: how Jellyfin names that server's media folder}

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

    def ask(self, method, path, **query):
        address = f"{self.address}{path}" + ("?" + urllib.parse.urlencode(query) if query else "")
        request = urllib.request.Request(address, method=method, headers={"Authorization": f'MediaBrowser Token="{self.key()}"'})
        with urllib.request.urlopen(request, timeout=60) as answer:
            data = answer.read()
        return json.loads(data) if data[:1] in (b"{", b"[") else None

    def state(self):
        """connected, no key, key refused or not reachable"""
        if not self.key() or not self.address:
            return "no key"
        try:
            self.ask("GET", "/System/Info")
            return "connected"
        except urllib.error.HTTPError as error:
            return "key refused" if error.code in (401, 403) else "not reachable"
        except (OSError, ValueError):
            return "not reachable"

    def items(self, kinds, fields="Path"):
        return self.ask("GET", "/Items", Recursive="true", IncludeItemTypes=kinds, Fields=fields,
                        EnableImages="false", EnableUserData="false")["Items"]

    def refresh(self, videos):
        """Ask for a new look at these (server, path) videos. Returns the ones that Jellyfin doesn't know yet."""
        wanted = {f"{self.folders[server]}/{path}": (server, path) for server, path in videos if server in self.folders}
        unknown = dict(wanted)
        for item in self.items("Movie,Episode"):
            if item.get("Path") in wanted:
                self.ask("POST", f"/Items/{item['Id']}/Refresh", metadataRefreshMode="FullRefresh", imageRefreshMode="Default",
                         replaceAllMetadata="false", replaceAllImages="false")
                unknown.pop(item["Path"], None)
        return list(unknown.values())

    def shows(self):
        """{(server, folder): IMDb number} of every show"""
        found = {}
        for item in self.items("Series", "Path,ProviderIds"):
            imdb = (item.get("ProviderIds") or {}).get("Imdb", "")
            for server, folder in self.folders.items():
                if imdb.startswith("tt") and item.get("Path", "").startswith(folder + "/"):
                    found[server, item["Path"][len(folder) + 1:]] = imdb
        return found
