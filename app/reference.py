"""When people talk in a video, so a downloaded subtitle can be compared with it.

Best source first: a full subtitle inside the video (English if there is one), otherwise the sound itself.
"""
import base64
import bisect
import collections
import json
import math
import re
import subprocess
import time

from mkv import SUBTITLE, Mkv, NotIndexed
from subs import PictureLines, parse, picture
from timing import correction
from tracks import COMMENTARY, PICTURE, SDH, TEXT, classify, is_forced
from voices import OUT, PIECE, RATE as FINE_RATE, Change, best_spots, pack, piece

CODECS = {"S_TEXT/UTF8": "subrip", "S_TEXT/ASS": "ass", "S_TEXT/SSA": "ssa", "S_TEXT/WEBVTT": "webvtt", "S_HDMV/PGS": PICTURE}
FEWEST = 40    # fewer lines than this can't be a full subtitle
SAMPLES = 6    # pictures shown of a track without a clear label
PLAIN = re.compile(r"<[^>]*>|\{[^}]*\}")  # italics and positions inside a line
DESCRIBED = re.compile(r"descri|\bad\b", re.I)  # audio for the blind, where a narrator fills the pauses
RATE = 5       # sound is measured this many times a second


def subtitles(video):
    return [t for t in video.tracks if t.kind == SUBTITLE]


def lines_in(track):
    """About how many lines a track has, judging by the index. None: unknown."""
    return len(track.cues) // (2 if track.codec == "S_HDMV/PGS" else 1) or None  # pictures: once to show, once to clear


def list_tracks(path):
    """Subtitle tracks of a video, as dicts. nth counts the subtitle tracks only, from 0."""
    if path.lower().endswith(".mkv"):
        try:
            with Mkv(path) as video:
                return [{"nth": n, "codec": CODECS.get(t.codec, t.codec), "language": t.language, "title": t.name,
                         "forced": is_forced(t.name, t.forced), "sdh": t.hearing_impaired or bool(SDH.search(t.name)),
                         "lines": lines_in(t), "complete": t.complete} for n, t in enumerate(subtitles(video))]
        except NotIndexed:
            pass
    return probe(path)


def probe(path):
    """The same through ffprobe, for other file types."""
    result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "s", "-of", "json", "-show_entries",
                             "stream=index,codec_name:stream_tags=language,title:stream_disposition=forced,hearing_impaired",
                             "file:" + path], capture_output=True, timeout=300)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace").strip()[-200:] or "the video could not be read")
    tracks = []
    for n, s in enumerate(json.loads(result.stdout).get("streams", [])):
        tags = {k.lower(): v for k, v in s.get("tags", {}).items()}
        flags, title = s.get("disposition", {}), tags.get("title", "")
        tracks.append({"nth": n, "codec": s.get("codec_name", ""), "language": tags.get("language", ""),
                       "title": title, "forced": is_forced(title, flags.get("forced")),
                       "sdh": bool(flags.get("hearing_impaired")) or bool(SDH.search(title)), "lines": None, "complete": False})
    return tracks


def lines_by_index(video, track):
    """Every line of one track: (start, end, text), with text None for picture subtitles."""
    if track.codec == "S_HDMV/PGS":
        found = PictureLines()
        for when, _, data in video.blocks(track, head=512):
            found.add(when, track.unpack(data, 64))
        return found.finish()
    lines = []
    for when, length, data in video.blocks(track):
        words = track.unpack(data).decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
        if track.codec in ("S_TEXT/ASS", "S_TEXT/SSA"):
            words = words.split(",", 8)[-1].replace("\\N", "\n")
        if length is None:
            raise NotIndexed("lines without an end time")
        words = "\n".join(part.strip() for part in words.strip().split("\n") if part.strip())
        lines.append((when, when + length, words))
    return sorted(lines, key=lambda line: line[0])


def spoken(lines):
    """Without lines that only describe a sound or give song words: translations usually skip those."""
    def words(text):
        text = re.sub(r"<[^>]*>|\{[^}]*\}", "", text)
        return re.sub(r"[\[(（][^\])）]*[\])）]|[♪♫].*?([♪♫]|$)|[-–#\s]", "", text, flags=re.S)
    said = [line for line in lines if line[2] is None or words(line[2])]
    return said if len(said) >= FEWEST else lines


def rank(title, language, is_picture, lines):
    """Lower is better: English first, then text over pictures, then without sound descriptions."""
    return (classify(language, title) != "en", is_picture, bool(SDH.search(title)), -lines)


def full_tracks(video):
    """The tracks that a download can be compared with, best first."""
    usable = []
    for t in subtitles(video):
        count = lines_in(t) or 0
        if t.codec not in CODECS or t.codec == "S_TEXT/WEBVTT" or count < FEWEST or COMMENTARY.search(t.name) or (
                is_forced(t.name, t.forced) and count < 200):
            continue
        usable.append((t, count))
    biggest = max((count for _, count in usable), default=0)
    usable = [(t, c) for t, c in usable if c * 2 >= biggest]
    usable.sort(key=lambda tc: rank(tc[0].name, tc[0].language, tc[0].codec == "S_HDMV/PGS", tc[1]))
    return [t for t, _ in usable]


def from_index(path):
    with Mkv(path) as video:
        for track in full_tracks(video):
            try:
                lines = lines_by_index(video, track)
            except NotIndexed:
                continue
            if len(lines) >= FEWEST:
                lines = spoken(lines)
                return described(lines, name(track.language, track.name), track.codec != "S_HDMV/PGS", video.duration)
    return None


def name(language, title):
    return "English" if classify(language, title) == "en" else f"built-in subtitle ({language or 'no label'})"


def described(lines, source, words, length):
    found = {"kind": "lines", "source": source, "length": length, "words": words, "lines": [[round(a, 3), round(b, 3)] for a, b, _ in lines]}
    return {**found, "texts": [text for _, _, text in lines]} if words else found


def pictures(path, starts):
    """[(start, PNG)] of lines in a picture track, by the start times that from_index() gave for them."""
    with Mkv(path) as video:
        for track in full_tracks(video):
            cues = collections.defaultdict(list)
            for cue in track.cues:
                cues[round(cue[0] * video.scale / 1e9, 3)].append(cue)
            if track.codec == "S_HDMV/PGS" and all(start in cues for start in starts):
                # one line may end at the moment that the next one starts, so there can be two blocks with the same time
                return [(start, picture([track.unpack(data) for _, _, data in video.blocks(track, cues=cues[start])])) for start in starts]
    return []


def places(total, count, turn):
    """Which lines to look at: spread over the whole track, and other ones for every turn."""
    shift = (0.5, 0.2, 0.8, 0.35, 0.65, 0.05)[turn] if 0 <= turn < 6 else (0.5 + turn * 0.618034) % 1
    return [min(total - 1, int(total * (i + shift) / count)) for i in range(count)] if total else []


def glimpses(path, nth, count=SAMPLES, turn=0):
    """Pictures from one picture-subtitle track, spread over the video, to see what language it is."""
    found = []
    with Mkv(path) as video:
        track = subtitles(video)[nth]
        for place in places(len(track.cues), count, turn):
            for cue in track.cues[place:][:6]:
                image = picture([track.unpack(data) for _, _, data in video.blocks(track, cues=[cue])])
                if image:
                    found.append({"at": round(cue[0] * video.scale / 1e9, 2), "png": base64.b64encode(image).decode()})
                    break
    return found


def excerpt(path, nth, count=SAMPLES, turn=0):
    """[(start, text)] from one text track, spread over the video."""
    with Mkv(path) as video:
        track = subtitles(video)[nth]
        cues = [track.cues[place] for place in dict.fromkeys(places(len(track.cues), count, turn))]
        return [(round(when, 2), plain(track, data)) for when, _, data in video.blocks(track, cues=cues)]


def plain(track, data):
    words = track.unpack(data).decode("utf-8", "replace").split(",", 8 if "ASS" in track.codec or "SSA" in track.codec else 0)[-1]
    return PLAIN.sub("", words.replace("\\N", "\n")).strip()


class Pictures:
    """One picture track, by what it shows at a moment."""
    def __init__(self, video, track):
        self.video, self.track, self.cues = video, track, collections.defaultdict(list)
        for cue in track.cues:
            self.cues[round(cue[0] * video.scale / 1e9, 3)].append(cue)  # one line may end at the moment that the next one starts
        self.times = sorted(self.cues)

    def last(self, at):
        """When what is on screen at this moment appeared."""
        i = bisect.bisect(self.times, at)
        return self.times[i - 1] if i else None

    def changes(self, at, within=0.3):
        i = bisect.bisect(self.times, at)
        return any(abs(when - at) <= within for when in self.times[max(0, i - 1):i + 1])

    def draw(self, when):
        """The PNG of what appears then, or None if the screen is only cleared."""
        return None if when is None else picture([self.track.unpack(data) for _, _, data in self.video.blocks(self.track, cues=self.cues[when])])


def in_step(tracks):
    """All moments at which to compare picture tracks: [when each one's line appeared], spread over the video.

    First those where all of them show a line for just as long, because then they translate the same words.
    """
    first, groups = tracks[0], ([], [])
    for i, at in enumerate(first.times[:-1]):
        end = first.times[i + 1]
        same = all(other.changes(at) and other.changes(end) for other in tracks[1:])
        groups[not same].append([at] + [other.last(min(at + 0.5, (at + end) / 2)) for other in tracks[1:]])
    order = []
    for group in groups:
        total = len(group)
        step = next(n for n in range(max(1, int(total * 0.618)), total + 2) if math.gcd(n, total) == 1) if total else 1
        order += [group[k * step % total] for k in range(total)]
    return order


def side_by_side(path, nths, start=0, english=None, count=10, patience=8):
    """The next few moments, counted from start, at which picture tracks don't show the same.

    english: the lines of an English file next to the video. next is where to go on, or None at the end.
    """
    found = []
    with Mkv(path) as video:
        every = subtitles(video)
        tracks = [Pictures(video, every[nth]) for nth in nths]
        order = in_step(tracks)
        built_in = None if english else next((t for t in full_tracks(video) if classify(t.language, t.name) == "en"), None)
        screen = Pictures(video, built_in) if built_in else None
        at, began = min(max(0, start), len(order)), time.monotonic()
        while at < len(order) and len(found) < count and time.monotonic() - began < (patience if found else 4 * patience):
            whens = order[at]
            at += 1
            shown = [tracks[0].draw(whens[0])]
            if not shown[0]:
                continue
            shown += [track.draw(when) for track, when in zip(tracks[1:], whens[1:])]
            if not any(shown[1:]) or all(one == shown[0] for one in shown):
                continue
            words, image = "", None
            if english:
                near = [line for line in english if line[0] - 1 <= whens[0] <= line[1]]
                words = PLAIN.sub("", min(near, key=lambda line: abs(line[0] - whens[0]))[2] or "") if near else ""
            elif screen and screen.last(whens[0] + 0.5) is not None:
                when = screen.last(whens[0] + 0.5)
                if screen.track.codec == "S_HDMV/PGS":
                    image = screen.draw(when)
                else:
                    words = next((plain(screen.track, data) for began_at, length, data in video.blocks(screen.track, cues=screen.cues[when])
                                  if length is None or began_at + length > whens[0]), "")
            found.append({"at": round(whens[0], 2), "english": words, "english_png": image and base64.b64encode(image).decode(),
                          "lines": [one and base64.b64encode(one).decode() for one in shown]})
        return {"moments": sorted(found, key=lambda one: one["at"]), "next": at if at < len(order) else None, "done": 100 * at // len(order) if order else 100}


def from_file(path):
    """An English file next to the video, which was saved from the video earlier."""
    with open(path, "rb") as f:
        lines = parse(f.read(), path.rsplit(".", 1)[-1].lower())
    return from_lines(lines, "English", True) if len(lines) >= FEWEST else None


def from_lines(lines, source, words):
    lines = spoken(lines)
    return described(lines, source, words, lines[-1][1])


def from_ffmpeg(path, run):
    """For videos without a usable index: let ffmpeg read the one best subtitle track."""
    usable = [t for t in probe(path) if not t["forced"] and not COMMENTARY.search(t["title"])
              and (t["codec"] in TEXT or t["codec"] == PICTURE)]
    usable.sort(key=lambda t: rank(t["title"], t["language"], t["codec"] == PICTURE, 0))
    for track in usable[:2]:
        kind = "sup" if track["codec"] == PICTURE else "srt"
        raw = run(["-i", "file:" + path, "-map", f"0:s:{track['nth']}", *(["-c", "copy"] if kind == "sup" else []), "-f", kind, "-"])
        lines = parse(raw, kind)
        if len(lines) >= FEWEST:
            return from_lines(lines, name(track["language"], track["title"]), kind != "sup")
    return None


def audio_track(path):
    """(number, channels) of the audio track to listen to: English if there is one, otherwise the first. Channels are 0 without sound."""
    result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-of", "json", "-show_entries",
                             "stream=channels:stream_tags=language,title:stream_disposition=comment,visual_impaired",
                             "file:" + path], capture_output=True, timeout=300)
    found = []
    for n, s in enumerate(json.loads(result.stdout or b"{}").get("streams", [])):
        tags, flags = {k.lower(): v for k, v in s.get("tags", {}).items()}, s.get("disposition", {})
        title = tags.get("title", "")
        talked_over = bool(flags.get("comment") or flags.get("visual_impaired") or COMMENTARY.search(title) or DESCRIBED.search(title))
        channels = int(s.get("channels") or 0)
        found.append((not channels, talked_over, classify(tags.get("language", ""), title) != "en", n, channels))
    return min(found)[3:] if found else (0, 0)


def loudness(path, run, start=0, length=0):
    """How loud the voices are and how loud everything is, fifty times a second. start and length: only that piece, in seconds.

    Some formats have more than a thousand tiny blocks a second, so they are joined first, which takes less work and changes nothing."""
    import numpy
    nth, channels = audio_track(path)
    if not channels:
        raise RuntimeError("the video has no sound to compare with")
    centre = "pan=mono|c0=FC" if channels >= 6 else "aformat=channel_layouts=mono"  # surround sound keeps speech in the centre
    raw = run([*(["-ss", f"{start:.3f}", "-t", f"{length:.3f}"] if length else []), "-i", "file:" + path, "-map", f"0:a:{nth}", "-af", f"asetnsamples=1024:p=0,asplit[a][b];[a]{centre},highpass=f=300,lowpass=f=3400[voice];[b]aformat=channel_layouts=mono[all];"
               "[voice][all]amerge=inputs=2,aresample=8000:async=1:first_pts=0", "-ac", "2", "-f", "mulaw", "-"])  # one byte for each, as a long film is a lot at once
    step, small = 8000 // RATE, 8000 // FINE_RATE
    count = len(raw) // (2 * step)
    if not count:
        raise RuntimeError("the sound of the video could not be read")
    sound, table, power = numpy.frombuffer(raw, "uint8", count=2 * count * step).reshape(-1, 2), mulaw() ** 2, []
    for first in range(0, count, 2000):  # a few minutes at a time
        power.append(table[sound[first * step:(first + 2000) * step]].reshape(-1, small, 2).mean(axis=1))
    return numpy.concatenate(power)


def from_sound(path, run):
    """How loud the voices are: each fifth of a second louder than its surroundings or not, and the level fifty times a second. Also when nothing sounds at all."""
    import numpy
    power = loudness(path, run)
    level = 10 * numpy.log10(power[:, 0].reshape(-1, 5, 2).mean(axis=2).max(axis=1) + 1)  # the loudest of five pieces
    return {"kind": "sound", "source": "the sound", "length": len(level) / RATE,
            "loud": base64.b64encode(numpy.packbits(louder(level))).decode(), "count": len(level),
            "voice": pack(numpy.log10(power[:, 0] + 30)), "quiet": silent(power[:, 1])}


def mulaw():
    """The sound pressure for each of the 256 values of a byte."""
    import numpy
    byte = 255 - numpy.arange(256)
    return (((byte & 15) * 8 + 132 << (byte >> 4 & 7)) - 132).astype("float32")


def silent(power, least=0.35):
    """[(start, end)] of the moments without any sound, as there are at the breaks for adverts."""
    import numpy
    edges = numpy.flatnonzero(numpy.diff(numpy.concatenate([[0], (power < 7).astype(int), [0]]))).reshape(-1, 2)
    return [[float(a) / FINE_RATE, float(b) / FINE_RATE] for a, b in edges if b - a >= least * FINE_RATE]


def louder(level):
    import numpy
    wide = 15 * RATE
    total = numpy.concatenate([[0], numpy.cumsum(level, dtype="float64")])
    spots = numpy.arange(len(level))
    low, high = numpy.maximum(0, spots - wide), numpy.minimum(len(level), spots + wide)
    return level > (total[high] - total[low]) / (high - low) + 3


def moved(found, change):
    """The same lines at other times. change: {speed, shift, jumps}"""
    change = Change(change)
    return {**found, "source": found["source"] + ", moved to match the voices", "lines": [[round(change(a), 3), round(change.end(b), 3)] for a, b in found["lines"]]}


def trusted(found, path, run):
    """Whether the subtitle inside a video is in step with its voices, by a few short pieces: True, False or None if they don't tell.

    One piece near the start, one in the middle and one near the end, where many lines start. If one isn't clear or seems off, another one near it."""
    import numpy
    told = []
    for spots in best_spots(found["lines"]):
        views = []
        for start in spots:
            power = loudness(path, run, start - 4, PIECE + 8)
            off = piece(numpy.log10(power[:, 0] + 30), [(a - start + 4, b - start + 4) for a, b in found["lines"] if start <= a < start + PIECE])
            if off is not None:
                views.append(abs(off) <= OUT)
                if views[-1]:
                    break
        if views:
            told.append(any(views))
    return None if not told else all(told)


def heard(found, path, run):
    """(lines that are in step with the voices, and the voices, what had to be changed for that or None). A subtitle inside a video can be out of step with it.

    The lines of a picture subtitle are shown by their own times, so there the sound itself takes their place."""
    sound = from_sound(path, run)
    change = correction(sound, [(a, b) for a, b in found["lines"]])
    if change and not found["words"]:
        return sound, change
    return {**(moved(found, change) if change else found), "voice": sound["voice"], "quiet": sound["quiet"]}, change


def reference(path, run, english=None):
    """run(arguments) must run ffmpeg and return its output, or is None if the video must not be read in full; then there may be no answer.

    english: a file saved from this video earlier, if any.
    """
    if path.lower().endswith(".mkv"):
        try:
            found = from_index(path)
            if found:
                return found
        except NotIndexed:
            pass
    return (english and from_file(english)) or (run and (from_ffmpeg(path, run) or from_sound(path, run)))
