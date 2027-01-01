"""Works on one server's own disks: knows which subtitles each video has, saves the built-in ones next to it, and puts
chosen downloads in place. A video itself is only changed where the user wants that: the label of a Chinese track, or without
tracks that nobody needs, and then what stays is compared with the original first.
No subtitle is overwritten: a replaced one moves to a backup first.

The app behind the page sends work and settings in its answers. Results go back with the next question and are kept until received.
"""
import base64
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import traceback
import uuid

import labels
import trim
from ai import NoAnswer, decide
from lead import PIECES, judge, words
from mkv import Mkv, NotIndexed
from reference import excerpt, from_file, from_sound, glimpses, heard, lines_by_index, list_tracks, moved, pictures, probe, reference, side_by_side, subtitles, trusted
from store import Store
from subs import adverts, decode, marked, parse, rewrite, write_srt
from timing import correction, trouble
from tracks import PICTURE, TEXT, classify, pick, script_of
from voices import FEWEST, Change

FOLDERS = ("movies", "tv")
VIDEO, SUBTITLE = (".mkv", ".mp4", ".m4v"), (".srt", ".ass", ".ssa", ".sup")
EXTRAS = re.compile(r"extras|featurettes|behind the scenes|deleted scenes|interviews|scenes|shorts|trailers|other|samples?|backdrops", re.I)
EXTRA = re.compile(r"[-.](trailer|sample|featurette|behindthescenes|deleted|interview|scene|short|other)\.\w+$")
# words in a subtitle's file name, after the video's own name
CHINESE, UNCLEAR = {"zh-tw", "zh-hant", "zh_tw", "cht", "zt", "zht", "tc"}, {"zh", "chi", "zho", "chinese"}
ENGLISH = {"en", "eng", "english", "en-us", "en-gb"}
WANTED = (("zh", "zh-TW", ("zh", "check")), ("en", "en", ("en",)))
WORDS = {"zh": "Chinese", "en": "English"}
LONGEST = 3 * 3600  # seconds that reading one video may take
SCAN_AT = "05:20"
QUIET = 120             # seconds that a video must have been left alone before its label is changed, because it may still be copied
TORRENTS = 1800         # seconds between looks whether a torrent still uses a video
KEPT = 30 * 86400       # seconds that a subtitle which was replaced stays in the backups
FAR = 0.6               # seconds by which a download is moved to go with the subtitle inside the video, if the voices don't tell. Less can be a choice of whoever made that one
CHANGES = ("cleaned up", "timing fixed", "delay set")  # what was done to a file that was there already, as the history starts it
TURNS, PICTURES = 3, 8  # how often the LLM gets other lines of a track when it isn't sure, and how many each time
SCHEMA = """
CREATE TABLE IF NOT EXISTS videos(path TEXT PRIMARY KEY, stamp TEXT, tracks TEXT, known TEXT, tried TEXT, pair TEXT, problem TEXT);
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, path TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT);
CREATE TABLE IF NOT EXISTS labels(id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT, nth INTEGER, number INTEGER, kind TEXT, old TEXT, who TEXT, at REAL,
    state TEXT, note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS placed(id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT, name TEXT, sha256 TEXT, away TEXT, source TEXT, at REAL, state TEXT);
CREATE TABLE IF NOT EXISTS marks(path TEXT PRIMARY KEY, stamp TEXT, count INTEGER);
CREATE TABLE IF NOT EXISTS sounds(path TEXT PRIMARY KEY, stamp TEXT, tracks TEXT);
CREATE TABLE IF NOT EXISTS steps(path TEXT PRIMARY KEY, stamp TEXT, change TEXT);
CREATE TABLE IF NOT EXISTS trust(path TEXT PRIMARY KEY, stamp TEXT, state TEXT);
"""


class Trouble(Exception):
    """Something the user should read. The text is shown on the page."""


class Broken(Trouble):
    """Reading a video failed. Several of these in a row point to a problem with the disk or the server."""


class Later(Exception):
    """This can't be done right now. The job stays and is tried again after some seconds."""

    def __init__(self, seconds):
        super().__init__("waiting")
        self.seconds = seconds


def timed(raw, kind):
    """The lines of a subtitle that are on screen for some time."""
    return [line for line in parse(raw, kind) if line[1] > line[0]]


GIVEN = re.compile(r".+\.(?:srt|ass|ssa|sup|zip|rar|7z)(?:, |$)", re.I)  # a download is known by its kind, and what the user handed in by its name

class Engine:
    def __init__(self, name, media, config, fetch, ai):
        """fetch(file id) returns a file that the app wants to have placed. ai: see ai.py."""
        self.ai, self.later, self.ours, self.writing = ai, {}, {}, threading.Lock()
        self.name, self.media, self.config, self.fetch = name, os.path.realpath(media), config, fetch
        self.stage = os.path.join(config, "stage")
        shutil.rmtree(self.stage, ignore_errors=True)
        os.makedirs(self.stage)
        self.store, self.wake, self.row = Store(os.path.join(config, "engine.db"), SCHEMA), threading.Condition(), threading.RLock()
        self.store.write("UPDATE placed SET source = replace(source, 'checked by the AI', 'checked by the LLM') WHERE source LIKE '%checked by the AI%'")  # as it was called up to 1.3
        self.ident = self.store.setting("ident") or self.store.set("ident", uuid.uuid4().hex)
        self.keep, self.save_new = self.store.setting("keep", {"zh": True, "en": True}), self.store.setting("save_new", True)
        self.fix_labels = self.store.setting("fix_labels", False)
        self.paused, self.stopped, self.failures = self.store.setting("paused", False), "", 0
        self.trim_new, self.origins = self.store.setting("trim_new", False), self.store.setting("origins", {})
        self.mine, self.shown = threading.local(), {}  # which worker this is, and what advert_lines() found
        self.now, self.scripts, self.halt, self.played = {}, {}, "", lambda path: False  # played: whether someone is watching a video
        left = self.store.setting("part", "")  # a copy that wasn't finished before a restart
        if left.endswith(".part") and os.path.realpath(left).startswith(self.media + os.sep) and os.path.isfile(left):
            os.unlink(left)

    # --- talking to the app ---------------------------------------------------------------------
    def outgoing(self):
        messages, size = [], 0
        for ident, body in self.store.read("SELECT id, body FROM messages ORDER BY id LIMIT 50"):
            size += len(body)
            if messages and size > 4_000_000:
                break
            messages.append({"id": ident, **json.loads(body)})
        state = self.state()
        busy = state["now"] or messages or (state["waiting"] and not (self.paused or self.stopped))
        return {"server": self.name, "engine": self.ident, "book": self.store.setting("book"),
                "last": self.store.setting("last", 0), "hold": 0 if busy else 20, "state": state, "messages": messages}

    def incoming(self, reply):
        with self.store.together():
            if reply["book"] != self.store.setting("book"):  # a new app database counts from the start again
                self.store.set("book", reply["book"])
                self.store.set("last", 0)
            if self.store.one("SELECT 1 FROM messages WHERE id <= ?", reply["received"]):
                self.store.write("DELETE FROM messages WHERE id <= ?", reply["received"])
            last = self.store.setting("last", 0)
            for command in reply["commands"]:
                if command["id"] > last:
                    last = command["id"]
                    self.accept(command)
            self.store.set("last", last)
            wanted = reply["settings"]
            self.keep, self.save_new = self.store.set("keep", wanted["keep"]), self.store.set("save_new", wanted["save_new"])
            self.fix_labels = self.store.set("fix_labels", wanted["fix_labels"])
            self.trim_new, self.origins = self.store.set("trim_new", wanted["trim_new"]), self.store.set("origins", wanted["origins"])
            if self.paused and not wanted["paused"]:
                self.stopped, self.failures = "", 0
            self.paused = self.store.set("paused", wanted["paused"])
        self.sweep()
        self.nudge()

    def accept(self, command):
        """Put work in the queue, unless the same thing is still waiting there."""
        kind, path, running = command["kind"], command.get("path", ""), [job["job"] for job in list(self.now.values())]
        waiting = [i for i, in self.store.read("SELECT id FROM jobs WHERE kind = ? AND path = ?", kind, path) if i not in running]
        if kind == "reference":  # only the latest question is still waited for
            for ident in waiting:
                self.store.write("DELETE FROM jobs WHERE id = ?", ident)
        elif kind in ("save", "renew", "scan", "identify", "relabel", "trim", "trimnew", "check") and waiting:
            return
        self.store.write("INSERT INTO jobs(kind, path, body) VALUES(?, ?, ?)", kind, path, json.dumps(command))

    def state(self):
        now, moment = [dict(job) for job in list(self.now.values())], time.time()
        put_off = sum(until > moment for until in list(self.later.values()))
        return {"now": now, "stopped": self.stopped, "waiting": max(0, self.store.one("SELECT count(*) FROM jobs")[0] - len(now) - put_off),
                "scanned": self.store.setting("scanned")}

    def tell(self, **message):
        self.store.write("INSERT INTO messages(body) VALUES(?)", json.dumps(message))

    def nudge(self):
        with self.wake:
            self.wake.notify_all()

    # --- the library ----------------------------------------------------------------------------
    def full(self, relative):
        path = os.path.realpath(os.path.join(self.media, relative))
        if os.path.relpath(path, self.media).split(os.sep)[0] not in FOLDERS or not path.lower().endswith(VIDEO):
            raise Trouble("that isn't a video in the library")
        if not os.path.isfile(path):
            raise Trouble("the video isn't there any more")
        return path

    def videos(self):
        """(path inside the library, names in the same folder)"""
        for folder in FOLDERS:
            for where, folders, names in os.walk(os.path.join(self.media, folder)):
                folders[:] = sorted(f for f in folders if not f.startswith(".") and not EXTRAS.fullmatch(f))
                for name in sorted(names):
                    if name.lower().endswith(VIDEO) and not name.startswith(".") and not EXTRA.search(name):
                        yield os.path.relpath(os.path.join(where, name), self.media).replace(os.sep, "/"), names

    def beside(self, relative, names=None):
        """Subtitle files next to a video, best first. Files with only the forced lines don't count."""
        folder, video = os.path.split(os.path.join(self.media, relative))
        names = os.listdir(folder) if names is None else names
        base, found = os.path.splitext(video)[0], {"zh": [], "en": []}
        # another version of the same film, whose name starts the same way
        others = tuple(b for b in (os.path.splitext(n)[0] for n in names if n.lower().endswith(VIDEO)) if len(b) > len(base))
        for name in sorted(names):
            if not name.startswith(base) or not name.lower().endswith(SUBTITLE) or name[len(base)] not in "._" or name.startswith(others):
                continue
            words = {t.lower() for t in name[len(base):].split(".")[1:-1]}
            if "forced" in words:
                continue
            if words & CHINESE or ((words & UNCLEAR or not words) and self.traditional(os.path.join(folder, name), words)):
                found["zh"].append(name)
            elif words & ENGLISH:
                found["en"].append(name)
        for language, label, _ in WANTED:
            found[language].sort(key=lambda n: not n[len(base):].startswith(f".{label}."))
        return found

    def traditional(self, path, words):
        """For a file whose name doesn't say which Chinese it holds: its text decides."""
        if path.lower().endswith(".sup"):
            return bool(words)
        info = os.stat(path)
        key = (path, info.st_size, info.st_mtime_ns)
        if key not in self.scripts:
            with open(path, "rb") as f:
                self.scripts[key] = script_of(decode(f.read(4_000_000))) == "traditional"
        return self.scripts[key]

    def update(self, relative, names=None):
        """Look at one video again. Returns what the app needs to know about it."""
        with self.row:  # two workers may be busy with the same video
            return self.look_again(relative, names)

    def look_again(self, relative, names):
        full = self.full(relative)
        info = os.stat(full)
        stamp = f"{info.st_size}:{int(info.st_mtime)}"  # whole seconds: moving a file to another disk may drop the rest
        old = self.store.one("SELECT stamp, tracks, known, tried, pair, problem FROM videos WHERE path = ?", relative)
        if old and old[0] == stamp:
            tracks, known, (tried, pair, problem) = json.loads(old[1]), json.loads(old[2]), old[3:]
        else:
            if old and old[0].split(":")[0] != stamp.split(":")[0]:  # another video under the same name. What the app does to a video itself is noted at once
                self.accept({"kind": "renew", "path": relative, "before": self.came_with(relative, json.loads(old[1]), json.loads(old[2]))})
            tracks, known, tried, pair, problem = list_tracks(full), {}, "", "", ""
            self.store.write("DELETE FROM labels WHERE path = ? AND state IN ('waiting', 'failed', 'unsure')", relative)
            self.store.write("UPDATE labels SET state = 'old' WHERE path = ? AND state = 'done'", relative)  # that was another video
            if self.unclear(relative, tracks):
                self.accept({"kind": "identify", "path": relative})
        beside, have = self.beside(relative, names), {}
        unsaved = [language for language, _, _ in self.todo(tracks, known, beside)] if tried != stamp else []
        inside = [(t["codec"], self.kind(t, known)) for t in self.whole(tracks)]
        for language, _, kinds in WANTED:
            # a text track without a clear label is read when it gets saved, so the user only has to look at pictures
            have[language] = ("file" if beside[language] else "inside" if language in unsaved or any(kind == kinds[0] for _, kind in inside)
                              else "check" if any(codec == PICTURE and kind in kinds[1:] for codec, kind in inside) else "")
        pair, problem = self.check_pair(full, beside, pair, problem)
        new = (stamp, json.dumps(tracks), json.dumps(known), tried, pair, problem)
        self.sounds(relative, full, stamp)
        if new != old:
            self.store.write("INSERT OR REPLACE INTO videos VALUES(?, ?, ?, ?, ?, ?, ?)", relative, *new)
        own = have["zh"] == "file" and any(kind == "zh" for _, kind in inside) and not self.downloaded(relative)  # it came with the video, so the app doesn't look for faults in it
        return {"path": relative, "stamp": stamp, "zh": have["zh"], "en": have["en"], "problem": "" if own else problem, "unsaved": unsaved,
                "inside": any(kind == "zh" for _, kind in inside), "own": own, "marks": self.markings(full, relative, beside), "ask": self.question(relative, tracks, known, have["zh"])}

    def came_with(self, relative, tracks, known):
        """The languages whose files next to a video were saved from it, by the tracks that it had."""
        found = {self.kind(track, known) for track in tracks if track["codec"] in TEXT}
        return [language for language in ("zh", "en") if language in found and not (language == "zh" and self.downloaded(relative))]

    def renew(self, relative, body):
        """The video was replaced by another one with the same name: save its own subtitles in place of those from the old one. Any other file stays."""
        beside = self.beside(relative)
        old = {language: beside[language] for language in body["before"] if beside[language]}
        return {**self.save(relative, {"old": old}), "had": bool(beside["zh"])}

    def downloaded(self, relative):
        """Whether the Chinese file next to a video was put there by the app, and not saved from the video."""
        return any(not source.startswith(CHANGES) for source, in self.store.read("SELECT source FROM placed WHERE path = ? AND state != 'undone'", relative))

    def came_from(self, relative):
        """Where the Chinese file that the app put next to a video is from: r3sub or upload. Empty if it wasn't the app."""
        for source, in self.store.read("SELECT source FROM placed WHERE path = ? AND state = 'done' ORDER BY id DESC", relative):
            if not source.startswith(CHANGES):  # only what was done to it later
                return "upload" if GIVEN.match(source) else "r3sub"
        return ""

    def sounds(self, relative, full, stamp):
        """All tracks of an .mkv, as trim.py tells them, read once for every version. Empty for other files."""
        if not relative.lower().endswith(".mkv"):
            return []
        row = self.store.one("SELECT stamp, tracks FROM sounds WHERE path = ?", relative)
        if row and row[0] == stamp:
            return json.loads(row[1])
        try:
            found = trim.read(full)
        except NotIndexed:
            found = []
        self.store.write("INSERT OR REPLACE INTO sounds VALUES(?, ?, ?)", relative, stamp, json.dumps(found))
        return found

    def markings(self, full, relative, beside):
        """How many lines of the Chinese file are adverts or marks of whoever made it, looked up once for every version. At least 1 for an ASS file."""
        name = beside["zh"][0] if beside["zh"] else ""
        kind = name.rsplit(".", 1)[-1].lower()
        if kind not in ("srt", "ass", "ssa"):
            return 0
        path = os.path.join(os.path.dirname(full), name)
        info = os.stat(path)
        stamp, row = f"2:{name}:{info.st_size}:{info.st_mtime_ns}", self.store.one("SELECT stamp, count FROM marks WHERE path = ?", relative)
        if row and row[0] == stamp:
            return row[1]
        count = 0
        with contextlib.suppress(ValueError, IndexError):  # an empty or damaged file
            with open(path, "rb") as f:
                lines = parse(f.read(20_000_000), kind)
            count = max(len(marked(lines)) if lines else 0, kind != "srt")
        self.store.write("INSERT OR REPLACE INTO marks VALUES(?, ?, ?)", relative, stamp, int(count))
        return int(count)

    def advert_lines(self, relative):
        """[(seconds, words)] of what clean() would take out, to show it before. One that is typed letter by letter is only told as a whole."""
        row = self.store.one("SELECT stamp FROM marks WHERE path = ? AND count > 0", relative)
        if not row:
            return []
        if self.shown.get(relative, ("",))[0] != row[0]:
            found = []
            with contextlib.suppress(OSError, ValueError, IndexError, Trouble):
                raw, kind, _ = self.file_of(os.path.dirname(self.full(relative)), row[0].split(":", 1)[1].rsplit(":", 2)[0])
                found = adverts(parse(raw, kind))
            self.shown[relative] = row[0], [(round(start, 1), words[:200]) for start, words, _ in found]
        return self.shown[relative][1]

    def clean(self, relative, body):
        """Take adverts and marks out of the Chinese file, and make it an SRT. Words and timing stay. The old file is kept, so it can be undone.

        keep: which ones of advert_lines() the user wants to stay."""
        full, beside = self.full(relative), self.beside(relative)
        if not self.markings(full, relative, beside):
            raise Trouble("there is nothing to clean up any more")
        old = beside["zh"][0]
        with open(os.path.join(os.path.dirname(full), old), "rb") as f:
            raw = f.read()
        kind = old.rsplit(".", 1)[1].lower()
        found = adverts(parse(raw, kind))
        stay = [number for n, (_, _, numbers) in enumerate(found) if n in (body.get("keep") or ()) for number in numbers]
        gone, new = sum(len(numbers) for *_, numbers in found) - len(stay), rewrite(raw, kind, Change({}), stay)
        if not gone and kind == "srt":
            raise Trouble("nothing was picked to take out")
        if not parse(new, "srt"):
            raise Trouble("nothing would be left of this subtitle")
        name, away = self.place(relative, "zh-TW", "srt", new, [old])
        mark = hashlib.sha256(new).hexdigest()
        words = ", ".join(filter(None, (f"{gone} line{'' if gone == 1 else 's'} left out" if gone else "", "saved as SRT" if kind != "srt" else "")))
        self.store.write("INSERT INTO placed(path, name, sha256, away, source, at, state) VALUES(?, ?, ?, ?, ?, ?, 'done')", relative, name, mark,
                         json.dumps([away, [old]]), "cleaned up: " + words, time.time())
        return {"video": self.update(relative), "words": words, "kept": len(stay), "file": mark}

    def tracks_of(self, relative):
        """(tracks, what is known about them) as update() stored them."""
        return (json.loads(x) for x in self.store.one("SELECT tracks, known FROM videos WHERE path = ?", relative))

    @staticmethod
    def kind(track, known):
        """What a track holds. What was learned from its words, or from the user, counts for more than its label."""
        learned = known.get(str(track["nth"]))
        return {"traditional": "zh", "choose": "check", None: classify(track["language"], track["title"])}.get(learned, "other")

    @staticmethod
    def check_pair(full, beside, pair, problem):
        """Compare the Chinese file with the English one next to it, once for every new version of either."""
        if not beside["zh"] or not beside["en"]:
            return "", ""
        files = [os.path.join(os.path.dirname(full), beside[language][0]) for language in ("zh", "en")]
        stamp = "|".join(f"{os.path.basename(f)}:{os.stat(f).st_size}:{os.stat(f).st_mtime_ns}" for f in files)
        if stamp != pair:
            pair, problem = stamp, ""
            try:
                english = from_file(files[1])
                with open(files[0], "rb") as f:
                    problem = trouble(english, parse(f.read(), files[0].rsplit(".", 1)[1].lower())) if english else ""
            except (ValueError, IndexError):
                pass
        return pair, problem

    @staticmethod
    def whole(tracks, maybe=False):
        """Without tracks that only have the foreign-language parts. maybe: keep those whose length isn't known yet."""
        most = max([t["lines"] or 0 for t in tracks], default=0)
        return [t for t in tracks if (t["lines"] * 4 >= most and (not t["forced"] or t["lines"] >= 200) if t["lines"] else maybe or not t["forced"])]

    def todo(self, tracks, known, beside):
        """[(language, label, text tracks to choose from)] that can still be saved next to the video."""
        found = []
        for language, label, kinds in WANTED:
            usable = [t for t in self.whole(tracks, True) if t["codec"] in TEXT and self.kind(t, known) in kinds]
            if self.keep[language] and usable and not beside[language]:
                found.append((language, label, usable))
        return found

    def scan(self, _, body):
        first, rows = not self.store.setting("scanned"), {}
        known = dict(self.store.read("SELECT path, stamp FROM videos"))
        stamps = set(known.values())  # a renamed video isn't new
        listed = list(self.videos())
        for folder in FOLDERS:
            # otherwise every video in it would count as new once the folder is back
            if not listed or any(p.startswith(folder + "/") for p in known) and not any(p.startswith(folder + "/") for p, _ in listed):
                raise Trouble(f"no videos found in the {folder} folder, so nothing was changed. Is it connected?")
        for count, (path, names) in enumerate(listed):
            self.now["scan"].update(path=path, percent=100 * count // len(listed))
            try:
                rows[path] = self.update(path, names)
            except Exception as error:  # one unreadable video must not hide the others
                print(f"can't be read: {path}: {error}", flush=True)
                rows[path] = {"path": path, "stamp": "", "zh": "", "en": "", "problem": "The video can't be opened. It may be damaged", "unsaved": []}
                continue
            if rows[path]["stamp"] not in stamps and not first and self.trim_new and path.lower().endswith(".mkv"):
                self.store.write("INSERT INTO jobs(kind, path, body) VALUES('trimnew', ?, ?)", path, json.dumps({"about": {"new": True}}))
            if rows[path]["stamp"] not in stamps and not first and self.save_new and rows[path]["unsaved"]:
                self.store.write("INSERT INTO jobs(kind, path, body) VALUES('save', ?, ?)", path, json.dumps({"about": {"new": True}}))
        with self.store.together():
            new = {row["stamp"]: path for path, row in rows.items() if path not in known}
            for path in set(known) - set(rows):
                if known[path] in new:  # it was only renamed
                    self.store.write("UPDATE labels SET path = ? WHERE path = ?", new[known[path]], path)
                self.store.write("DELETE FROM placed WHERE path = ?", path)
                for table in ("marks", "sounds", "steps", "trust"):
                    self.store.write(f"DELETE FROM {table} WHERE path = ?", path)
                self.store.write("DELETE FROM videos WHERE path = ?", path)
            self.store.set("scanned", time.time())
        self.nudge()
        return {"videos": list(rows.values())}

    # --- saving built-in subtitles --------------------------------------------------------------
    def save(self, relative, body):
        full = self.full(relative)
        before, row = os.stat(full), self.update(relative)
        if (body.get("about") or {}).get("new") and not self.save_new:
            return {"saved": [], "video": row}
        stamp, (tracks, known) = row["stamp"], self.tracks_of(relative)
        old = body.get("old") or {}  # files from an earlier version of the video, which make place for new ones
        todo, saved, learned = self.todo(tracks, known, {language: [] if language in old else names for language, names in self.beside(relative).items()}), [], {}
        if todo:
            wanted = [t for _, _, usable in todo for t in usable]
            texts = self.by_index(full, wanted) or self.by_reading(full, wanted, len(tracks))
            after = os.stat(full)
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise Trouble("the video changed while it was being read")
            lines = {nth: len(parse(raw, kind)) for nth, (raw, kind) in texts.items()}
            most = max([t["lines"] or 0 for t in tracks] + list(lines.values()))
            for language, label, usable in todo:
                options = []
                for track in usable:
                    nth, (raw, kind) = track["nth"], texts[track["nth"]]
                    if language == "zh":
                        learned[str(nth)] = script_of(decode(raw))
                    if language == "en" or learned[str(nth)] == "traditional":
                        options.append({**track, "cues": lines[nth], "index": nth, "raw": raw, "kind": kind,
                                        "unlabelled": classify(track["language"], track["title"]) == "check"})
                best = pick(options)
                if best and best["cues"] * 4 >= most:
                    raw, kind = best["raw"], best["kind"]
                    if kind != "srt":  # many players can't draw ASS
                        raw, kind = write_srt(parse(raw, kind)), "srt"
                    change = self.change_of(relative, stamp) if language == "en" else None
                    if change:
                        raw = rewrite(raw, kind, Change(change))
                    self.place(relative, label, kind, raw, old.get(language, ()))
                    saved.append(language)
        with self.row:
            _, known = self.tracks_of(relative)
            self.store.write("UPDATE videos SET tried = ?, known = ? WHERE path = ?", stamp, json.dumps({**known, **learned}), relative)
        if self.unclear(relative, tracks):
            self.accept({"kind": "identify", "path": relative})  # its words were just read, so the label can be corrected
        return {"saved": saved, "video": self.update(relative)}

    @staticmethod
    def by_index(full, wanted):
        """{nth: (content, type)} through the video's index, or None if that can't be trusted for every track."""
        if not full.lower().endswith(".mkv") or not all(t["complete"] and t["codec"] == "subrip" for t in wanted):
            return None
        try:
            with Mkv(full) as video:
                tracks = subtitles(video)
                return {t["nth"]: (write_srt(lines_by_index(video, tracks[t["nth"]])), "srt") for t in wanted}
        except (NotIndexed, IndexError):
            return None

    def by_reading(self, full, wanted, count):
        """The same by letting ffmpeg read the whole video once."""
        if len(probe(full)) != count:
            raise Trouble("the subtitle tracks can't be told apart")
        with tempfile.TemporaryDirectory(dir=self.stage) as folder:
            outputs, files = [], {}
            for track in wanted:
                nth, kind = track["nth"], TEXT[track["codec"]]
                files[nth] = (os.path.join(folder, f"{nth}.{kind}"), kind)
                outputs += ["-map", f"0:s:{nth}", "-c:s", "copy" if track["codec"] in ("subrip", "srt", "ass", "ssa") else "srt", files[nth][0]]
            self.run(["-i", "file:" + full, *outputs])
            texts = {}
            for nth, (path, kind) in files.items():
                with open(path, "rb") as f:
                    texts[nth] = (f.read(), kind)
            return texts

    def place(self, relative, label, kind, raw, replacing=()):
        """Put a subtitle next to the video: whole or not at all, and never over an existing file."""
        folder, base = os.path.split(os.path.splitext(self.full(relative))[0])
        target = f"{base}.{label}.{kind}"
        if os.path.exists(os.path.join(folder, target)) and target not in replacing:
            raise Trouble("there is already a subtitle with that name")
        part = os.path.join(folder, target + ".part")
        try:
            with open(part, "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(part, 0o666)
            if replacing:
                away = self.away(relative)
                os.makedirs(away, exist_ok=True)
                for name in replacing:
                    shutil.copyfile(os.path.join(folder, name), os.path.join(away, name))
                    with open(os.path.join(folder, name), "rb") as a, open(os.path.join(away, name), "rb") as b:
                        if a.read() != b.read():
                            raise Trouble("the old subtitle couldn't be backed up, so it was left in place")
                for name in replacing:
                    os.unlink(os.path.join(folder, name))
            os.rename(part, os.path.join(folder, target))
        except BaseException:
            if os.path.exists(part):
                os.unlink(part)
            raise
        return target, away if replacing else ""

    def away(self, relative):
        """A new backup folder for a subtitle of this video."""
        place, count = os.path.join(self.config, "backups", time.strftime("%Y%m%d-%H%M%S")), 1
        while os.path.exists(place + (f"-{count}" if count > 1 else "")):  # two changes in the same second
            count += 1
        return os.path.join(place + (f"-{count}" if count > 1 else ""), os.path.dirname(relative))

    # --- other work for the app -----------------------------------------------------------------
    def add(self, relative, body):
        """Put a download next to a video. change: what brings it near the voices, which decide about the rest. exact: the user chose it like that."""
        raw, kind, about = self.fetch(body["file"]), body["type"], body.get("about") or {}
        if hashlib.sha256(raw).hexdigest() != body["sha256"]:
            raise Trouble("the subtitle arrived damaged")
        if "." + kind not in SUBTITLE:
            raise Trouble("that isn't a subtitle")
        full, have = self.full(relative), self.beside(relative)["zh"]
        raw, found = self.in_step(full, raw, kind, body.get("change") or {}, body.get("exact") or "change" not in body)  # one that was sent before 1.4 is right already
        target, digest = f"{os.path.splitext(full)[0]}.zh-TW.{kind}", hashlib.sha256(raw).hexdigest()
        done = {"timing": {**found, "file": digest}, "about": {**about, "from": about.get("from", "") + (", " + words(found["moved"]) if words(found["moved"]) else "") + about.get("more", "")}}
        if os.path.exists(target):
            with open(target, "rb") as f:
                if f.read() == raw:  # it was placed just before a restart
                    return {"video": self.update(relative), **done}
        if have and not body.get("replace"):
            raise Trouble("there is already a Chinese subtitle next to it")
        name, away = self.place(relative, "zh-TW", kind, raw, have)
        self.store.write("INSERT INTO placed(path, name, sha256, away, source, at, state) VALUES(?, ?, ?, ?, ?, ?, 'done')", relative, name, digest,
                         json.dumps([away, have]), done["about"]["from"], time.time())
        return {"video": self.update(relative), **done}

    def in_step(self, full, raw, kind, change, exact=False):
        """(a download with the times that it should have, what the voices said about it and how it was moved). It stays as it is wherever that isn't clear."""
        found, moved_by = {"state": "ok"}, change
        if not exact:
            speed = {"speed": change["speed"], "shift": 0, "jumps": []}  # a frame rate is known for sure, so the voices only have to tell the rest
            raw = rewrite(raw, kind, Change(speed)) if speed["speed"] != 1 else raw
            try:
                found = self.listened(full, timed(raw, kind), change["shift"])
            except (Trouble, RuntimeError) as error:
                print(f"timing not measured: {full}: {error}", flush=True)
                found = {"state": "unsure"}
            moved_by = found["change"] if found["state"] in ("ok", "off", "speed") else {**change, "speed": 1} if found["state"] == "unsure" and abs(change["shift"]) > FAR else {}
            return rewrite(raw, kind, Change(moved_by)), {**found, "state": "ok" if found["state"] in ("off", "speed") else found["state"], "moved": {**moved_by, "speed": moved_by.get("speed", 1) * speed["speed"]}}
        return rewrite(raw, kind, Change(moved_by)), {**found, "moved": moved_by}

    def remove(self, relative, body):
        """Take back a download that was added, and put what it replaced in its place again."""
        row = self.store.one("SELECT name, sha256, away, source FROM placed WHERE id = ? AND path = ? AND state = 'done'", body["placed"], relative)
        if not row:
            raise Trouble("that can't be undone any more")
        (name, digest, (away, old, *more)), folder = (row[0], row[1], json.loads(row[2])), os.path.dirname(self.full(relative))
        target = os.path.join(folder, name)
        if not os.path.exists(target):
            raise Trouble("that subtitle isn't there any more")
        if not all(os.path.exists(os.path.join(away, one)) for one in old):
            raise Trouble("the old subtitle isn't kept any more")
        with open(target, "rb") as f:
            if hashlib.sha256(f.read()).hexdigest() != digest:
                raise Trouble("that subtitle was changed since, so it was left in place")
        keep = self.away(relative)
        os.makedirs(keep, exist_ok=True)
        shutil.copyfile(target, os.path.join(keep, name))
        os.unlink(target)
        for one in old:
            if os.path.exists(os.path.join(away, one)) and not os.path.exists(os.path.join(folder, one)):
                shutil.copyfile(os.path.join(away, one), os.path.join(folder, one))
                os.chmod(os.path.join(folder, one), 0o666)
        for name, digest, away, old in more:  # the English that was corrected together with it
            target = os.path.join(folder, name)
            with contextlib.suppress(OSError):
                with open(target, "rb") as f:
                    same = hashlib.sha256(f.read()).hexdigest() == digest
                if same and os.path.exists(os.path.join(away, old)):
                    os.unlink(target)
                    shutil.copyfile(os.path.join(away, old), os.path.join(folder, old))
                    os.chmod(os.path.join(folder, old), 0o666)
        self.store.write("UPDATE placed SET state = 'undone' WHERE id = ?", body["placed"])
        back = {}
        if row[3].startswith("cleaned up") and len(old) == 1:  # the same times as before, so what is known about them stays true
            with open(os.path.join(folder, old[0]), "rb") as f:
                back = {"file": hashlib.sha256(f.read()).hexdigest()}
        return {"video": self.update(relative), "cleaned": row[3].startswith(CHANGES), "placed": body["placed"], **back}

    # --- the timing of a subtitle that is there already -----------------------------------------
    def check(self, relative, body):
        """Whether the Chinese file next to a video goes with the voices. Changes nothing.

        known: the file as it was at the last check, which doesn't have to be done again then. own: the file was saved from the video."""
        full, own, beside = self.full(relative), self.update(relative)["own"], self.beside(relative)
        if not beside["zh"]:
            raise Trouble("there is no Chinese file next to the video")
        self.stage_is("read")
        raw, kind, digest = self.file_of(os.path.dirname(full), beside["zh"][0])
        if body.get("known") == digest:
            return {"same": True}
        lines = timed(raw, kind)
        if len(lines) < FEWEST:
            raise Trouble("it has too few lines to tell")
        try:
            return {**self.listened(full, lines), "own": own, "file": digest}
        except Trouble:
            raise
        except RuntimeError as error:
            raise Trouble(str(error)) from None

    def listened(self, full, lines, rough=0.0):
        """What the voices of a video say about these lines. See lead.py."""
        series = os.path.relpath(full, self.media).startswith("tv")
        return judge(full, lines, self.staged("listen", PIECES), rough, self.staged("all"), series, lambda: reference(full, None))

    @staticmethod
    def file_of(folder, name):
        """(content, type, what tells it from any other file) of a subtitle next to a video."""
        with open(os.path.join(folder, name), "rb") as f:
            raw = f.read(200_000_000)
        return raw, name.rsplit(".", 1)[1].lower(), hashlib.sha256(raw).hexdigest()

    def staged(self, stage, pieces=1):
        """run() for work that the page shows as this stage. A video that can't be read still counts as broken."""
        turn = iter(range(100))

        def run(arguments):
            part = min(next(turn), pieces - 1)
            try:
                return self.run(arguments, "ffmpeg", 0, stage, (100 * part // pieces, 100 * (part + 1) // pieces))
            except Trouble as error:
                if str(error) == "stopped" or isinstance(error, Broken):
                    raise
                raise Broken(str(error)) from None
        return run

    def retime(self, relative, body):
        """Give the Chinese file the times that check() found, or the delay that the user wants.

        The old file is kept, so it can be undone. file: what was checked. Without it the file is moved as it is now."""
        folder, beside = os.path.dirname(self.full(relative)), self.beside(relative)
        if not beside["zh"]:
            raise Trouble("there is no Chinese file next to the video any more")
        old = beside["zh"][0]
        raw, kind, digest = self.file_of(folder, old)
        if body.get("file") and digest != body["file"]:
            raise Trouble("the subtitle was changed after the check, so check it again")
        form, new = "sup" if kind == "sup" else "srt", rewrite(raw, kind, Change(body["change"]), None)  # adverts only go if the user wants that
        if not parse(new, form):
            raise Trouble("nothing would be left of this subtitle")
        name, away = self.place(relative, "zh-TW", form, new, [old])
        mark = hashlib.sha256(new).hexdigest()
        ident = self.store.write("INSERT INTO placed(path, name, sha256, away, source, at, state) VALUES(?, ?, ?, ?, ?, ?, 'done')", relative, name, mark,
                                 json.dumps([away, [old]]), body.get("why", "timing fixed") + ": " + body["words"], time.time())
        return {"video": self.update(relative), "placed": ident, "file": mark}

    def reference(self, relative, body):
        full, row, beside = self.full(relative), self.update(relative), self.beside(relative)
        folder, (tracks, _) = os.path.dirname(full), self.tracks_of(relative)
        # an English file next to the video only counts if the video has such a track, so it can have come from there
        own = beside["en"] and any(t["codec"] in TEXT and not t["forced"] and classify(t["language"], t["title"]) == "en" for t in tracks)
        quick = (body.get("about") or {}).get("quick")  # only guessing which film a file is for, which isn't worth reading a whole video
        change = self.change_of(relative, row["stamp"])  # known from an earlier comparison with the sound
        listen = body.get("listen") and not quick
        found = reference(full, None if quick else self.run, os.path.join(folder, beside["en"][0]) if own and not change else None)
        if not found:
            raise Trouble("nothing built in to compare with")
        steady = self.trust(relative, row["stamp"], found, full) if found["kind"] == "lines" and not quick and not change else None
        if found["kind"] == "lines" and (listen or steady is False):  # the subtitle inside comes first, unless it is out of step itself
            known, (found, change) = change, heard(found, full, self.run)
            self.store.write("INSERT OR REPLACE INTO steps VALUES(?, ?, ?)", relative, row["stamp"], json.dumps(change))
            if change and own and not known:
                self.correct_english(relative, beside["en"][0], found)
        elif found["kind"] == "lines" and change:
            found = moved(found, change) if found["words"] else from_sound(full, self.run) if not quick else found
        found.update(checked=not quick, trusted=bool(change) or steady is not False)
        if row["problem"] and beside["zh"]:
            with open(os.path.join(folder, beside["zh"][0]), "rb") as f:
                raw = f.read(2_000_001)
            if len(raw) <= 2_000_000:
                found["current"] = {"name": beside["zh"][0], "data": base64.b64encode(raw).decode()}
        return {"reference": found, "stamp": row["stamp"]}

    def trust(self, relative, stamp, found, full, run=None):
        """Whether the subtitle inside a video is in step with what is said. None: it can't be told. Only looked at once."""
        row = self.store.one("SELECT state FROM trust WHERE path = ? AND stamp = ?", relative, stamp)
        if not row:
            try:
                state = json.dumps(trusted(found, full, run or self.run))
            except (Broken, RuntimeError):
                state = "null"
            row = (state,)
            self.store.write("INSERT OR REPLACE INTO trust VALUES(?, ?, ?)", relative, stamp, state)
        return json.loads(row[0])

    def change_of(self, relative, stamp):
        """{speed, shift, jumps} that brings the built-in subtitles of a video in step with its sound, if they are known to be out of step."""
        row = self.store.one("SELECT change FROM steps WHERE path = ? AND stamp = ?", relative, stamp)
        return json.loads(row[0]) if row else None

    def correct_english(self, relative, name, sound):
        """The English file next to a video was saved from it, so it is out of step in the same way, unless it was corrected before. The old one is kept in the backups."""
        with open(os.path.join(os.path.dirname(self.full(relative)), name), "rb") as f:
            raw, kind = f.read(20_000_000), name.rsplit(".", 1)[1].lower()
        change = kind in ("srt", "ass", "ssa") and correction(sound, timed(raw, kind))
        if change:
            self.place(relative, "en", "srt", rewrite(raw, kind, Change(change)), [name])
            self.tell(kind="state", path=relative, ok=True, video=self.update(relative))

    def look(self, relative, body):
        """Lines from the Chinese tracks that the user has to decide about."""
        full, found = self.full(relative), []
        row = self.update(relative)
        tracks, known = self.tracks_of(relative)
        undecided, compare = self.undecided(relative, tracks, known, row["ask"]), None
        if row["ask"] == "taiwan" and len(undecided) > 1:  # turn: how far the comparison is
            with contextlib.suppress(NotIndexed, IndexError):
                compare = side_by_side(full, [track["nth"] for track in undecided], body.get("turn", 0), self.english_beside(relative))
        for track in undecided:
            try:
                if compare:
                    found.append({"nth": track["nth"], "number": self.number(tracks, track["nth"]), "title": track["title"], "samples": []})
                    continue
                if track["codec"] == PICTURE:
                    samples = glimpses(full, track["nth"], turn=body.get("turn", 0))
                else:
                    samples = [{"at": at, "text": text} for at, text in excerpt(full, track["nth"], turn=body.get("turn", 0))]
            except (NotIndexed, IndexError):
                samples = []
            found.append({"nth": track["nth"], "number": self.number(tracks, track["nth"]), "title": track["title"], "samples": samples})
        return {"tracks": found, "question": row["ask"] or "which", "compare": compare}

    def english_beside(self, relative):
        """The lines of the English file next to a video, if there is one with words."""
        folder = os.path.dirname(self.full(relative))
        for name in self.beside(relative)["en"]:
            if not name.lower().endswith(".sup"):
                try:
                    with open(os.path.join(folder, name), "rb") as f:
                        return parse(f.read(20_000_000), name.rsplit(".", 1)[-1].lower())
                except (OSError, ValueError):
                    pass
        return None

    def peek(self, relative, body):
        """Pictures of some built-in lines, to show next to the Chinese."""
        return {"pictures": [(start, base64.b64encode(png).decode()) for start, png in pictures(self.full(relative), body["starts"]) if png]}

    def label(self, relative, body):
        """The user looked at a track and said what it is."""
        with self.row:
            self.update(relative)
            _, known = self.tracks_of(relative)
            for nth, answer in body["answers"].items():
                if answer in (*labels.NAMES, "other"):
                    known[nth] = answer
                    known.setdefault("by", {})[nth] = "you"
                    self.store.write("DELETE FROM labels WHERE path = ? AND nth = ? AND state = 'unsure'", relative, int(nth))
            self.store.write("UPDATE videos SET known = ? WHERE path = ?", json.dumps(known), relative)
            self.accept({"kind": "identify", "path": relative})
            return {"video": self.update(relative)}

    def forget(self, _, body):
        """The user stopped the search, so nobody is waiting for these any more."""
        self.store.write("DELETE FROM jobs WHERE kind = 'reference' AND id != ?", self.now.get("slow", {}).get("job", 0))

    # --- leaving out tracks ---------------------------------------------------------------------
    def original(self, relative):
        """The language that a film or show was made in, or empty if nobody told."""
        return self.origins.get("/".join(relative.split("/")[:2]), "")

    def library_tracks(self, folder=""):
        """{path: (stamp, tracks, numbers of those that can go, numbers of the sound that always stays)} of every .mkv"""
        found = {}
        for path, stamp, tracks, known, lines in self.store.read("SELECT s.path, s.stamp, s.tracks, v.known, v.tracks FROM sounds s JOIN videos v ON v.path = s.path AND v.stamp = s.stamp "
                                                                 "WHERE substr(s.path, 1, ?) = ? ORDER BY s.path", len(folder), folder):
            tracks, original = trim.learned(json.loads(tracks), json.loads(known)), self.original(path)
            found[path] = stamp, tracks, trim.suggested(tracks, original, [one["lines"] for one in json.loads(lines)]), trim.stays(tracks, original)
        return found

    def trimnew(self, relative, body):
        """A video that was just added: leave out what can go, before its subtitles are looked at."""
        return self.trim(relative, body) if self.trim_new else {"video": self.update(relative)}

    def trim(self, relative, body):
        """Write a video without some tracks, compare what stays with the original, and only then put it in its place.

        body: gone, the names of the tracks to leave out. Without it those that are suggested. add: zh and en, for the files next to it that go inside."""
        with tempfile.TemporaryDirectory(dir=self.stage) as folder:
            return self.written(relative, body, self.extras(relative, body.get("add", ()), folder))

    def extras(self, relative, wanted, folder):
        """[(language, file, how many lines)] of subtitles next to a video, as they go into it: text always as SRT in UTF-8."""
        found, beside = [], self.beside(relative)
        for language in (one for one in trim.INSIDE if one in wanted and beside[one]):
            name = beside[language][0]
            with open(os.path.join(os.path.dirname(self.full(relative)), name), "rb") as f:
                raw = f.read()
            kind = os.path.splitext(name)[1].lower()[1:]
            lines = parse(raw, kind)
            raw, kind = (raw, kind) if kind == "sup" else (write_srt(lines), "srt")
            if not raw or not lines:
                raise Trouble("the subtitle next to the video can't be read")
            found.append((language, os.path.join(folder, f"{language}.{kind}"), raw.count(b" --> ") if kind == "srt" else 0))
            with open(found[-1][1], "wb") as f:
                f.write(raw)
        return found

    def written(self, relative, body, extras):
        full = self.full(relative)
        before, stamp, original = os.stat(full), self.update(relative)["stamp"], self.original(relative)
        entry = self.library_tracks(relative).get(relative)
        if not entry or not entry[1]:
            raise Trouble("the tracks of this video can't be read")
        _, tracks, gone, fixed = entry
        if "gone" in body:
            gone = trim.chosen(tracks, set(body["gone"]), fixed, any(language == "en" for language, *_ in extras))
        sounds = [one["number"] for one in tracks if one["kind"] == "sound"]
        if sounds and not set(sounds) - gone:
            raise Trouble("no sound would be left")
        if not gone and not extras:
            return {"gone": 0, "video": self.update(relative)}
        if not trim.room(os.path.dirname(full), before.st_size):
            raise Trouble("there isn't enough free space for a second copy while it is checked")
        part, left, streams = full + ".part", [one for one in tracks if one["number"] not in gone], [one["number"] for one in tracks if one["kind"]]
        self.store.set("part", part)
        try:
            self.run(trim.arguments(full, part, tracks, gone, trim.first_after(tracks, gone, original), [(language, file) for language, file, _ in extras]), "mkvmerge", before.st_size, "copy")
            self.stage_is("check")
            now = trim.read(part)
            new, lines = now[len(left):], [one["lines"] for one in list_tracks(part)][-len(extras):] if extras else []
            if not trim.same([one for one in trim.read(full) if one["number"] not in gone], now[:len(left)]) or [one["kind"] == "subtitle" and (one["chinese"] or one["language"]) for one in new] != [one[0] for one in extras]:
                raise Trouble("the new file has other tracks than it should, so nothing was changed")
            if any(there is not None and there < 0.9 * count for there, (_, _, count) in zip(lines, extras)):
                raise Trouble("the subtitle didn't get into the new file completely, so nothing was changed")
            size = os.path.getsize(part)
            old = trim.hashes(lambda a: self.run(a, "ffmpeg", before.st_size, "check", (0, 50)), full, [n for n, number in enumerate(streams) if number not in gone])
            copy = trim.hashes(lambda a: self.run(a, "ffmpeg", size, "check", (50, 100)), part, range(len([one for one in left if one["kind"]])))
            if not old or old != copy:
                raise Trouble("the new file isn't the same as the original, so nothing was changed")
            os.chmod(part, before.st_mode & 0o777)
            self.stage_is("replace")
            return {**self.swap(relative, full, part, before, stamp, tracks, gone), "added": [one["name"] for one in new]}
        except OSError as error:
            raise Trouble(f"the copy couldn't be written ({error.strerror or type(error).__name__}), so nothing was changed") from None
        finally:
            if os.path.exists(part):
                os.unlink(part)
            self.store.set("part", "")

    def swap(self, relative, full, part, before, stamp, tracks, gone):
        """Put the finished copy in the place of the original, and remember it as the same video. It has a new date, so that Plex and others read it again."""
        until = time.monotonic() + LONGEST
        while True:
            if self.played(relative):  # a player that jumps to another place would read the new file as if it were the old one
                self.stage_is("replace")
                self.now["slow"]["held"] = True
                if time.monotonic() > until:
                    raise Trouble("someone was watching this video for more than 3 hours, so nothing was changed")
                time.sleep(3)
                continue
            self.now.get("slow", {}).pop("held", None)
            with self.writing:  # nobody else may be changing or listing this video now
                if "scan" not in self.now:
                    with self.row:
                        now = os.stat(full)
                        if (now.st_size, now.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                            raise Trouble("the video was replaced meanwhile, so it was left alone")
                        os.replace(part, full)
                        info = os.stat(full)
                        new = f"{info.st_size}:{int(info.st_mtime)}"
                        self.ours[relative] = new
                        # subtitles are counted from 0, and some of them are gone
                        places = {one["nth"]: n for n, one in enumerate(one for one in tracks if one["kind"] == "subtitle" and one["number"] not in gone)}
                        _, known = self.tracks_of(relative)
                        by = known.pop("by", {})
                        known, by = ({str(places[int(nth)]): what for nth, what in one.items() if int(nth) in places} for one in (known, by))
                        with self.store.together():
                            self.store.write("UPDATE videos SET stamp = ?, tried = CASE WHEN tried = ? THEN ? ELSE tried END, tracks = ?, known = ? WHERE path = ?",
                                             new, stamp, new, json.dumps(list_tracks(full)), json.dumps({**known, "by": by} if by else known), relative)
                            self.store.write("UPDATE steps SET stamp = ? WHERE path = ? AND stamp = ?", new, relative, stamp)
                            self.store.write("UPDATE trust SET stamp = ? WHERE path = ? AND stamp = ?", new, relative, stamp)
                            for ident, nth, state in self.store.read("SELECT id, nth, state FROM labels WHERE path = ? ORDER BY nth", relative):
                                if nth in places:
                                    self.store.write("UPDATE labels SET nth = ? WHERE id = ?", places[nth], ident)
                                elif state == "done":
                                    self.store.write("UPDATE labels SET state = 'old' WHERE id = ?", ident)
                                else:
                                    self.store.write("DELETE FROM labels WHERE id = ?", ident)
                            return {"gone": len(gone), "words": trim.words(tracks, gone), "was": stamp, "video": self.update(relative)}
            time.sleep(2)

    def stop(self, path, kind="trim"):
        """Don't trim or check this video any more. A copy that is being written is thrown away, and the video stays as it was."""
        self.store.write("DELETE FROM jobs WHERE kind = ? AND path = ? AND id != ?", kind, path, self.now.get("slow", {}).get("job", 0))
        if self.now.get("slow", {}).get("kind") == kind:
            self.halt = path

    def stage_is(self, stage):
        """For the page: copy, check or replace, or read, compare or listen."""
        if "slow" in self.now:
            self.now["slow"].update(stage=stage, percent=0)
        if self.halt == self.now.get("slow", {}).get("path"):
            raise Trouble("stopped")

    def first(self, relative, _):
        """Make the original sound the one that players start with. Changes a few bytes at the start of the video."""
        full, original = self.full(relative), self.original(relative)
        stamp = self.update(relative)["stamp"]
        _, tracks, gone, _ = self.library_tracks(relative).get(relative) or (0, [], set(), 0)
        number = trim.first_after(tracks, gone, original)
        if number is None:
            return {"video": self.update(relative)}
        if os.stat(full).st_nlink > 1:
            raise Trouble("a torrent still uses this video, so it can't be changed in place")
        with self.writing:
            if "scan" in self.now or self.now.get("slow", {}).get("path") == relative:
                raise Trouble("the video is being read right now. Try again in a few minutes")
            with self.row:
                result = subprocess.run(["mkvpropedit", full, *(part for one in tracks if one["kind"] == "sound" for part in
                                         ("--edit", f"track:@{one['number']}", "--set", f"flag-default={int(one['number'] == number)}"))], capture_output=True, stdin=subprocess.DEVNULL, timeout=600)
                if result.returncode:
                    raise Trouble("the video couldn't be changed: " + " ".join(result.stdout.decode(errors="replace").split())[-200:])
                info = os.stat(full)
                new = f"{info.st_size}:{int(info.st_mtime)}"
                self.ours[relative] = new
                with self.store.together():
                    self.store.write("UPDATE videos SET stamp = ?, tried = CASE WHEN tried = ? THEN ? ELSE tried END WHERE path = ?", new, stamp, new, relative)
                    self.store.write("UPDATE steps SET stamp = ? WHERE path = ? AND stamp = ?", new, relative, stamp)
                    self.store.write("UPDATE trust SET stamp = ? WHERE path = ? AND stamp = ?", new, relative, stamp)
                    return {"was": stamp, "video": self.update(relative)}

    # --- labels of Chinese tracks ---------------------------------------------------------------
    def unclear(self, relative, tracks):
        """Chinese tracks whose label doesn't say which Chinese it is. Only an .mkv can be corrected without rewriting all of it."""
        return [t for t in self.whole(tracks) if classify(t["language"], t["title"]) == "check"] if relative.lower().endswith(".mkv") else []

    @staticmethod
    def number(tracks, nth):
        """1 for the first Chinese track, and so on."""
        return 1 + sum(t["nth"] < nth and classify(t["language"], t["title"]) not in ("en", "other") for t in tracks)

    def undecided(self, relative, tracks, known, question):
        """The tracks that a question to the user is about."""
        # unclear: nobody is asked about these, but the user can open them from the history
        answers = {"taiwan": ("choose",), "which": (None,)}.get(question, ("unclear",))
        return [t for t in self.unclear(relative, tracks) if known.get(str(t["nth"])) in answers and (t["codec"] == PICTURE or question != "which")]

    def question(self, relative, tracks, known, zh):
        """taiwan: several Traditional tracks, and only the user can tell which one is Taiwanese. which: there is no LLM to look at a track."""
        answers = [known.get(str(t["nth"])) for t in self.unclear(relative, tracks)]
        return "taiwan" if "choose" in answers else "which" if zh == "check" and not self.ai.ready else ""

    def sweep(self):
        """Look at all unclear labels again after the LLM or the setting for labels changed."""
        now = [self.fix_labels, self.ai.signature()]
        if self.store.setting("swept") != now:
            with self.store.together():
                if not self.fix_labels:
                    self.store.write("DELETE FROM labels WHERE state IN ('waiting', 'failed')")
                for path, tracks in self.store.read("SELECT path, tracks FROM videos"):
                    if self.unclear(path, json.loads(tracks)):
                        self.accept({"kind": "identify", "path": path})
                self.store.set("swept", now)
            self.try_now()

    def try_now(self):
        """What was put off may work now."""
        self.later.clear()
        self.nudge()

    def identify(self, relative, _):
        """Find out which Chinese the unclear tracks of a video hold, and correct their labels."""
        full, late = self.full(relative), None
        self.update(relative)
        tracks, known = self.tracks_of(relative)
        for track in self.unclear(relative, tracks):
            nth, have, who = str(track["nth"]), known.get(str(track["nth"])), "the words"
            try:
                if track["codec"] == PICTURE:
                    if have not in (None, "no") or not self.ai.ready or late:  # "no" is what the user said before the app asked for more
                        continue
                    found, who = self.read_pictures(full, track["nth"]), self.ai.given["model"]
                    if found == "unclear" and have:
                        continue
                elif have in (None, "unsure"):
                    found = script_of("".join(text for _, text in excerpt(full, track["nth"], 200)))
                    if found == "unsure":
                        continue
                else:
                    continue
            except NoAnswer:  # the other tracks can still be done
                late = Later(max(60, self.ai.rested - time.monotonic()))
                continue
            except (NotIndexed, IndexError):
                if track["codec"] != PICTURE:
                    continue
                found = "unclear"
            self.learn(relative, {nth: found}, who)
            if found == "unclear":
                self.store.write("INSERT INTO labels(path, nth, number, kind, who, at, state) VALUES(?, ?, ?, ?, ?, ?, 'unsure')",
                                 relative, track["nth"], self.number(tracks, track["nth"]), found, who, time.time())
        with self.row:
            tracks, known = self.tracks_of(relative)
            unclear, by = self.unclear(relative, tracks), known.get("by", {})
            several = [str(t["nth"]) for t in unclear if t["codec"] == PICTURE and known.get(str(t["nth"])) == "traditional" and by.get(str(t["nth"]), "you") != "you"]
            if self.fix_labels and len(several) > 1:
                self.learn(relative, dict.fromkeys(several, "choose"), "")
                _, known = self.tracks_of(relative)
            for track in unclear if self.fix_labels else ():
                nth, kind = track["nth"], known.get(str(track["nth"]))
                if kind in labels.NAMES and not self.store.one("SELECT 1 FROM labels WHERE path = ? AND nth = ? AND state IN ('waiting', 'failed')", relative, nth):
                    who = by.get(str(nth)) or ("you" if track["codec"] == PICTURE else "the words")
                    self.store.write("INSERT INTO labels(path, nth, number, kind, who, at, state) VALUES(?, ?, ?, ?, ?, ?, 'waiting')",
                                     relative, nth, self.number(tracks, nth), kind, who, time.time())
        if late:
            with self.row:
                self.tell(kind="state", path=relative, ok=True, video=self.update(relative))  # the user isn't asked meanwhile
            self.relabel(relative, {})
            raise late
        return {"video": self.update(relative), **self.relabel(relative, {})}

    def learn(self, relative, answers, who):
        with self.row:
            _, known = self.tracks_of(relative)
            fresh = {nth: answer for nth, answer in answers.items() if known.get("by", {}).get(nth) != "you"}  # the user may have answered meanwhile
            known.update(fresh)
            if who:
                known.setdefault("by", {}).update(dict.fromkeys(fresh, who))
            self.store.write("UPDATE videos SET known = ? WHERE path = ?", json.dumps(known), relative)

    def read_pictures(self, full, nth):
        """What the LLM says a picture track is, or unclear if it still isn't sure after seeing other lines."""
        lines, kinds = [], []
        for turn in range(TURNS):
            samples = [sample["png"] for sample in glimpses(full, nth, PICTURES, turn)]
            if not samples:
                break
            more, kind = self.ai.read(samples)
            lines, kinds = lines + more, kinds + [kind]
            found = decide(lines, kinds)
            if found != "unsure":
                return found
        return "unclear"

    def relabel(self, relative, _):
        """Write the labels that are waiting for a video, unless a torrent still needs it as it is."""
        stamp = self.update(relative)["stamp"]
        rows = self.store.read("SELECT id, nth, kind FROM labels WHERE path = ? AND state = 'waiting' ORDER BY nth", relative)
        if not rows or not self.fix_labels:
            return {}
        info = os.stat(self.full(relative))
        shared = info.st_nlink > 1
        self.store.write("UPDATE labels SET note = ? WHERE path = ? AND state = 'waiting'", "torrent" if shared else "", relative)
        if shared:
            return {}
        if -QUIET < time.time() - info.st_mtime < QUIET and self.ours.get(relative) != stamp:
            raise Later(QUIET)
        at = time.time()
        try:
            old = self.write_labels(relative, stamp, {nth: labels.label_for(kind) for _, nth, kind in rows})
        except (labels.Unwritable, NotIndexed) as error:
            self.store.write("UPDATE labels SET state = 'failed', note = ? WHERE path = ? AND state = 'waiting'", str(error)[:300], relative)
            raise Trouble(str(error)) from None
        for ident, nth, _ in rows:
            self.store.write("UPDATE labels SET state = 'done', at = ?, old = ? WHERE id = ?", at, json.dumps(old[nth]), ident)
        return {}

    def write_labels(self, relative, was, wanted):
        """Change labels in the video itself, and remember it as the same video although its time changed. Returns the old labels.

        was: the stamp of the video that these labels are for."""
        with self.writing:  # nobody else may be reading this video now
            if "scan" in self.now or self.now.get("slow", {}).get("path") == relative:
                raise Later(60)
            with self.row:
                full = self.full(relative)
                if self.update(relative)["stamp"] != was:
                    raise Later(QUIET)
                old, problem = labels.current(full), None
                try:
                    labels.write(full, wanted)
                except labels.Unwritable as error:
                    problem = error
                info = os.stat(full)
                stamp = f"{info.st_size}:{int(info.st_mtime)}"
                self.ours[relative] = stamp
                if stamp != was or not problem:
                    with self.store.together():
                        self.store.write("UPDATE steps SET stamp = ? WHERE path = ? AND stamp = ?", stamp, relative, was)
                        self.store.write("UPDATE trust SET stamp = ? WHERE path = ? AND stamp = ?", stamp, relative, was)
                        self.store.write("UPDATE videos SET stamp = ?, tried = CASE WHEN tried = ? THEN ? ELSE tried END, tracks = ? WHERE path = ?",
                                         stamp, was, stamp, json.dumps(list_tracks(full)), relative)
                        self.tell(kind="restamp", path=relative, ok=True, was=was, video=self.update(relative),
                                  labels=[] if problem else sorted({labels.words(label) for label in wanted.values()}))
                if problem:
                    raise problem
                return old

    def tidy(self):
        """Forget subtitles that were replaced long ago. What was done stays in the history, but can't be undone any more."""
        place, limit = os.path.join(self.config, "backups"), time.time() - KEPT
        for name in os.listdir(place) if os.path.isdir(place) else ():
            with contextlib.suppress(ValueError):  # anything else in there isn't ours
                if time.mktime(time.strptime(name[:15], "%Y%m%d-%H%M%S")) < limit:
                    shutil.rmtree(os.path.join(place, name), ignore_errors=True)
        for ident, away in self.store.read("SELECT id, away FROM placed WHERE state = 'done' AND at < ?", limit):
            if json.loads(away)[1]:
                self.store.write("UPDATE placed SET state = 'old' WHERE id = ?", ident)

    def undo(self, relative, body):
        """Put the old labels back that were changed together with one of them. The user decides what these tracks are from now on."""
        row = self.store.one("SELECT at, who FROM labels WHERE id = ? AND path = ? AND state = 'done'", body["label"], relative)
        if not row:
            raise Trouble("that change can't be undone any more")
        rows = self.store.read("SELECT id, nth, old FROM labels WHERE path = ? AND at = ? AND who = ? AND state = 'done'", relative, *row)
        if os.stat(self.full(relative)).st_nlink > 1:
            raise Trouble("a torrent uses this video now, so its label can't be changed")
        try:
            self.write_labels(relative, self.update(relative)["stamp"], {nth: json.loads(old) for _, nth, old in rows})
        except Later:
            raise Trouble("the video is being read right now. Try again in a few minutes") from None
        except (labels.Unwritable, NotIndexed) as error:
            raise Trouble(str(error)) from None
        with self.row:
            self.store.write("UPDATE labels SET state = 'undone' WHERE path = ? AND at = ? AND who = ? AND state = 'done'", relative, *row)
            _, known = self.tracks_of(relative)
            for _, nth, _ in rows:
                known[str(nth)] = "unclear"
                known.setdefault("by", {})[str(nth)] = "you"
            self.store.write("UPDATE videos SET known = ? WHERE path = ?", json.dumps(known), relative)
        return {"video": self.update(relative)}

    def retry(self, relative):
        """Try again to write labels that failed."""
        self.store.write("UPDATE labels SET state = 'waiting', note = '' WHERE path = ? AND state = 'failed'", relative)
        self.accept({"kind": "relabel", "path": relative})
        self.nudge()

    def history(self):
        """Label changes for the page, newest first. Those that were made together are one entry."""
        found = {}
        for ident, path, number, kind, old, who, at, state, note in self.store.read(
                "SELECT id, path, number, kind, old, who, at, state, note FROM labels ORDER BY state NOT IN ('waiting', 'failed'), at DESC, number LIMIT 300"):
            entry = found.setdefault((path, state, who, at if state in ("done", "old", "undone") else 0),
                                     {"id": ident, "path": path, "who": who, "at": at, "state": state, "note": note, "tracks": []})
            entry["tracks"].append({"number": number, "old": labels.words(json.loads(old)) if old else "", "new": labels.NAMES[kind][0] if kind in labels.NAMES else ""})
        asleep = [path for ident, path in self.store.read("SELECT id, path FROM jobs WHERE kind = 'identify' ORDER BY path") if self.later.get(ident, 0) > time.time()]
        placed = [dict(zip(("id", "path", "source", "at", "state"), row)) for row in
                  self.store.read("SELECT id, path, source, at, state FROM placed ORDER BY at DESC LIMIT 300")]
        return {"labels": list(found.values()), "added": placed, "reading": list(dict.fromkeys(asleep)) if self.ai.state != "connected" else []}

    # --- doing the work -------------------------------------------------------------------------
    WORK = {"scan": {"scan": "looking for new videos"},
            "adding": {"add": "saving the Chinese subtitle"},  # by itself, as it listens to a few pieces of the video first
            "quick": {"first": "changing which sound plays first", "look": "reading a few subtitle pictures",
                      "peek": "reading a few subtitle pictures", "label": "updating", "clean": "cleaning up a subtitle", "retime": "correcting the timing of a subtitle", "remove": "taking a subtitle back", "undo": "putting the old label back", "forget": "stopping"},
            "labels": {"identify": "finding out which Chinese it has", "relabel": "correcting a label"},
            "slow": {"check": "checking the timing of a subtitle", "trimnew": "leaving out tracks", "trim": "leaving out tracks", "save": "saving built-in subtitles", "renew": "saving the subtitles of a video that was replaced", "reference": "finding out when people talk"}}

    def run(self, arguments, program="ffmpeg", size=0, stage="", share=(0, 100)):
        """Run ffmpeg or mkvmerge at low priority and return what it prints. The percentage is how much of the video was read.

        stage and share: for work in several steps, which one this is and which part of its percentage."""
        size, active, output, held, mine = size or os.path.getsize(next(a[5:] for a in arguments if a.startswith("file:"))), 0, [], False, getattr(self.mine, "which", "slow")
        if stage and mine in self.now:
            self.now[mine].update(stage=stage, percent=share[0])
        with tempfile.TemporaryFile(dir=self.stage) as errors:
            process = subprocess.Popen(["nice", "-n", "15", program, *(["-hide_banner", "-nostdin", "-v", "error"] if program == "ffmpeg" else []), *arguments],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors)
            reader = threading.Thread(target=lambda: output.append(process.stdout.read()), daemon=True)
            reader.start()
            try:
                while process.poll() is None:
                    time.sleep(0.5)
                    active += 0 if held else 0.5
                    if self.paused != held:
                        held = self.paused
                        process.send_signal(signal.SIGSTOP if held else signal.SIGCONT)
                    if self.halt and mine == "slow" and self.halt == self.now.get("slow", {}).get("path") and stage:
                        raise Trouble("stopped")
                    if active > LONGEST:
                        raise Broken("reading the video took more than 3 hours")
                    try:
                        with open(f"/proc/{process.pid}/io") as f:
                            done = int(f.readline().split()[1])
                        if mine in self.now:
                            self.now[mine]["percent"] = min(99, share[0] + (share[1] - share[0]) * done // max(1, size))
                    except (OSError, ValueError, IndexError):
                        pass
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
            reader.join(30)
            if process.returncode and not (program == "mkvmerge" and process.returncode == 1):  # 1 is only a warning there
                errors.seek(0)
                told = errors.read() or (output[0] if output else b"")
                raise (Trouble if stage else Broken)(f"{program}: " + (told.decode(errors="replace").strip()[-200:] or "failed"))
        return output[0] if output else b""

    def worker(self, which):
        kinds = tuple(self.WORK[which])
        while True:
            job = None
            if which not in ("slow", "labels") or not (self.paused or self.stopped):
                put_off = [str(ident) for ident, until in list(self.later.items()) if until > time.time()]
                job = self.store.one(f"SELECT id, kind, path, body FROM jobs WHERE kind IN ({','.join('?' * len(kinds))}) "
                                     f"AND id NOT IN ({','.join(put_off)}) ORDER BY kind IN ('trim', 'check'), kind = 'reference', id LIMIT 1", *kinds)  # between two videos of a long job, subtitles come first
            if job:
                self.do(which, *job)
            else:
                with self.wake:
                    self.wake.wait(5)

    def do(self, which, ident, kind, path, body):
        body, self.mine.which = json.loads(body), which
        if which == "slow":
            self.halt = ""
        self.now[which] = {"worker": which, "kind": kind, "path": path, "what": self.WORK[which][kind], "percent": None, "job": ident}
        message = {"kind": kind, "path": path, "re": body.get("id"), "about": body.get("about"), "ok": True}
        try:
            if which in ("slow", "scan"):
                with self.writing:  # a label that is just being changed comes first
                    pass
            message.update(getattr(self, kind)(path, body) or {})
            if which == "slow":
                self.failures = 0
        except Later as error:
            if self.store.one("SELECT 1 FROM jobs WHERE kind = ? AND path = ? AND id > ?", kind, path, ident):
                self.store.write("DELETE FROM jobs WHERE id = ?", ident)  # the same is waiting once more
            else:
                self.later[ident] = time.time() + error.seconds
            self.now.pop(which, None)
            return
        except Exception as error:  # whatever happens, the next job must still get its turn
            message.update(ok=False, text=str(error)[:300] or type(error).__name__)
            print(f"{kind} failed: {path}: {message['text']}", flush=True)
            if not isinstance(error, (Trouble, NotIndexed, OSError, RuntimeError, subprocess.SubprocessError)):
                traceback.print_exc()
            if which == "slow" and (isinstance(error, Broken) or not isinstance(error, Trouble)):
                self.failures += 1
                if self.failures >= 3:
                    self.stopped = f"Stopped after 3 problems in a row. The last one: {message['text']}"
        with self.row:  # so that no older state of a video is told after a newer one
            if message.get("video"):
                try:
                    message["video"] = self.update(path)
                except (Trouble, OSError, RuntimeError):  # it was moved or deleted a moment ago
                    pass
            with self.store.together():
                self.store.write("DELETE FROM jobs WHERE id = ?", ident)
                self.tell(**message)
        self.later.pop(ident, None)
        self.now.pop(which, None)

    def clock(self):
        """Look for new videos when starting and once a day, in case an import wasn't announced."""
        due, looked = 0, 0
        while True:
            if time.time() - looked > TORRENTS:
                for path, in self.store.read("SELECT DISTINCT path FROM labels WHERE state = 'waiting'"):
                    self.accept({"kind": "relabel", "path": path})
                self.nudge()
                looked = time.time()
            if time.time() >= due:
                self.accept({"kind": "scan"})
                self.nudge()
                self.tidy()
                due = time.mktime(time.strptime(time.strftime("%Y-%m-%d ") + SCAN_AT, "%Y-%m-%d %H:%M"))
                while due <= time.time() + 60:
                    due += 86400
            time.sleep(30)

    def start(self):
        for which in self.WORK:
            threading.Thread(target=self.worker, args=(which,), daemon=True).start()
        threading.Thread(target=self.clock, daemon=True).start()
