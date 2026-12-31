"""Hands a link over to the user's own agent through a webhook. The app itself never opens the link."""
import hashlib
import hmac
import json
import re
import time
import urllib.error
import urllib.request
import uuid

from service import Service

PROMPT = "Get the Chinese subtitles for {title}, {episodes}.\nTaiwan version only.\n\n{downloadlink}\n\nHand the files in to Subtitle Scraper when you have them."
NAMES = ("title", "episodes", "downloadlink", "version")
LONGEST = 4000  # letters in a prompt


class Stay(urllib.request.HTTPRedirectHandler):
    """A signed request only goes to the address that the user typed."""

    def redirect_request(self, *_):
        return None


class Agent(Service):
    def __init__(self, key_file, name="", address="", prompt="", state=""):
        super().__init__(address, key_file)
        self.name, self.prompt, self.state = name, prompt or PROMPT, (state or "checking") if address else "off"  # as it was last seen: a test by itself could look like a job
        self.open = urllib.request.build_opener(Stay).open

    def use(self, name, address, key, prompt):
        name, prompt = " ".join(name.split())[:30], prompt.replace("\r\n", "\n").strip()
        if address.strip() and "{downloadlink}" not in prompt:
            raise ValueError("the prompt needs {downloadlink}, or your agent doesn't know what to get")
        if len(prompt) > LONGEST:
            raise ValueError("that prompt is too long")
        self.connect(address, key)
        self.name, self.prompt = name or "Agent", prompt or PROMPT
        self.test()

    def fill(self, values):
        """The prompt with the names in it replaced. What is put in isn't looked at again."""
        tidy = {name: re.sub(r"[\x00-\x1f\x7f]+", " ", str(values.get(name, ""))).strip() for name in NAMES}
        return re.sub(r"\{(" + "|".join(NAMES) + r")\}", lambda found: tidy[found[1]], self.prompt)

    def post(self, event, **more):
        """Signed together with the time, so that nobody can send it once more later."""
        body, now, ident = json.dumps({"event_type": event, **more}, ensure_ascii=False).encode(), str(int(time.time())), uuid.uuid4().hex
        headers = {"Content-Type": "application/json", "User-Agent": "Subtitle-Scraper", "X-Request-ID": ident}
        if self.key():
            headers.update({"X-Webhook-Timestamp": now, "X-Webhook-Signature-V2": hmac.new(self.key().encode(), f"{now}.".encode() + body, hashlib.sha256).hexdigest()})
        with self.open(urllib.request.Request(self.address, body, headers), timeout=20) as answer:
            answer.read(10000)

    def attempt(self, ask):
        if not self.address:
            return "off"
        try:
            ask()
            return "connected"
        except urllib.error.HTTPError as error:
            return {401: "key refused", 403: "key refused", 404: "unknown address"}.get(error.code, "not reachable")
        except (OSError, ValueError):
            return "not reachable"

    def test(self):
        """An event of its own, so that an agent that only listens to "subtitles" ignores it once the secret was right."""
        self.state = self.attempt(lambda: self.post("test", prompt="This is only a test of the connection. There is nothing to do."))
        return self.state

    def hand_over(self, values):
        self.state = self.attempt(lambda: self.post("subtitles", prompt=self.fill(values), **{name: str(values.get(name, "")) for name in NAMES}))
        if self.state != "connected":
            raise ValueError({"key refused": f"{self.name} refused the secret", "unknown address": f"{self.name} doesn't know that address"}.get(self.state, f"{self.name} can't be reached"))

    def about(self):
        """For the page. The secret itself is never shown."""
        return {"name": self.name, "address": self.address, "key": bool(self.key()), "prompt": self.prompt, "state": self.state}
