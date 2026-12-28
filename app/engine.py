"""Works on one server's own disks: knows which subtitles each video has, saves the built-in ones next to it, and puts
chosen downloads in place. Of a video itself only an unclear label of a Chinese track is ever changed, and the old one is kept.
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
from ai import NoAnswer, decide
from mkv import Mkv, NotIndexed
from reference import excerpt, from_file, glimpses, lines_by_index, list_tracks, pictures, probe, reference, side_by_side, subtitles
from store import Store
from subs import decode, marked, parse, rewrite, write_srt
from timing import trouble
from tracks import PICTURE, TEXT, classify, pick, script_of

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
TURNS, PICTURES = 3, 8  # how often the AI gets other lines of a track when it isn't sure, and how many each time
SCHEMA = """
CREATE TABLE IF NOT EXISTS videos(path TEXT PRIMARY KEY, stamp TEXT, tracks TEXT, known TEXT, tried TEXT, pair TEXT, problem TEXT);
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, path TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT);
CREATE TABLE IF NOT EXISTS labels(id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT, nth INTEGER, number INTEGER, kind TEXT, old TEXT, who TEXT, at REAL,
    state TEXT, note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS placed(id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT, name TEXT, sha256 TEXT, away TEXT, source TEXT, at REAL, state TEXT);
CREATE TABLE IF NOT EXISTS marks(path TEXT PRIMARY KEY, stamp TEXT, count INTEGER);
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


class Engine:
    def __init__(self, name, media, config, fetch, ai):
        """fetch(file id) returns a file that the app wants to have placed. ai: see ai.py."""
        self.ai, self.later, self.ours, self.writing = ai, {}, {}, threading.Lock()
        self.name, self.media, self.config, self.fetch = name, os.path.realpath(media), config, fetch
        self.stage = os.path.join(config, "stage")
        shutil.rmtree(self.stage, ignore_errors=True)
        os.makedirs(self.stage)
        self.store, self.wake, self.row = Store(os.path.join(config, "engine.db"), SCHEMA), threading.Condition(), threading.RLock()
        self.ident = self.store.setting("ident") or self.store.set("ident", uuid.uuid4().hex)
        self.keep, self.save_new = self.store.setting("keep", {"zh": True, "en": True}), self.store.setting("save_new", True)
        self.fix_labels = self.store.setting("fix_labels", False)
        self.paused, self.stopped, self.failures = self.store.setting("paused", False), "", 0
        self.now, self.scripts = {}, {}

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
        elif kind in ("save", "scan", "identify", "relabel") and waiting:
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
        if new != old:
            self.store.write("INSERT OR REPLACE INTO videos VALUES(?, ?, ?, ?, ?, ?, ?)", relative, *new)
        return {"path": relative, "stamp": stamp, "zh": have["zh"], "en": have["en"], "problem": problem, "unsaved": unsaved,
                "inside": any(kind == "zh" for _, kind in inside), "marks": self.markings(full, relative, beside), "ask": self.question(relative, tracks, known, have["zh"])}

    def markings(self, full, relative, beside):
        """How many lines of the Chinese file are adverts or marks of whoever made it, looked up once for every version. At least 1 for an ASS file."""
        name = beside["zh"][0] if beside["zh"] else ""
        kind = name.rsplit(".", 1)[-1].lower()
        if kind not in ("srt", "ass", "ssa"):
            return 0
        path = os.path.join(os.path.dirname(full), name)
        info = os.stat(path)
        stamp, row = f"{name}:{info.st_size}:{info.st_mtime_ns}", self.store.one("SELECT stamp, count FROM marks WHERE path = ?", relative)
        if row and row[0] == stamp:
            return row[1]
        count = 0
        with contextlib.suppress(ValueError, IndexError):  # an empty or damaged file
            with open(path, "rb") as f:
                lines = parse(f.read(20_000_000), kind)
            count = max(len(marked(lines)) if lines else 0, kind != "srt")
        self.store.write("INSERT OR REPLACE INTO marks VALUES(?, ?, ?)", relative, stamp, int(count))
        return int(count)

    def clean(self, relative, _):
        """Take adverts and marks out of the Chinese file, and make it an SRT. Words and timing stay. The old file is kept, so it can be undone."""
        full, beside = self.full(relative), self.beside(relative)
        if not self.markings(full, relative, beside):
            raise Trouble("there is nothing to clean up any more")
        old = beside["zh"][0]
        with open(os.path.join(os.path.dirname(full), old), "rb") as f:
            raw = f.read()
        kind = old.rsplit(".", 1)[1].lower()
        gone, new = len(marked(parse(raw, kind))), rewrite(raw, kind, lambda when: when)
        if not parse(new, "srt"):
            raise Trouble("nothing would be left of this subtitle")
        name, away = self.place(relative, "zh-TW", "srt", new, [old])
        words = ", ".join(filter(None, (f"{gone} line{'' if gone == 1 else 's'} left out" if gone else "", "saved as SRT" if kind != "srt" else "")))
        self.store.write("INSERT INTO placed(path, name, sha256, away, source, at, state) VALUES(?, ?, ?, ?, ?, ?, 'done')", relative, name, hashlib.sha256(new).hexdigest(),
                         json.dumps([away, [old]]), "cleaned up: " + words, time.time())
        return {"video": self.update(relative), "words": words}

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
            if rows[path]["stamp"] not in stamps and not first and self.save_new and rows[path]["unsaved"]:
                self.store.write("INSERT INTO jobs(kind, path, body) VALUES('save', ?, ?)", path, json.dumps({"about": {"new": True}}))
        with self.store.together():
            new = {row["stamp"]: path for path, row in rows.items() if path not in known}
            for path in set(known) - set(rows):
                if known[path] in new:  # it was only renamed
                    self.store.write("UPDATE labels SET path = ? WHERE path = ?", new[known[path]], path)
                self.store.write("DELETE FROM placed WHERE path = ?", path)
                self.store.write("DELETE FROM marks WHERE path = ?", path)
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
        todo, saved, learned = self.todo(tracks, known, self.beside(relative)), [], {}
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
                    self.place(relative, label, kind, raw)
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
        return os.path.join(self.config, "backups", time.strftime("%Y%m%d-%H%M%S"), os.path.dirname(relative))

    # --- other work for the app -----------------------------------------------------------------
    def add(self, relative, body):
        raw, kind = self.fetch(body["file"]), body["type"]
        if hashlib.sha256(raw).hexdigest() != body["sha256"]:
            raise Trouble("the subtitle arrived damaged")
        if "." + kind not in SUBTITLE:
            raise Trouble("that isn't a subtitle")
        target, have = f"{os.path.splitext(self.full(relative))[0]}.zh-TW.{kind}", self.beside(relative)["zh"]
        if os.path.exists(target):
            with open(target, "rb") as f:
                if f.read() == raw:  # it was placed just before a restart
                    return {"video": self.update(relative)}
        if have and not body.get("replace"):
            raise Trouble("there is already a Chinese subtitle next to it")
        name, away = self.place(relative, "zh-TW", kind, raw, have)
        self.store.write("INSERT INTO placed(path, name, sha256, away, source, at, state) VALUES(?, ?, ?, ?, ?, ?, 'done')", relative, name, body["sha256"],
                         json.dumps([away, have]), (body.get("about") or {}).get("from", ""), time.time())
        return {"video": self.update(relative)}

    def remove(self, relative, body):
        """Take back a download that was added, and put what it replaced in its place again."""
        row = self.store.one("SELECT name, sha256, away, source FROM placed WHERE id = ? AND path = ? AND state = 'done'", body["placed"], relative)
        if not row:
            raise Trouble("that can't be undone any more")
        (name, digest, (away, old)), folder = (row[0], row[1], json.loads(row[2])), os.path.dirname(self.full(relative))
        target = os.path.join(folder, name)
        if not os.path.exists(target):
            raise Trouble("that subtitle isn't there any more")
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
        self.store.write("UPDATE placed SET state = 'undone' WHERE id = ?", body["placed"])
        return {"video": self.update(relative), "cleaned": row[3].startswith("cleaned up")}

    def reference(self, relative, body):
        full, row, beside = self.full(relative), self.update(relative), self.beside(relative)
        folder, (tracks, _) = os.path.dirname(full), self.tracks_of(relative)
        # an English file next to the video only counts if the video has such a track, so it can have come from there
        own = beside["en"] and any(t["codec"] in TEXT and not t["forced"] and classify(t["language"], t["title"]) == "en" for t in tracks)
        quick = (body.get("about") or {}).get("quick")  # only guessing which film a file is for, which isn't worth reading a whole video
        found = reference(full, None if quick else self.run, os.path.join(folder, beside["en"][0]) if own else None)
        if not found:
            raise Trouble("nothing built in to compare with")
        if row["problem"] and beside["zh"]:
            with open(os.path.join(folder, beside["zh"][0]), "rb") as f:
                raw = f.read(2_000_001)
            if len(raw) <= 2_000_000:
                found["current"] = {"name": beside["zh"][0], "data": base64.b64encode(raw).decode()}
        return {"reference": found, "stamp": row["stamp"]}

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
        """taiwan: several Traditional tracks, and only the user can tell which one is Taiwanese. which: there is no AI to look at a track."""
        answers = [known.get(str(t["nth"])) for t in self.unclear(relative, tracks)]
        return "taiwan" if "choose" in answers else "which" if zh == "check" and not self.ai.ready else ""

    def sweep(self):
        """Look at all unclear labels again after the AI or the setting for labels changed."""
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
        """What the AI says a picture track is, or unclear if it still isn't sure after seeing other lines."""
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
                        self.store.write("UPDATE videos SET stamp = ?, tried = CASE WHEN tried = ? THEN ? ELSE tried END, tracks = ? WHERE path = ?",
                                         stamp, was, stamp, json.dumps(list_tracks(full)), relative)
                        self.tell(kind="restamp", path=relative, ok=True, was=was, video=self.update(relative),
                                  labels=[] if problem else sorted({labels.words(label) for label in wanted.values()}))
                if problem:
                    raise problem
                return old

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
            "quick": {"add": "saving the Chinese subtitle", "look": "reading a few subtitle pictures",
                      "peek": "reading a few subtitle pictures", "label": "updating", "clean": "cleaning up a subtitle", "remove": "taking a subtitle back", "undo": "putting the old label back", "forget": "stopping"},
            "labels": {"identify": "finding out which Chinese it has", "relabel": "correcting a label"},
            "slow": {"save": "saving built-in subtitles", "reference": "finding out when people talk"}}

    def run(self, arguments):
        """Run ffmpeg at low priority and return what it prints. The percentage is how much of the video was read."""
        size, active, output, held = os.path.getsize(next(a[5:] for a in arguments if a.startswith("file:"))), 0, [], False
        with tempfile.TemporaryFile(dir=self.stage) as errors:
            process = subprocess.Popen(["nice", "-n", "15", "ffmpeg", "-hide_banner", "-nostdin", "-v", "error", *arguments],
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
                    if active > LONGEST:
                        raise Broken("reading the video took more than 3 hours")
                    try:
                        with open(f"/proc/{process.pid}/io") as f:
                            done = int(f.readline().split()[1])
                        if "slow" in self.now:
                            self.now["slow"]["percent"] = min(99, 100 * done // max(1, size))
                    except (OSError, ValueError, IndexError):
                        pass
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
            reader.join(30)
            if process.returncode:
                errors.seek(0)
                raise Broken("ffmpeg: " + (errors.read().decode(errors="replace").strip()[-200:] or "failed"))
        return output[0] if output else b""

    def worker(self, which):
        kinds = tuple(self.WORK[which])
        while True:
            job = None
            if which not in ("slow", "labels") or not (self.paused or self.stopped):
                put_off = [str(ident) for ident, until in list(self.later.items()) if until > time.time()]
                job = self.store.one(f"SELECT id, kind, path, body FROM jobs WHERE kind IN ({','.join('?' * len(kinds))}) "
                                     f"AND id NOT IN ({','.join(put_off)}) ORDER BY kind = 'reference', id LIMIT 1", *kinds)
            if job:
                self.do(which, *job)
            else:
                with self.wake:
                    self.wake.wait(5)

    def do(self, which, ident, kind, path, body):
        body = json.loads(body)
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
                due = time.mktime(time.strptime(time.strftime("%Y-%m-%d ") + SCAN_AT, "%Y-%m-%d %H:%M"))
                while due <= time.time() + 60:
                    due += 86400
            time.sleep(30)

    def start(self):
        for which in self.WORK:
            threading.Thread(target=self.worker, args=(which,), daemon=True).start()
        threading.Thread(target=self.clock, daemon=True).start()
