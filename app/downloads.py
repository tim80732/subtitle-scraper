"""Opens a downloaded file or archive and finds the subtitle in it that fits a video.

Downloads come from strangers, so nothing in them is trusted: archives are unpacked in an empty folder of limited size,
only ordinary files are looked at, and the words themselves decide the language, not the file name.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile

from r3sub import numeral
from subs import decode, parse, picture, sup_sets, write_srt
from timing import after_pause, compare
from tracks import MAINLAND, script_of

KINDS = {".srt": "srt", ".ass": "ass", ".ssa": "ssa", ".sup": "sup"}
ARCHIVES = (".zip", ".rar", ".7z")
BIGGEST, MOST = 200 << 20, 400  # bytes in one subtitle, files in one archive

# what a file name says about its language; the first match counts
NAMED = [("cantonese", r"yue|cantonese|粵|粤|香港|hong ?kong|(?<![a-z])hk(?![a-z])"),
         ("simplified", r"hans|(?<![a-z])(chs|sc|gb|gbk|cn)(?![a-z])|simpl|简|簡體|簡中|mainland"),
         ("zh", r"hant|(?<![a-z])(cht|tc|big5|tw)(?![a-z])|tradition|繁|正體|台灣|臺灣"),
         ("other", r"[._ \[(-](en|eng|english|ja|jpn?|ko|kor|th|tha|vi|vie|id|ms|fr|fre|de|ger|es|spa)([-_](us|gb|jp|kr))?[\])._ ]*(\w{2,3}[._ ]*)?\.\w+$")]


class Unusable(Exception):
    """This download can't be used. The message says why, in words for the page."""


# --- file names ---------------------------------------------------------------------------------
def language_of(name):
    """zh, simplified, cantonese, other, or empty when the name doesn't say."""
    return next((language for language, sign in NAMED if re.search(sign, name, re.I)), "")


def episode_of(name, season=None):
    """(season, episode) of a file in a season pack, or None. season: used when only the episode is named."""
    folder, _, base = name.replace("\\", "/").rpartition("/")
    base = os.path.splitext(base)[0]
    match = re.search(r"(?<![a-z0-9])s(\d{1,2})[ ._-]*ep?[ ._-]*(\d{1,3})(?!\d)", base, re.I)
    match = match or re.search(r"(?<![\d.])(\d{1,2})x(?!26[45])(\d{2,3})(?!\d)", base, re.I)
    if match:
        return int(match[1]), int(match[2])
    n = r"(\d{1,2}|[一二三四五六七八九十]{1,3})"
    for place in (base, folder):
        named = re.search(rf"第\s*{n}\s*季|(?<![a-z])s(?:eason)?[ ._-]*(\d{{1,2}})(?!\d)", place, re.I)
        if named:
            season = numeral(named[1]) if named[1] else int(named[2])
            break
    match = re.search(r"(?<![a-z])(?:episode|ep|e)[ ._-]*(\d{1,3})(?!\d)", base, re.I)
    match = match or re.search(rf"第\s*{n}\s*[集話话回]", base)
    match = match or re.match(r"[\[(]?(\d{1,2})(?=[\])._ -]|$)", base) or re.search(r"[\[(._ -](\d{1,2})[\])]?$", base)
    return (season, numeral(match[1])) if match and season is not None else None


def worth_downloading(names, wanted, season):
    """False when the site's own list of files shows that nothing in the download can be used."""
    useful = [n for n in names if os.path.splitext(n)[1].lower() in KINDS and language_of(n) in ("zh", "")]
    if not names or any(n.lower().endswith(ARCHIVES) for n in names):
        return True  # the site gave no list, or there is another archive inside
    if wanted == [None]:
        return bool(useful)
    found = {episode_of(n, season) for n in useful}
    return None in found or bool(found & set(wanted))


# --- opening ------------------------------------------------------------------------------------
def first_chinese(name):
    """For sorting: a pack may hold a season in fifty languages, and only MOST files are read."""
    return {"zh": 0, "": 1}.get(language_of(name), 2)


def unpack(raw, folder, name=""):
    """Save the subtitles in raw (an archive or a single file) in folder. Returns [{name, kind, file}]."""
    os.makedirs(folder, exist_ok=True)
    found = []
    with tempfile.TemporaryDirectory(prefix="unpack-") as work:
        for inner, path in opened(raw, work, name):
            kind = KINDS.get(os.path.splitext(inner)[1].lower())
            if kind and 0 < os.path.getsize(path) <= BIGGEST and len(found) < MOST:
                target = f"{len(found)}.{kind}"
                shutil.copyfile(path, os.path.join(folder, target))
                found.append({"name": inner, "kind": kind, "file": target})
            elif inner.lower().endswith((".idx", ".sub")):
                found.append({"name": inner, "kind": "", "file": ""})
    if not any(f["kind"] for f in found):
        raise Unusable("only DVD picture subtitles inside, which aren't supported" if found else "no subtitle inside")
    found = [f for f in found if f["kind"]]
    with open(os.path.join(folder, "files.json"), "w", encoding="utf-8") as f:
        json.dump(found, f)
    return found


def opened(raw, work, name="", depth=0):
    """[(name, path)] of the ordinary files in an archive, and in archives inside it."""
    head = raw[:8]
    if not (head[:2] == b"PK" or head[:4] == b"Rar!" or head[:6] == b"7z\xbc\xaf\x27\x1c"):
        kind = "sup" if head[:2] == b"PG" else "ass" if b"[Script Info]" in raw[:4000].replace(b"\0", b"") else "srt"
        if kind == "srt" and b"-->" not in raw[:20000].replace(b"\0", b""):
            raise Unusable("this isn't a subtitle or an archive")
        path = os.path.join(work, "single")
        with open(path, "wb") as f:
            f.write(raw)
        return [(os.path.splitext(os.path.basename(name) or "subtitle")[0] + "." + kind, path)]
    out = tempfile.mkdtemp(dir=work)
    files = open_zip(raw, out) if head[:2] == b"PK" else None
    if files is None:
        files = open_archive(raw, work, out)
    for inner, path in list(files):
        if depth == 0 and inner.lower().endswith(ARCHIVES) and os.path.getsize(path) <= BIGGEST:
            with open(path, "rb") as f:
                data = f.read()
            try:
                files += [(f"{inner}/{n}", p) for n, p in opened(data, work, inner, 1)]
            except Unusable:
                pass
    return files


def open_zip(raw, out):
    """Python's own reader, because it can repair Chinese names in old zip files. None: let bsdtar try."""
    import io
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as box:
            files, total = [], 0
            for number, (name, item) in enumerate(sorted(((named(i), i) for i in box.infolist() if not i.is_dir()), key=lambda one: first_chinese(one[0]))[:MOST]):
                with box.open(item) as f:
                    data = f.read(BIGGEST + 1)
                total += len(data)
                if len(data) > BIGGEST or total > 2 * BIGGEST:
                    raise Unusable("the archive is far too big for subtitles")
                path = os.path.join(out, str(number))
                with open(path, "wb") as f:
                    f.write(data)
                files.append((name.replace("\\", "/"), path))
            return files
    except RuntimeError as error:  # also raised for ways of packing that Python doesn't know
        if "password" in str(error):
            raise Unusable("the archive needs a password") from None
        return None
    except (zipfile.BadZipFile, NotImplementedError, OSError, EOFError, ValueError):
        return None


def named(item):
    """The name of a file in a zip."""
    if item.flag_bits & 0x800:  # marked as Unicode
        return item.filename
    try:
        return readable(item.filename.encode("cp437"))
    except UnicodeEncodeError:
        return item.filename


def readable(name):
    for encoding in ("utf-8", "cp950", "gb18030"):
        try:
            return name.decode(encoding)
        except UnicodeDecodeError:
            pass
    return name.decode("utf-8", "replace")


def open_archive(raw, work, out):
    source = os.path.join(work, "archive")
    with open(source, "wb") as f:
        f.write(raw)
    try:
        # bsdtar refuses names that point outside the folder
        result = subprocess.run(["bsdtar", "-x", "-f", source, "-C", out, "--no-same-owner", "--no-same-permissions"],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=180,
                                env={"PATH": os.environ.get("PATH", ""), "LC_ALL": "C.UTF-8"})
    except subprocess.TimeoutExpired:
        raise Unusable("the archive took too long to open") from None
    files = []
    for where, folders, names in os.walk(out):
        folders.sort()
        for name in sorted(names):
            path = os.path.join(where, name)
            if os.path.isfile(path) and not os.path.islink(path) and os.path.getsize(path) <= BIGGEST:
                files.append((os.fsencode(os.path.relpath(path, out)).decode("utf-8", "replace").replace("\\", "/"), path))
    if not files:
        why = result.stderr.decode("utf-8", "replace").lower()
        raise Unusable("the archive needs a password" if "passphrase" in why or "encrypt" in why else "the archive can't be opened")
    return sorted(files, key=lambda one: first_chinese(one[0]))[:MOST]


# --- choosing -----------------------------------------------------------------------------------
def load(folder, item):
    with open(os.path.join(folder, item["file"]), "rb") as f:
        return f.read()


def with_traditional(folder, files, labelled):
    """The files with Traditional Chinese in them, each with remarks for the page."""
    found = []
    for item in files:
        try:
            item, both = without_english(folder, item)
            remarks = notes_on(folder, item, labelled)
        except (ValueError, IndexError):  # a damaged file
            continue
        if remarks is not None:
            found.append({**item, "remarks": remarks + both})
    return found


def without_english(folder, item):
    """Some files hold every line in Chinese and in English, together or each with its own time. Returns the file with only the Chinese, and remarks."""
    if item["kind"] == "sup":
        return item, []
    lines, chinese, latin = parse(load(folder, item), item["kind"]), re.compile(r"[\u4e00-\u9fff]"), re.compile(r"[A-Za-z]{2}")

    def other(text):
        return bool(latin.search(text)) and not chinese.search(text)
    english = sum(other(text) for _, _, text in lines)
    both = sum(bool(chinese.search(text)) and any(map(other, text.split("\n"))) for _, _, text in lines)
    if english == len(lines) or english <= len(lines) * 0.25 and both <= len(lines) * 0.4:
        return item, []
    left = [(a, b, "\n".join(part for part in text.split("\n") if not other(part))) for a, b, text in lines]
    name = os.path.splitext(item["file"])[0] + "-chinese.srt"
    with open(os.path.join(folder, name), "wb") as f:
        f.write(write_srt([line for line in left if line[2]]))
    return {**item, "file": name, "kind": "srt"}, ["its English lines are left out"]


def notes_on(folder, item, labelled):
    """Remarks about the words in a file, or None if it isn't Traditional Chinese. labelled: the site says that it is."""
    named = language_of(item["name"])
    if named == "cantonese":  # ordinary written Chinese from Hong Kong can't be told by its words
        return None
    if item["kind"] == "sup":
        if named in ("simplified", "cantonese", "other"):
            return None
        return [] if named == "zh" or labelled else ["language not confirmed, check the preview"]
    raw = load(folder, item)
    text = decode(raw)
    if script_of(text) != "traditional":
        return None
    remarks, lines = [], parse(raw, item["kind"])
    mainland = [w for w in MAINLAND if w in text]
    if len(mainland) >= 2:
        remarks.append("some mainland wording: " + "、".join(mainland[:4]))
    double = sum(bool(re.search(r"[\u4e00-\u9fff]", t)) and bool(re.search(r"[A-Za-z']+(?: [A-Za-z',]+){2}", t)) for _, _, t in lines)
    if double > len(lines) * 0.4:
        remarks.append("Chinese and English together in one file")
    return remarks


ORDER = {"fits": 0, "unsure": 1, "other cut": 2, "no match": 3}


def mostly_fits(result):
    """Whether a file that doesn't clearly fit still may be right: at least half of its parts match, from start to end, and no part fits at another shift."""
    states = [part["state"] for part in result["parts"] if part["state"] in ("match", "no", "shift")]
    third = len(states) / 3
    parts = [states[round(third * n):round(third * (n + 1))] for n in range(3)]
    return (result["verdict"] == "no match" and len(states) >= 12 and states.count("match") * 2 >= len(states) and "shift" not in states
            and all(part.count("match") >= 2 for part in parts))


def best_for(folder, files, reference, wanted, season, fine=True):
    """The file that fits one video best, as a dict with its timing, or None if there is nothing for this video.

    files: what with_traditional() returned. wanted: (season, episode), or None for a film. fine: see compare().
    """
    best = None
    for item in files:
        if wanted and episode_of(item["name"], season) != wanted:
            continue
        try:
            lines = parse(load(folder, item), item["kind"])
        except (ValueError, IndexError):
            continue
        if not lines:
            continue
        result = {**compare(reference, lines, fine), **item, "lines": len(lines), "until": reference["lines"][-1][1] if reference.get("lines") else None}
        result["mostly"] = mostly_fits(result)
        del result["parts"]  # worked out again when someone wants to see them
        # of those that don't fit, the one that comes nearest, because the user may still want it
        near = 0 if ORDER[result["verdict"]] < 2 else -result["good"] / max(1, result["points"])
        rank = (min(ORDER[result["verdict"]], 2), near, len(result["missing"]), len(item["remarks"]), -result["strength"])
        if best is None or rank < best[0]:
            best = (rank, result)
    return best and best[1]


# --- preview ------------------------------------------------------------------------------------
class Preview:
    """Lines of a video next to the Chinese of a download, whose timing is corrected here in the same way as when it is saved.

    Most useful are lines after a pause: there a new line starts at the same moment in both languages.
    """
    NEAR = 2  # seconds between the starts of two lines that can still belong together

    def __init__(self, folder, result, reference):
        raw, speed, shift = load(folder, result), result.get("speed", 1), result.get("shift", 0)
        self.chinese = sorted(((a * speed + shift, b * speed + shift, t) for a, b, t in parse(raw, result["kind"])), key=lambda line: line[0])
        self.blocks = [(when * speed + shift, block) for when, block in sup_sets(raw)] if result["kind"] == "sup" else []
        self.starts = [line[0] for line in self.chinese]
        self.heard = reference.get("kind") != "lines"  # only the sound could be compared, so there is nothing to put next to it
        self.lines = self.chinese if self.heard else [(a, b) for a, b in reference["lines"]]
        self.texts = reference.get("texts")
        self.pauses = after_pause(self.lines)
        self.pairs = {} if self.heard else self.paired()

    def nearest(self, when, numbers, lines):
        found = min(numbers, key=lambda i: abs(lines[i][0] - when), default=None)
        return found if found is not None and abs(lines[found][0] - when) <= self.NEAR else None

    def paired(self):
        """{built-in line: Chinese line} for those after a pause in both, where each is the other's nearest."""
        ours, found = after_pause(self.chinese), {}
        for i in self.pauses:
            j = self.nearest(self.lines[i][0], ours, self.chinese)
            if j is not None and self.nearest(self.chinese[j][0], self.pauses, self.lines) == i:
                found[i] = j
        return found

    def spread(self, turn, most=8):
        """(lines from start to end, whether there are others). The first real line, one near the end, and those after the longest pauses between."""
        pauses = [i for i in self.pauses if self.lines[i][0] >= 0]
        if not pauses:
            return [], False
        first, last = self.lines[pauses[0]][0], self.lines[pauses[-1]][0]
        blocks = [[] for _ in range(most)]
        for i in pauses:
            blocks[min(most - 1, int((self.lines[i][0] - first) / (last - first + 0.001) * most))].append(i)
        found, others = [], False
        for number, block in enumerate(blocks):
            # where nothing belongs together, show that too
            pool = [i for i in block if i in self.pairs] or block
            if 0 < number < most - 1:
                pool.sort(key=lambda i: -self.pauses[i])
            elif number:
                pool.reverse()
            if pool:
                found.append(pool[turn % len(pool)])
                others = others or len(pool) > 1
        return found, others

    def between(self, start, end, most=10):
        """Lines of one stretch: after a pause if there are enough of those, otherwise any."""
        inside = [i for i, line in enumerate(self.lines) if start <= line[0] <= end]
        chosen = [i for i in inside if i in self.pauses]
        chosen = chosen if len(chosen) >= 3 else inside
        return [chosen[len(chosen) * n // min(most, len(chosen))] for n in range(min(most, len(chosen)))]

    def show(self, i):
        """One line for the page. off: how many seconds the Chinese starts later, None if it was already on screen."""
        start, end = self.lines[i][:2]
        entry = {"at": round(start, 3), "text": None, "png": None, "chinese": None, "chinese_png": None, "chinese_at": None, "off": None}
        if self.heard:
            j = i
        else:
            entry["text"] = self.texts and self.texts[i]
            j = self.pairs.get(i)
            if j is None:  # not after a pause: only if no other line is nearer
                j = self.nearest(start, range(len(self.chinese)), self.chinese)
                j = j if j is not None and self.nearest(self.chinese[j][0], range(len(self.lines)), self.lines) == i else None
            if j is not None:
                entry["off"] = round(self.chinese[j][0] - start, 2)
            else:
                middle = (start + end) / 2
                j = next((n for n, line in enumerate(self.chinese) if line[0] <= middle <= line[1]), None)
        if j is not None:
            when, _, text = self.chinese[j]
            entry.update(chinese=text, chinese_at=round(when, 3))
            if text is None:
                image = picture([block for at, block in self.blocks if abs(at - when) < 0.002])
                entry["chinese_png"] = image and base64.b64encode(image).decode()
        return entry
