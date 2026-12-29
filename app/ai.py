"""Lets an AI with an OpenAI-compatible API say which Chinese a picture subtitle is, and whether a download says the same as the
built-in subtitle. Optional.

The lines and pictures only ever go to the address from the settings.
"""
import base64
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from tracks import ONLY_CANTONESE, ONLY_SIMPLIFIED, ONLY_TRADITIONAL, TAIWANESE

ASK = ("These pictures are lines from one subtitle track of a film. Copy the text of every picture exactly as it is written. Never convert between "
       "Traditional and Simplified Chinese. Then say what the track is: traditional (Traditional Chinese), cantonese (Traditional characters, but "
       "written in Cantonese), simplified (Simplified Chinese), other (another language) or unsure. "
       'Answer only with JSON: {"lines": ["..."], "kind": "..."}')
MATCH = ("You check whether a Chinese subtitle belongs to {name}. Each numbered moment has the built-in subtitle line of the video and the Chinese line that "
         "would be shown at the same time, as text or as a picture. Translations are often free, shorter, or split over neighbouring lines. For every moment "
         "answer yes if the Chinese can be a translation of the built-in line or of a part of it, no if they are about different things, or unsure, for example "
         "when a line is only a name or an exclamation.")
ALONE = ("You check whether a Chinese subtitle belongs to {name}. Below are lines from it. The video has nothing to compare them with, so answer for every "
         "line: yes if it could be from this title, no if it names people or things that belong to something else, or unsure.")
FORM = ("For every moment first copy the Chinese line exactly as it is written, without converting between Traditional and Simplified, then say in a few English "
        "words what it means, and only then judge. kind is what the Chinese lines are: "
        "traditional, cantonese (written in Cantonese), simplified, other or unsure. clean is false only if most lines are unreadable garble or advertising; "
        "titles and credits are fine. wording is whose everyday vocabulary the Chinese uses, whatever the script: taiwan (影片, 軟體, 網路, 品質, 計程車), mainland (視頻, 軟件, "
        "網絡, 質量, 出租車, also when converted to Traditional) or unsure. Say mainland only if at least two words or phrases show it, and list them in words. "
        'Answer only with JSON: {"moments": [{"n": 1, "chinese": "...", "means": "...", "match": "yes"}], "kind": "...", "clean": true, "wording": "...", "words": []}')
PATIENCE = 180     # seconds that one answer may take
REST = 900         # seconds before trying again after the AI didn't answer
EXAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "example.png")  # says 這是測試
WORDS = {401: "key refused", 403: "key refused", 404: "unknown model"}


class NoAnswer(Exception):
    """The AI can't be used right now. The text says why."""


def tidy(address):
    """People paste all kinds of forms of the same address."""
    address = re.sub(r"/(chat/completions|models)$", "", address.strip().rstrip("/"))
    parts = urllib.parse.urlsplit(address)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise ValueError("the address has to start with http:// or https://")
    return address if parts.path else address + "/v1"


class AI:
    def __init__(self, file):
        self.file, self.busy, self.rested, self.simple = file, threading.Lock(), 0, False
        self.models, self.took, self.heard = [], None, []
        try:
            with open(file, encoding="utf-8") as f:
                self.given = json.load(f)
        except (OSError, ValueError):
            self.given = {"address": "", "model": "", "key": ""}
        self.state = "checking" if self.ready else "off"

    @property
    def ready(self):
        return bool(self.given["address"] and self.given["model"])

    def about(self):
        """For the page. The key itself is never shown."""
        return {"address": self.given["address"], "model": self.given["model"], "key": bool(self.given["key"]), "state": self.state,
                "models": self.models, "took": self.took}

    def signature(self):
        return [self.given["address"], self.given["model"]] if self.ready else None

    def connect(self, address, model, key):
        """Use another address, model or key. An empty key keeps the old one, but never for another address."""
        address = tidy(address) if address.strip() else ""
        key = key.strip() or (self.given["key"] if address == self.given["address"] else "")
        self.models = self.models if address == self.given["address"] else []
        self.given = {"address": address, "model": model.strip() if address else "", "key": key if address else ""}
        self.simple, self.rested, self.took = False, 0, None
        if address:
            self.list_models()
            if not self.given["model"] and self.models:
                self.given["model"] = self.models[0]
        part = self.file + ".part"
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(self.given, f)
        os.replace(part, self.file)
        self.test()

    def test(self):
        """Have it read a picture whose text is known."""
        if not self.ready:
            self.state = "needs a model" if self.given["address"] else "off"
            return
        with open(EXAMPLE, "rb") as f:
            picture = base64.b64encode(f.read()).decode()
        began, self.rested = time.monotonic(), 0
        try:
            lines, _ = self.read([picture])
        except NoAnswer:
            return  # read() noted why
        self.took = round(time.monotonic() - began, 1)
        self.state = "connected" if "這是測試" in "".join(lines).replace(" ", "") else "can't read pictures"

    def start(self):
        """After a restart: see if it is still there, without making anyone wait."""
        if self.ready:
            self.list_models()
            if self.state == "checking":
                self.state = "connected" if self.models else "not reachable"

    def request(self, path, body=None, patience=PATIENCE):
        request = urllib.request.Request(self.given["address"] + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
        if self.given["key"]:
            request.add_unredirected_header("Authorization", "Bearer " + self.given["key"])
        with urllib.request.urlopen(request, timeout=patience) as answer:
            return json.loads(answer.read(4_000_000))

    def list_models(self):
        try:
            self.models = sorted(str(m["id"]) for m in self.request("/models", patience=10)["data"])[:200]
        except (OSError, ValueError, KeyError, TypeError):
            self.models = []

    def read(self, pictures):
        """([text of each picture], what the AI thinks the track is). Raises NoAnswer if it can't be asked now."""
        found = self.chat([shown(picture) for picture in pictures] + [said(ASK)])
        return [str(line) for line in found.get("lines") or []], str(found.get("kind", "")).strip().lower()

    def compare(self, name, moments):
        """({number of a moment: (Chinese as the AI read it, yes, no, unsure or lost)}, kind, clean). See MATCH. Raises NoAnswer if it can't be asked now."""
        alone = not any(m["text"] or m["png"] for m in moments)
        content = [said((ALONE if alone else MATCH).format(name=name))]
        for number, m in enumerate(moments, 1):
            for label, text, picture in (("built-in", m["text"], m["png"]), ("Chinese", m["chinese"], m["chinese_png"])):
                if text or picture:
                    content += [said(f"{number}, {label}:"), shown(picture)] if picture else [said(f"{number}, {label}: {text}")]
        found, read = self.chat(content + [said(FORM)]), {}
        for m in found.get("moments") if isinstance(found.get("moments"), list) else []:
            if isinstance(m, dict) and str(m.get("n")).isdigit() and 1 <= int(m["n"]) <= len(moments):
                copy, sent = str(m.get("chinese") or ""), moments[int(m["n"]) - 1]["chinese"]
                # an AI that wants to help may put a line where it fits better, and then its answer says nothing about this moment
                read[int(m["n"]) - 1] = copy, str(m.get("match", "")).strip().lower() if not sent or same_line(copy, sent) else "lost"
        words = [str(word) for word in found["words"][:20]] if isinstance(found.get("words"), list) else []
        spoken = "".join(copy for copy, _ in read.values())  # only words that really are in the lines count
        self.heard = [word for word in dict.fromkeys(words) if len(word) > 1 and word in spoken and word not in TAIWANESE] if str(found.get("wording", "")).strip().lower() == "mainland" else []
        return read, str(found.get("kind", "")).strip().lower(), found.get("clean") is not False

    def chat(self, content):
        """The JSON that the AI answers with, or {} if it answers something else."""
        if time.monotonic() < self.rested:
            raise NoAnswer(self.state)
        given = self.given  # another address may be saved while this one is still being asked
        body, answer = {"model": self.given["model"], "messages": [{"role": "user", "content": content}]}, None
        with self.busy:
            try:
                if not self.simple:
                    try:  # no long thinking, but not every API knows these
                        answer = self.request("/chat/completions", {**body, "temperature": 0, "max_tokens": 3000, "reasoning_effort": "none"})
                    except urllib.error.HTTPError as error:
                        if error.code not in (400, 422):
                            raise
                if answer is None:
                    answer, self.simple = self.request("/chat/completions", body), True
                words = answer["choices"][0]["message"]["content"] or ""
            except urllib.error.HTTPError as error:
                raise self.gone(WORDS.get(error.code, "can't read pictures" if error.code in (400, 413, 415, 422) else f"error {error.code}"), given) from None
            except OSError:
                raise self.gone("not reachable", given) from None
            except (ValueError, KeyError, IndexError, TypeError):
                raise self.gone("gives an answer that can't be used", given) from None
        if given is self.given:
            self.state = "connected"
        return self.understand(words)

    def gone(self, why, given):
        if given is self.given:
            self.state, self.rested = why, time.monotonic() + REST
        return NoAnswer(why)

    @staticmethod
    def understand(words):
        words = re.sub(r"<think>.*?</think>", "", words, flags=re.S)
        try:
            found = json.loads(words[words.index("{"):words.rindex("}") + 1])
            return found if isinstance(found, dict) else {}
        except ValueError:
            return {}


def same_line(one, other):
    one, other = ({c for c in text if c.isalnum()} for text in (one, other))
    return len(one & other) >= 0.6 * len(other)


def said(text):
    return {"type": "text", "text": text}


def shown(picture):
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + picture}}


def decide(lines, kinds):
    """What a track is, if the characters that were read and the AI's own opinion agree. Otherwise unsure."""
    text = "".join(lines)
    simplified, traditional, cantonese = (sum(c in letters for c in text) for letters in (ONLY_SIMPLIFIED, ONLY_TRADITIONAL, ONLY_CANTONESE))
    chinese, last = sum("\u4e00" <= c <= "\u9fff" for c in text), kinds[-1] if kinds else "unsure"
    if traditional >= 4 and traditional >= 10 * simplified and last in ("traditional", "cantonese"):
        # whether ordinary written Chinese is from Taiwan or Hong Kong can't be told, but these characters are only used in one
        return "cantonese" if cantonese >= 4 else "traditional"
    if simplified >= 4 and simplified >= 10 * traditional and last == "simplified":
        return "simplified"
    if last == "other" and lines and not chinese:
        return "other"
    return "unsure"


def agrees(answers, pictures, alone, voices=False):
    """What the AI's answers about a download add up to: (True, False or None for not sure yet, why).

    answers: [what compare() returned]. pictures: the Chinese is a picture subtitle, so which Chinese it is has to be read as well.
    voices: every line starts with a voice, so it belongs to this video, and without anything to compare with only the words are judged.
    """
    marks = [mark for read, _, _ in answers for _, mark in read.values()]
    yes, no = marks.count("yes"), marks.count("no")
    dirty = sum(not clean for _, _, clean in answers)
    if dirty > (alone and voices):
        return False, "the text is garbled or advertising"
    if pictures:
        kind = decide([text for read, _, _ in answers for text, _ in read.values()], [kind for _, kind, _ in answers])
        if kind in ("simplified", "cantonese", "other"):
            return False, {"simplified": "it is Simplified Chinese", "cantonese": "it is written in Cantonese", "other": "it isn't Chinese"}[kind]
        if kind == "unsure":
            return None, "it isn't sure that this is Traditional Chinese"
    if alone and voices and 2 * no <= len(marks):  # a few wrong guesses about names don't matter then
        return (None, "the text may be garbled or advertising") if dirty and len(answers) < 3 else (True, "it goes with the voices, and nothing speaks against the words")
    if alone:  # hardly any line names something, and there is nothing to compare with, so a no is only a doubt
        return (True, "nothing speaks against it") if yes + marks.count("unsure") >= 5 and no <= 1 else (None, "the lines may be from something else")
    if yes >= 5 and yes >= 3 * no:
        return True, f"{yes} of {yes + no} lines say the same as the built-in subtitle"
    if no >= 4 and no > yes:
        return False, f"{no} of {yes + no} lines say something else than the built-in subtitle"
    return None, f"only {yes} of {yes + no} lines clearly say the same as the built-in subtitle"
