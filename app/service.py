"""Another app on the network that is reached with an address and a key."""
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
