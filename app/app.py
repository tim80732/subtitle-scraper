"""Behind the web page: what the library has, what is missing, what was found for it, and what the user chose."""
import base64
import collections
import contextlib
import hashlib
import json
import os
import re
import shutil
import threading
import time
import traceback
import unicodedata
import uuid

import lead
import trim

from ai import NoAnswer, agrees
from downloads import KINDS as SUBTITLES, ORDER, Preview, Unusable, best_for, episode_of, language_of, load, unpack, with_traditional, worth_downloading
from plex import SignIn
from r3sub import SOURCES, Blocked, Failed, Unreachable, seasons
from store import Store
from subhd import KINDS as HD_KINDS, SOURCES as HD_SOURCES, Away, address, chinese_name, original_name, season_in_chinese, suitable
from subs import CREDIT, parse, rewrite
from timing import clock, compare, long_gap
from voices import SPEEDS, Change

DEFAULTS = {"keep": {"zh": True, "en": True}, "save_new": True, "search_new": True, "approve": "ai", "prefer": "sup", "r3sub": True, "subhd": True, "fix_labels": True, "trim_new": False, "trim_at": "02:00"}
REVIEWS = 3                 # how often the LLM gets other lines of a download when it isn't sure
MOST, ENOUGH = 4, 2         # downloads tried in one search, and the number of fitting ones after which it stops
LOOKS = 12                  # results opened in one search to see which files they hold
SILENCE = 4 * 3600          # seconds without any answer after which a server's comparison is given up
SETTLE = 120                # seconds before searching for a new video, so that a whole season is searched for once
AGAIN = (1, 3, 7, 14)       # days after an import at which the search is repeated while Chinese is still missing
MONTH = 30 * 86400          # seconds after which everything that is still missing is searched for again
OFFERED = 3 * 86400         # seconds before a title is looked up again while only browsers may download
HD_PAGES = 3                # pages with results that are read on SubHD while nothing usable was on the ones before
HD_LOOKS = 10               # pages of single subtitles that are read for one title on SubHD, to see which files they have
HD_LATER = 6 * 3600         # seconds after which SubHD is asked again if it couldn't be
GUESSES = 20                # films that a dropped file without a telling name is compared with
UNUSED = 86400              # seconds after which what the app downloaded itself is deleted, once nobody needs it any more
WATCHED = 30                # seconds between questions to Jellyfin and Plex whether someone is watching
GONE = 120                  # seconds without a word after which a server counts as not connected
SERVICES = {"DSNP": "Disney+", "AMZN": "Amazon", "ATVP": "Apple TV+", "ATV": "Apple TV", "NF": "Netflix", "HULU": "Hulu", "PCOK": "Peacock", "PMTP": "Paramount+",
            "MAX": "HBO Max", "HMAX": "HBO Max", "HBO": "HBO", "IT": "iTunes", "MA": "Movies Anywhere", "CR": "Crunchyroll", "STAN": "Stan", "CRAV": "Crave",
            "BCORE": "Bravia Core", "IP": "BBC iPlayer", "FRIDAY": "friDay", "LINETV": "LINE TV"}
KINDS = {"sup": "PGS", "srt": "SRT", "ass": "SRT", "ssa": "SRT"}  # as they are saved
BY_HAND = "r3sub only lets browsers download right now"
WAITS = {"breaks": "Different ad breaks", "speed": "Another speed", "unsure": "Timing unclear", "inside": "Built-in Chinese is off"}  # timing that the user has to decide about
STAGES = ("search", "download", "timing", "ai", "done")  # what a title goes through, as the page shows it
# how a video's file name shows where it came from, and the matching label on r3sub
RELEASES = ((r"2160p.*(remux|blu-?ray)|(remux|blu-?ray).*2160p", ("4K藍光原碟", "藍光原碟")), (r"remux|blu-?ray", ("藍光原碟", "4K藍光原碟")),
            (r"\bNF\b", ("Netflix官方",)), (r"\bDSNP\b", ("Disney官方",)), (r"\bAMZN\b", ("Amazon官方",)), (r"\bATVP?\b", ("AppleTV",)),
            (r"\[iT WEB|iTunes", ("iTunes官方",)), (r"\b(H?MAX|HBO)\b", ("HBOGO",)), (r"\bCP\b|CatchPlay", ("CatchPlay官方",)))
DISC, DISC_SOURCES = re.compile(r"remux|blu-?ray|bd-?rip", re.I), ("4K藍光原碟", "藍光原碟")
SCHEMA = """
CREATE TABLE IF NOT EXISTS titles(id INTEGER PRIMARY KEY, server TEXT, folder TEXT, season INTEGER, name TEXT, year INTEGER, imdb TEXT,
    state TEXT DEFAULT '', note TEXT DEFAULT '', seen TEXT DEFAULT '{}', again REAL DEFAULT 0, tries INTEGER DEFAULT 0, redo INTEGER DEFAULT 0,
    offer TEXT DEFAULT '{}', searched INTEGER DEFAULT 0, hd TEXT DEFAULT '', picked TEXT DEFAULT '[]',
    UNIQUE(server, folder, season));
CREATE TABLE IF NOT EXISTS videos(server TEXT, path TEXT, title INTEGER, stamp TEXT, zh TEXT, en TEXT, problem TEXT, unsaved INTEGER, ask TEXT DEFAULT '',
    inside INTEGER DEFAULT 0, marks INTEGER DEFAULT 0, own INTEGER DEFAULT 0, PRIMARY KEY(server, path));
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, title INTEGER, kind TEXT, ref TEXT, after REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS candidates(id INTEGER PRIMARY KEY AUTOINCREMENT, title INTEGER, source TEXT, folder TEXT, about TEXT, results TEXT);
CREATE TABLE IF NOT EXISTS refs(server TEXT, path TEXT, stamp TEXT, source TEXT, body TEXT, PRIMARY KEY(server, path));
CREATE TABLE IF NOT EXISTS commands(id INTEGER PRIMARY KEY AUTOINCREMENT, server TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, server TEXT, title INTEGER, name TEXT, text TEXT, tone TEXT);
CREATE TABLE IF NOT EXISTS accepted(server TEXT, path TEXT, problem TEXT, PRIMARY KEY(server, path));
CREATE TABLE IF NOT EXISTS drops(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, name TEXT, folder TEXT, titles TEXT DEFAULT '[]', problem TEXT DEFAULT '', gone INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS refresh(server TEXT, path TEXT, since REAL, PRIMARY KEY(server, path));
CREATE TABLE IF NOT EXISTS plexes(server TEXT, path TEXT, since REAL, inside INTEGER, PRIMARY KEY(server, path));
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY AUTOINCREMENT, title INTEGER, name TEXT, about TEXT, ended REAL DEFAULT 0, state TEXT DEFAULT 'open',
    stage TEXT DEFAULT 'search', steps TEXT DEFAULT '{}', wanted INTEGER DEFAULT 0, added INTEGER DEFAULT 0, paths TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS given(title INTEGER, folder TEXT, name TEXT, at REAL, PRIMARY KEY(title, folder));
CREATE TABLE IF NOT EXISTS trims(title INTEGER PRIMARY KEY, gone TEXT, at REAL, timed INTEGER, state TEXT, paths TEXT DEFAULT '[]', now TEXT DEFAULT '', total INTEGER DEFAULT 0, done INTEGER DEFAULT 0, ended REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS trimmed(server TEXT, path TEXT, at REAL, count INTEGER, PRIMARY KEY(server, path));
CREATE TABLE IF NOT EXISTS checks(server TEXT, path TEXT, at REAL, state TEXT, off REAL DEFAULT 0, way TEXT DEFAULT '', body TEXT DEFAULT '{}', file TEXT DEFAULT '', lib INTEGER DEFAULT 0,
    placed INTEGER DEFAULT 0, PRIMARY KEY(server, path));
CREATE TABLE IF NOT EXISTS delays(server TEXT, path TEXT, at REAL, shift REAL, placed INTEGER, PRIMARY KEY(server, path));
CREATE TABLE IF NOT EXISTS checking(server TEXT, path TEXT, lib INTEGER DEFAULT 0, first INTEGER DEFAULT 0, since REAL DEFAULT 0, PRIMARY KEY(server, path));
CREATE TABLE IF NOT EXISTS arrivals(server TEXT, path TEXT, at REAL, PRIMARY KEY(server, path));
CREATE TABLE IF NOT EXISTS sent(address TEXT PRIMARY KEY, title INTEGER, episode TEXT, at REAL);
"""
UNDER_WAY, PATIENCE = ("wait", "compare"), 1800  # links that the agent got, and how long the app waits for a file
Title = collections.namedtuple("Title", "id server folder season name year imdb state note seen again tries redo offer searched hd picked")
Video = collections.namedtuple("Video", "path stamp zh problem")


class Offline(Exception):
    """The server with this video isn't connected right now."""


class Stopped(Exception):
    """The user stopped the search."""


class ByHand(Exception):
    """The site has something, but only a browser may download it. until: when the app may try again."""

    def __init__(self, until):
        super().__init__(BY_HAND)
        self.until = until


# --- names --------------------------------------------------------------------------------------
def title_of(path):
    """(folder, season or -1, name, year, IMDb number) of the film or show that a video belongs to."""
    parts = path.split("/")
    folder = "/".join(parts[:2]) if len(parts) > 2 else os.path.splitext(path)[0]
    base = re.sub(r"\s*[\[{(](?:imdb|tmdb|tvdb)[^\])}]*[\])}]", "", folder.rsplit("/", 1)[1])
    year, imdb = re.search(r"\((\d{4})\)", base), re.search(r"\bimdb(?:id)?-(tt\d+)", path)
    season = (episode_of(parts[-1]) or (0, 0))[0] if parts[0] == "tv" else -1
    return folder, season, re.sub(r"\s*\(\d{4}\)\s*$", "", base), int(year[1]) if year else None, imdb[1] if imdb else ""


def version(path):
    """Which release a video is, by its file name: 4K Blu-ray remux, 4K WEB-DL (Netflix)... Empty if the name doesn't say."""
    name = path.rsplit("/", 1)[-1]
    size = re.search(r"\b(2160|1080|720|576|480)[pi]\b", name, re.I)
    web = re.search(r"\bweb[-. ]?(dl|rip)?(?=[-. \]]|$)", name, re.I)
    if re.search(r"\bremux\b", name, re.I):
        kind = "Blu-ray remux"
    elif re.search(r"\bblu-?ray\b|\bb[dr]rip\b", name, re.I):
        kind = "Blu-ray encode"
    elif web and (size or web[1]):
        service = re.search(r"(\w+)[-. ]$", name[:web.start()])
        service = SERVICES.get(service[1].upper()) if service else None
        kind = ("WEBRip" if (web[1] or "").lower() == "rip" else "WEB-DL") + (f" ({service})" if service else "")
    elif re.search(r"\bhdtv\b", name, re.I):
        kind = "HDTV"
    elif re.search(r"\bdvd", name, re.I):
        kind = "DVD"
    else:
        kind = ""
    return " ".join(filter(None, ({"2160": "4K"}.get(size[1], size[1] + "p") if size else "", kind)))


def release(path):
    """The group that made a release, as named at the end of a file name. Empty if it isn't."""
    found = re.search(r"-(\w+)$", os.path.splitext(path.rsplit("/", 1)[-1])[0])
    return found[1] if found and not re.fullmatch(r"(?i)dl|rip|ray|\d+p?", found[1]) else ""


def spans(paths):
    """The episodes of these videos in words: E01–E04, E06"""
    numbers, found = sorted({episode[1] for episode in (episode_of(path.rsplit("/", 1)[-1]) for path in paths) if episode}), []
    for number in numbers:
        if found and found[-1][1] == number - 1:
            found[-1][1] = number
        else:
            found.append([number, number])
    return ", ".join(f"E{a:02}" + ("" if a == b else f"{', ' if b == a + 1 else '–'}E{b:02}") for a, b in found)


def listed(versions):
    """The versions of a season's episodes in words, the most common one first."""
    names = [name for name, _ in versions.most_common() if name]
    return " and ".join(names[:2]) + (" and others" if len(names) > 2 else "")


def short(path):
    """A readable name for one video: Banshee S01E04, or the film."""
    _, season, name, _, _ = title_of(path)
    found = episode_of(path.rsplit("/", 1)[-1]) if season >= 0 else None
    return f"{name} S{found[0]:02}E{found[1]:02}" if found else name


def variants(name):
    """The name as it is, and without what sites often leave out: Marvel's Daredevil, Star Wars - Andor."""
    found = [name, re.sub(r"^\w+(?: \w+)?['’]s ", "", name), *re.split(r" - |: ", name)[1:]]
    return list(dict.fromkeys(v for v in found if len(v) > 3 or v == name))


def plain(name):
    name = unicodedata.normalize("NFKD", name.lower().replace("&", "and"))
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in name if not unicodedata.combining(c)))


def same_title(name, year, result):
    ours, theirs = {plain(v) for v in variants(name)[:2]}, {plain(v) for v in variants(result["name"])[:2]}
    return bool((ours & theirs) - {""}) and (not year or not result["year"] or abs(year - result["year"]) <= 1)


def spelled(text):
    """The words of a name with a space around each, so that whole words can be found in it."""
    text = unicodedata.normalize("NFKD", re.sub(r"['\u2019]", "", text.lower()).replace("&", " and "))
    return " " + " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c)))) + " "


def names(text, title):
    """How well a file name names a title: the number of letters they share, or 0."""
    if title.imdb and re.search(rf"{title.imdb}(?!\d)", text):
        return 1000
    years = [int(y) for y in re.findall(r"(?<!\d)(?:19|20)\d\d(?!\d)", text) if y not in title.name]
    if title.season < 0 and title.year and years and all(abs(y - title.year) > 1 for y in years):
        return 0  # another film with the same name
    best = 0
    for name in variants(title.name):
        size = len(plain(name))
        if size < 4 and title.year not in years:
            continue  # Up, Us and It are in many names
        if spelled(name).strip() and spelled(name) in spelled(text) or size >= 8 and plain(name) in plain(text):
            best = max(best, size)
    chinese = [re.sub(r"[^0-9\u4e00-\u9fff]", "", value) for value in (text, *(o["title"] for o in json.loads(title.offer or "{}").get("found", [])))]
    return max([best, *(2 * len(name) for name in chinese[1:] if len(name) >= 3 and name in chinese[0])])


def named_in(text, titles):
    """The ids of the titles that a file name names. Empty if it could be several."""
    scores = {title.id: names(text, title) for title in titles}
    top = max(scores.values(), default=0)
    found = [title for title in titles if top and scores[title.id] == top]
    if any(title.season >= 0 for title in found):
        episode = episode_of(text)
        named = {episode[0]} if episode else seasons(re.sub(r"[_.]", " ", text))
        if named:
            return {title.id for title in found if title.season in named}
    return {found[0].id} if len(found) == 1 else set()


def telling(lines, compared):
    """The different ones among these moments that have something to compare, without very short lines if enough others are left."""
    lines = [line for line in lines if (line["chinese"] or line["chinese_png"]) and (not compared or line["text"] or line["png"])]
    lines = list({line["at"]: line for line in lines}.values())
    long = [line for line in lines if not line["text"] or len(line["text"].split()) >= 4]
    return sorted(long if len(long) >= 8 else lines, key=lambda line: line["at"])


def amount(number, word):
    return f"{number} {word}{'' if number == 1 else 's'}"


STAGED = re.compile(r"up-[0-9a-f]{12}")  # the folder of a file that the user handed in
# Small jobs that are done in a moment, but not at once: what they are called under Progress, and what happens
WORKS = {"clean": ("Clean up", "Taking out adverts and names"), "retime": ("Timing", "Moving the subtitle"), "remove": ("Undo", "Putting the old subtitle back"), "first": ("Sound", "Setting the default sound")}


DRIFT = "Timing drift"


def waits(state, path):
    """What the user has to decide about, in words. A film has no breaks for adverts: parts that are off by their own amount mean that its subtitle is from another edition."""
    return DRIFT if state == "breaks" and title_of(path)[1] < 0 else WAITS[state]


class App:
    def __init__(self, name, config, jellyfin, site, ai, sonarr, hd, radarr=None, plex=None):
        """name: this server, as shown on the page."""
        self.name, self.ai = name, ai
        self.radarr, self.tracks, self.stop_trim, self.watched = radarr, lambda folder="": {}, lambda path, kind="trim": None, (0, False)
        self.advert_lines = lambda path: []
        self.came_from = lambda path: ""
        self.plex, self.plex_state, self.plex_matched, self.plex_later, self.playing, self.blocked = plex, "checking", (None, ""), 0, [], set()
        self.plex_name, self.signing, self.helper, self.heard, self.extras = "", None, None, (0, {}), set()
        self.config, self.jellyfin, self.site, self.sonarr, self.hd = config, jellyfin, site, sonarr, hd
        self.downloads, self.files = os.path.join(config, "downloads"), os.path.join(config, "files")
        os.makedirs(self.downloads, exist_ok=True)
        os.makedirs(self.files, exist_ok=True)
        self.store, self.changed = Store(os.path.join(config, "app.db"), SCHEMA), threading.Condition()
        if "ask" not in [column[1] for column in self.store.read("PRAGMA table_info(videos)")]:  # made before the app asked about labels
            self.store.write("ALTER TABLE videos ADD COLUMN ask TEXT DEFAULT ''")
        if "inside" not in [column[1] for column in self.store.read("PRAGMA table_info(videos)")]:
            self.store.write("ALTER TABLE videos ADD COLUMN inside INTEGER DEFAULT 0")
        if "marks" not in [column[1] for column in self.store.read("PRAGMA table_info(videos)")]:
            self.store.write("ALTER TABLE videos ADD COLUMN marks INTEGER DEFAULT 0")
        if "own" not in [column[1] for column in self.store.read("PRAGMA table_info(videos)")]:
            self.store.write("ALTER TABLE videos ADD COLUMN own INTEGER DEFAULT 0")
        if not self.store.setting("leads"):  # before 1.4 the timing was measured in another way
            self.store.write("DELETE FROM checks WHERE state != 'fixed'")
            self.store.set("leads", True)
        if "offer" not in [column[1] for column in self.store.read("PRAGMA table_info(titles)")]:
            self.store.write("ALTER TABLE titles ADD COLUMN offer TEXT DEFAULT '{}'")
        if "searched" not in [column[1] for column in self.store.read("PRAGMA table_info(titles)")]:  # made before first searches started by themselves
            with self.store.together():
                self.store.write("ALTER TABLE titles ADD COLUMN searched INTEGER DEFAULT 0")
                self.store.write("UPDATE titles SET searched = 1 WHERE note != '' OR seen != '{}' OR offer NOT IN ('', '{}') OR tries > 0 OR again > 0")
        if "hd" not in [column[1] for column in self.store.read("PRAGMA table_info(titles)")]:
            self.store.write("ALTER TABLE titles ADD COLUMN hd TEXT DEFAULT ''")
        if "picked" not in [column[1] for column in self.store.read("PRAGMA table_info(titles)")]:
            self.store.write("ALTER TABLE titles ADD COLUMN picked TEXT DEFAULT '[]'")
        if "paths" not in [column[1] for column in self.store.read("PRAGMA table_info(runs)")]:
            self.store.write("ALTER TABLE runs ADD COLUMN paths TEXT DEFAULT '[]'")
        if "gone" not in [column[1] for column in self.store.read("PRAGMA table_info(drops)")]:
            self.store.write("ALTER TABLE drops ADD COLUMN gone INTEGER DEFAULT 0")
        for column, start in (("extra", "[]"), ("failed", "[]"), ("note", "")):
            if column not in [one[1] for one in self.store.read("PRAGMA table_info(trims)")]:
                self.store.write(f"ALTER TABLE trims ADD COLUMN {column} TEXT DEFAULT '{start}'")
        for column in ("most", "even"):
            if column not in [one[1] for one in self.store.read("PRAGMA table_info(trims)")]:
                self.store.write(f"ALTER TABLE trims ADD COLUMN {column} INTEGER DEFAULT 0")
        # before SubHD was searched by IMDb number and Chinese name, it could find nothing or another show
        self.store.write("UPDATE titles SET hd = '' WHERE hd != '' AND hd NOT LIKE '%\"chinese\"%'")
        for table, column in (("events", "text"), ("titles", "note"), ("runs", "steps")):  # up to 1.3 the LLM was called AI
            self.store.write(f"UPDATE {table} SET {column} = replace(replace({column}, 'the AI', 'the LLM'), 'The AI', 'The LLM') WHERE {column} LIKE '%checked by the AI%' OR {column} LIKE 'The AI %' OR {column} LIKE '%\"The AI %'")
        if not self.store.setting("given"):  # files of the user from before they were remembered by title
            with self.store.together():
                for name, folder, titles, at in self.store.read("SELECT name, folder, titles, at FROM drops WHERE problem = ''"):
                    for title in json.loads(titles):
                        self.store.write("INSERT OR IGNORE INTO given VALUES(?, ?, ?, ?)", title, folder, name, at)
                self.store.set("given", True)
        self.book = self.store.setting("book") or self.store.set("book", uuid.uuid4().hex)
        self.servers, self.awaited, self.answers, self.adding = {}, set(), {}, {}
        self.swaps = {}  # subtitles that the user handed in to be used right away: {number: {commands, look, why, over}}
        self.works = {}  # what the user started and waits for: {command: {kind, path, server, at, state, text}}
        self.failed, self.ticks, self.sizes, self.handing = set(), 0, {}, threading.Lock()
        self.working, self.halt, self.jellyfin_state = "", False, "checking"
        self.matched = None, ""  # how many videos Jellyfin has in its media folder, and the path of one
        if not self.store.setting("runs"):  # what was added before the stages were remembered
            with self.store.together():
                for title, at, names in self.store.read("SELECT title, max(at), count(DISTINCT name) FROM events WHERE text LIKE 'Chinese added%' AND title > 0 GROUP BY title ORDER BY 2"):
                    if self.title(title) and not (self.title(title).season < 0 and self.wanted(title)):
                        self.store.write("INSERT INTO runs(title, name, about, ended, state, stage, wanted, added) VALUES(?, ?, ?, ?, 'done', 'done', ?, ?)",
                                         title, self.heading(self.title(title)), self.version_of(title), at, names, names)
                self.store.set("runs", True)

    def options(self):
        given = self.store.setting("options", {})
        if given.pop("ask_first", True) is False:  # an older name
            given.setdefault("approve", "timing")
        return {**DEFAULTS, **given}

    def judge_is(self):
        """Who decides about downloads: ai, timing or me. Without an LLM that is the user."""
        approve = self.options()["approve"]
        return approve if approve != "ai" or self.ai.ready else "me"

    def review_waiting(self):
        """Let the LLM look at what is still waiting for the user, and at what an error kept it from."""
        if self.judge_is() == "ai":
            for title, state in self.store.read("SELECT id, state FROM titles WHERE state IN ('choose', 'none') AND NOT redo"):
                if state == "choose" or any(self.sure(r) and self.hopeful(r) for row in self.choices(title) for r in row[4].values()):
                    self.add_task(title, "review", "online")

    @staticmethod
    def hopeful(result):
        """The LLM didn't read it yet, or agreed with it."""
        return not result.get("review") or result["review"]["ok"]

    def ai_changed(self):
        self.store.write("UPDATE tasks SET after = 0 WHERE kind = 'review'")
        self.choose_options({})

    def choose_options(self, wanted):
        options = self.options()
        for name, value in wanted.items():
            if name == "prefer" and value in ("sup", "srt") or name == "approve" and value in ("ai", "timing", "me") or name in (
                    "save_new", "search_new", "r3sub", "subhd", "fix_labels", "trim_new") and isinstance(value, bool):
                options[name] = value
            elif name == "trim_at" and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(value)):
                options[name] = value
            elif name == "keep" and all(isinstance(value.get(language), bool) for language in ("zh", "en")):
                options[name] = {language: value[language] for language in ("zh", "en")}
        self.store.set("options", options)
        self.review_waiting()
        for title, in self.store.read("SELECT id FROM titles WHERE state IN ('choose', 'none')"):
            self.settle(title)  # who decides may be someone else now
        self.nudge()

    def nudge(self):
        """Something happened: wake everyone who is waiting."""
        with self.changed:
            self.ticks += 1
            self.changed.notify_all()

    def wait(self, ticks, seconds):
        """Wait for the next nudge after ticks was read. Never read the store in here: a writer nudges while holding it."""
        with self.changed:
            self.changed.wait_for(lambda: self.ticks != ticks, max(0, seconds))

    def event(self, server, path, text, tone):
        self.store.write("INSERT INTO events(at, server, title, name, text, tone) VALUES(?, ?, ?, ?, ?, ?)", time.time(), server,
                         self.title_id(server, path) if path else None, short(path) if path else server, text, tone)

    def tell(self, server, path, inside=False):
        """Jellyfin and Plex should look at a video again. inside: the video itself changed, not only the files next to it."""
        self.store.write("INSERT OR REPLACE INTO refresh VALUES(?, ?, ?)", server, path, time.time())
        self.tell_plex(server, path, inside)

    def tell_plex(self, server, path, inside=False):
        if self.plex and self.plex.key():
            self.store.write("INSERT INTO plexes VALUES(?, ?, ?, ?) ON CONFLICT(server, path) DO UPDATE SET since = excluded.since, inside = max(inside, excluded.inside)", server, path, time.time(), int(inside))
            self.plex_later = 0

    # --- the servers ----------------------------------------------------------------------------
    def settings_for(self, server):
        options = self.options()
        return {"keep": options["keep"], "save_new": options["save_new"], "fix_labels": options["fix_labels"], "trim_new": options["trim_new"], "origins": self.origins(), "paused": server in self.store.setting("paused", [])}

    def agent(self, body):
        """One exchange with a server's engine: take its results, and answer with new work."""
        server, received = body["server"], 0
        with self.store.together():
            received = self.store.setting("received:" + body["engine"], 0)
            for message in body["messages"]:
                if message["id"] > received:
                    received = message["id"]
                    try:
                        self.handle(server, message)
                    except Exception:  # one odd message must not block the ones after it
                        traceback.print_exc()
            self.store.set("received:" + body["engine"], received)
        for message in body["messages"]:  # after everything about it is stored, as the page looks again right away
            if message.get("re") in self.works:
                self.works[message["re"]].update(state="done" if message["ok"] else "failed", text=message.get("text") or "", at=time.time())
        if body["messages"]:
            self.heard = 0, {}
            if body["book"] == self.book and self.store.one("SELECT 1 FROM commands WHERE server = ? AND id <= ?", server, body["last"]):
                self.store.write("DELETE FROM commands WHERE server = ? AND id <= ?", server, body["last"])
        before = self.servers.get(server, {})
        if not self.connected(server):  # it is back, so what was put off can go on
            self.store.write("UPDATE tasks SET after = 0 WHERE after > 0 AND title IN (SELECT id FROM titles WHERE server = ?)", server)
        if body["state"]["stopped"] and not before.get("state", {}).get("stopped"):
            self.pause(server, True)  # it stopped by itself after several problems, so wait for the user
        settings = self.settings_for(server)
        self.servers[server] = {"seen": time.monotonic(), "state": body["state"], "sent": settings}
        self.nudge()
        until = time.monotonic() + min(20, body["hold"]) * (settings == before.get("sent"))
        while True:
            ticks = self.ticks
            commands = self.store.read("SELECT id, body FROM commands WHERE server = ? ORDER BY id LIMIT 100", server)
            latest = self.settings_for(server)
            if commands or latest != settings or time.monotonic() >= until:
                break
            self.wait(ticks, until - time.monotonic())
        settings = latest
        self.servers[server].update(seen=time.monotonic(), sent=settings)
        return {"book": self.book, "received": received, "settings": settings,
                "commands": [{**json.loads(text), "id": ident} for ident, text in commands]}

    def connected(self, server):
        return time.monotonic() - self.servers.get(server, {}).get("seen", -GONE) < GONE

    def send(self, server, kind, path="", **more):
        with self.store.together():
            ident = self.store.write("INSERT INTO commands(server, body) VALUES(?, ?)", server, json.dumps({"kind": kind, "path": path, **more}))
            if kind in WORKS or kind == "add":
                for old in [old for old, one in self.works.items() if one["state"] != "run" and time.time() - one["at"] > 600]:
                    del self.works[old]
                self.works[ident] = {"kind": kind, "path": path, "server": server, "at": time.time(), "state": "run", "text": ""}
        self.nudge()
        return ident

    def ended(self, idents):
        """How far these commands are: how many still run, and what went wrong."""
        found = [self.works.get(ident, {"state": "failed", "text": "the app was restarted meanwhile"}) for ident in idents]
        return {"left": sum(one["state"] == "run" for one in found), "failed": [one["text"][:1].upper() + one["text"][1:] for one in found if one["state"] == "failed"]}

    def works_now(self):
        """The small jobs that run now, one entry for each kind."""
        with self.store.together():
            found, now = {}, time.time()
            for one in self.works.values():
                if one["state"] != "run" or one["kind"] not in WORKS:
                    continue
                state = self.servers.get(one["server"], {}).get("state", {"now": [], "waiting": 1})
                if now - one["at"] > 300 and self.connected(one["server"]) and not state["now"] and not state["waiting"] and not self.store.one("SELECT 1 FROM commands WHERE server = ?", one["server"]):
                    one.update(state="failed", text="it was interrupted", at=now)  # nobody knows about it any more
                    continue
                found.setdefault(one["kind"], []).append(one["path"])
        return [{"kind": WORKS[kind][0], "name": self.spot(paths[0]), "about": WORKS[kind][1], "more": len(paths) - 1} for kind, paths in found.items()]

    def handle(self, server, message):
        kind, path, ok, row = message["kind"], message["path"], message["ok"], message.get("video")
        about = message.get("about") or {}
        if message.get("re") in self.awaited:
            self.answers[message["re"]] = message
        if kind in ("add", "retime", "remove") and ok:  # it was chosen, measured or adjusted, so a mere comparison with the subtitle inside doesn't count any more
            self.store.write("INSERT OR REPLACE INTO accepted VALUES(?, ?, ?)", server, path, row["problem"])
        if message.get("was"):  # only a label changed, so everything that is known about this video stays true
            self.restamp(server, path, message["was"], row["stamp"])
        if row and not self.store.one("SELECT 1 FROM videos WHERE server = ? AND (path = ? OR stamp != '' AND stamp = ?)", server, path, row["stamp"]) and self.store.one(
                "SELECT 1 FROM videos WHERE server = ?", server):
            self.store.write("INSERT OR IGNORE INTO arrivals VALUES(?, ?, ?)", server, path, time.time())
            self.tell_plex(server, path)
        title = self.remember(server, row) if row else None
        if kind == "scan" and ok:
            self.library(server, message["videos"])
        elif kind == "restamp":
            if message["labels"]:
                self.event(server, path, "Label changed to " + " and ".join(message["labels"]), "ok")
            self.tell(server, path, True)
        elif kind == "save" and ok:
            if about.get("imdb"):
                self.store.write("UPDATE titles SET imdb = ? WHERE id = ? AND imdb = ''", about["imdb"], title)
            words = " and ".join({"zh": "Chinese", "en": "English"}[language] for language in message["saved"])
            if words or not row["zh"]:
                text = f"{words} saved from the video" if words else "No usable subtitle inside the video"
                self.event(server, path, text + ("" if row["zh"] else " · No Chinese yet"), "ok" if row["zh"] and not row["problem"] else "warn")
            if "zh" in message["saved"]:
                self.forget_check(server, path)
            if message["saved"]:
                self.tell(server, path)
            if about.get("new") and not row["zh"]:
                self.arrived(title)
        elif kind == "renew" and ok:  # the video was replaced under the same name
            words = " and ".join({"zh": "Chinese", "en": "English"}[language] for language in message["saved"])
            if words:
                self.event(server, path, f"{words} saved from the video, which was replaced", "ok")
                self.forget_check(server, path)
                self.tell(server, path)
            if message["had"] and row["zh"] == "file" and "zh" not in message["saved"]:  # it was made for the old one
                self.check_timing(path=path)
        elif kind == "reference" and ok:
            body = {name: value for name, value in message["reference"].items() if name != "current"}
            self.store.write("INSERT OR REPLACE INTO refs VALUES(?, ?, ?, ?, ?)", server, path, message["stamp"], body["source"], json.dumps(body))
        elif kind == "add":
            title = title or self.title_id(server, path)
            if ok:
                self.forget_check(server, path)
                if message.get("timing"):
                    self.note_timing(server, path, message["timing"])
                self.store.write("UPDATE runs SET added = added + 1 WHERE title = ? AND state = 'open'", title)
                self.event(server, path, "Chinese added · " + about.get("from", ""), "warn" if row["problem"] else "ok")
                self.tell(server, path)
            else:
                self.event(server, path, f"Chinese not added: {message['text']}", "bad")
            self.adding.pop(message.get("re"), None)
            if title not in self.adding.values():
                self.settle(title)
                self.finish(title)
        elif kind in ("trim", "trimnew"):
            self.trim_result(server, path, message, title or self.title_id(server, path))
        elif kind == "first" and ok:
            self.tell(server, path, True)
        elif kind == "check":
            self.check_result(server, path, message)
        elif kind == "retime" and ok and "delay" in about:
            self.forget_check(server, path)
            self.store.write("INSERT OR REPLACE INTO delays VALUES(?, ?, ?, ?, ?)", server, path, time.time(), about["delay"], message["placed"])
            self.note_timing(server, path, {"state": "left", "why": "Adjusted by you", "file": message["file"]})
            self.tell(server, path)
        elif kind == "retime" and ok:
            self.store.write("DELETE FROM delays WHERE server = ? AND path = ?", server, path)
            self.store.write("UPDATE checks SET state = 'fixed', at = ?, file = ?, placed = ? WHERE server = ? AND path = ?", time.time(), message["file"], message["placed"], server, path)
            self.tell(server, path)
        elif kind == "remove" and ok and message.get("file"):  # only adverts came back
            self.same_times(server, path, message["file"])
        elif kind == "remove" and ok:
            self.store.write("DELETE FROM delays WHERE server = ? AND path = ? AND placed = ?", server, path, message.get("placed", 0))
            row = self.store.one("SELECT body FROM checks WHERE server = ? AND path = ? AND state = 'fixed' AND placed = ?", server, path, message.get("placed", 0))
            if row:  # the user wants it like this
                self.note_timing(server, path, {**json.loads(row[0]), "state": "left", "why": "You took the change back"})
            else:
                self.forget_check(server, path)
        elif kind == "clean" and ok:
            self.same_times(server, path, message["file"])
            if message.get("kept"):  # what the user left in isn't asked about again
                self.store.set("kept", {**self.store.setting("kept", {}), path: int(row.get("marks", 0))})
            self.event(server, path, "Chinese cleaned up · " + message["words"], "ok")
            self.tell(server, path)
        elif not ok and not about.get("quick") and (about.get("alone") or kind not in ("peek", "look", "undo", "remove", "first", "retime")):  # those were answered on the page
            self.event(server, path, message["text"], "bad")

    def restamp(self, server, path, was, now):
        self.store.write("UPDATE videos SET stamp = ? WHERE server = ? AND path = ? AND stamp = ?", now, server, path, was)
        self.store.write("UPDATE refs SET stamp = ? WHERE server = ? AND path = ? AND stamp = ?", now, server, path, was)
        self.store.write("UPDATE titles SET seen = replace(seen, ?, ?) WHERE id = ?", json.dumps(was), json.dumps(now), self.title_id(server, path))

    def title_id(self, server, path):
        folder, season, name, year, imdb = title_of(path)
        row = self.store.one("SELECT id FROM titles WHERE server = ? AND folder = ? AND season = ?", server, folder, season)
        return row[0] if row else self.store.write(
            "INSERT INTO titles(server, folder, season, name, year, imdb) VALUES(?, ?, ?, ?, ?, ?)", server, folder, season, name, year, imdb)

    def remember(self, server, row, before=None):
        """Store what a server said about one video. before: its earlier (stamp, problem), if already looked up."""
        before = before or self.store.one("SELECT stamp, problem FROM videos WHERE server = ? AND path = ?", server, row["path"]) or ("", "")
        title, accepted = self.title_id(server, row["path"]), self.store.one("SELECT problem FROM accepted WHERE server = ? AND path = ?", server, row["path"])
        if before[0] and row["stamp"] and before[0] != row["stamp"]:  # another video now, so what was found doesn't count any more
            self.store.write("DELETE FROM candidates WHERE title = ?", title)
            self.store.write("DELETE FROM accepted WHERE server = ? AND path = ?", server, row["path"])
            self.forget_check(server, row["path"])
            self.store.write("UPDATE titles SET state = '' WHERE id = ? AND state = 'choose'", title)
            self.store.write("UPDATE titles SET offer = '{}', hd = '' WHERE id = ?", title)
        elif accepted and accepted[0] == row["problem"]:
            row = {**row, "problem": ""}
        self.store.write("INSERT OR REPLACE INTO videos VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", server, row["path"], title,
                         row["stamp"], row["zh"], row["en"], row["problem"], len(row["unsaved"]), row.get("ask", ""), int(row.get("inside", False)), int(row.get("marks", 0)), int(row.get("own", False)))
        if row["problem"] != before[1] and row["zh"] == "file" and row["problem"]:
            self.store.write("UPDATE titles SET state = '' WHERE id = ? AND state = 'skipped'", title)
            self.add_task(title, "own")  # perhaps the file only needs another timing
        return title

    def library(self, server, rows):
        """The full list of a server, sent after it looked for new videos."""
        before = {path: (stamp, problem) for path, stamp, problem in self.store.read("SELECT path, stamp, problem FROM videos WHERE server = ?", server)}
        known = {stamp for stamp, _ in before.values()}  # by size and time, because a renamed video isn't new
        self.store.write("DELETE FROM videos WHERE server = ?", server)
        for row in rows:
            title = self.remember(server, row, before.get(row["path"], ("", "")))
            if before and row["path"] not in before and (not row["stamp"] or row["stamp"] not in known):
                self.store.write("INSERT OR IGNORE INTO arrivals VALUES(?, ?, ?)", server, row["path"], time.time())
                self.tell_plex(server, row["path"])
            if before and row["stamp"] not in known and not row["zh"] and not row["unsaved"]:
                self.arrived(title)

    def job_words(self, server, job):
        """What the page says about a video whose built-in subtitles are being saved."""
        if job.get("kind") not in ("save", "trimnew") or not job["path"]:
            return {}
        title = self.title(self.title_id(server, job["path"]))
        return {"title": title.id, "heading": self.heading(title), "episode": short(job["path"]).rsplit(" ", 1)[-1] if title.season >= 0 else "", "version": version(job["path"]), "trimmed": self.was_trimmed(title.id)}

    def newest(self, most=40):
        """What was added to the library lately, newest first. Episodes of a season that came within a day are one entry."""
        found, last = [], {}
        for at, title, path, zh in self.store.read("SELECT a.at, v.title, v.path, v.zh FROM arrivals a JOIN videos v ON v.server = a.server AND v.path = a.path "
                                                   "ORDER BY a.at DESC, v.path LIMIT 600"):
            entry = last.get(title)
            if not entry or entry["at"] - at > 86400:
                if len(found) == most:
                    break
                entry = last[title] = {"id": title, "at": at, "paths": [], "good": 0}
                found.append(entry)
            entry["paths"].append(path)
            entry["good"] += zh in ("file", "inside")
        for entry in found:
            title, paths = self.title(entry["id"]), entry.pop("paths")
            part = title.season >= 0 and len(paths) < self.store.one("SELECT count(*) FROM videos WHERE title = ?", title.id)[0]
            entry.update(name=self.heading(title), version=version(paths[0]), total=len(paths), film=title.season < 0,
                         episodes=(short(paths[0]).rsplit(" ", 1)[-1] if len(paths) == 1 else spans(paths)) if part else "")
        return found

    def arrived(self, title):
        """A new video has no Chinese: try what the user handed in for this title before, search now, and a few times more in the next two weeks."""
        found = self.title(title)
        episodes = {episode_of(v.path.rsplit("/", 1)[-1]) for v in self.wanted(title)} if found.season >= 0 else set()
        for folder, name, own in self.store.read("SELECT g.folder, g.name, max(t.id = ?) FROM given g JOIN titles t ON t.id = g.title WHERE t.server = ? AND t.folder = ? GROUP BY g.folder ORDER BY g.at DESC",
                                                 title, found.server, found.folder):
            # a pack for another season counts if the names in it tell that it has this one as well
            inside = {episode_of(f["name"], found.season if own else None) for f in self.unpacked(folder) or []} if found.season >= 0 else {None} if self.unpacked(folder) else set()
            if inside & episodes or own and None in inside:
                self.add_task(title, "upload", json.dumps({"folder": folder, "name": name}), after=time.time() + SETTLE / 4)
        if self.options()["search_new"]:
            self.store.write("UPDATE titles SET state = '', tries = 0, again = ? WHERE id = ?", time.time() + AGAIN[0] * 86400, title)
            self.add_task(title, "online", after=time.time() + SETTLE)

    def imported(self, server, payload):
        """Radarr or Sonarr finished an import."""
        if payload.get("eventType") != "Download":
            return
        files = [payload.get("movieFile"), payload.get("episodeFile"), *(payload.get("episodeFiles") or [])]
        about = payload.get("movie") or payload.get("series") or {}

        def inside(found):
            paths = {f["path"] for f in found if isinstance(f, dict) and isinstance(f.get("path"), str)}
            return sorted(m[1] for m in (re.search(r"/((?:movies|tv)/.+)$", path) for path in paths) if m)
        new = inside(files)
        for path in inside(payload.get("deletedFiles") or []):  # the version that this one replaces
            if path not in new:
                self.store.write("DELETE FROM videos WHERE server = ? AND path = ?", server, path)
        language = trim.by_name((about.get("originalLanguage") or {}).get("name"))
        if new and self.options()["trim_new"]:
            if language:
                self.store.set("origins", {**self.store.setting("origins", {}), "/".join(new[0].split("/")[:2]): language})
            elif "/".join(new[0].split("/")[:2]) not in self.origins():
                for service in filter(None, (self.sonarr, self.radarr)):
                    service.test()
        for path in new:
            if self.options()["trim_new"] and path.lower().endswith(".mkv"):  # first, so that everything after it sees the video as it stays
                self.send(server, "trimnew", path, about={"new": True})
            self.send(server, "save", path, about={"new": True, "imdb": str(about.get("imdbId") or "")})

    # --- searching ------------------------------------------------------------------------------
    def title(self, ident):
        row = self.store.one("SELECT * FROM titles WHERE id = ?", ident)
        return Title(*row) if row else None

    def wanted(self, title):
        """Videos of a title that need Chinese, have a Chinese file with a problem, or should get another one (redo)."""
        rows = self.store.read("SELECT path, v.stamp, zh, problem, picked FROM videos v JOIN titles t ON t.id = v.title WHERE t.id = ? AND v.stamp != '' "
                               "AND (zh = '' OR zh = 'file' AND problem != '' OR redo) ORDER BY path", title)
        picked = set(json.loads(rows[0][4])) if rows else ()  # the episodes that should get another one, or none for all of them
        return [Video(*row[:4]) for row in rows if not picked or row[0] in picked or row[2] == "" or row[2] == "file" and row[3]]

    def add_task(self, title, kind, ref="", after=0):
        with self.store.together():
            if self.store.one("SELECT 1 FROM tasks WHERE title = ? AND kind = ? AND ref = ?", title, kind, ref):
                self.store.write("UPDATE tasks SET after = ? WHERE title = ? AND kind = ? AND ref = ?", after, title, kind, ref)
            else:
                self.store.write("INSERT INTO tasks(title, kind, ref, after) VALUES(?, ?, ?, ?)", title, kind, ref, after)
        self.nudge()

    def first_searches(self):
        """Search once, without being asked, for every title that needs Chinese and was never searched for."""
        options, paused = self.options(), self.store.setting("paused", [])
        if not options["search_new"] or not options["r3sub"]:
            return
        with self.store.together():
            for ident, server in self.store.read(
                    "SELECT DISTINCT t.id, t.server FROM titles t JOIN videos v ON v.title = t.id WHERE NOT t.searched AND NOT t.redo AND t.state IN ('', 'none') "
                    "AND v.stamp != '' AND (v.zh = '' OR v.zh = 'file' AND v.problem != '') AND t.id NOT IN (SELECT title FROM tasks) ORDER BY t.id"):
                if server not in paused:  # its videos can't be read now, so nothing could be compared
                    self.add_task(ident, "online", after=time.time() + SETTLE)
            # what isn't a new import any more is searched for once a month
            self.store.write("UPDATE titles SET again = ?, tries = ? WHERE searched AND again = 0 AND NOT redo AND state IN ('', 'none') AND id NOT IN (SELECT title FROM tasks) "
                             "AND id IN (SELECT title FROM videos WHERE stamp != '' AND zh = '')", time.time() + MONTH, len(AGAIN))
            if options["subhd"] and not self.store.setting("held", False):  # searched for before the app knew SubHD, or before that was switched on
                for ident, in self.store.read("SELECT DISTINCT t.id FROM titles t JOIN videos v ON v.title = t.id WHERE t.searched AND t.hd = '' AND NOT t.redo AND t.state IN ('', 'none') "
                                              "AND v.stamp != '' AND v.zh = '' AND t.id NOT IN (SELECT title FROM tasks) ORDER BY t.id"):
                    self.add_task(ident, "subhd")

    def search(self, titles):
        """The user asks for these, so they go first, also while searching is paused."""
        for ident in titles:
            self.store.write("UPDATE titles SET state = '' WHERE id = ? AND state IN ('skipped', 'none')", ident)
            self.add_task(ident, "online", after=-1)

    def redo(self, title, paths=()):
        """The user wants another subtitle than the one that is there, for these videos or all. Nothing is replaced until they choose one."""
        self.store.write("UPDATE titles SET redo = 1, picked = ? WHERE id = ?", json.dumps(sorted(paths)), title)
        self.store.set("alone", [one for one in self.store.setting("alone", []) if one != title])
        self.search([title])

    def had(self, title, folder, stamps):
        """Remember that the user had this download for these videos, or turned it down, so that the next search goes on with another one."""
        if folder.startswith("r3-"):
            with self.store.together():
                had = self.store.setting("had", {})
                mine = had.setdefault(str(title), {})
                mine[folder[3:]] = sorted({*mine.get(folder[3:], []), *stamps})
                self.store.set("had", had)

    def find_again(self, ident, paths=()):
        """Look for a subtitle for any title, or for some of its episodes. If there is Chinese already, that stays until the user chooses another one."""
        if not self.title(ident):
            raise Unusable("that title isn't there any more")
        have = {path for path, in self.store.read("SELECT path FROM videos WHERE title = ? AND zh != '' AND problem = '' AND stamp != ''", ident)} & set(paths)
        if have:
            self.redo(ident, have)
        elif self.wanted(ident):
            self.search([ident])
        else:
            self.redo(ident)

    def adverts(self, title=None):
        """{path: lines} for the Chinese files with adverts or the name of whoever made them, without those that the user wants to leave as they are."""
        kept = self.store.setting("kept", {})
        return {path: count for path, count in self.store.read("SELECT path, marks FROM videos WHERE marks > 0 AND zh = 'file' AND stamp != '' AND (? IS NULL OR title = ?) ORDER BY path", title, title) if kept.get(path) != count}

    def clean(self, ident, paths=(), keep=None):
        """Take adverts and names out of the Chinese files of a title, or of some of its episodes. Returns the commands for that.

        keep: {path: which of its adverts stay}"""
        rows = [(server, path) for server, path in self.store.read("SELECT server, path FROM videos WHERE title = ? AND marks > 0 AND stamp != '' ORDER BY path", ident) if not paths or path in paths]
        return [self.send(server, "clean", path, keep=(keep or {}).get(path, [])) for server, path in rows]

    def keep_adverts(self, ident, paths=()):
        """The user wants these files as they are, so they are no trouble any more."""
        self.store.set("kept", {**self.store.setting("kept", {}), **{path: count for path, count in self.adverts(ident).items() if not paths or path in paths}})
        self.nudge()

    def library_of(self, words):
        """The titles whose name has these words, for the search on the page. "clean" also gives those with something to clean up."""
        want, tidy = plain(words), words.strip().lower() == "clean"
        busy = {title for title, kind, after in self.store.read("SELECT title, kind, after FROM tasks") if kind not in ("online", "subhd") or after <= time.time() + SETTLE}
        rows = self.store.read("SELECT t.*, count(*), sum(v.zh IN ('file', 'inside')), sum(v.marks > 0), sum(v.marks) FROM titles t JOIN videos v ON v.title = t.id GROUP BY t.id "
                               "ORDER BY t.name COLLATE NOCASE, t.season")
        found = []
        for *row, total, good, files, marks in rows:
            title = Title(*row)
            if want and want in plain(self.heading(title)) or tidy and files:
                found.append({"id": title.id, "name": self.heading(title), "version": self.version_of(title.id), "film": title.season < 0, "total": total, "good": good or 0,
                              "marks": marks or 0, "skipped": title.state == "skipped", "busy": title.id in busy or bool(self.working and self.working["id"] == title.id)})
        return {"titles": found[:40], "more": max(0, len(found) - 40)}

    def hold(self, on):
        """Pause searching, or go on. Everything keeps its place. New imports and what the user asks for are still searched."""
        self.store.set("held", on)
        if on and self.working and self.working["kind"] in ("online", "subhd"):
            self.interrupt()
        self.nudge()

    def interrupt(self):
        """Leave the title that is being worked on now, but not the ones after it."""
        if self.working:
            self.halt = True
            self.send(self.working["server"], "forget")

    def resume(self):
        """Try r3sub again now, although it asked for a break."""
        self.store.set("quiet", {"until": 0})
        self.store.set("shut", {"until": 0})
        self.store.write("UPDATE tasks SET after = 0 WHERE kind = 'online' AND after > 0")
        self.nudge()

    def searcher(self):
        while True:
            try:
                self.step()
            except Exception:
                traceback.print_exc()
                time.sleep(30)

    def step(self):
        """Do the next piece of searching or checking, if there is any."""
        now, ticks = time.time(), self.ticks
        for ident, tries in self.store.read("SELECT id, tries FROM titles WHERE again > 0 AND again <= ?", now):
            later = (AGAIN[tries + 1] - AGAIN[tries]) * 86400 if tries + 1 < len(AGAIN) else MONTH
            wanted = self.title(ident).state != "choose" and bool(self.wanted(ident))
            self.store.write("UPDATE titles SET again = ?, tries = ? WHERE id = ?", now + later if wanted else 0, tries + 1, ident)
            if wanted and self.options()["search_new"]:
                self.add_task(ident, "online")
        self.first_searches()
        online = self.store.setting("quiet", {"until": 0})["until"] <= now
        held = self.store.setting("held", False)
        task = self.store.one("SELECT id, title, kind, ref FROM tasks WHERE after <= ? AND (kind != 'online' OR ? AND (NOT ? OR after < 0 OR title IN "
                              "(SELECT id FROM titles WHERE again > 0 AND tries < ?))) ORDER BY kind = 'online', kind = 'subhd', after >= 0, id LIMIT 1", now, online, held, len(AGAIN))  # new imports
        if not task:
            return self.wait(ticks, 15)
        ident, title, kind, ref = task
        if kind == "subhd" and title in self.adding.values():  # some episodes may be done in a moment
            return self.store.write("UPDATE tasks SET after = ? WHERE id = ?", now + 5, ident)
        found, note, later, self.halt, self.failed = self.title(title), None, 0, False, set()
        if found:
            self.working = {"id": title, "name": self.heading(found), "server": found.server, "kind": kind, "what": "starting"}
            if kind != "subhd":
                self.open_run(title, kind != "review")
            elif self.wanted(title) and found.state != "choose":  # what was compared before stays in view
                self.open_run(title, not self.choices(title))
        try:
            if found:
                note = {"online": self.search_online, "own": self.check_own, "upload": self.check_upload, "review": self.review, "subhd": self.search_subhd}[kind](found, ref)
            elif kind == "sort":
                self.sort(int(ref))
        except ByHand as error:
            note, later = str(error), error.until
        except Away as error:
            print(error, flush=True)
            later = now + HD_LATER
        except (Blocked, Unreachable) as error:
            self.store.set("quiet", {"until": now + (error.wait if isinstance(error, Blocked) else 1800), "why": str(error)})
            print(error, flush=True)
            return
        except Offline:
            self.store.write("UPDATE tasks SET after = ? WHERE id = ?", now + 300, ident)
            return
        except NoAnswer:
            self.store.write("UPDATE tasks SET after = ? WHERE id = ?", now + max(60, self.ai.rested - time.monotonic()), ident)
            self.settle(title)
            return
        except Stopped:  # skipped, and then its task is gone, or paused, and then it goes on later
            return
        except (Failed, Unusable) as error:
            note = str(error)[:1].upper() + str(error)[1:]
        except Exception as error:
            traceback.print_exc()
            note = f"Something went wrong: {type(error).__name__}"
        finally:
            self.working = ""
        if later:
            self.store.write("UPDATE tasks SET after = ? WHERE id = ?", later, ident)
        else:
            self.store.write("DELETE FROM tasks WHERE id = ?", ident)
        if found and kind == "upload" and not later and "swap" in json.loads(ref):  # unless it is noted already
            self.swap_over(title, json.loads(ref), note or "It didn't work")
        if found:
            if kind == "online" and self.options()["r3sub"]:  # whatever came out, it isn't searched for by itself again
                self.store.write("UPDATE titles SET searched = 1 WHERE id = ?", title)
                if self.options()["subhd"] and not found.redo and not later:
                    self.add_task(title, "subhd")
            if self.judge_is() == "ai" and not found.redo:
                if kind not in ("review", "subhd") and any(self.sure(r) or r.get("mostly") for row in self.choices(title) for r in row[4].values()):
                    self.add_task(title, "review", kind)
                elif "own" in (kind, ref) and self.options()["r3sub"] and any(v.zh == "file" for v in self.wanted(title)) and self.title(title).state != "saving":
                    self.add_task(title, "online")  # another timing didn't help, so look for another file
            if kind == "online" and found.redo and not later and any(card["title"] == title for card in self.waiting_timings()) and not any(
                    self.usable(result) or result.get("mostly") for row in self.choices(title) for result in row[4].values()):
                with self.store.together():  # its card says so, and lets the user adjust the one that is there
                    self.store.set("alone", sorted({*self.store.setting("alone", []), title}))
                    self.store.write("UPDATE titles SET redo = 0, picked = '[]' WHERE id = ?", title)
            self.settle(title, note)
            self.finish(title)

    # --- the stages of a title, for the page ----------------------------------------------------
    def open_run(self, title, fresh, paths=None):
        """Remember how a title gets on. fresh: from the first stage, otherwise it goes on where it was. paths: the videos that it is about."""
        with self.store.together():
            row, count = self.store.one("SELECT id, state, added, paths FROM runs WHERE title = ? ORDER BY id DESC LIMIT 1", title), len(self.wanted(title))
            if not row or row[1] == "done":
                row = [self.store.write("INSERT INTO runs(title) VALUES(?)", title), "", 0, "[]"]
                fresh = True
            going = row[1] == "open"  # episodes may come one by one
            added, before = (row[2], json.loads(row[3])) if going else (0, [])
            paths = sorted({*before, *(paths or (self.meant_for(title) if fresh or not before else []))})
            count += added
            found = self.title(title)
            about = " · ".join(filter(None, (self.version_of(title), "" if found.season < 0 else amount(count, "episode"))))
            self.store.write("UPDATE runs SET state = 'open', ended = 0, name = ?, about = ?, wanted = ?, added = ?, paths = ? WHERE id = ?",
                             self.heading(found), about, count, added, json.dumps(paths), row[0])
            if fresh:
                self.store.write("UPDATE runs SET stage = 'search', steps = '{}' WHERE id = ?", row[0])

    def meant_for(self, title):
        """The videos that are looked for now: all that need Chinese, or only those that the files of the user are for."""
        paths, season, inside = [v.path for v in self.wanted(title)], self.title(title).season, set()
        if season >= 0:
            for ref, in self.store.read("SELECT ref FROM tasks WHERE title = ? AND kind = 'upload'", title):
                inside |= {episode_of(f["name"], season) for f in self.unpacked(json.loads(ref)["folder"]) or []}
        return [path for path in paths if episode_of(path.rsplit("/", 1)[-1]) in inside] or paths if None not in inside else paths

    def looks_at(self, path):
        """Which episode is worked on now, for the page."""
        if self.working:
            self.working = {**self.working, "path": path}

    def mark(self, title, stage, text=None):
        """A title reached a stage, or is through with it if there is a text. What came after it belongs to an earlier download."""
        if stage in ("search", "download"):
            self.looks_at("")
        with self.store.together():
            row = self.store.one("SELECT id, steps FROM runs WHERE title = ? AND state = 'open'", title)
            if row:
                steps = {name: step for name, step in json.loads(row[1]).items() if STAGES.index(name) < STAGES.index(stage)}
                steps[stage] = {"text": text or "", "at": 0 if text is None else time.time()}
                self.store.write("UPDATE runs SET stage = ?, steps = ? WHERE id = ?", stage, json.dumps(steps), row[0])

    def finish(self, title):
        """Close the run of a title if nothing more happens to it by itself."""
        with self.store.together():
            row = self.store.one("SELECT id, stage, steps, wanted, added FROM runs WHERE title = ? AND state = 'open'", title)
            if not row or title in self.adding.values():
                return
            ident, stage, steps, count, added = row
            steps, now = json.loads(steps), time.time()
            if added and self.store.one("SELECT 1 FROM tasks WHERE title = ? AND kind IN ('upload', 'own', 'review')", title):
                return  # there are files for more episodes
            if added:
                steps["done"] = {"text": f"{added} of {amount(count, 'episode')}" if added < count else "", "at": now}
                state = stage = "done"
            elif self.store.one("SELECT 1 FROM tasks WHERE title = ? AND NOT (kind IN ('online', 'subhd') AND after > ?)", title, now + SETTLE):
                return
            elif not self.wanted(title):
                return self.store.write("DELETE FROM runs WHERE id = ?", ident)
            else:
                found = self.title(title)
                state = "action" if found.redo or found.state == "choose" or json.loads(found.offer or "{}").get("found") or self.undecided(title) or self.other_release(title) or self.refused(found) or json.loads(found.hd or "{}").get("links") else "none"
                if not steps.get(stage, {}).get("at"):
                    steps[stage] = {"text": "Nothing usable", "at": now}
            self.store.write("UPDATE runs SET state = ?, stage = ?, steps = ?, ended = ? WHERE id = ?", state, stage, json.dumps(steps), now, ident)

    def undecided(self, title, rows=None, paths=None):
        """Why the user has to look at what was found although an LLM decides: it isn't sure, or the timing leaves a doubt. Empty if there is nothing to decide."""
        return next((why for _, _, why in self.doubts(title, rows, paths)), "")

    def doubtful(self, title, rows=None, paths=None):
        """{path: why the user has to look at it}, by the best file for each."""
        found = {}
        for path, share, why in self.doubts(title, rows, paths):
            if path not in found or share > found[path][0]:
                found[path] = share, why
        return {path: found[path][1] for path in sorted(found)}

    def doubts(self, title, rows=None, paths=None):
        """Every doubt, as (path, how much of the timing matches, why)."""
        if self.judge_is() != "ai":
            return
        paths = {v.path for v in self.wanted(title)} if paths is None else paths
        rows = [json.loads(row) for row, in self.store.read("SELECT results FROM candidates WHERE title = ?", title)] if rows is None else rows
        # each episode by itself: one file of a pack may be wrong or right whatever the others are, and so may the release of one video
        for path, result in (item for results in rows for item in results.items()):
            review = result.get("review")
            if path not in paths or not (self.usable(result) or result.get("mostly")) or (review and not review.get("unsure") and not ((result.get("mostly") or self.edged(result)) and review["ok"])):
                continue
            share = result.get("good", 0) / max(1, result.get("points", 1))
            if result.get("mostly"):
                yield path, share, f"It mostly fits: {result['good']} of {result['points']} checks match" + (f". The LLM {'agrees' if review['ok'] else 'isn\'t sure'}: {review['why']}" if review else "")
            elif self.edged(result):
                yield path, share, waits("breaks" if result.get("jumps") else "speed", path) + (f". The LLM isn't sure: {review['why']}" if review and not review["ok"] else "")
            elif review:
                yield path, share, f"The LLM isn't sure: {review['why']}"
            elif result["verdict"] == "unsure":
                yield path, share, "The sound gave no clear answer"
            else:
                gap = long_gap(result["missing"], result.get("until") or result["ends"])
                if gap:
                    yield path, share, f"It fits, but has no Chinese between {clock(gap[0])} and {clock(gap[1])}"

    def other_release(self, title):
        """For a season: which releases of other episodes have Traditional Chinese inside, unlike those of the episodes without it. None if there are none."""
        now, good = collections.defaultdict(list), collections.defaultdict(list)
        if self.title(title).season < 0:
            return None
        for path, zh, inside in self.store.read("SELECT path, zh, inside FROM videos WHERE title = ? AND stamp != '' ORDER BY path", title):
            if inside or not zh:
                (good if inside else now)[release(path), version(path)].append(path)
        good = {made: paths for made, paths in good.items() if made[0] and made not in now}
        if not now or not good:
            return None

        def words(found):
            return [{"group": made[0], "version": made[1], "episodes": spans(paths)} for made, paths in sorted(found.items(), key=lambda one: -len(one[1]))]
        lacking = [path for paths in now.values() for path in paths]
        return {"count": len(lacking), "episodes": spans(lacking), "now": words(now), "good": words(good), "link": self.sonarr.link(self.title(title).folder)}

    def fit_words(self, title, results, count):
        """How the best file of a download fits, in a few words."""
        good = [r for r in results.values() if self.usable(r)]
        if title.season >= 0:
            return f"{len(good)} of {count} fit"
        if not good:
            return "Doesn't fit"
        return "Other ad breaks" if good[0].get("jumps") else "Another speed" if self.edged(good[0]) else "Speed corrected" if good[0].get("speed_name") else "Fits"

    def episodes_in(self, title, current, run=0):
        """What the page shows about the episodes of a run, by default the one that is open. look: ok, now, look for one that the user has to decide about, or empty."""
        row = self.store.one("SELECT paths, added, state FROM runs WHERE id = ?" if run else "SELECT paths, added, state FROM runs WHERE title = ? AND state = 'open'", run or title)
        paths, added, state = (json.loads(row[0]), *row[1:]) if row else ([], 0, "open")
        lacking = {v.path for v in self.wanted(title)}
        rows = [json.loads(results) for results, in self.store.read("SELECT results FROM candidates WHERE title = ?", title)]
        doubts, found = self.doubtful(title, rows, lacking), []
        for path in paths:
            results = [results[path] for results in rows if path in results]
            good = path not in lacking or state == "open" and any(self.sure(r) and self.hopeful(r) for r in results)
            asks = path in doubts and (state != "open" or any(r.get("review") for r in results))
            found.append({"name": short(path).rsplit(" ", 1)[-1], "look": "now" if path == current else "ok" if good else "look" if asks else ""})
        film = self.title(title).season < 0
        return {"episodes": [] if film else found, "added": added, "asks": sum(one["look"] == "look" for one in found), "film": film,
                "version": version(current or (paths[0] if paths else "")) or self.version_of(title), "episode": "" if film or not current else short(current).rsplit(" ", 1)[-1]}

    def runs(self, before=0, most=20):
        """What was completed, newest first."""
        return [self.run_row(row) for row in self.store.read(
            "SELECT id, title, name, about, ended, state, stage, steps FROM runs WHERE state = 'done' AND (? = 0 OR ended < ?) ORDER BY ended DESC LIMIT ?", before, before, most)]

    @staticmethod
    def run_row(row):
        return {**dict(zip(("id", "title", "name", "about", "ended", "state", "stage"), row)), "steps": json.loads(row[7])}

    def progress(self, shut, quiet):
        """Which titles wait, which are in progress and which just ended."""
        now, held = time.time(), self.store.setting("held", False)
        tasks = [row for row in self.store.read("SELECT title, kind, after FROM tasks WHERE title > 0 ORDER BY kind = 'online', after >= 0, id")
                 if not (row[1] == "online" and shut and row[2] >= shut or row[1] == "subhd" and row[2] > now)]
        working = self.working if self.working and self.working["id"] else None
        going = {working["id"]: {"what": working["what"], "kind": working["kind"], "path": working.get("path", ""), "nth": working.get("nth", 0)}} if working else {}
        reading = [(name, job["path"]) for name, info in self.servers.items() for job in info["state"]["now"] if job.get("kind") == "reference"]
        if working and not going[working["id"]]["path"]:
            going[working["id"]]["path"] = next((path for name, path in reading if self.title_id(name, path) == working["id"]), "")
        busy = [job.get("kind") for info in self.servers.values() for job in info["state"]["now"]]
        if working and not reading and working["what"].startswith("comparing the timing") and any(kind in ("trim", "trimnew") for kind in busy):
            going[working["id"]]["waits"] = "waits until the trimming is done"  # both read whole videos, so one comes after the other
        for title, kind, after in tasks:
            if kind == "review" and title not in going:
                going[title] = {"what": "", "kind": kind, **({"until": after, "why": "The LLM doesn't answer"} if after > now else {})}
        for title in list(self.adding.values()):
            going.setdefault(title, {"what": "saving it next to the video", "kind": "add"})
        if quiet and not held and not working:  # the first one shows what everything waits for
            first = next((title for title, kind, _ in tasks if kind == "online"), None)
            if first and first not in going:
                going[first] = {"what": "", "kind": "online", "until": quiet["until"], "why": quiet["why"]}
        runs = {row[1]: self.run_row(row) for row in self.store.read("SELECT id, title, name, about, ended, state, stage, steps FROM runs WHERE state = 'open'")}
        shown = []
        for title, more in going.items():
            found = self.title(title)
            if found:
                run = runs.get(title) or {"id": 0, "title": title, "name": self.heading(found), "about": self.version_of(title), "ended": 0, "state": "open", "stage": "search", "steps": {}}
                shown.append({**run, **self.episodes_in(title, more.pop("path", "")), **more, "redo": bool(found.redo), "trimmed": self.was_trimmed(title)})
        waiting = list(dict.fromkeys(title for title, _, _ in tasks if title not in going))
        stopped = next((title for title in waiting if title in runs), next(iter(waiting), None)) if held and not shown else None
        if stopped and self.title(stopped):  # where it goes on
            run = runs.get(stopped) or {"id": 0, "title": stopped, "name": self.heading(self.title(stopped)), "about": self.version_of(stopped), "ended": 0, "state": "open", "stage": "search", "steps": {}}
            stopped = {**run, **self.episodes_in(stopped, "")}
        ended = [self.run_row(row) for row in self.store.read(
            "SELECT id, title, name, about, ended, state, stage, steps FROM runs WHERE state != 'open' ORDER BY ended DESC LIMIT 4")]
        ended = [{**run, **self.episodes_in(run["title"], "", run["id"]), "trimmed": self.was_trimmed(run["title"])} if run["ended"] > now - 60 and self.title(run["title"]) else run for run in ended]
        return {"clock": now, "waiting": waiting, "now": shown, "ended": ended, "held": held, "stopped": stopped or None,
                "done": {"count": self.store.one("SELECT count(*) FROM runs WHERE state = 'done'")[0], "runs": self.runs(most=5)}}

    def say(self, what):
        if self.halt and self.working:
            raise Stopped
        if self.working:
            self.working = {**self.working, "what": what}

    def settle(self, title, note=None):
        """Work out what the page should show for a title."""
        found = self.title(title)
        if not found or found.state == "skipped":
            return
        if found.state == "saving" and title in self.adding.values():
            if note is not None:  # for the episodes that are left once these are saved
                self.store.write("UPDATE titles SET note = ? WHERE id = ?", note, title)
            return
        paths = {v.path for v in self.wanted(title)}
        rows = self.store.read("SELECT results FROM candidates WHERE title = ?", title)
        good = any((self.usable(r) or r.get("mostly")) and path in paths for results, in rows for path, r in json.loads(results).items())
        note = found.note if note is None else note
        if self.judge_is() == "ai" and not found.redo:
            if good and self.store.one("SELECT 1 FROM tasks WHERE title = ? AND kind = 'review'", title):
                note = "Found something. The LLM checks it next" if self.ai.state == "connected" else "Found something. It waits until the LLM can check it"
            good = False  # nobody is asked; it is searched for again later
        state = "" if not paths else "choose" if good else "none" if note else ""
        self.store.write("UPDATE titles SET state = ?, note = ? WHERE id = ?", state, note if state == "none" else "", title)

    @staticmethod
    def usable(result):
        return result["verdict"] in ("fits", "unsure")

    @staticmethod
    def edged(result):
        """It has other breaks for adverts than the video, or drifts in an unusual way. Then the user decides."""
        return lead.edged(result, result["ends"])

    @staticmethod
    def sure(result):
        """The timing leaves no doubt, so only the words still have to be checked."""
        return result["verdict"] == "fits" and not long_gap(result["missing"], result.get("until") or result["ends"])

    def references(self, title, videos, quick=False, listen=False):
        """{path: when people talk in it}, asking the video's server for what isn't known yet. quick: only if no video has to be read in full.

        listen: ask again, and compare the subtitle inside with the sound."""
        found, asked, ask = {}, {}, []
        for video in (v for v in videos if v.path not in self.failed):
            row = self.store.one("SELECT body FROM refs WHERE server = ? AND path = ? AND stamp = ?", title.server, video.path, video.stamp)
            body = json.loads(row[0]) if row and not listen else None
            if body and (quick or body.get("voice") or body["kind"] != "sound" and body.get("checked")):  # an older version knew less
                found[video.path] = body
            else:
                ask.append(video)
        if ask and not self.connected(title.server):
            raise Offline
        with self.store.together():
            for video in ask:
                ident = self.send(title.server, "reference", video.path, listen=listen, about={"quick": quick})
                self.awaited.add(ident)
                asked[ident] = video
        everything, heard = set(asked), time.monotonic()
        try:
            while asked and time.monotonic() - heard < SILENCE:
                self.say("comparing the timing with the voices" if listen else f"comparing the timing with {amount(len(asked), 'video')}")
                if not self.connected(title.server):
                    raise Offline
                ticks, ready = self.ticks, [i for i in asked if i in self.answers]
                for ident in ready:
                    answer, video, heard = self.answers.pop(ident), asked.pop(ident), time.monotonic()
                    if answer["ok"]:
                        found[video.path] = answer["reference"]
                    else:
                        self.failed.add(video.path)  # reading it again for the next download wouldn't help
                if not ready:
                    self.wait(ticks, 5)
        finally:
            self.awaited -= everything
            for ident in everything:
                self.answers.pop(ident, None)
        return found

    def find(self, title):
        """What r3sub has for this film or season."""
        found = {}
        for query in ([title.imdb] if title.imdb else []) + variants(title.name):
            self.say("searching r3sub")
            for result in self.site.search(query):
                if (title.imdb and result["imdb"] == title.imdb) or same_title(title.name, title.year, result):
                    found[result["id"]] = result
            if found:
                break
        numbers = collections.Counter(r["imdb"] for r in found.values() if r["imdb"])
        if not title.imdb and numbers:  # next time the search is exact
            self.store.write("UPDATE titles SET imdb = ? WHERE server = ? AND folder = ?", numbers.most_common(1)[0][0], title.server, title.folder)
        return [r for r in found.values() if title.season < 0 or not r["seasons"] or title.season in r["seasons"]]

    def order(self, result, release):
        """Most promising first: Blu-ray for a Blu-ray, the preferred type, official over fan translations, then the same source as the video."""
        near = next((sources for sign, sources in RELEASES if re.search(sign, release, re.I)), ())
        prefer = {"sup": "SUP", "srt": "SRT"}[self.options()["prefer"]]
        fans = result["source"] in ("個人翻譯", "字幕組翻譯", "中國官方譯本", "其他", "")
        other = bool(DISC.search(release)) and result["source"] not in DISC_SOURCES
        return (other, prefer not in result["kinds"], fans, near.index(result["source"]) if result["source"] in near else 9)

    def search_online(self, title, _):
        wanted = self.wanted(title.id)
        if not wanted:
            return ""
        if not self.options()["r3sub"]:
            raise Failed("searching r3sub is switched off in Settings")
        self.mark(title.id, "search")
        shut, offer = self.shut(), json.loads(title.offer or "{}")
        if shut and offer.get("found") and offer["at"] > time.time() - OFFERED:
            raise ByHand(shut)  # nothing would be different
        found, seen, stamps = self.find(title), json.loads(title.seen), {v.stamp for v in wanted}
        suitable = [r for r in found if (not r["languages"] or "繁" in r["languages"]) and "香港" not in r["source"]
                    and (not r["kinds"] or set(r["kinds"]) & {"SRT", "ASS", "SSA", "SUP"})]
        if title.redo:  # another one than the user had: first what nobody looked at yet, then what was compared but not used
            had = self.store.setting("had", {})
            fresh = sorted((r for r in suitable if stamps - set(had.get(str(title.id), {}).get(r["id"], []))), key=lambda r: (not stamps - set(seen.get(r["id"], [])), self.order(r, wanted[0].path)))
            if suitable and not fresh:
                self.store.set("had", {ident: some for ident, some in had.items() if ident != str(title.id)})
                self.mark(title.id, "search", "Nothing else")
                return "You had everything that r3sub has. The next search starts over"
        else:
            fresh = sorted((r for r in suitable if stamps - set(seen.get(r["id"], []))), key=lambda r: self.order(r, wanted[0].path))
        self.mark(title.id, "search", f"{len(suitable)} found" if fresh else "Nothing new" if suitable else "Nothing found")
        season = title.season if title.season >= 0 else None
        episodes = [episode_of(v.path.rsplit("/", 1)[-1]) if season is not None else None for v in wanted]
        tried = fitting = compared = 0
        odd, left = None, []
        for nth, result in enumerate(fresh[:LOOKS], 1):
            if tried >= MOST or fitting >= ENOUGH:
                break
            self.working = self.working and {**self.working, "nth": nth}
            folder, files, failed = "r3-" + result["id"], [], False
            self.mark(title.id, "download")
            try:
                files = self.unpacked(folder)
                if not files and shut:
                    left.append(result)
                    continue
                if not files:
                    self.say("looking at what r3sub has")
                    names, form = self.site.look(result["id"])
                    if worth_downloading(names, episodes, season):
                        self.say("downloading from r3sub")
                        files = unpack(self.site.download(result["id"], form), os.path.join(self.downloads, folder), form.get("filename", ""))
            except (Unusable, Failed) as error:  # one odd page or archive says nothing about the others
                print(f"r3sub {result['id']}: {error}", flush=True)
                odd, failed = error, isinstance(error, Failed)
            except Blocked as error:  # searching may still be allowed, so find out what the user could download
                print(error, flush=True)
                shut = self.store.set("shut", {"until": time.time() + error.wait, "why": str(error)})["until"]
                left.append(result)
                continue
            if files:
                tried += 1
                about = {"heading": SOURCES.get(result["source"], result["source"] or "Unknown source"), "title": result["title"],
                         "address": f"https://r3sub.com/show.php?id={result['id']}", "sure": result["languages"] == ["繁"]}
                self.mark(title.id, "download", self.offered(result)["about"])
                each = self.judge_each(title, wanted, folder, files, about["sure"])
                compared += bool(each)
                fitting += any(sum(r["verdict"] == "fits" and not r["missing"] and not r.get("drift") for r in results.values()) == len(wanted) for results in each)
                self.candidate(title, "r3sub", folder, about, each)
            if not failed:  # otherwise the next search tries it again
                seen[result["id"]] = sorted(stamps | set(seen.get(result["id"], [])))
                self.store.write("UPDATE titles SET seen = ? WHERE id = ?", json.dumps(seen), title.id)
        self.store.write("UPDATE titles SET offer = ? WHERE id = ?", json.dumps({"at": time.time(), "found": [self.offered(r) for r in left[:6]]} if left else {}), title.id)
        self.choose_alone(title)
        if left and fitting < ENOUGH:
            raise ByHand(shut)
        if self.failed and len(self.failed) == len(wanted):
            return "The video couldn't be read, so nothing could be compared"
        if compared:
            return f"{amount(compared, 'download')} checked, nothing fits"
        if tried:  # a film with the name of the show, or other episodes
            return "r3sub only has something else with this name"
        if odd:
            raise odd
        if not found:
            return "Nothing on r3sub yet"
        return "r3sub has nothing usable in Traditional Chinese" if not suitable else "Nothing new on r3sub"

    @staticmethod
    def refused(title):
        """Whether something was downloaded for a title, and none of it was good."""
        return bool(re.match(r"\d+ downloads? checked|The LLM checked|Your file", title.note))

    def search_subhd(self, title, _):
        """What the user could get on SubHD, which only lets people download."""
        lacking = [v.path for v in self.wanted(title.id) if v.zh == ""]
        if not lacking or title.state == "choose" or not self.options()["subhd"]:
            return title.note
        compared = bool(self.choices(title.id))  # then the page keeps showing how far those downloads came
        if not compared:
            self.mark(title.id, "search")
        found, numbers = {}, {episode_of(path.rsplit("/", 1)[-1]) for path in lacking} if title.season >= 0 else set()

        def enough():
            return any(r["episode"] is None for r in found.values()) or bool(found) and {episode[1] for episode in numbers if episode} <= {r["episode"] for r in found.values()}

        def look(query, pages=HD_PAGES):
            for number in range(1, pages + 1):
                self.say("searching SubHD")
                results, more = self.hd.search(query, number)
                found.update({r["id"]: r for r in results if suitable(r) and self.meant(title, r, chinese)})
                if enough() or not more:
                    break
        chinese = self.chinese_for(title)
        if chinese and title.season > 0:  # the only search that gives one season and nothing else
            look(f"{chinese} {season_in_chinese(title.season)}")
        elif title.imdb:
            look(title.imdb)
        elif chinese:
            look(chinese)
        for query in dict.fromkeys((self.by_hand(title), *([variants(title.name)[-1]] if title.season > 0 else []))):
            if enough():
                break
            look(query)
        best = self.best_on_subhd(title, lacking, list(found.values()))
        self.store.write("UPDATE titles SET hd = ? WHERE id = ?", json.dumps({"at": time.time(), "chinese": chinese, **best}), title.id)
        if not compared:
            self.mark(title.id, "search", "Found on SubHD" if best["links"] else "Nothing found")
        return title.note or "Nothing on r3sub yet"

    def chinese_for(self, title):
        """What SubHD calls a film or show, by its IMDb number, or else by its name and year. Empty if that can't be told."""
        self.say("searching SubHD")
        if title.imdb:
            results = self.hd.search(title.imdb)[0]
        elif title.year:
            results = [r for r in self.hd.search(f"{variants(title.name)[-1]} {title.year}")[0]
                       if self.same_name(title, original_name(r)) and re.search(rf"(?<!\d){title.year}(?!\d)", r["title"]) and bool(r["seasons"]) == (title.season >= 0)]
        else:
            return ""
        counted = collections.Counter(filter(None, map(chinese_name, results))).most_common(1)
        return counted[0][0] if counted and counted[0][1] * 2 > len(results) else ""

    @staticmethod
    def same_name(title, name):
        return bool(({plain(one) for one in variants(title.name)} & {plain(one) for one in variants(name)}) - {""})

    @classmethod
    def meant(cls, title, result, chinese=""):
        """Whether a result on SubHD is for this film or season. Its name is the Chinese one, and then usually the original one."""
        original = original_name(result)
        if chinese and chinese_name(result):
            same = chinese_name(result) == chinese
        elif original:
            same = cls.same_name(title, original)
        else:  # by what the file is called up to its season, year or size: SKY.Castle isn't Castle
            head = re.split(r"[ ._(\[-]*(?:\bS\d{1,2}(?!\d)|(?<!\d)(?:19|20)\d\d(?!\d)|(?<!\d)\d{3,4}[pi]\b)", re.sub(r"[\u3000-\u9fff\uac00-\ud7af]+", " ", result["title"]), maxsplit=1, flags=re.I)[0]
            same = cls.same_name(title, head.strip(" ._-"))
        if title.season < 0:
            years = [int(year) for year in re.findall(r"(?<!\d)(?:19|20)\d\d(?!\d)", result["title"]) if year not in title.name]
            return same and not result["seasons"] and (not title.year or not years or any(abs(year - title.year) <= 1 for year in years))
        return same and title.season in result["seasons"]

    def with_files(self, title, numbers, results):
        """These results without those that have no usable file, as their own pages list them. covers: the episodes that each has something for."""
        season, looked, enough = title.season if title.season >= 0 else None, 0, False
        for result in results:
            every = set(numbers) if result["episode"] is None else {result["episode"]} & set(numbers)
            if every or not numbers:
                files = []
                if looked < HD_LOOKS and not enough:
                    self.say("looking at what SubHD has")
                    files, looked = self.hd.files(result["id"]), looked + 1
                good = [name for name in files if os.path.splitext(name)[1].lower() in SUBTITLES and language_of(name) in ("zh", "")]
                if files and not good and not any(name.lower().endswith((".zip", ".rar", ".7z")) for name in files):
                    continue  # only Simplified, or from Hong Kong
                named = [episode_of(name, season) for name in good] if season is not None else []
                if named and None not in named:
                    every &= {number for part, number in named if part == season}
                    if not every:
                        continue
                enough = enough or bool(good) and result["episode"] is None and every == set(numbers) and result["source"] == "官方字幕"
                yield {**result, "covers": every}

    def best_on_subhd(self, title, lacking, results):
        """{links: one for the whole film or season, or one for each episode; about: in words; more: others}"""
        groups, versions = {release(path).lower() for path in lacking} - {""}, [version(path) for path in lacking]
        order = list(HD_SOURCES.values())

        def rank(result):
            made = version(result["title"])
            return (order.index(HD_SOURCES.get(result["source"], "")), release(result["title"] + ".x").lower() not in groups, made not in versions,
                    not any(made.split(" ", 1)[-1] in v for v in versions if made))

        def link(result, label):
            return {"label": label, "address": address(result), "title": result["title"]}

        def about(chosen):
            made, group = version(chosen["title"]), release(chosen["title"] + ".x")
            return " · ".join(filter(None, (HD_SOURCES.get(chosen["source"], ""), "/".join(HD_KINDS[kind] for kind in chosen["kinds"]),
                                            f"same release as yours ({group})" if group.lower() in groups else f"made for {made}" + (", like yours" if made in versions else "") if made else "")))
        numbers = sorted({episode[1] for episode in (episode_of(path.rsplit("/", 1)[-1]) for path in lacking) if episode}) if title.season >= 0 else []
        results = [r for r in self.with_files(title, numbers, sorted(results, key=rank))]
        whole, single = sorted((r for r in results if r["episode"] is None), key=lambda r: len(r["covers"]) < len(numbers)), {}
        for result in results:
            if result["episode"] in numbers:
                single.setdefault(result["episode"], result)
        official = [r for r in single.values() if HD_SOURCES.get(r["source"]) == "Official"]
        if single and (not whole or len(official) == len(numbers) <= 3 and HD_SOURCES.get(whole[0]["source"]) != "Official"):
            first = next(iter(single.values()))
            links = [link(single[number], "Open on SubHD" if len(numbers) == 1 else f"E{number:02}") for number in sorted(single)]
            words = " · ".join(filter(None, (f"{len(single)} of {len(numbers)} missing episodes" if len(numbers) > 1 else "", about(first))))
            used = {r["id"] for r in single.values()}
        elif whole:
            part = f"{len(whole[0]['covers'])} of {len(numbers)} missing episodes" if len(whole[0]["covers"]) < len(numbers) else ""
            links, words, used = [link(whole[0], "Open on SubHD")], " · ".join(filter(None, (part, about(whole[0])))), {whole[0]["id"]}
        else:
            return {"links": [], "about": "", "more": []}
        return {"links": links, "about": words, "more": [{**link(r, " ".join(filter(None, (HD_SOURCES.get(r["source"], ""), "/".join(HD_KINDS[k] for k in r["kinds"]))))), "id": r["id"]}
                                                         for r in results if r["id"] not in used][:5]}

    def shut(self):
        """Until when only browsers may download from r3sub, or 0."""
        until = self.store.setting("shut", {"until": 0})["until"]
        return until if until > time.time() else 0

    @staticmethod
    def offered(result):
        """What the page needs to know about something that the user could download."""
        kinds = "/".join(dict.fromkeys(KINDS.get(kind.lower(), kind) for kind in result["kinds"]))
        return {"about": " ".join(filter(None, (SOURCES.get(result["source"], result["source"]), kinds))) or "Subtitle", "title": result["title"],
                "address": f"https://r3sub.com/show.php?id={result['id']}"}

    def unpacked(self, folder):
        """The files of an earlier download, so a pack with several seasons is fetched only once."""
        try:
            with open(os.path.join(self.downloads, folder, "files.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def judge(self, title, wanted, folder, files, sure):
        """{path: the best file for it and how it fits}"""
        season, place, results = title.season if title.season >= 0 else None, os.path.join(self.downloads, folder), {}
        files = with_traditional(place, files, sure)  # reading a video takes longer, so this comes first
        episodes = {v.path: episode_of(v.path.rsplit("/", 1)[-1]) if season is not None else None for v in wanted}
        inside = {episode_of(f["name"], season) if season is not None else None for f in files}
        for path, reference in self.references(title, [v for v in wanted if episodes[v.path] in inside and (season is None or episodes[v.path])]).items():
            self.looks_at(path)
            best = self.fitted(title, path, place, files, reference, episodes[path], season)
            if best:
                results[path] = best
        return results

    def fitted(self, title, path, place, files, reference, episode, season):
        """The best file for one video. If it leaves a doubt, both the file and the subtitle inside the video are compared with the voices.

        For an episode that is also if it doesn't fit at all, because its breaks for adverts may differ. A film has none, and takes long to read."""
        best = best_for(place, files, reference, episode, season)
        doubt = best and (best.get("mostly") or self.usable(best) and self.edged(best) or title.season >= 0 and (best["verdict"] != "fits" or best.get("uneven")))
        if doubt and reference["kind"] == "lines" and not reference.get("voice"):
            video, before = next((v for v in self.wanted(title.id) if v.path == path), None), set(self.failed)
            heard = self.references(title, [video], listen=True).get(path) if video else None
            self.failed = before  # what was compared already still counts
            if heard:
                best, reference = best_for(place, files, heard, episode, season) or best, heard
        if best and self.usable(best) and self.edged(best) and reference.get("voice"):  # what each part needs, as exactly as the voices tell
            told = lead.whole(reference, parse(load(place, best), best["kind"]))
            if told["state"] != "unsure":
                best.update(told["change"], parted=told.get("ends") or [])
        if best and title.season < 0 and best["verdict"] == "fits" and not self.edged(best) and reference["kind"] == "lines":
            far = lead.drifts(reference, parse(load(place, best), best["kind"]))
            if far:  # from another edition of the disc, so a better one goes first
                best["drift"] = far
        return best

    def judge_each(self, title, wanted, folder, files, sure):
        """[what judge() says]. Several picture files whose names don't tell which Chinese they are count one by one, so that the LLM can."""
        unclear = [f for f in files if f["kind"] == "sup" and not language_of(f["name"])] if title.season < 0 else []
        groups = [[f for f in files if f not in unclear], *([f] for f in unclear[:8])] if len(unclear) > 1 else [files]
        self.mark(title.id, "timing")
        each = [results for results in (self.judge(title, wanted, folder, group, sure) for group in groups if group) if results]
        best = max(each, key=lambda results: sum(self.usable(r) for r in results.values()), default={})
        self.mark(title.id, "timing", self.fit_words(title, best, len(wanted)))
        return each

    def candidate(self, title, source, folder, about, each):
        if each:
            with self.store.together():
                self.store.write("DELETE FROM candidates WHERE title = ? AND folder = ?", title.id, folder)
                for results in each:
                    self.store.write("INSERT INTO candidates(title, source, folder, about, results) VALUES(?, ?, ?, ?, ?)",
                                     title.id, source, folder, json.dumps(about), json.dumps(results))

    def check_upload(self, title, ref):
        """A file that the user downloaded and dropped on the page."""
        given = json.loads(ref)
        self.store.write("INSERT OR IGNORE INTO given VALUES(?, ?, ?, ?)", title.id, given["folder"], given["name"], time.time())
        files, meant = self.unpacked(given["folder"]), given.get("paths")
        self.mark(title.id, "search", "Not needed")
        self.mark(title.id, "download", "Your file")
        each = self.judge_each(title, [v for v in self.wanted(title.id) if meant is None or v.path in meant], given["folder"], files, False) if files else []
        self.candidate(title, "upload", given["folder"], {"heading": given["name"], "title": "", "address": "", "sure": False}, each)
        note = "The video couldn't be read, so your file couldn't be compared" if self.failed and not each else "Your file doesn't fit this version" if each else "Your file has no Traditional Chinese for this title"
        return note if meant is None else self.put_in(title, given, note)

    def stage(self, title, name, raw):
        """Keep a file until the user presses Start. Raises Unusable at once if there is no subtitle in it."""
        if not self.title(title):
            raise Unusable("that title isn't there any more")
        folder = "up-" + uuid.uuid4().hex[:12]
        try:
            unpack(raw, os.path.join(self.downloads, folder), name)
        except Unusable:
            shutil.rmtree(os.path.join(self.downloads, folder), ignore_errors=True)
            raise
        return {"id": folder, "name": name, "size": len(raw)}

    def unstage(self, folder):
        if STAGED.fullmatch(folder) and folder not in self.needed():
            shutil.rmtree(os.path.join(self.downloads, folder), ignore_errors=True)

    def swap(self, ident, files, paths=()):
        """Check these files, [(folder, name)], and use what fits right away, also where there is Chinese already. Returns a number for swapped()."""
        title = self.title(ident)
        videos = {path: zh for path, zh in self.store.read("SELECT path, zh FROM videos WHERE title = ? AND stamp != ''", ident) if not paths or path in paths}
        refs = []
        for folder, name in files:
            if not STAGED.fullmatch(folder) or not os.path.isfile(os.path.join(self.downloads, folder, "files.json")):
                raise Unusable("your file isn't here any more, so choose it again")
            inside = {episode_of(f["name"], title.season) for f in self.unpacked(folder) or []} if title.season >= 0 else {None}
            meant = [path for path in videos if None in inside or episode_of(path.rsplit("/", 1)[-1]) in inside]
            if not meant:
                raise Unusable(f"{name} is for other episodes")
            refs.append({"folder": folder, "name": name, "paths": sorted(meant)})
        with self.store.together():
            number = max(self.swaps, default=0) + 1
            for old in [old for old in self.swaps if old < number - 50]:
                del self.swaps[old]
            self.swaps[number] = {"title": ident, "server": title.server, "commands": [], "look": set(), "why": [], "over": set()}
            have = {path for ref in refs for path in ref["paths"] if videos[path]}
            if have:  # these are wanted once more now, together with what the user asked for before
                before = set(json.loads(title.picked)) or {path for path, zh in videos.items() if zh} if title.redo else set()
                self.store.write("UPDATE titles SET redo = 1, picked = ? WHERE id = ?", json.dumps(sorted(before | have)), ident)
            self.store.write("UPDATE titles SET state = '' WHERE id = ? AND state = 'skipped'", ident)
            for ref in refs:
                self.add_task(ident, "upload", json.dumps({**ref, "swap": number}))
        return number

    def put_in(self, title, given, note):
        """Use what fits of a file that the user wants to have. What isn't clear is left for them to look at, and what is there stays if nothing fits."""
        rows = [(ident, json.loads(results)) for ident, results in self.store.read("SELECT id, results FROM candidates WHERE title = ? AND folder = ? ORDER BY id", title.id, given["folder"])]
        chosen, look, why = collections.defaultdict(set), set(), ""
        for path in given["paths"]:
            for ident, results in rows:
                result = results.get(path)
                if not result or not (self.usable(result) or result.get("mostly")):
                    continue
                look.add(path)
                if not self.sure(result) or self.edged(result):
                    continue
                verdict = {"ok": True}
                if self.judge_is() == "ai":
                    self.mark(title.id, "ai")
                    with contextlib.suppress(NoAnswer):  # the timing fits, and the user chose it
                        verdict = self.inspect(title, ident, path)
                if verdict["ok"]:
                    chosen[ident].add(path)
                    look.discard(path)
                    break
                why = f"The LLM isn't convinced: {verdict['why']}"
        with self.store.together():
            before = set(self.works)
            for ident, paths in chosen.items():
                self.use(ident, paths)
            self.swap_over(title.id, given, "" if chosen else why or note, look, [command for command, one in self.works.items() if command not in before and one["kind"] == "add"])
        return "" if chosen and not look else why or note

    def swap_over(self, title, given, why, look=(), commands=()):
        """One file of a swap is through. look: the videos for which the user has to decide."""
        with self.store.together():
            one = self.swaps.get(given["swap"], {"over": set(), "commands": [], "why": [], "look": set()})
            if given["folder"] in one["over"]:
                return
            one["over"].add(given["folder"])
            one["commands"] += commands
            one["look"] |= set(look)
            one["why"] += [why] if why else []
            have = {path for path, in self.store.read("SELECT path FROM videos WHERE title = ? AND zh != ''", title)}
            left = set(json.loads(self.title(title).picked)) - set(given["paths"]) | set(look) & have
            self.store.write("UPDATE titles SET redo = ?, picked = ? WHERE id = ?", int(bool(left)), json.dumps(sorted(left)), title)

    def swapped(self, number):
        """What became of swap(). state: run, done, look (the user has to decide) or failed."""
        one = self.swaps.get(number)
        if not one:
            return {"state": "failed", "text": "The app was restarted meanwhile"}
        told = self.ended(one["commands"])
        if told["left"] or self.store.one("SELECT 1 FROM tasks WHERE kind = 'upload' AND json_extract(ref, '$.swap') = ?", number):
            return {"state": "run", "paused": one["server"] in self.store.setting("paused", [])}
        good = len(one["commands"]) - len(told["failed"])
        return {"state": "done" if good else "look" if one["look"] else "failed", "count": good, "look": len(one["look"]), "text": next(iter(told["failed"] + one["why"]), "It was stopped")}

    def check_own(self, title, _):
        """The Chinese file next to the video has a problem. See if another timing solves it."""
        wanted = [v for v in self.wanted(title.id) if v.zh == "file"]
        for video in wanted:  # ask again, because the answer then includes the file itself
            self.store.write("DELETE FROM refs WHERE server = ? AND path = ?", title.server, video.path)
        folder, results = f"own-{title.id}", {}
        self.mark(title.id, "search", "Not needed")
        self.mark(title.id, "download", "The file you have")
        self.mark(title.id, "timing")
        shutil.rmtree(os.path.join(self.downloads, folder), ignore_errors=True)
        os.makedirs(os.path.join(self.downloads, folder))
        for path, reference in self.references(title, wanted).items():
            current = reference.get("current")
            if current and self.store.one("SELECT 1 FROM checks WHERE server = ? AND path = ? AND state IN ('ok', 'fixed', 'left') AND file = ?", title.server, path, hashlib.sha256(base64.b64decode(current["data"])).hexdigest()):
                self.store.write("INSERT OR REPLACE INTO accepted SELECT server, path, problem FROM videos WHERE server = ? AND path = ?", title.server, path)
                self.store.write("UPDATE videos SET problem = '' WHERE server = ? AND path = ?", title.server, path)  # its timing is known from the voices, or the user wants it like this
            elif current:
                kind = current["name"].rsplit(".", 1)[1].lower()
                item = {"name": current["name"], "kind": kind, "file": f"{len(results)}.{kind}", "remarks": []}
                with open(os.path.join(self.downloads, folder, item["file"]), "wb") as f:
                    f.write(base64.b64decode(current["data"]))
                best = self.fitted(title, path, os.path.join(self.downloads, folder), [item], reference, None, None)
                if best and best["verdict"] == "fits" and (abs(best["shift"]) > 0.3 or abs(best["speed"] - 1) > 1e-5 or best.get("jumps")):
                    results[path] = best
        self.mark(title.id, "timing", self.fit_words(title, results, len(wanted)))
        self.candidate(title, "own", folder, {"heading": "The file you have now", "title": "", "address": "", "sure": True}, [results] if results else [])
        return ""

    # --- files that the user downloaded, for any title ------------------------------------------
    def lacking(self):
        """The titles that need Chinese, those that the user was asked to download something for first. Of a season, more episodes may come while one is being saved."""
        found = [Title(*row) for row in self.store.read(
            "SELECT * FROM titles WHERE (state != 'saving' OR season >= 0) AND id IN (SELECT title FROM videos WHERE stamp != '' AND (zh = '' OR zh = 'file' AND problem != '')) OR redo ORDER BY id")]
        return sorted(found, key=lambda title: (not json.loads(title.offer or "{}").get("found"), title.state != "none"))

    def drop(self, name, raw):
        """Take a file for whichever title it belongs to. Its names may tell, otherwise the timing has to."""
        folder, titles, found, problem = "up-" + uuid.uuid4().hex[:12], self.lacking(), set(), ""
        try:
            files = unpack(raw, os.path.join(self.downloads, folder), name)
            found = set().union(*(named_in(f["name"], titles) for f in files)) or named_in(name, titles)
        except Unusable as error:
            problem = str(error)[:1].upper() + str(error)[1:]
        ident = self.store.write("INSERT INTO drops(at, name, folder, problem) VALUES(?, ?, ?, ?)", time.time(), name, folder, problem)
        if found:
            self.assign(ident, *sorted(found))
        elif not problem:
            self.add_task(0, "sort", str(ident))
        return ident

    def assign(self, ident, *titles):
        """Compare a dropped file with these titles."""
        row = self.store.one("SELECT name, folder, titles FROM drops WHERE id = ? AND problem = ''", ident)
        if not row or not all(map(self.title, titles)):
            raise Unusable("that isn't there any more")
        self.store.write("UPDATE drops SET titles = ? WHERE id = ?", json.dumps(sorted({*json.loads(row[2]), *titles})), ident)
        for title in titles:
            self.store.write("UPDATE titles SET state = '' WHERE id = ? AND state = 'skipped'", title)
            self.add_task(title, "upload", json.dumps({"folder": row[1], "name": row[0]}))

    def dismiss(self, idents):
        """The user has seen what became of these files. Without any: the messages about what went wrong."""
        with self.store.together():
            for ident in idents:
                self.store.write("UPDATE drops SET gone = 1 WHERE id = ?", ident)
                self.store.write("DELETE FROM tasks WHERE kind = 'sort' AND ref = ?", str(ident))
        if not idents:
            self.store.set("seen", time.time())

    def sort(self, ident):
        """Find the film for a dropped file by its timing, which is like a fingerprint."""
        name, folder = self.store.one("SELECT name, folder FROM drops WHERE id = ?", ident)
        place, films = os.path.join(self.downloads, folder), [title for title in self.lacking() if title.season < 0][:GUESSES]
        self.working = {"id": 0, "name": name, "server": self.name, "kind": "sort", "what": "finding out which film this is"}
        files = with_traditional(place, self.unpacked(folder) or [], False)
        for title in films if files else ():
            for reference in self.references(title, self.wanted(title.id)[:1], quick=True).values():
                best = best_for(place, files, reference, None, None, False) if reference["kind"] == "lines" else None
                if best and best["verdict"] == "fits":
                    return self.assign(ident, title.id)

    def dropped(self, skipped=False):
        """What became of the files that were dropped in the last day, newest first: a row for each title."""
        rows = []
        for ident, name, folder, titles, problem in self.store.read(
                "SELECT id, name, folder, titles, problem FROM drops WHERE at > ? AND (? OR NOT gone) ORDER BY id DESC LIMIT 100", time.time() - 86400, skipped):
            row = {"id": ident, "name": name, "title": 0, "text": problem, "state": "problem"}
            if json.loads(titles):
                for title in filter(self.title, json.loads(titles)):
                    outcome = self.outcome(title, folder)
                    if skipped or self.title(title).state != "skipped" or outcome["state"] == "added":  # the user is done with a skipped one
                        rows.append({**row, "title": title, **outcome})
            elif problem:
                rows.append(row)
            elif self.store.one("SELECT 1 FROM tasks WHERE kind = 'sort' AND ref = ?", str(ident)):
                rows.append({**row, "text": "Finding out which film this is", "state": "busy"})
            else:
                rows.append({**row, "text": "Couldn't tell which film this is", "state": "ask"})
        return rows

    # --- for other programs ---------------------------------------------------------------------
    def pending(self):
        """The titles for which a person has to download something, with the links, best first."""
        view, items = self.overview(), []
        moving = {*view["progress"]["waiting"], *(run["title"] for run in view["progress"]["now"])}
        for title in view["hand"]["titles"] + view["missing"]:
            if title["id"] in moving or title["state"] == "skipped" or not self.links_of(title)[0]:
                continue
            offers, hd, (best, others) = title.get("offers") or [], title.get("hd") or {}, self.links_of(title)
            missing = self.numbers(title["id"])
            other = title.get("other")
            items.append({"id": title["id"], "name": title["name"], "film": title["film"], "version": title["version"], "missing": missing, "episodes": title["total"],
                          "about": offers[0]["about"] if offers else hd.get("about", ""), "links": best, "others": others,
                          "or_replace_video": {"release": [made["group"] for made in other["good"]], "sonarr": other["link"]} if other else None})
        return {"server": self.name, "count": len(items), "items": sorted(items, key=lambda item: item["name"])}

    def numbers(self, ident):
        """The episodes of a season that need Chinese, like S01E02."""
        return sorted(short(v.path).rsplit(" ", 1)[-1] for v in self.wanted(ident)) if self.title(ident).season >= 0 else []

    def links_of(self, entry):
        """(the best links for a title of the overview, the others)"""
        offers, hd, season = entry.get("offers") or [], entry.get("hd") or {}, self.title(entry["id"]).season

        def link(site, one):
            return {"site": site, "url": one["address"], "file": one["title"], "for": f"S{season:02}{one['label']}" if site == "SubHD" and season >= 0 and re.fullmatch(r"E\d+", one["label"]) else ""}
        first, more = ([link(site, one) for one in some] for site, some in (("r3sub", offers), ("SubHD", hd.get("links") or [])))
        return (first[:1] or more), first[1:] + (more if first else []) + [link("SubHD", one) for one in hd.get("more") or []]

    def drop_result(self, ident):
        """What became of one dropped file. done: nothing more happens to it by itself."""
        rows = [row for row in self.dropped(True) if row["id"] == ident]
        if not rows:
            raise Unusable("that file isn't known, or it was dropped more than a day ago")
        return {"done": all(row["state"] != "busy" for row in rows), "results": [{"title": row["title"], "name": row["name"], "state": row["state"], "text": row["text"]} for row in rows]}

    def outcome(self, ident, folder):
        """What became of a dropped file for one title, in words."""
        title, wanted = self.title(ident), {v.path for v in self.wanted(ident)}
        found = {"name": self.heading(title), "text": "", "state": "busy"}
        if self.store.one("SELECT 1 FROM tasks WHERE title = ? AND kind = 'upload' AND instr(ref, ?)", ident, folder):
            return {**found, "text": "Comparing the timing"}
        results = [r | {"path": path} for body, in self.store.read("SELECT results FROM candidates WHERE title = ? AND folder = ?", ident, folder)
                   for path, r in json.loads(body).items()]
        used = [r for r in results if r.get("used")]
        if used and ident in self.adding.values():
            return {**found, "text": "Saving it next to the video"}
        done = [r for r in used if r["path"] not in wanted]
        episodes = {episode_of(f["name"], title.season) for f in self.unpacked(folder) or []} if title.season >= 0 else set()
        lacking = {episode_of(path.rsplit("/", 1)[-1]) for path in wanted} if title.season >= 0 else set()
        if done:
            words = [KINDS[done[0]["kind"]], self.checked(ident)[1](done[0]["path"])["words"] if title.season < 0 else f"for {amount(len(done), 'episode')}",
                     "checked by the LLM" if all((r.get("review") or {}).get("ok") for r in done) else ""]
            return {**found, "text": " · ".join(filter(None, words)), "state": "added"}
        if not wanted or results and not {r["path"] for r in results} & wanted or episodes - {None} and None not in episodes and not episodes & lacking:
            return {**found, "text": "Chinese is in place here", "state": "added"}
        if any(self.sure(r) and self.hopeful(r) for r in results) and self.store.one("SELECT 1 FROM tasks WHERE title = ? AND kind = 'review'", ident):
            return {**found, "text": "The LLM checks it next" if self.ai.state == "connected" else "It waits until the LLM can check it"}
        if title.state == "choose":
            return {**found, "text": "It's up to you", "state": "look"}
        if any(r.get("mostly") or self.edged(r) for r in results) and self.undecided(ident):
            return {**found, "text": self.undecided(ident), "state": "look"}
        gap = next((long_gap(r["missing"], r.get("until") or r["ends"]) for r in results if r["verdict"] == "fits" and not self.sure(r)), None)
        if gap and not any(r.get("review") for r in results):  # perhaps only a song, but the user should know
            return {**found, "text": f"It fits, but has no Chinese between {clock(gap[0])} and {clock(gap[1])}", "state": "look"}
        why = [r["review"]["why"] for r in results if r.get("review") and not r["review"]["ok"]]
        return {**found, "text": f"The LLM isn't convinced: {why[0]}" if why else title.note or "It doesn't fit this version", "state": "look" if results else "problem"}

    # --- choosing -------------------------------------------------------------------------------
    def choices(self, title):
        """The candidates of a title, best first, as (row id, source, folder, about, results)."""
        paths, prefer = {v.path for v in self.wanted(title)}, self.options()["prefer"]
        rows = []
        for ident, source, folder, about, results in self.store.read("SELECT id, source, folder, about, results FROM candidates WHERE title = ? ORDER BY id", title):
            results = {path: r for path, r in json.loads(results).items() if path in paths}
            if results:
                rows.append((ident, source, folder, json.loads(about), results))

        def rank(row):
            results, disc = list(row[4].values()), row[1] == "r3sub" and row[3]["heading"] in [SOURCES[s] for s in DISC_SOURCES]
            # made for the same disc as the video: always first, unless its timing shows that it is for another version
            same = disc and any(self.usable(r) and DISC.search(path) for path, r in row[4].items())
            gaps = sum(bool(r["missing"]) for r in results)
            # one that drifts comes after those that fit better, but before what doesn't fit
            return (1 if any(r.get("drift") for r in results) else 0 if any(map(self.usable, results)) else 2, not same, -sum(r["verdict"] == "fits" for r in results), min(ORDER[r["verdict"]] for r in results), 0 if same else gaps,
                    sum(bool(r["remarks"]) for r in results), results[0]["kind"] != prefer, gaps, row[0])
        return sorted(rows, key=rank)

    def choose_alone(self, title):
        """Use the best one without asking, if the user wants that and there is no doubt at all."""
        rows, wanted = self.choices(title.id), self.wanted(title.id)
        if self.judge_is() != "timing" or not rows:
            return
        results = rows[0][4]
        if len(results) == len(wanted) and all(r["verdict"] == "fits" and not self.edged(r) and not r["missing"] and not r["remarks"] and r["kind"] != "sup" for r in results.values()):
            self.use(rows[0][0])

    def review(self, title, _):
        """Let the LLM read what fits by its timing, best first, and use the first one that it agrees with for every video."""
        rows, chosen, refused, wanted = self.choices(title.id), collections.defaultdict(set), 0, self.wanted(title.id)
        self.mark(title.id, "ai")
        for video in wanted:
            second = None  # what is used if nothing better comes
            for ident, _, _, _, results in rows:
                result = results.get(video.path)
                if result and self.sure(result) and not self.edged(result):
                    verdict = result.get("review") or self.inspect(title, ident, video.path)
                    if not verdict["ok"]:
                        refused += 1
                    elif verdict.get("mainland") or any("mainland" in remark for remark in result["remarks"]):  # perhaps another one has Taiwanese words
                        second = second or ident
                    else:
                        second = ident
                        break
            if second:
                chosen[second].add(video.path)
                continue
            for ident, _, _, _, results in rows:  # nothing clearly fits, so see what the words say about what mostly does
                result = results.get(video.path)
                if result and (result.get("mostly") or self.sure(result) and self.edged(result)) and not result.get("review"):
                    self.inspect(title, ident, video.path)
        self.mark(title.id, "ai", "Agrees" if chosen else "Not sure" if self.undecided(title.id) else "Disagrees")
        with self.store.together():  # otherwise the first could be in place before the second is noted
            still = {video.path for video in self.wanted(title.id)}  # an episode may have got its subtitle while the LLM read the others
            if title.id in self.adding.values():  # or it is being saved right now, after another check
                still -= {path for row in self.choices(title.id) for path, result in row[4].items() if result.get("used")}
            for ident, paths in chosen.items():
                if paths & still:
                    self.use(ident, paths & still)
        if sum(map(len, chosen.values())) == len(wanted):
            return ""
        return f"The LLM checked {amount(refused, 'subtitle')} and wasn't convinced" if refused else "Nothing fits without doubt" if not title.note or title.note.startswith("Found something") else title.note

    def inspect(self, title, ident, path):
        """Have the LLM compare lines of one download with what is said in one video, and remember the outcome."""
        heard = []
        answers, name, episode = [], f"the film {title.name}" if title.season < 0 else f"the series {title.name}", episode_of(path.rsplit("/", 1)[-1])
        name += f" ({title.year})" if title.year else ""
        name += f", season {episode[0]}, episode {episode[1]}" if title.season >= 0 and episode else ""
        ok, why = None, "the lines couldn't be read"
        result = json.loads(self.store.one("SELECT results FROM candidates WHERE id = ?", ident)[0]).get(path, {})
        self.looks_at(path)
        for turn in range(REVIEWS):
            self.say(f"the LLM reads {short(path)}")
            views = [self.preview(ident, path, 2 * turn + more) for more in (0, 1)]
            view, lines = views[0], telling([line for one in views for line in one["lines"] if not CREDIT.fullmatch((line["chinese"] or "").strip())], bool(views[0]["source"]))
            if not lines:
                break
            answers.append(self.ai.compare(name, lines))
            heard += [word for word in self.ai.heard if word not in heard]
            ok, why = agrees(answers, any(line["chinese_png"] for line in lines), not view["source"], bool(result.get("voices")))
            if ok is not None or not view["others"]:
                break
        return self.note(ident, path, review={"ok": bool(ok), "why": why, "unsure": ok is None, "mainland": heard if len(heard) > 1 else []})["review"]

    def note(self, ident, path, **more):
        """Remember something about one video of a candidate."""
        with self.store.together():
            row = self.store.one("SELECT results FROM candidates WHERE id = ?", ident)
            results = json.loads(row[0]) if row else {path: {}}
            results[path].update(more)
            self.store.write("UPDATE candidates SET results = ? WHERE id = ?", json.dumps(results), ident)
        return results[path]

    def take_back(self, server, path, placed):
        """The user doesn't want a download that was added. The LLM must not add it once more."""
        answer = self.ask(server, "remove", path, placed=placed)
        if answer.get("cleaned"):  # the same subtitle as before, only with its marks again
            self.tell(server, path)
            return
        title = self.title_id(server, path)
        for ident, results in self.store.read("SELECT id, results FROM candidates WHERE title = ?", title):
            if json.loads(results).get(path, {}).get("used"):
                self.note(ident, path, used=False, review={"ok": False, "why": "you took it back"})
        if self.title(title).season < 0:
            self.store.write("UPDATE runs SET state = 'none' WHERE title = ? AND state = 'done'", title)
        self.tell(server, path)
        self.settle(title)

    def use(self, ident, only=None, shifts=()):
        """Put a chosen subtitle next to its videos, with its timing corrected. Returns how many videos that is for.

        only: the user looked at this one video and wants the subtitle for it, even if it doesn't seem to fit. Or several, as a set.
        shifts: what the user chose for each part, if the breaks for adverts differ.
        """
        only = {only} if isinstance(only, str) else only
        row = self.store.one("SELECT title, folder, about, results FROM candidates WHERE id = ?", ident)
        if not row:
            raise Unusable("that choice isn't there any more")
        title, folder, about, results = self.title(row[0]), row[1], json.loads(row[2]), json.loads(row[3])
        wanted = {v.path: v for v in self.wanted(title.id)}
        # of a season only episodes that clearly fit by themselves; the user takes any other one by one
        fits = self.usable if title.season < 0 else self.sure
        chosen = {path: r for path, r in results.items() if path in wanted and (path in only if only else fits(r))}
        if not chosen and only:
            raise Unusable("this video doesn't need it any more")
        if not chosen:
            raise Unusable("this one doesn't fit your version" if title.season < 0 else "no episode clearly fits, so choose them one by one")
        with self.store.together():  # so that no answer is handled before all of these are noted
            if not self.store.one("SELECT 1 FROM runs WHERE title = ? AND state = 'open'", title.id):
                self.open_run(title.id, False, list(chosen))
            agreed = all((r.get("review") or {}).get("ok") for r in chosen.values())
            alone = self.working and self.working["id"] == title.id and self.judge_is() == "timing"
            kinds = "/".join(sorted({KINDS[r["kind"]] for r in chosen.values()}))
            self.settle_run(title.id, {"up": "Your file", "own": "The file you have"}.get(folder.split("-")[0], about["heading"]) + " " + kinds, self.fit_words(title, chosen, len(wanted)), "Agrees" if agreed else "Not used" if alone else "Chosen by you")
            for path, result in chosen.items():
                exact = self.edged(result)
                change = {"speed": result["speed"], "shift": result["shift"], "jumps": result.get("jumps") or []} if exact else {"speed": (speed := SPEEDS[result.get("speed_name") or ""]), "shift": round(Change(result)(result["ends"] / 2) - speed * result["ends"] / 2, 3), "jumps": []}
                change = lead.tuned(change, shifts) if shifts else change
                data = rewrite(load(os.path.join(self.downloads, folder), result), result["kind"], Change({}))
                digest = hashlib.sha256(data).hexdigest()
                with open(os.path.join(self.files, digest), "wb") as f:
                    f.write(data)
                more = ("" if self.usable(result) else ", used anyway") + (
                    ", checked by the LLM" if (result.get("review") or {}).get("ok") else "") + (", some mainland wording" if (result.get("review") or {}).get("mainland") or any("mainland" in remark for remark in result["remarks"]) else "")
                self.note(ident, path, used=True)
                self.had(title.id, folder, [wanted[path].stamp])
                command = self.send(title.server, "add", path, file=digest, sha256=digest, type="sup" if result["kind"] == "sup" else "srt",
                                    replace=wanted[path].zh == "file", change=change, exact=exact, about={"from": about["heading"], "more": more})
                self.adding[command] = title.id
            # after one episode of a season, the others can still be chosen
            self.store.write("UPDATE titles SET state = 'saving', again = 0, redo = ? WHERE id = ?", int(title.redo and len(chosen) < len(wanted) and bool(only)), title.id)
        return len(chosen)

    def settle_run(self, title, download, timing, ai):
        """Several downloads may have been compared, so show the stages of the one that is used."""
        ident, steps = self.store.one("SELECT id, steps FROM runs WHERE title = ? AND state = 'open'", title)
        steps, now = json.loads(steps), time.time()
        for name, text in (("download", download), ("timing", timing), ("ai", ai)):
            steps[name] = {"text": text, "at": steps.get(name, {}).get("at") or (now if name == "ai" else 0)}
        if ai == "Chosen by you":
            steps["ai"]["at"] = now
        self.store.write("UPDATE runs SET stage = 'done', steps = ? WHERE id = ?", json.dumps(steps), ident)

    def skip(self, title):
        """Leave a title as it is: no more searching, and no more questions about the files it has."""
        with self.store.together():
            if self.title(title) and self.title(title).redo:  # the user keeps the one that is there, so these were turned down
                stamps = {v.path: v.stamp for v in self.wanted(title)}
                for _, _, folder, _, results in self.choices(title):
                    self.had(title, folder, [stamps[path] for path, result in results.items() if self.usable(result)])
            self.store.write("DELETE FROM tasks WHERE title = ?", title)
            self.store.write("DELETE FROM runs WHERE title = ? AND state != 'done'", title)
            self.store.write("INSERT OR REPLACE INTO accepted SELECT server, path, problem FROM videos WHERE title = ? AND problem != '' AND stamp != ''", title)
            self.store.write("UPDATE videos SET problem = '' WHERE title = ? AND stamp != ''", title)
            self.store.write("UPDATE titles SET state = CASE WHEN redo THEN '' ELSE 'skipped' END, again = 0, redo = 0 WHERE id = ?", title)
        if self.working and self.working["id"] == title:
            self.interrupt()

    def upload(self, title, name, raw):
        """A subtitle from the user. Raises Unusable at once if it can't be opened."""
        if not self.title(title):
            raise Unusable("that title isn't there any more")
        folder = "up-" + uuid.uuid4().hex[:12]
        unpack(raw, os.path.join(self.downloads, folder), name)
        self.store.write("UPDATE titles SET state = '' WHERE id = ? AND state = 'skipped'", title)
        if not self.wanted(title):  # it has Chinese, which stays until the user chooses this one
            self.store.write("UPDATE titles SET redo = 1, picked = CASE WHEN redo THEN picked ELSE '[]' END WHERE id = ?", title)
        self.add_task(title, "upload", json.dumps({"folder": folder, "name": name}))

    def chosen(self, ident, path):
        """(server, folder of the download, about, result, reference) for one video of a candidate."""
        row = self.store.one("SELECT c.folder, c.results, t.server, c.about FROM candidates c JOIN titles t ON t.id = c.title WHERE c.id = ?", ident)
        result = row and json.loads(row[1]).get(path)
        if not result:
            raise Unusable("that choice isn't there any more")
        reference = self.store.one("SELECT body FROM refs WHERE server = ? AND path = ?", row[2], path)
        if not reference:
            raise Unusable("the video changed, so search again to compare it")
        return row[2], os.path.join(self.downloads, row[0]), json.loads(row[3]), result, json.loads(reference[0])

    def preview(self, ident, path, turn=0, part=None):
        """Lines spread over a video, others for every turn, or those of one part (start, end), next to the Chinese."""
        server, folder, about, result, reference = self.chosen(ident, path)
        view = Preview(folder, result, reference)
        numbers, others = (view.between(*part), False) if part else view.spread(turn)
        lines, unread = [view.show(i) for i in numbers], bool(reference.get("words")) and not view.texts
        if not view.heard and not reference.get("words") and lines:
            try:
                found = dict(self.ask(server, "peek", path, starts=[line["at"] for line in lines])["pictures"])
            except Unusable:
                found = {}
            for line in lines:
                line["png"] = found.get(line["at"])
            unread = not found
        return {"lines": lines, "others": others, "unread": unread, "source": "" if view.heard else reference["source"],
                "changed": f"{about['heading']}, {self.change_words(result)}"}

    def checks(self, ident, path):
        """Every part of a video that was compared, and what came out."""
        _, folder, _, result, reference = self.chosen(ident, path)
        return [{name: part.get(name) for name in ("at", "end", "english", "chinese", "state", "shift")}
                for part in compare(reference, parse(load(folder, result), result["kind"]))["parts"]]

    def file(self, ident):
        """A corrected subtitle that a server has to put in place."""
        if not re.fullmatch(r"[0-9a-f]{64}", ident) or not os.path.isfile(os.path.join(self.files, ident)):
            raise Unusable("that file isn't there any more")
        with open(os.path.join(self.files, ident), "rb") as f:
            return f.read()

    def save_missing(self, server):
        """Save the built-in subtitles of every video on a server that has no files next to it yet."""
        with self.store.together():
            for path, in self.store.read("SELECT path FROM videos WHERE server = ? AND unsaved > 0 ORDER BY path", server):
                self.send(server, "save", path)

    def look(self, server, path, turn=0):
        """Lines from the Chinese tracks of a video whose label isn't clear, others for every turn."""
        answer = self.ask(server, "look", path, turn=turn)
        return {"name": self.heading(self.title(self.title_id(server, path))) if path.startswith("movies/") else short(path),
                "version": version(path), "question": answer["question"], "tracks": answer["tracks"], "compare": answer.get("compare"), "fix": self.options()["fix_labels"]}

    def history(self, labels):
        """What was done to the library: label changes, and subtitles that were saved."""
        names = {title: name for title, name in ((row[0], self.heading(Title(*row))) for row in self.store.read("SELECT * FROM titles"))}
        titles = {path: title for title, path in self.store.read("SELECT title, path FROM videos")}

        def about(path):  # the video may be gone
            title, name = titles.get(path, 0), short(path)
            return {"name": name, "title": title, "heading": names.get(title, name), "episode": name.rsplit(" ", 1)[-1] if title_of(path)[1] >= 0 else ""}
        rows, added = ([{**entry, **about(entry["path"])} for entry in labels[part]] for part in ("labels", "added"))
        return {"labels": rows, "added": added, "reading": [short(path) for path in labels["reading"]], "ai": self.ai.state,
                "events": [{"at": at, "text": text, "title": title or 0, "name": name, "heading": names.get(title, name), "episode": name.rsplit(" ", 1)[-1] if re.search(r" S\d+E\d+$", name) else ""}
                           for at, title, name, text in self.store.read("SELECT at, title, name, text FROM events WHERE text LIKE 'Trimmed · %' OR text LIKE 'Chinese% saved from the video%' ORDER BY id DESC")]}

    def ask(self, server, kind, path, **more):
        """Let a server's engine do something small and wait for the answer."""
        ident = self.send(server, kind, path, **more)
        self.awaited.add(ident)
        try:
            start, ticks = time.monotonic(), self.ticks
            while ident not in self.answers:
                state = self.servers.get(server, {}).get("state", {})
                limit = 900 if kind in WORKS and (state.get("now") or state.get("waiting")) else 60  # it may be busy with something else first
                if time.monotonic() > start + limit or not self.connected(server):
                    raise Unusable(f"{server} didn't answer")
                self.wait(ticks, 5)
                ticks = self.ticks
            answer = self.answers.pop(ident)
        finally:
            self.awaited.discard(ident)
        if not answer["ok"]:
            raise Unusable(answer["text"])
        return answer

    # --- what the user handed in ----------------------------------------------------------------
    def stored(self, folder):
        """(bytes, episodes) of one upload. It never changes, so it is looked at once."""
        if folder not in self.sizes:
            place = os.path.join(self.downloads, folder)
            size = sum(os.path.getsize(os.path.join(place, name)) for name in os.listdir(place)) if os.path.isdir(place) else 0
            self.sizes[folder] = size, {episode_of(f["name"]) for f in self.unpacked(folder) or []} - {None}
        return self.sizes[folder]

    def uploads(self):
        """The subtitles that the user handed in, those for one film or show together."""
        shows = {}
        for folder, at, server, place, season, name in self.store.read("SELECT g.folder, g.at, t.server, t.folder, t.season, t.name FROM given g JOIN titles t ON t.id = g.title"):
            show = shows.setdefault((server, place), {"folder": place, "name": name, "at": 0, "files": {}, "seasons": set()})
            show["at"] = max(show["at"], at)
            show["files"][folder], inside = self.stored(folder)
            if season >= 0:
                show["seasons"] |= {season, *(number for number, _ in inside)}
        have = collections.defaultdict(set)
        for server, place, season in self.store.read("SELECT DISTINCT t.server, t.folder, t.season FROM titles t JOIN videos v ON v.title = t.id"):
            have[server, place].add(season)
        return {"shows": [{**show, "files": len(show["files"]), "size": sum(show["files"].values()), "seasons": sorted(show["seasons"]), "later": sorted(show["seasons"] - have[key])} for key, show in shows.items()]}

    def delete_uploads(self, server, place):
        """Forget what was handed in for one film or show. Files that something still waits for go later."""
        ids = [ident for ident, in self.store.read("SELECT id FROM titles WHERE server = ? AND folder = ?", server, place)]
        folders = {folder for ident in ids for folder, in self.store.read("SELECT folder FROM given WHERE title = ?", ident)}
        if not folders:
            raise Unusable("there is nothing stored for that any more")
        with self.store.together():
            for ident in ids:
                self.store.write("DELETE FROM given WHERE title = ?", ident)
        for folder in folders - self.needed():
            shutil.rmtree(os.path.join(self.downloads, folder), ignore_errors=True)
            self.sizes.pop(folder, None)
        return len(folders)

    def needed(self):
        """The folders with downloads that are still used for something."""
        waiting = {json.loads(ref)["folder"] for ref, in self.store.read("SELECT ref FROM tasks WHERE kind = 'upload'")}
        return waiting | {folder for folder, in self.store.read("SELECT folder FROM candidates UNION SELECT folder FROM given UNION SELECT folder FROM drops")}

    # --- what the page shows --------------------------------------------------------------------
    @staticmethod
    def heading(title):
        return title.name + ("" if title.season < 0 else ", specials" if title.season == 0 else f", season {title.season}")

    def version_of(self, title):
        return listed(collections.Counter(version(path) for path, in self.store.read("SELECT path FROM videos WHERE title = ?", title)))

    def pause(self, server, on):
        paused = set(self.store.setting("paused", [])) - {server} | ({server} if on else set())
        self.store.set("paused", sorted(paused))
        self.nudge()

    def overview(self):
        read = self.store.read
        quiet, shut = self.store.setting("quiet", {"until": 0}), self.shut()
        quiet = quiet if quiet["until"] > time.time() else None
        put_off = {title for title, after in read("SELECT title, after FROM tasks WHERE kind = 'online'") if quiet or shut and after >= shut}
        busy = {title for title, kind, after in read("SELECT title, kind, after FROM tasks") if (kind != "online" or title not in put_off) and not (kind == "subhd" and after > time.time())}
        count, zh, en = self.store.one("SELECT count(*), sum(zh = 'file'), sum(en = 'file') FROM videos")
        total = dict(read("SELECT title, count(*) FROM videos GROUP BY title"))
        lacking, problems, paths = collections.Counter(), collections.defaultdict(list), collections.defaultdict(set)
        for title, state, problem, path in read("SELECT title, zh, problem, path FROM videos WHERE (zh = '' OR problem != '') AND stamp != ''"):
            paths[title].add(path)
            if problem:
                problems[title].append(problem)
            else:
                lacking[title] += 1
        versions = collections.defaultdict(collections.Counter)
        for title, path in read("SELECT title, path FROM videos"):
            versions[title][version(path)] += 1
        found, compared = collections.Counter(), collections.defaultdict(list)
        for title, results in read("SELECT title, results FROM candidates"):
            compared[title].append(json.loads(results))
            found[title] += any(self.usable(r) or r.get("mostly") for r in compared[title][-1].values())
        choose, missing, hand, asked, timings = [], [], [], self.judge_is() != "ai", self.waiting_timings()
        sent = self.handed()
        under_way = {one["title"] for one in sent.values() if one["state"] in UNDER_WAY}
        for row in read("SELECT * FROM titles ORDER BY name COLLATE NOCASE, season"):
            title = Title(*row)
            entry = {"id": title.id, "name": self.heading(title), "server": title.server, "busy": title.id in busy, "found": found[title.id],
                     "state": title.state, "note": title.note, "version": listed(versions[title.id]), "count": lacking[title.id], "total": total.get(title.id, 0), "film": title.season < 0}
            if not entry["total"]:
                continue  # its videos are gone
            entry["episodes"] = spans(paths[title.id]) if title.season >= 0 and len(paths[title.id]) < entry["total"] else ""  # empty: all of them
            bad = problems[title.id]
            if title.state not in ("skipped", "saving") and (bad and asked or title.redo or title.state == "choose" and lacking[title.id]):
                entry["why"] = "You asked for another subtitle" if title.redo else bad[0] if len(bad) == 1 else (
                    f"{len(bad)} episodes have a Chinese file with a problem" if bad else
                    "No Chinese" if title.season < 0 else f"{amount(lacking[title.id], 'episode')} without Chinese")
                choose.append(entry)
            elif (lacking[title.id] or bad) and (title.state != "saving" or title.id in under_way):
                doubts = self.doubtful(title.id, compared[title.id], paths[title.id]) if title.state != "skipped" else {}
                timings += (parted := self.parted(title.id, doubts))
                parted = {one["path"] for one in parted}
                entry.update(undecided=self.undecided(title.id, compared[title.id], paths[title.id]) if doubts else "", searched=bool(title.searched), again=title.again,
                             doubts=[{"name": "" if title.season < 0 else short(path).rsplit(" ", 1)[-1], "why": why, "timing": path in parted} for path, why in doubts.items()],
                             other=self.other_release(title.id) if title.searched and title.state != "skipped" else None,
                             refused=self.refused(title), hd=json.loads(title.hd or "{}") if title.state != "skipped" else {})
                entry.update(count=lacking[title.id] + len(bad), note=" · ".join(filter(None, (bad[0] if bad else "", title.note))))
                if title.id in under_way or title.id not in busy and (title.id in put_off or title.state == "none"):  # the user may be able to get one
                    hand.append({**entry, "offers": json.loads(title.offer or "{}").get("found", []), "search": self.by_hand(title), "chinese": self.in_chinese(title), "imdb": title.imdb})
                else:
                    missing.append(entry)
        labels = [{"server": server, "path": path, "name": short(path), "ask": ask, "title": title} for server, path, ask, title in
                  read("SELECT server, path, ask, title FROM videos WHERE ask != '' ORDER BY path")]
        unread = [{"server": server, "name": short(path), "why": problem, "title": title} for server, path, problem, title in
                  read("SELECT server, path, problem, title FROM videos WHERE stamp = '' ORDER BY path LIMIT 20")]
        unsaved, paused = dict(read("SELECT server, count(*) FROM videos WHERE unsaved > 0 GROUP BY server")), self.store.setting("paused", [])
        # what the user skipped isn't missing
        have, skipped = collections.Counter(), {ident for ident, in read("SELECT id FROM titles WHERE state = 'skipped'")}
        for ident, videos in self.troubles().items():
            for path, why in videos.items():
                if not (why and ident in skipped):
                    kind = "films" if path.startswith("movies/") else "episodes"
                    have.update([kind] if why else [kind, kind + "_done"])
        sounds = collections.Counter(ident for ident, path in read("SELECT title, path FROM videos") if path in self.sounds() and ident not in skipped)
        return {"have": {name: have[name] for name in ("films", "films_done", "episodes", "episodes_done")}, "sounds": dict(sounds), "unsaved": dict(read("SELECT title, count(*) FROM videos WHERE unsaved > 0 GROUP BY title")), "wrongs": self.wrongs(), "finished": self.lately(), "timings": timings, "adverts": self.advert_cards(),
                "counts": {"videos": count, "zh": zh or 0, "en": en or 0, "added": self.store.one("SELECT count(*) FROM videos WHERE zh = 'file' AND stamp != '' AND NOT own")[0], "choose": len(choose) + len(labels)},
                "name": self.name,
                "library": [{"working": self.connected(name), "paused": name in paused,
                             "unsaved": unsaved.get(name, 0), **info["state"],
                             "now": [{**job, "name": short(job["path"]) if job["path"] else "", **self.job_words(name, job)} for job in info["state"]["now"]]}
                            for name, info in sorted(self.servers.items())],
                "search": {"working": self.working, "waiting": self.store.one("SELECT count(*) FROM tasks WHERE NOT (kind = 'online' AND after >= ?) AND NOT (kind = 'subhd' AND after > ?)", shut or 1e12, time.time())[0], "quiet": quiet},
                "hand": {"titles": hand, "dropped": self.dropped(), "until": shut, "why": self.store.setting("shut")["why"] if shut else ""},
                "choose": choose, "labels": labels, "missing": missing, "unread": unread, "jellyfin": self.jellyfin_state, "jellyfin_about": self.jellyfin_about(), "plex_about": self.plex_about(), "agent": self.helper.about() if self.helper else None, "sent": sent, "options": self.options(),
                "ai": self.ai.about(), "solver": self.site.about(), "sonarr": self.sonarr.about(), "radarr": self.radarr.about() if self.radarr else {}, "trims": self.trims(), "check": self.check_card(), "works": self.works_now(), "progress": self.progress(shut, quiet), "events": self.latest(15), "seen": self.store.setting("seen", 0), "newest": self.newest()}

    def wrongs(self):
        """What went wrong in the last day and wasn't put aside by the user, the newest first. A trim that can be tried again isn't in here, as it is shown by itself."""
        found, seen, aside = {}, max(self.store.setting("seen", 0), time.time() - 86400), self.store.setting("aside", {})
        stuck = {title for title, in self.store.read("SELECT title FROM trims WHERE state = 'stuck'")}
        for at, title, name, text in self.store.read("SELECT at, title, name, text FROM events WHERE tone = 'bad' AND at > ? ORDER BY id DESC LIMIT 200", seen):
            if at > aside.get(str(title or 0), 0) and not (title in stuck and text.startswith("Not trimmed")):
                found.setdefault((title, name, text), {"at": at, "title": title or 0, "name": name, "text": text})
        # what is out of sync is corrected right after the check, so it is only still there if that didn't work. It stays until it is fixed
        off = [{"at": at, "title": title, "name": short(path), "text": f"Out of sync, {shift:.1f} s {way}", "fix": path} for at, title, path, shift, way in self.store.read(
            "SELECT c.at, v.title, c.path, c.off, c.way FROM checks c JOIN videos v ON v.server = c.server AND v.path = c.path JOIN titles t ON t.id = v.title "
            "WHERE c.state = 'off' AND v.zh = 'file' AND t.state != 'skipped' AND c.at < ? ORDER BY c.path", time.time() - 60)]
        return off + list(found.values())

    def advert_cards(self):
        """The files with adverts or names, with the lines that would go, so that the user can decide."""
        titles = dict(self.store.read("SELECT v.path, v.title FROM videos v JOIN titles t ON t.id = v.title WHERE v.marks > 0 AND t.state != 'skipped'"))
        return [{"title": titles[path], "path": path, "name": short(path).rsplit(" ", 1)[-1] if title_of(path)[1] >= 0 else "", "count": count, "lines": self.advert_lines(path)} for path, count in self.adverts().items() if path in titles]

    def put_aside(self, title):
        """The user has seen what went wrong with this title. 0: with nothing in particular."""
        old = time.time() - 86400
        self.store.set("aside", {**{name: at for name, at in self.store.setting("aside", {}).items() if at > old}, str(title): time.time()})
        self.nudge()

    def lately(self, most=5):
        """What was finished last, the newest first: one entry for a title, a day and a kind of work."""
        found = {}
        rows = [(at, title, path and self.spot(path), "Timing fixed", 0) for at, title, path in self.store.read(
            "SELECT c.at, v.title, c.path FROM checks c JOIN videos v ON v.server = c.server AND v.path = c.path WHERE c.state = 'fixed' ORDER BY c.at DESC LIMIT 60")]
        for at, title, name, text in self.store.read("SELECT at, title, name, text FROM events WHERE text LIKE 'Chinese added%' OR text LIKE 'Chinese cleaned up%' OR text LIKE 'Chinese saved%' OR text LIKE 'Chinese and English saved%' ORDER BY id DESC LIMIT 200"):
            rows.append((at, title, name, "Cleaned up" if text.startswith("Chinese cleaned") else "Subtitle added", 0))
        for at, title, name, words, _ in sorted(rows, reverse=True, key=lambda row: row[0]):
            one = found.setdefault((title or name, time.strftime("%Y%m%d", time.localtime(at)), words), {"title": title, "at": at, "names": set(), "words": words})
            one["names"].add(name)
        done = []
        for one in found.values():
            title, names = self.title(one["title"]) if one["title"] else None, one.pop("names")
            done.append({**one, "name": self.heading(title) if title and len(names) > 1 else min(names), "videos": len(names)})
        for one in self.finished():
            parts = [one["count"] and f"{'' if one['same'] else 'up to '}{amount(one['count'], 'track')} removed", one["added"] and f"{' and '.join(one['added'])} put into the video"]
            words = ", ".join(filter(None, parts))
            done.append({"title": one["title"], "at": one["at"], "name": one["name"], "videos": one["videos"], "words": words[:1].upper() + words[1:]})
        return sorted(done, key=lambda one: -one["at"])[:most]

    def latest(self, most):
        """The newest events, with those of several episodes in a row as one."""
        found = []
        for at, server, title, name, text, tone in self.store.read("SELECT at, server, title, name, text, tone FROM events ORDER BY id DESC LIMIT 200"):
            last = found[-1] if found else None
            if last and title and (last["title"], last["text"], last["tone"]) == (title, text, tone):
                last["names"].add(name)
            elif len(found) == most:
                break
            else:
                found.append({"at": at, "server": server, "title": title, "names": {name}, "text": text, "tone": tone})
        for event in found:
            names = event.pop("names")
            event["name"] = min(names) if len(names) == 1 else f"{self.heading(self.title(event['title']))}, {len(names)} episodes"
        return found

    @staticmethod
    def in_chinese(title):
        """What to type into the search box of a Chinese site, if SubHD told the Chinese name."""
        chinese = json.loads(title.hd or "{}").get("chinese", "")
        return chinese and chinese + (f" {season_in_chinese(title.season)}" if title.season > 0 else "")

    @staticmethod
    def by_hand(title):
        """What to type into a site's search box."""
        return variants(title.name)[-1] + ("" if title.season < 1 else f" S{title.season:02}")

    def title_page(self, ident):
        title = self.title(ident)
        if not title:
            raise Unusable("that title isn't there any more")
        wanted, rows, shut = self.wanted(ident), self.choices(ident), self.shut()
        sources = {source for source, in self.store.read(
            "SELECT r.source FROM refs r JOIN videos v ON v.server = r.server AND v.path = r.path WHERE v.title = ?", ident)}
        return {"id": ident, "name": self.heading(title), "server": title.server, "state": title.state, "note": title.note, "film": title.season < 0,
                "marks": self.store.one("SELECT coalesce(sum(marks), 0) FROM videos WHERE title = ?", ident)[0],
                "redo": bool(title.redo), "connected": self.connected(title.server),
                "searched": title.seen != "{}", "imdb": title.imdb, "total": self.store.one("SELECT count(*) FROM videos WHERE title = ?", ident)[0],
                "version": listed(collections.Counter(version(path) for path, in self.store.read("SELECT path FROM videos WHERE title = ?", ident))),
                "search": self.by_hand(title), "chinese": self.in_chinese(title), "compared": sorted(sources),
                "busy": self.working["what"] if self.working and self.working["id"] == ident else
                "waiting" if self.store.one("SELECT 1 FROM tasks WHERE title = ? AND NOT (kind = 'online' AND after >= ?) AND NOT (kind = 'subhd' AND after > ?)", ident, shut or 1e12, time.time()) else "",
                "offers": json.loads(title.offer or "{}").get("found", []), "hd": json.loads(title.hd or "{}"),
                "videos": [{"path": v.path, "name": short(v.path), "file": v.path.rsplit("/", 1)[-1], "problem": v.problem} for v in wanted],
                "labels": [{"server": title.server, "path": path, "name": short(path), "ask": ask} for path, ask in
                           self.store.read("SELECT path, ask FROM videos WHERE title = ? AND ask != '' ORDER BY path", ident)],
                "reading": self.store.one("SELECT count(*) FROM videos WHERE title = ? AND zh = 'check' AND ask = ''", ident)[0],
                "candidates": [self.describe(row, len(wanted), number == 0, title.season < 0) for number, row in enumerate(rows)]}

    @staticmethod
    def shift_words(results):
        """How the times have to change, in words. Empty if they already fit."""
        if any(r.get("jumps") for r in results):
            return "Made for a version with other breaks"
        speeds = {round(r["speed"], 3) for r in results}
        if speeds != {1.0}:
            return "Made for a faster or slower version"
        shifts = sorted(r["shift"] for r in results)
        middle = shifts[len(shifts) // 2]
        if max(abs(s) for s in shifts) <= 0.6:  # the subtitle inside may be that far off itself
            return ""
        if shifts[-1] - shifts[0] > 1.5:
            return f"Between {abs(min(shifts, key=abs)):.1f} and {abs(max(shifts, key=abs)):.1f} s off"
        return f"{abs(middle):.1f} s too {'late' if middle < 0 else 'early'}"

    @staticmethod
    def change_words(result):
        """What was done to the times of one subtitle, in words."""
        speed, shift, words = result["speed"], result["shift"], []
        if abs(shift) >= 0.05:
            words.append(f"moved {abs(shift):.1f} s {'earlier' if shift < 0 else 'later'}")
        if abs(speed - 1) > 1e-5:
            words.append(f"speed adjusted {max(0.01, abs(speed - 1) * 100):.{1 if abs(speed - 1) > 0.0005 else 2}f}%")
        if result.get("jumps"):
            words.append(f"{amount(len(result['jumps']), 'break')} adjusted")
        if result.get("drift"):
            words.append(f"drifts by {abs(result['drift']):.1f} s until the end")
        return ", ".join(words) or "timing not changed"

    def evidence(self, result):
        """What speaks for and against one episode of a download, judged by itself."""
        clear, review, words = self.sure(result), result.get("review") or {}, []
        gap = long_gap(result["missing"], result.get("until") or result["ends"]) if self.usable(result) else None
        if result["points"]:
            words.append(f"{result['good']} of {amount(result['points'], 'sound check' if result['typical'] is None else 'check')} match")
        if result["verdict"] == "other cut":
            words.append(f"the timing jumps at {clock(result['jump_at'])}")
        if self.usable(result):
            words.append(self.change_words(result))
        if gap:
            words.append(f"no Chinese between {clock(gap[0])} and {clock(gap[1])}")
        if review:
            words.append(f"the LLM {'agrees' if review['ok'] else 'isn\'t sure' if review.get('unsure') else 'says no'}: {review['why']}")
        remark = next((remark for remark in result["remarks"] if "mainland" in remark), "")
        if remark or review.get("mainland"):
            words.append(remark or f"some mainland wording: {'、'.join(review['mainland'][:4])}")
        return {"clear": clear, "look": "fits" if clear else "mostly" if result.get("mostly") else "part" if result["verdict"] == "fits" else "vague" if result["verdict"] == "unsure" else "no", "words": " · ".join(words)}

    def describe(self, row, wanted, first, film):
        """One candidate, in words for the page."""
        ident, source, folder, about, results = row
        by = collections.defaultdict(list)
        for result in results.values():
            by[result["verdict"]].append(result)
        good, any_one = by["fits"] + by["unsure"], next(iter(results.values()))
        kinds = " and ".join(sorted({KINDS[r["kind"]] for r in results.values()}))
        lines, moved = [], self.shift_words(good) if good else ""
        near = sum(bool(r.get("mostly")) for r in results.values())
        if near and not good:
            tag = ("Mostly fits", "warn")
            lines.append("Most of its timing matches, from start to end. Look at its lines before you use it")
        elif not good:
            tag = ("Wrong version" if by["other cut"] else "Doesn't fit", "bad")
            cut = next(iter(by["other cut"]), None)
            lines.append(f"The timing jumps by {abs(cut['jump']):.0f} s at {clock(cut['jump_at'])}" if cut else "The timing doesn't match what is said")
        elif not by["fits"]:
            tag = ("Not sure", "warn")
            lines.append("The sound gave no clear answer. Check it before you keep it")
        else:
            tag = ("Best match", "ok") if first else ("Needs a shift", "warn") if moved else ("Fits", "ok")
            points = [r for r in by["fits"] if r["typical"] is not None]
            if points:
                lines.append(f"Timing matches at {sum(r['good'] for r in points)} of {sum(r['points'] for r in points)} points")
            else:
                lines.append("Timing matches the sound of the video")
        if moved:
            lines.append(moved + ", corrected when saved")
        gaps = [gap for r in good for gap in r["missing"]]
        if film:
            cover = "covers the whole film" if good and not gaps else ""
            lines += [f"Nothing between {clock(a)} and {clock(b)}" for a, b in gaps[:2]]
        else:
            clear = sum(map(self.sure, results.values()))
            cover = f"{clear} of {amount(wanted, 'episode')} clearly fit{'s' if clear == 1 else ''}" + (f", {len(good) - clear} not clear" if len(good) > clear else "") + (f", {near} mostly" if near else "")
            if gaps:
                lines.append(f"{amount(sum(bool(r['missing']) for r in good), 'episode')} with a part that has no Chinese")
        reviews = [r["review"] for r in results.values() if r.get("review")]
        if len(reviews) == 1:
            lines.append(f"The LLM {'agrees' if reviews[0]['ok'] else 'is not convinced'}: {reviews[0]['why']}")
        elif reviews:
            lines.append(f"The LLM agrees for {sum(r['ok'] for r in reviews)} of {len(reviews)} episodes")
        for remark in sorted({x for r in good for x in r["remarks"]})[:2]:
            lines.append(remark[:1].upper() + remark[1:])
        place = {"r3sub": "r3sub", "upload": "your file", "own": "already next to the video"}[source]
        return {"id": ident, "heading": about["heading"] + ("" if source == "upload" else ", Traditional Chinese"), "source": source, "address": about["address"],
                "title": about["title"], "summary": " · ".join(x for x in (place, kinds, cover) if x), "tag": tag[0], "tone": tag[1], "usable": len(good), "clear": sum(map(self.sure, results.values())), "lines": lines,
                "file": any_one["name"] if film and source != "own" else "",
                "episodes": [{"path": path, "name": short(path), "verdict": r["verdict"], "good": r["good"], "points": r["points"], **self.evidence(r),
                              "jump": clock(r["jump_at"]) if r["verdict"] == "other cut" else ""} for path, r in sorted(results.items())]}

    # --- leaving out tracks ---------------------------------------------------------------------
    def origins(self):
        """{folder: the language it was made in}, as Sonarr and Radarr told it last."""
        now = {**self.store.setting("origins", {}), **self.sonarr.origins, **(self.radarr.origins if self.radarr else {})}
        return self.store.set("origins", now)

    def trimming(self, more=(), words="", only=None, paths=()):
        """What the page shows about tracks that can go. more: the titles whose tracks are listed one by one. words: also find titles by name, whether anything can go or not. only: just this title, and of it only these paths, if there are any."""
        want, looked = plain(words), []
        rows, groups, planned = {path: title for title, path in self.store.read("SELECT title, path FROM videos")}, collections.defaultdict(dict), {row["title"]: row for row in self.trims()}
        for path, entry in (self.tracks(self.title(only).folder + "/") if only else self.tracks()).items():
            if path in rows and entry[1] and (not only or rows[path] == only and (not paths or path in paths)):
                groups[rows[path]][path] = entry
        found, known = [], self.origins()
        for ident, videos in groups.items():
            title = self.title(ident)
            names, first, size, languages, touched = {}, collections.Counter(), 0, set(), 0
            for stamp, tracks, gone, fixed in videos.values():
                now = trim.plays_first(tracks)
                if now and now["number"] in gone:
                    after = trim.first_after(tracks, gone, known.get(title.folder, ""))
                    first[now["name"], next((one["name"] for one in tracks if one["number"] == after), "")] += 1
                size += int(stamp.split(":")[0]) if gone else 0
                touched += bool(gone)
                languages |= {one["language"] for one in tracks if one["kind"] == "sound" and one["language"]}
                for one in tracks:
                    if one["kind"] in ("sound", "subtitle"):
                        name = names.setdefault(trim.key(one), {"key": trim.key(one), "kind": one["kind"], "name": one["name"], "more": one["more"], "off": False, "fixed": "", "count": 0,
                                                                "order": (one["kind"], one["number"] not in fixed, one["language"] != "en", one["language"] != "zh", one["name"], one["more"])})
                        name.update(off=name["off"] or one["number"] in gone, count=name["count"] + 1,
                                    fixed=name["fixed"] or one["number"] in fixed and ("original" if one["original"] or one["language"] and one["language"] == known.get(title.folder) else "the only sound") or "")
            unsure = title.folder not in known and len(languages) > 1
            counts = [len(trim.chosen(tracks, {key for key, name in names.items() if name["off"]}, fixed)) for _, tracks, _, fixed in videos.values()]
            count, even = max(counts), len({one for one in counts if one}) < 2  # tracks with the same name are more than one
            listed_, asked = count or unsure or ident in planned, bool(only) or bool(want) and want in plain(self.heading(title))
            if listed_ or asked:
                entry = {"id": ident, "name": self.heading(title), "version": self.version_of(ident), "film": title.season < 0, "videos": len(videos), "touched": touched, "count": count, "even": even, **dict(zip(("first", "next"), first.most_common(1)[0][0] if first else ("", ""))),
                         "unsure": unsure, "minutes": self.minutes(size, touched), "plan": planned.get(ident)}
                if ident in more:
                    beside = {path: (zh, en) for path, zh, en in self.store.read("SELECT path, zh = 'file', en = 'file' FROM videos WHERE title = ?", ident) if not paths or path in paths}
                    chinese, english = (any(one[n] for one in beside.values()) for n in (0, 1))
                    # so that the page can count for any choice: how many tracks of each name a video has, and how many videos are alike
                    alike = collections.Counter((tuple(sorted(collections.Counter(trim.key(one) for one in tracks if one["kind"] in ("sound", "subtitle") and one["number"] not in fixed).items())),
                                                 *beside.get(path, (0, 0))) for path, (_, tracks, _, fixed) in videos.items())
                    entry["alike"] = [{"has": dict(has), "zh": bool(zh), "en": bool(en), "videos": many} for (has, zh, en), many in alike.items()]
                    entry["external"] = [{"key": key, "name": name} for key, name, there in (("zh", "Chinese (Traditional)", chinese), ("en", "English", english)) if there]  # files next to the videos
                    entry["tracks"] = [{name: value for name, value in one.items() if name != "order"} for one in sorted(names.values(), key=lambda one: one["order"])]
                found += [entry] if listed_ else []
                looked += [entry] if asked else []
        found, looked = (sorted(some, key=lambda one: plain(one["name"])) for some in (found, looked))
        return {"titles": found, "found": looked[:40], "more": max(0, len(looked) - 40), "trims": list(planned.values()), "finished": self.finished(), "options": self.options(), "origins": bool(known)}

    @staticmethod
    def minutes(size, count):
        """About how long it takes to write and compare this much, in minutes."""
        return max(1, round((size / 50e6 + 10 * count) / 60))

    def trims(self):
        """What is trimmed now, what is planned, in the order in which it is done, and what didn't work and waits for the user."""
        found, now, here = [], time.time(), next((job for info in self.servers.values() for job in info["state"]["now"] if job.get("kind") == "trim"), {})
        for ident, gone, at, timed, state, paths, path, total, done, extra, note, most, even in self.store.read(
                "SELECT title, gone, at, timed, state, paths, now, total, done, extra, note, most, even FROM trims ORDER BY state = 'stuck', state = 'plan', at, title"):
            title = self.title(ident)
            if not title:
                continue
            going = here if path and here.get("path") == path else {}
            found.append({"title": ident, "name": self.heading(title), "count": most or len(json.loads(gone)), "even": bool(even), "add": len(json.loads(extra)), "note": note, "at": at, "timed": bool(timed), "state": state, "total": total, "done": done, "minutes": self.minutes(*self.size_of(json.loads(paths))) if state == "plan" else 0,
                          "stage": going.get("stage", ""), "percent": going.get("percent") or 0, "time": time.strftime("%H:%M", time.localtime(at)) if timed else "",
                          "waits": bool(going.get("held") or state not in ("done", "stuck") and not path and (timed and at <= now and self.watched[1] or ident in self.blocked))})
        return found

    def finished(self):
        """The last five that were trimmed, the newest first: one entry for a title and a day. The history has them all."""
        found = {}
        for at, title, name, text in self.store.read("SELECT at, title, name, text FROM events WHERE text LIKE 'Trimmed · %' ORDER BY id DESC"):
            count, added = re.fullmatch(r"Trimmed · (?:(\d+) tracks? removed: .*?)?(?:(?:; )?added: (.*))?", text).groups()
            one = found.setdefault((title or name, time.strftime("%Y%m%d", time.localtime(at))), {"title": title, "at": at, "names": set(), "counts": set(), "added": []})
            one["names"].add(name)
            one["counts"].add(int(count or 0))
            one["added"] += [language for language in (added or "").split(", ") if language and language not in one["added"]]
        for one in list(found.values())[:5]:
            title, names, counts = self.title(one["title"]) if one["title"] else None, one.pop("names"), one.pop("counts")
            one.update(name=self.heading(title) if title and len(names) > 1 else min(names), videos=len(names), count=max(counts), same=len(counts) == 1)
        return list(found.values())[:5]

    def size_of(self, paths):
        stamps = [self.store.one("SELECT stamp FROM videos WHERE path = ?", path) for path in paths]
        return sum(int(stamp[0].split(":")[0]) for stamp in stamps if stamp and stamp[0]), len(paths)

    def tracks_in(self, title):
        """[(path, what library_tracks() says)] of the videos that a title has now. One that was replaced a moment ago isn't among them."""
        here = {path for path, in self.store.read("SELECT path FROM videos WHERE title = ? AND stamp != ''", title.id)}
        return [(path, entry) for path, entry in sorted(self.tracks(title.folder + "/").items()) if path in here]

    def plan_trim(self, ident, gone, at="", extra=(), some=()):
        """Leave out these tracks, by their names, now or the next time that the clock shows at. some: only from these videos. extra: zh and en, for the files next to the videos that go inside."""
        title, gone, extra = self.title(ident), sorted(set(gone)), [one for one in ("zh", "en") if one in extra]
        if not title or not gone and not extra:
            raise Unusable("there is nothing to remove")
        if self.store.one("SELECT 1 FROM trims WHERE title = ? AND state = 'run'", ident):
            raise Unusable("this title is being trimmed right now")
        beside = {path: (zh, en) for path, zh, en in self.store.read("SELECT path, zh = 'file' AND ?, en = 'file' AND ? FROM videos WHERE title = ?", "zh" in extra, "en" in extra, ident)}
        counts = {path: len(trim.chosen(tracks, set(gone), fixed, bool(beside.get(path, (0, 0))[1]))) for path, (_, tracks, _, fixed) in self.tracks_in(title) if not some or path in some}
        paths = [path for path, count in counts.items() if count or any(beside.get(path, ()))]
        if not paths:
            raise Unusable("no video has these tracks any more")
        self.store.write("INSERT OR REPLACE INTO trims(title, gone, at, timed, state, paths, total, extra, most, even) VALUES(?, ?, ?, ?, 'plan', ?, ?, ?, ?, ?)",
                         ident, json.dumps(gone), self.next_time(at) if at else time.time(), int(bool(at)), json.dumps(paths), len(paths), json.dumps(extra), max(counts.values()), int(len({one for one in counts.values() if one}) < 2))
        if at:
            self.choose_options({"trim_at": at})
        self.nudge()

    @staticmethod
    def next_time(at):
        """When the clock shows this time next."""
        hours, minutes = (int(part) for part in re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", at).groups())
        now = time.localtime()
        when = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, hours, minutes, 0, 0, 0, -1))
        return when if when > time.time() else time.mktime((now.tm_year, now.tm_mon, now.tm_mday + 1, hours, minutes, 0, 0, 0, -1))

    def move_trim(self, ident, at):
        """Another time for what is planned, or didn't work before. Empty: now."""
        self.store.write("UPDATE trims SET at = ?, timed = ?, state = 'plan', note = '' WHERE title = ? AND state IN ('plan', 'stuck')", self.next_time(at) if at else time.time(), int(bool(at)), ident)
        self.nudge()

    def cancel_trim(self, ident):
        """Leave out nothing more. A video that is being worked on stays as it was."""
        row = self.store.one("SELECT now FROM trims WHERE title = ?", ident)
        if row:
            self.store.write("DELETE FROM trims WHERE title = ?", ident)
            if row[0]:
                for command, body in self.store.read("SELECT id, body FROM commands"):
                    if json.loads(body).get("kind") == "trim" and json.loads(body)["path"] == row[0]:
                        self.store.write("DELETE FROM commands WHERE id = ?", command)
                self.stop_trim(row[0])
        self.nudge()

    # --- the timing of subtitles that are there already -----------------------------------------
    def forget_check(self, server, path):
        """There is another subtitle or another video now."""
        self.store.write("DELETE FROM delays WHERE server = ? AND path = ?", server, path)
        self.store.write("DELETE FROM checks WHERE server = ? AND path = ?", server, path)

    def same_times(self, server, path, file):
        """Other words, but the times are as they were, so what is known about them stays. A correction before that can't be taken back by itself any more."""
        self.store.write("DELETE FROM delays WHERE server = ? AND path = ?", server, path)
        self.store.write("UPDATE checks SET file = CASE WHEN file = '' THEN '' ELSE ? END, body = json_set(body, '$.file', ?), state = CASE WHEN state = 'fixed' THEN 'ok' ELSE state END WHERE server = ? AND path = ?", file, file, server, path)

    def check_timing(self, title=None, path=None, some=()):
        """See whether Chinese files go with what is said: one video, a title or some of its episodes, or the whole library. What the user picks comes before the library."""
        whole = title is None and path is None  # then without what was saved from the videos themselves
        rows = self.store.read("SELECT server, path FROM videos WHERE zh = 'file' AND stamp != '' AND (? IS NULL OR title = ?) AND (? IS NULL OR path = ?) AND NOT (? AND own) ORDER BY path", title, title, path, path, whole)
        rows = [row for row in rows if not some or row[1] in some]
        if not rows:
            raise Unusable("there is no Chinese file to check")
        with self.store.together():
            if whole:
                self.store.write("UPDATE checks SET lib = 0")
                self.store.set("sweep", {"total": len(rows), "done": 0, "running": True, "at": self.store.setting("sweep", {}).get("at", 0)})
            for server, one in rows:
                self.store.write(f"INSERT INTO checking(server, path, {'lib' if whole else 'first'}) VALUES(?, ?, 1) ON CONFLICT(server, path) DO UPDATE SET {'lib' if whole else 'first'} = 1", server, one)
        self.nudge()
        return len(rows)

    def stop_check(self):
        """Stop what the page shows: the videos that the user picked, or else the whole library. What was found stays."""
        now = self.store.one("SELECT server, path, first FROM checking WHERE since > 0")
        picked = now[2] if now else self.store.one("SELECT 1 FROM checking WHERE first")
        with self.store.together():
            sweep = self.store.setting("sweep", {})
            if picked:
                both, = self.store.one("SELECT count(*) FROM checking WHERE first AND lib")
                self.store.write("DELETE FROM checking WHERE first")
                if both:
                    self.store.set("sweep", {**sweep, "total": sweep["total"] - both})
            else:
                self.store.write("DELETE FROM checking WHERE lib")
                self.store.set("sweep", {**sweep, "running": False})
            self.swept()
            if now:
                for command, body in self.store.read("SELECT id, body FROM commands WHERE server = ?", now[0]):
                    if json.loads(body)["kind"] == "check" and json.loads(body)["path"] == now[1]:
                        self.store.write("DELETE FROM commands WHERE id = ?", command)
        if now:
            self.stop_trim(now[1], "check")
        self.nudge()

    def swept(self):
        """Note when the whole library is done."""
        sweep = self.store.setting("sweep", {})
        if sweep.get("running") and not self.store.one("SELECT 1 FROM checking WHERE lib"):
            self.store.set("sweep", {**sweep, "running": False, "at": time.time()})

    def checker(self):
        while True:
            ticks = self.ticks
            try:
                self.check_step()
            except Exception:
                traceback.print_exc()
                time.sleep(30)
            self.wait(ticks, 10)

    def check_step(self):
        """Hand the next video to its server when the one before it is done."""
        row = self.store.one("SELECT server, path, since FROM checking WHERE since > 0")
        if row:
            state = self.servers.get(row[0], {}).get("state", {"now": [], "waiting": 1})
            if time.time() - row[2] < 300 or not self.connected(row[0]) or state["waiting"] or any(job.get("kind") == "check" for job in state["now"]) or self.store.one("SELECT 1 FROM commands WHERE server = ?", row[0]):
                return
            self.store.write("UPDATE checking SET since = 0")  # nobody knows about it any more, so ask again
        self.store.write("DELETE FROM checking WHERE NOT EXISTS(SELECT 1 FROM videos v WHERE v.server = checking.server AND v.path = checking.path AND v.zh = 'file')")
        self.swept()
        row = self.store.one("SELECT server, path, first FROM checking ORDER BY first DESC, path LIKE 'movies/%', path LIMIT 1")  # films take much longer
        if row and self.connected(row[0]) and row[0] not in self.store.setting("paused", []):
            before = None if row[2] else self.store.one("SELECT file FROM checks WHERE server = ? AND path = ? AND state != 'failed' AND (state != 'fixed' OR json_extract(body, '$.lead') IS NOT NULL)", *row[:2])
            with self.store.together():
                self.store.write("UPDATE checking SET since = ? WHERE server = ? AND path = ?", time.time(), *row[:2])
                self.send(row[0], "check", row[1], known=before[0] if before else "")

    def check_result(self, server, path, message):
        row = self.store.one("SELECT lib, first FROM checking WHERE server = ? AND path = ?", server, path)
        if not row or not message["ok"] and message["text"] == "stopped":
            return self.nudge()  # stopped, and perhaps asked for once more meanwhile
        self.store.write("DELETE FROM checking WHERE server = ? AND path = ?", server, path)
        if message.get("same"):
            self.store.write("UPDATE checks SET at = ?, lib = max(lib, ?), off = CASE WHEN state = 'fixed' THEN 0 ELSE off END, state = CASE WHEN state = 'fixed' THEN 'ok' ELSE state END WHERE server = ? AND path = ?",
                             time.time(), row[0], server, path)
        else:
            told = message if message["ok"] else {"state": "failed", "why": message["text"]}
            if told["state"] == "off" and told.get("own"):  # what came with the video is only moved if the user wants that
                told = {**told, "state": "inside"}
            self.note_timing(server, path, told, row[0])
        if row[0]:
            sweep = self.store.setting("sweep", {})
            self.store.set("sweep", {**sweep, "done": sweep.get("done", 0) + 1})
            self.swept()
        if row[1]:
            self.store.set("checked", {"path": path, "at": time.time()})
        if message["ok"] and message.get("state") in ("off", "speed") and not message.get("own"):  # it can be undone in the history
            self.send_fix(server, path)
        self.nudge()

    def note_timing(self, server, path, told, lib=0):
        """Remember what is known about the timing of a Chinese file."""
        before = self.store.one("SELECT lib FROM checks WHERE server = ? AND path = ?", server, path)  # one from the list of the library stays there
        change = told.get("change") or {}
        most = max([change.get("shift", 0), *(shift for _, shift in change.get("jumps") or [])], key=abs)
        self.store.write("INSERT OR REPLACE INTO checks(server, path, at, state, off, way, body, file, lib) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)", server, path, time.time(), told["state"], abs(most), "early" if most > 0 else "late",
                         json.dumps({name: told[name] for name in ("change", "file", "why", "lead", "ends", "moved") if name in told}), told.get("file", ""), max(lib, before[0] if before else 0))

    def leave_timing(self, server, path):
        """The user wants it as it is, so nobody asks about this file again."""
        row = self.store.one(f"SELECT body FROM checks WHERE server = ? AND path = ? AND state IN ('off', {','.join('?' * len(WAITS))})", server, path, *WAITS)
        if not row:
            raise Unusable("there is nothing to decide any more")
        self.note_timing(server, path, {**json.loads(row[0]), "state": "left", "why": "Left as it is"})
        self.nudge()

    def fix_timing(self, server, path, shifts=()):
        """Correct what the last check found. shifts: what the user chose for each part instead."""
        found = self.found_for(server, path, shifts)
        self.store.write("UPDATE checks SET body = json_set(body, '$.change', json(?)) WHERE server = ? AND path = ?", json.dumps(found["change"]), server, path)
        self.ask(server, "retime", path, **found)

    def waiting_timings(self):
        """The files whose timing the user has to decide about."""
        return [self.timing_card(title, path, state, json.loads(body)) for title, path, state, body in self.store.read(
            f"SELECT v.title, c.path, c.state, c.body FROM checks c JOIN videos v ON v.server = c.server AND v.path = c.path JOIN titles t ON t.id = v.title WHERE v.zh = 'file' AND t.state != 'skipped' AND c.state IN ({','.join('?' * len(WAITS))}) ORDER BY c.path", *WAITS)]

    def parted(self, title, doubts):
        """The same for downloads that aren't used yet, because their breaks or speed differ: the best one for each video."""
        found, edge = {}, (WAITS["breaks"], WAITS["speed"], DRIFT)
        if any(why.startswith(edge) for why in doubts.values()):
            for ident, _, _, about, results in self.choices(title):
                for path, result in results.items():
                    review = result.get("review")
                    if path not in found and doubts.get(path, "").startswith(edge) and self.usable(result) and self.edged(result) and (not review or review["ok"] or review.get("unsure")):
                        change = {name: result.get(name) or [] if name == "jumps" else result[name] for name in ("speed", "shift", "jumps")}
                        found[path] = {**self.timing_card(title, path, "breaks" if change["jumps"] else "speed", {"change": change, "ends": result.get("parted")}), "candidate": ident, "from": about["heading"],
                                       "unsure": f"The LLM isn't sure: {review['why']}" if review and not review["ok"] else ""}
        return list(found.values())

    def timing_card(self, title, path, state, found):
        change = found.get("change") or {"speed": 1, "shift": 0, "jumps": []}
        edges = [at + shift for at, shift in change["jumps"]]  # as the video counts
        return {"title": title, "path": path, "name": short(path).rsplit(" ", 1)[-1] if title_of(path)[1] >= 0 else "", "kind": state, "heading": waits(state, path), "film": title_of(path)[1] < 0, "alone": title in self.store.setting("alone", []), "candidate": 0, "ends": found.get("ends") or [],
                "moved": lead.words(found.get("moved") or {}),
                "parts": [{"from": begin, "to": end, "shift": shift} for begin, end, shift in zip([0, *edges], [*edges, 0], [change["shift"], *(shift for _, shift in change["jumps"])])]}

    def send_fix(self, server, path):
        """The same without waiting for it."""
        return self.send(server, "retime", path, about={"alone": True}, **self.found_for(server, path))

    def fix_all(self):
        """Correct everything that is known to be off. Returns the commands for that."""
        rows = self.store.read("SELECT c.server, c.path FROM checks c JOIN videos v ON v.server = c.server AND v.path = c.path WHERE c.state = 'off' AND v.zh = 'file' ORDER BY c.at")
        return [self.send_fix(server, path) for server, path in rows]

    def found_for(self, server, path, shifts=()):
        row = self.store.one("SELECT body FROM checks WHERE server = ? AND path = ? AND state IN ('off', 'inside', 'breaks', 'speed')", server, path)
        if not row:
            raise Unusable("there is nothing to correct any more")
        found = json.loads(row[0])
        change = lead.tuned(found["change"], shifts) if shifts else found["change"]
        return {"file": found["file"], "change": change, "words": lead.words(change)}

    def set_delay(self, server, path, shift):
        """Show the Chinese subtitle this many seconds later, or earlier if it is below zero, because the user saw that it is off."""
        change = self.delay(shift)
        if not self.store.one("SELECT 1 FROM videos WHERE server = ? AND path = ? AND zh = 'file'", server, path):
            raise Unusable("there is no Chinese file to move")
        self.ask(server, "retime", path, **change)

    @staticmethod
    def delay(shift):
        """What the engine has to know to move a subtitle by this many seconds."""
        shift = round(shift, 2)
        if not 0.05 <= abs(shift) <= 600:
            raise Unusable("choose a delay between 0.1 and 600 seconds")
        return {"change": {"speed": 1.0, "shift": shift, "jumps": []}, "why": "delay set", "words": f"{abs(shift):.1f} s {'later' if shift > 0 else 'earlier'}", "about": {"delay": shift}}

    def undo_delay(self, server, path):
        row = self.store.one("SELECT placed FROM delays WHERE server = ? AND path = ?", server, path)
        if not row:
            raise Unusable("that can't be undone any more")
        self.take_back(server, path, row[0])

    def undo_timing(self, server, path):
        row = self.store.one("SELECT placed FROM checks WHERE server = ? AND path = ? AND state = 'fixed'", server, path)
        if not row:
            raise Unusable("that can't be undone any more")
        self.take_back(server, path, row[0])

    @staticmethod
    def spot(path):
        """The Bear · S01E06, or the film."""
        name = short(path)
        return " · ".join(name.rsplit(" ", 1)) if title_of(path)[1] >= 0 and re.search(r" S\d+E\d+$", name) else name

    def check_card(self):
        """What is checked now, or was a moment ago."""
        now, clock_, sweep = self.store.one("SELECT server, path, lib, first FROM checking ORDER BY since > 0 DESC, first DESC, path LIKE 'movies/%', path LIMIT 1"), time.time(), self.store.setting("sweep", {})
        last, card = self.store.setting("checked", {}), None
        if now:
            job = next((job for info in self.servers.values() for job in info["state"]["now"] if job.get("kind") == "check" and job["path"] == now[1]), {})
            picked = self.store.one("SELECT count(*) FROM checking WHERE first")[0]
            card = {"name": self.spot(now[1]), "whole": not now[3], "left": picked - 1 if now[3] else 0, "done": sweep.get("done", 0), "total": sweep.get("total", 0), "stage": job.get("stage", ""), "percent": job.get("percent") or 0,
                    "paused": now[0] in self.store.setting("paused", []), "state": "run"}
        elif clock_ - last.get("at", 0) < 12:
            card = {"name": self.spot(last["path"]), "state": "done"}
        return card

    def checked(self, title=None):
        """({path: what the last check found}, a function that tells it in words) for the Chinese files of a title or the whole library."""
        checks = {path: {"state": state, "off": off, "way": way, "lib": lib, "at": at, "body": json.loads(body)} for path, state, off, way, lib, at, body in
                  self.store.read("SELECT c.path, c.state, c.off, c.way, c.lib, c.at, c.body FROM checks c JOIN videos v ON v.server = c.server AND v.path = c.path WHERE v.zh = 'file' AND (? IS NULL OR v.title = ?)", title, title)}
        waiting = {path: "now" if since else "waiting" if first else "" for path, since, first in self.store.read("SELECT path, since, first FROM checking")}
        own = {path for path, in self.store.read("SELECT path FROM videos WHERE own AND (? IS NULL OR title = ?)", title, title)}

        def told(path):
            found = checks.get(path, {})
            body, state = found.get("body", {}), waiting.get(path) or found.get("state") or ("own" if path in own else "")
            off, moved = f"{found.get('off', 0):.1f} s {found.get('way')}", lead.words((body.get("change") if state == "fixed" else body.get("moved")) or {})
            text = {**{one: waits(one, path) for one in WAITS}, "ok": ", ".join(filter(None, ("In sync", moved))), "fixed": ", ".join(filter(None, ("In sync", moved))), "off": off, "inside": f"Built-in Chinese is {off}", "left": body.get("why", ""),
                    "own": "Came with the video", "failed": f"Not checked: {body.get('why')}"}
            return {"path": path, "name": self.spot(path), "state": state, "words": text.get(state, "")}
        return checks, told

    # --- the library page -----------------------------------------------------------------------
    def sounds(self):
        """{path: (the sound that starts now, the one that should)} of the videos that start with a sound nobody asked for."""
        if time.monotonic() - self.heard[0] > 60 or not self.heard[0]:
            known, found = self.origins(), {}
            folders = {path: folder for path, folder in self.store.read("SELECT v.path, t.folder FROM videos v JOIN titles t ON t.id = v.title")}
            self.extras = {path for path, (_, _, gone, _) in self.tracks().items() if gone}
            for path, (_, tracks, gone, _) in self.tracks().items():
                now = trim.plays_first(tracks)
                if now and now["number"] in gone and path in folders:
                    after = trim.first_after(tracks, gone, known.get(folders[path], ""))
                    found[path] = now["name"], next((one["name"] for one in tracks if one["number"] == after), "")
            self.heard = time.monotonic(), found
        return self.heard[1]

    def troubles(self, title=None):
        """{title: {path: what isn't right about a video, in words}} with an empty list for a clean one. Tracks that could go are no trouble."""
        sounds, found, adverts = self.sounds(), collections.defaultdict(dict), self.adverts(title)
        off = {path: f"Out of sync, {shift:.1f} s {way}" if state == "off" else f"Built-in Chinese is {shift:.1f} s {way}" if state == "inside" else waits(state, path) for path, state, shift, way in
               self.store.read(f"SELECT c.path, c.state, c.off, c.way FROM checks c JOIN videos v ON v.server = c.server AND v.path = c.path JOIN titles t ON t.id = v.title WHERE t.state != 'skipped' AND c.state IN ('off', {','.join('?' * len(WAITS))})", *WAITS)}
        for ident, path, stamp, zh, problem in self.store.read("SELECT title, path, stamp, zh, problem FROM videos WHERE ? IS NULL OR title = ? ORDER BY path", title, title):
            found[ident][path] = [f"Can't be read: {problem}"] if not stamp else list(filter(None, (
                path in sounds and f"{sounds[path][0]} is set as default", "No Chinese subtitle" if zh == "" else problem or zh == "check" and "Not clear which Chinese it is", zh == "file" and off.get(path), path in adverts and "Adverts or names inside")))
        return found

    def shelf(self):
        """Every title of the library in a line, for the list on the page."""
        troubles, sounds, rows = self.troubles(), self.sounds(), []
        unsaved = dict(self.store.read("SELECT title, sum(unsaved > 0) FROM videos GROUP BY title"))
        for row in self.store.read("SELECT * FROM titles ORDER BY name COLLATE NOCASE, season"):
            title = Title(*row)
            videos = troubles.get(title.id)
            if videos:
                bad = [why for why in videos.values() if why]
                kinds = collections.Counter(why[0] for why in bad)
                rows.append({"id": title.id, "name": self.heading(title), "version": self.version_of(title.id), "film": title.season < 0, "total": len(videos), "bad": len(bad), "why": kinds.most_common(1)[0][0] if len(kinds) == 1 else "",
                             "skipped": title.state == "skipped", "sound": next((sounds[path][0] for path in videos if path in sounds), ""), "sounds": sum(path in sounds for path in videos),
                             "extra": any(path in self.extras for path in videos), "unsaved": unsaved.get(title.id, 0)})
        return {"titles": rows}

    def steps(self, ident, paths=()):
        """One title with its episodes and what can be done with them. paths: the ones that the user picked, or none for all."""
        title = self.title(ident)
        if not title:
            raise Unusable("that title isn't there any more")
        (_, told), adverts = self.checked(ident), self.adverts(ident)
        rows = {path: (zh, stamp, en, own) for path, zh, stamp, en, own in self.store.read("SELECT path, zh, stamp, en, own FROM videos WHERE title = ?", ident)}
        some = {path for path in paths if path in rows}
        tracks = next(iter(self.trimming({ident}, only=ident, paths=some)["found"]), None)
        return {"id": ident, "name": self.heading(title), "version": self.version_of(ident), "film": title.season < 0, "search": self.by_hand(title), "chinese": self.in_chinese(title), "imdb": title.imdb,
                "skipped": title.state == "skipped", "redo": bool(title.redo),
                "busy": bool(self.working and self.working["id"] == ident) or bool(self.store.one("SELECT 1 FROM tasks WHERE title = ? AND after <= ?", ident, time.time() + SETTLE)),
                "episodes": [{"path": path, "short": short(path).rsplit(" ", 1)[-1] if title.season >= 0 else "", "why": why, "file": rows[path][0] == "file", "inside": rows[path][0] == "inside", "chinese": rows[path][0] in ("file", "inside"), "origin": "extracted" if rows[path][0] == "inside" or rows[path][3] else self.came_from(path) or "there" if rows[path][0] == "file" else "", "english": rows[path][2] != "", "adverts": adverts.get(path, 0), "advert_lines": self.advert_lines(path) if path in adverts else [],
                              "timing": told(path)} for path, why in self.troubles(ident)[ident].items()],
                "tracks": tracks, "trim_at": self.options()["trim_at"], "origins": bool(self.origins())}

    def begin(self, ident, paths=(), gone=(), extra=(), at="", find=False, fix=False, shift=0, clean=False, keep=None, files=()):
        """Do what the user ticked for a title or some of its episodes. shift: show the Chinese this many seconds later instead of having it checked. What can be refused comes first, so that it is all or nothing.

        files: [(folder, name)] from stage(). Then it returns the number of the swap.
        Returns the commands of what is done in a moment. The rest is seen under Progress."""
        title = self.title(ident)
        if not title:
            raise Unusable("that title isn't there any more")
        given, files = files, [path for path, in self.store.read("SELECT path FROM videos WHERE title = ? AND zh = 'file' AND stamp != ''", ident) if not paths or path in paths]
        if given and (find or fix or shift or clean):
            raise Unusable("choose either your own file or something else")
        if not (gone or extra or find or fix or shift or clean or given):
            raise Unusable("nothing was picked")
        if shift and (fix or find):
            raise Unusable("choose either a delay, or let the app do it")
        if shift and not files:
            raise Unusable("there is no Chinese file to move")
        if fix and not files and not find:  # a subtitle that is found gets the right timing anyway
            raise Unusable("there is no Chinese file to check")
        change, works = shift and self.delay(shift), []
        if gone or extra:
            self.plan_trim(ident, gone, at, extra, paths)
        if given:
            return self.swap(ident, given, paths)
        if clean:  # before the file is moved or checked
            works += self.clean(ident, paths, keep)
        for path in files if shift else ():
            works.append(self.send(title.server, "retime", path, **{**change, "about": {**change["about"], "alone": True}}))
        if fix and files:  # what is off is corrected right after the check
            self.check_timing(ident, None, set(files))
        if find:
            self.find_again(ident, paths)
        return works

    # --- the user's agent -----------------------------------------------------------------------
    def hand_over(self, ident, address):
        """Send one of the links that this title needs a person for to the user's agent. Not a second one for the same episode while the first is on its way."""
        if not self.helper or not self.helper.address:
            raise Unusable("no agent is connected. You can add one in Settings")
        with self.handing:  # two presses right after each other
            view = self.overview()
            entry = next((one for one in view["hand"]["titles"] + view["missing"] if one["id"] == ident and one["state"] != "skipped"), None)
            link = next((one for some in self.links_of(entry) for one in some if one["url"] == address), None) if entry else None
            if not link:
                raise Unusable("that link isn't there any more")
            if any(one["title"] == ident and one["state"] in UNDER_WAY and (not link["for"] or one["episode"] in ("", link["for"])) for one in view["sent"].values()):
                raise Unusable(f"{self.helper.name} is already getting one for this")
            title = self.title(ident)
            try:
                self.helper.hand_over({"title": self.heading(title), "episodes": "the movie" if title.season < 0 else link["for"] or ", ".join(self.numbers(ident)), "downloadlink": address, "version": self.version_of(ident)})
            except ValueError as error:
                raise Unusable(str(error)) from None
            finally:
                self.keep_helper()
            self.store.write("INSERT OR REPLACE INTO sent VALUES(?, ?, ?, ?)", address, ident, link["for"], time.time())
        self.nudge()

    def handed(self):
        """{link: how far it is} for what the agent got in the last day. The app can't see what the agent does, only the file that it hands in.

        An agent does one after the other, so the time for a link starts when the one before it is through."""
        now, free, found = time.time(), 0, {}
        drops = [(at, folder, json.loads(titles)) for at, folder, titles in self.store.read("SELECT at, folder, titles FROM drops WHERE at > ? AND titles != '[]' ORDER BY id", now - 86400)]
        for address, ident, episode, at in self.store.read("SELECT address, title, episode, at FROM sent WHERE at > ? ORDER BY at", now - 86400):
            title, start = self.title(ident), max(at, free)
            if not title:
                continue
            number = int(episode.rsplit("E", 1)[1]) if episode else None
            files = []
            for came, folder, titles in drops:
                if came >= at and ident in titles:
                    inside = {episode_of(f["name"], title.season) for f in self.unpacked(folder) or []} if episode else set()
                    if not inside or None in inside or (title.season, number) in inside:
                        files.append({**self.outcome(ident, folder), "at": came})
            best = min(files, key=lambda one: ("added", "busy", "look", "problem").index(one["state"])) if files else None
            busy = next((one for one in files if one["state"] == "busy"), None) if not episode else None  # a season may come in several files
            free = files[0]["at"] if files else start + PATIENCE
            if files:
                best = busy or best
                state = {"busy": "compare"}.get(best["state"], best["state"])
                found[address] = {"state": state, "text": best["text"] if state in ("look", "problem") else ""}
            elif not self.wanted(ident) or episode and episode not in self.numbers(ident):
                found[address] = {"state": "added", "text": ""}  # it came in another way
                free = start
            else:
                found[address] = {"state": "wait" if now < start + PATIENCE else "late", "text": ""}
            found[address].update(title=ident, episode=episode, at=at)
        return found

    def use_helper(self, name, address, key, prompt):
        self.helper.use(name, address, key, prompt)
        self.keep_helper()

    def keep_helper(self):
        self.store.set("agent", {"name": self.helper.name, "address": self.helper.address, "prompt": self.helper.prompt, "state": self.helper.state})

    def timing(self, words=""):
        """What the page shows about the timing of the files in the library."""
        card, clock_, sweep = self.check_card(), time.time(), self.store.setting("sweep", {})
        checks, told = self.checked()
        rows = [told(path) for path, found in sorted(checks.items(), key=lambda one: one[1]["at"]) if found["lib"] and (found["state"] == "off" or found["state"] == "fixed" and clock_ - found["at"] < 600)]
        titles, want = [], plain(words)
        for row in self.store.read("SELECT * FROM titles ORDER BY name COLLATE NOCASE, season") if want else ():
            title = Title(*row)
            if want in plain(self.heading(title)):
                videos = self.store.read("SELECT path, zh FROM videos WHERE title = ? AND stamp != '' ORDER BY path", title.id)
                if videos:
                    titles.append({"id": title.id, "name": self.heading(title), "film": title.season < 0, "version": self.version_of(title.id),
                                   "videos": [{**told(path), "short": short(path).rsplit(" ", 1)[-1], "file": zh == "file", "inside": zh == "inside"} for path, zh in videos]})
        delays = [{"path": path, "name": self.spot(path), "shift": shift} for path, shift in self.store.read(
            "SELECT d.path, d.shift FROM delays d JOIN videos v ON v.server = d.server AND v.path = d.path WHERE d.at > ? ORDER BY d.at DESC LIMIT 20", clock_ - 30 * 86400)]
        return {"now": card, "delays": delays, "rows": rows, "library": {"running": bool(sweep.get("running")), "at": sweep.get("at", 0), "done": sweep.get("done", 0), "total": sweep.get("total", 0)},
                "titles": titles[:20], "more": max(0, len(titles) - 20)}

    def play_first(self, ident, some=()):
        """Make the original sound of a title, or of these videos, the one that players start with."""
        title, count = self.title(ident), 0
        for path, (_, tracks, gone, _) in self.tracks_in(title):
            now = trim.plays_first(tracks)
            if now and now["number"] in gone and (not some or path in some):
                self.ask(title.server, "first", path)
                count += 1
        return count

    def play_first_everywhere(self):
        """The same for the whole library, without waiting for it. Returns the commands for that."""
        found = [(self.title(ident), path) for ident, path in self.store.read("SELECT title, path FROM videos WHERE stamp != '' ORDER BY path") if path in self.sounds()]
        return [self.send(title.server, "first", path, about={"alone": True}) for title, path in found if title.state != "skipped"]

    def someone_watches(self):
        """Asked at most every half minute. Without Jellyfin and Plex nobody can tell, so nothing waits."""
        if time.monotonic() - self.watched[0] > WATCHED or not self.watched[0]:
            found = []
            for name, player, state in (("Plex", self.plex, self.plex_state), ("Jellyfin", self.jellyfin, self.jellyfin_state)):
                if player and state == "connected":
                    try:
                        found += [{"app": name, "file": file, "at": at, "paused": paused, "ours": next(((server, file[len(folder) + 1:]) for server, folder in player.folders.items() if file.startswith(folder + "/")), None)}
                                  for file, at, paused in player.now()]
                    except Exception as error:  # an odd answer must not keep anything from being trimmed
                        print(f"{name} can't tell who is watching: {type(error).__name__}", flush=True)
            self.playing, self.watched = found, (time.monotonic(), bool(found))
        return self.watched[1]

    def is_played(self, server, path):
        """Whether someone is watching this very video."""
        return self.someone_watches() and any(one["ours"] == (server, path) for one in self.playing)

    def trimmer(self):
        while True:
            ticks = self.ticks
            try:
                self.trim_step()
            except Exception:
                traceback.print_exc()
                time.sleep(30)
            self.wait(ticks, 10)

    def trim_step(self):
        """Hand the next video to its server when the one before it is done. One title after another."""
        self.store.write("DELETE FROM trims WHERE state = 'done' AND ended < ?", time.time() - 15)
        rows, self.blocked = self.store.read("SELECT title, gone, timed, state, paths, now, extra, failed FROM trims WHERE state = 'run'") or self.store.read(
            "SELECT title, gone, timed, state, paths, now, extra, failed FROM trims WHERE state = 'plan' AND at <= ? ORDER BY timed, at, title", time.time()), set()
        for row in rows:
            if self.hand_out(*row):
                return

    def hand_out(self, ident, gone, timed, state, paths, now, extra, failed):
        """The next video of one title. False if it has to wait because someone is watching, and then another title may go first."""
        if now:
            return True
        title, paths = self.title(ident), json.loads(paths)
        if timed and self.someone_watches():
            return False
        if title and not paths and json.loads(failed):  # these can be tried again
            self.store.write("UPDATE trims SET state = 'stuck', now = '', timed = 0, paths = failed, failed = '[]', total = ?, done = 0 WHERE title = ?", len(json.loads(failed)), ident)
            self.nudge()
            return True
        if not title or not paths:
            self.store.write("UPDATE trims SET state = 'done', now = '', ended = ? WHERE title = ?", time.time(), ident)
            self.nudge()
            return True
        path = next((one for one in paths if not self.is_played(title.server, one)), None)  # one that is being watched comes last
        if not path:
            self.blocked.add(ident)
            return False
        if self.connected(title.server):
            with self.store.together():
                self.store.write("UPDATE trims SET state = 'run', now = ?, paths = ? WHERE title = ?", path, json.dumps([one for one in paths if one != path]), ident)
                self.send(title.server, "trim", path, gone=json.loads(gone), add=json.loads(extra))
        return True

    def trim_result(self, server, path, message, title):
        """One video is done, or it was left alone, and then the user should know why."""
        if message["ok"] and (message.get("gone") or message.get("added")):
            parts = [message["gone"] and f"{amount(message['gone'], 'track')} removed: {message['words']}", message.get("added") and "added: " + ", ".join(message["added"])]
            self.event(server, path, "Trimmed · " + "; ".join(filter(None, parts)), "ok")
            self.tell(server, path, True)
            if message["kind"] == "trimnew":
                self.store.write("INSERT OR REPLACE INTO trimmed VALUES(?, ?, ?, ?)", server, path, time.time(), message["gone"])
        elif not message["ok"] and message["text"] != "stopped":
            self.event(server, path, "Not trimmed: " + message["text"], "bad")
        if message["kind"] == "trim":
            row = self.store.one("SELECT failed FROM trims WHERE title = ? AND now = ?", title, path)
            if row and not message["ok"]:
                self.store.write("UPDATE trims SET failed = ?, note = ? WHERE title = ?", json.dumps([*json.loads(row[0]), path]), message["text"], title)
            self.store.write("UPDATE trims SET now = '', done = done + 1 WHERE title = ? AND now = ?", title, path)

    def was_trimmed(self, title):
        """Whether a video of this title was trimmed right after its import, so that the page can show it as the first stage."""
        return bool(self.store.one("SELECT 1 FROM trimmed t JOIN videos v ON v.server = t.server AND v.path = t.path WHERE v.title = ? AND t.at > ?", title, time.time() - 3600))

    # --- Jellyfin and tidying up ----------------------------------------------------------------
    def chores(self):
        checked = learned = tidied = 0
        while True:
            try:
                rows = self.store.read("SELECT server, path, since FROM refresh")
                if time.time() - checked > 600 or self.jellyfin_state in ("checking", "no key"):
                    self.jellyfin_state, checked = self.jellyfin.state(), time.time()
                    self.site.test()
                    self.sonarr.test()
                    if self.radarr:
                        self.radarr.test()
                if rows and self.jellyfin_state == "connected":
                    unknown = set(self.jellyfin.refresh([(server, path) for server, path, _ in rows]))
                    for server, path, since in rows:
                        # Jellyfin may not have noticed a new video yet, so keep asking for a day
                        if (server, path) not in unknown or time.time() - since > 86400:
                            self.store.write("DELETE FROM refresh WHERE server = ? AND path = ? AND since = ?", server, path, since)
                # without a folder it is looked for again soon, because the library may not have been read yet
                if self.jellyfin_state == "connected" and self.servers and time.time() - learned > (86400 if self.jellyfin.folders else 600):
                    for server in list(self.jellyfin.folders or self.servers):
                        self.match_jellyfin(server)
                    for (server, folder), imdb in self.jellyfin.shows().items():
                        self.store.write("UPDATE titles SET imdb = ? WHERE server = ? AND folder = ? AND imdb = ''", imdb, server, folder)
                    learned = time.time()
            except Exception as error:
                self.jellyfin_state = "not reachable"
                print(f"Jellyfin: {error}", flush=True)
            if self.plex:
                self.serve_plex()
            if time.time() - tidied > 3 * 3600:
                self.tidy()
                tidied = time.time()
            time.sleep(300 if self.jellyfin_state == "connected" and self.store.one("SELECT 1 FROM refresh") else 20)

    def tidy(self):
        """Forget downloads and messages that nobody needs any more. Those of the last day stay, as the user may want another one after all."""
        self.store.write("DELETE FROM given WHERE title NOT IN (SELECT title FROM videos)")
        self.store.write("DELETE FROM sent WHERE at < ?", time.time() - 86400)
        old = time.time() - UNUSED
        self.store.write("DELETE FROM candidates WHERE title NOT IN (SELECT title FROM videos WHERE zh = '' OR problem != '') "
                         "AND title NOT IN (SELECT id FROM titles WHERE redo OR state = 'saving') AND title NOT IN (SELECT title FROM runs WHERE ended = 0 OR ended > ?)", old)
        used = self.needed()  # what the user handed in is kept, for new episodes and in case a video is replaced by another version
        for name in os.listdir(self.downloads):
            path = os.path.join(self.downloads, name)
            if name not in used and os.path.getmtime(path) < old:
                shutil.rmtree(path, ignore_errors=True)
        for name in os.listdir(self.files):
            path = os.path.join(self.files, name)
            if os.path.getmtime(path) < old and not self.store.one("SELECT 1 FROM commands WHERE instr(body, ?)", name):
                os.unlink(path)
        with self.store.together():
            self.store.write("DELETE FROM events WHERE id <= (SELECT max(id) - 500 FROM events)")
            self.store.write("DELETE FROM drops WHERE at < ?", time.time() - 7 * 86400)
            self.store.write("DELETE FROM trimmed WHERE at < ?", time.time() - 86400)
            self.store.write("DELETE FROM checks WHERE NOT EXISTS(SELECT 1 FROM videos v WHERE v.server = checks.server AND v.path = checks.path)")
            self.store.write("DELETE FROM runs WHERE title NOT IN (SELECT title FROM videos) AND state != 'done'")

    def serve_plex(self):
        """What chores() does for Jellyfin, for Plex. It has its own list, so that neither waits for the other."""
        now = time.monotonic()
        try:
            if self.plex_state in ("checking", "no key") or now > self.plex.tested + 600:
                self.plex_state, self.plex.tested = self.plex.test(), now
            if self.plex_state != "connected":
                return
            if self.servers and now > self.plex.learned + (86400 if self.plex.folders else 600):
                self.plex.learned = now
                for server in list(self.plex.folders or self.servers):
                    self.match_plex(server)
                if self.plex_matched[0]:  # videos that Plex doesn't have: it may not have looked since they came. Given up after an hour, as its library may leave them out
                    there = self.plex.paths()
                    for server, folder in self.plex.folders.items():
                        for path, in self.store.read("SELECT path FROM videos WHERE server = ?", server):
                            if f"{folder}/{path}" not in there:
                                self.store.write("INSERT OR IGNORE INTO plexes VALUES(?, ?, ?, 0)", server, path, time.time() - 82800)
                for (server, folder), imdb in self.plex.shows().items():
                    self.store.write("UPDATE titles SET imdb = ? WHERE server = ? AND folder = ? AND imdb = ''", imdb, server, folder)
            rows = self.store.read("SELECT server, path, since, inside FROM plexes")
            if rows and self.plex.folders and now > self.plex_later:
                unknown = set(self.plex.refresh([(server, path, inside) for server, path, _, inside in rows]))
                for server, path, since, _ in rows:
                    if (server, path) not in unknown or time.time() - since > 86400:
                        self.store.write("DELETE FROM plexes WHERE server = ? AND path = ? AND since = ?", server, path, since)
                self.plex_later = now + 300  # one that it doesn't know yet is asked for again later
                if len(unknown) < len(rows) and any(self.plex_matched[0] is not None and self.plex_matched[0] < total for total, in self.store.read("SELECT count(*) FROM videos GROUP BY server")):
                    self.match_plex(rows[0][0])  # there may be more of them now
        except Exception as error:
            self.plex_state = "not reachable"
            print(f"Plex: {type(error).__name__}", flush=True)

    def plex_about(self):
        """For the page. The key itself is never shown."""
        return {"address": self.plex.address, "key": bool(self.plex.key()), "state": self.plex_state, "folder": next(iter(self.plex.folders.values()), ""),
                "found": self.plex_matched[0], "asked": bool(self.store.one("SELECT 1 FROM plexes")), "example": self.plex_matched[1], "name": self.plex_name, "signing": self.signing and {
                    "state": self.signing.state, "link": self.signing.link, "why": self.signing.why,
                    "servers": [{"id": one.ident, "name": one.name, "found": one.has, "there": bool(one.address)} for one in self.signing.servers]}} if self.plex else {}

    # signing in with Plex: a page of Plex opens, and this waits until the user has allowed the app there
    def sign_in(self):
        """Returns the page to open."""
        try:
            mine = self.signing = SignIn(self.store.setting("plexclient") or self.store.set("plexclient", uuid.uuid4().hex))
        except (OSError, ValueError, KeyError, TypeError):
            raise Unusable("Plex's website can't be reached right now") from None
        threading.Thread(target=self.signed, args=(mine,), daemon=True).start()
        return mine.link

    def signed(self, mine, pause=2, patience=900):
        until = time.monotonic() + patience
        try:
            token = ""
            while self.signing is mine and not token:
                time.sleep(pause)
                try:
                    token = mine.token()
                except OSError:
                    token = ""  # Plex's website is away for a moment
                if token is None or not token and time.monotonic() > until:
                    mine.state, mine.why = "failed", "Nobody allowed the app in time"
                    return
            if self.signing is not mine:
                return
            mine.state, (server, videos) = "looking", self.ours()
            for one in mine.look(token):
                if one.address:
                    try:
                        one.media, one.has, _ = one.match(videos, "")
                    except (OSError, ValueError, KeyError, TypeError):
                        one.address = ""
            there, having = [one for one in mine.servers if one.address], [one for one in mine.servers if one.has]
            if self.signing is not mine:
                return
            if len(having) == 1 or not having and len(there) == 1:
                self.choose_plex((having or there)[0].ident)
            elif there:
                mine.state = "choose"
            else:
                mine.state, mine.why = "failed", "None of the addresses of your Plex server works from here" if mine.servers else "There is no Plex server in this account"
        except Exception as error:
            print(f"Plex: {type(error).__name__}", flush=True)
            mine.state, mine.why = "failed", "That didn't work. Try again"

    def ours(self):
        """(this server, the paths of its videos)"""
        server = next(iter(self.servers), None) or (self.store.one("SELECT server FROM videos LIMIT 1") or [""])[0]
        return server, [path for path, in self.store.read("SELECT path FROM videos WHERE server = ?", server)]

    def choose_plex(self, ident):
        """Use this server of the account."""
        one = next((one for one in (self.signing.servers if self.signing else []) if one.ident == ident and one.address), None)
        if not one:
            raise Unusable("that server can't be used")
        self.use_plex(self.ours()[0], one.address, one.token, one.media, one.name)
        self.signing = None

    def leave_plex(self):
        """Forget the address and the token."""
        self.signing = None
        self.use_plex(self.ours()[0], "", "", "")
        self.store.write("DELETE FROM plexes")

    def use_plex(self, server, address, key, folder, name=None):
        """Another address, key or media folder. An empty folder is looked up in Plex. name: of the server, if Plex told it."""
        before = self.plex.address
        self.plex.connect(address, key)
        self.plex_name = name if name is not None else self.plex_name if self.plex.address == before else ""
        self.plex_state, folder = self.plex.test(), folder.strip().rstrip("/")
        self.plex.folders, self.plex.tested, self.plex.learned = {server: folder} if folder else {}, time.monotonic(), float("-inf")
        self.match_plex(server)
        self.store.set("plex", {"address": self.plex.address, "folder": self.plex.folders.get(server, ""), "name": self.plex_name})
        if self.plex_matched[0] and not self.store.setting("plexed"):  # what was trimmed before Plex was connected still has its old tracks there
            self.store.set("plexed", True)
            for path, in self.store.read("SELECT path FROM videos WHERE server = ? AND title IN (SELECT title FROM events WHERE text LIKE 'Trimmed · %')", server):
                self.tell(server, path, True)

    def match_plex(self, server):
        """See whether the videos are where the media folder in Plex says."""
        self.plex_matched = None, ""
        if self.plex_state == "connected":
            try:
                folder, *self.plex_matched = self.plex.match([path for path, in self.store.read("SELECT path FROM videos WHERE server = ?", server)], self.plex.folders.get(server, ""))
            except (OSError, ValueError, KeyError, TypeError) as error:
                print(f"Plex: {type(error).__name__}", flush=True)
                return
            if folder and not self.plex.folders:
                self.plex.folders = {server: folder}
                self.store.set("plex", {"address": self.plex.address, "folder": folder, "name": self.plex_name})

    def jellyfin_about(self):
        """For the page. The key itself is never shown."""
        return {"address": self.jellyfin.address, "key": bool(self.jellyfin.key()), "state": self.jellyfin_state, "folder": next(iter(self.jellyfin.folders.values()), ""),
                "found": self.matched[0], "example": self.matched[1]}

    def use_jellyfin(self, server, address, key, folder):
        """Another address, key or media folder. An empty folder is looked up in Jellyfin."""
        self.jellyfin.connect(address, key)
        self.jellyfin_state, folder = self.jellyfin.state(), folder.strip().rstrip("/")
        self.jellyfin.folders = {server: folder} if folder else {}
        self.match_jellyfin(server)
        self.store.set("jellyfin", {"address": self.jellyfin.address, "folder": self.jellyfin.folders.get(server, "")})

    def match_jellyfin(self, server):
        """See whether the videos are where the media folder in Jellyfin says."""
        self.matched = None, ""
        if self.jellyfin_state == "connected":
            videos = [path for path, in self.store.read("SELECT path FROM videos WHERE server = ?", server)]
            try:
                folder, *self.matched = self.jellyfin.match(videos, self.jellyfin.folders.get(server, ""))
            except (OSError, ValueError, KeyError, TypeError) as error:
                print(f"Jellyfin: {error}", flush=True)
                return
            if folder and not self.jellyfin.folders:
                self.jellyfin.folders = {server: folder}
                self.store.set("jellyfin", {"address": self.jellyfin.address, "folder": folder})

    def use_sonarr(self, address, key):
        self.sonarr.connect(address, key)
        self.store.set("sonarr", self.sonarr.address)
        self.sonarr.test()

    def use_radarr(self, address, key):
        self.radarr.connect(address, key)
        self.store.set("radarr", self.radarr.address)
        self.radarr.test()
        self.nudge()

    def use_solver(self, address):
        """Another FlareSolverr, or none. What waited for a browser is tried again if it answers."""
        self.site.connect(address)
        self.store.set("solver", self.site.solver)
        if self.site.state == "connected":
            self.resume()

    def start(self):
        for ident, in self.store.read("SELECT id FROM titles WHERE state = 'saving'"):
            self.settle(ident)  # it isn't known any more which files were still being saved
        self.review_waiting()
        for ident, in self.store.read("SELECT id FROM titles WHERE state = 'choose'"):
            self.settle(ident)
        for target in (self.searcher, self.chores, self.trimmer, self.checker):
            threading.Thread(target=target, daemon=True).start()
