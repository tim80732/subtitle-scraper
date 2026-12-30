"""Sound and subtitle tracks that nobody here uses: names them, suggests which can go, and writes a video without them.

Which sound may go is decided by its language alone, never by its format. The picture and every track that stays are compared
with the original before that is replaced, so a video is changed completely or not at all.
"""
import json
import os
import re
import subprocess

from mkv import SUBTITLE, Mkv
from tracks import COMMENTARY, SDH, classify, is_forced

SOUND, PICTURE = 2, 1
CODES = """en eng English|zh chi zho cmn yue Chinese|ja jpn Japanese|ko kor Korean|fr fre fra French|de ger deu German|es spa Spanish|it ita Italian|pt por Portuguese|
ru rus Russian|uk ukr Ukrainian|pl pol Polish|cs cze ces Czech|sk slo slk Slovak|hu hun Hungarian|ro rum ron Romanian|bg bul Bulgarian|el gre ell Greek|tr tur Turkish|
ar ara Arabic|he heb Hebrew|fa per fas Persian|hi hin Hindi|ta tam Tamil|te tel Telugu|ml mal Malayalam|kn kan Kannada|mr mar Marathi|bn ben Bengali|pa pan Punjabi|
gu guj Gujarati|ur urd Urdu|th tha Thai|vi vie Vietnamese|id ind Indonesian|ms may msa Malay|tl fil tgl Tagalog|km khm Khmer|lo lao Lao|my bur mya Burmese|mn mon Mongolian|
nl dut nld Dutch|sv swe Swedish|da dan Danish|no nor nb nob nn nno Norwegian|fi fin Finnish|is ice isl Icelandic|et est Estonian|lv lav Latvian|lt lit Lithuanian|
sl slv Slovenian|hr hrv Croatian|sr srp Serbian|bs bos Bosnian|mk mac mkd Macedonian|sq alb sqi Albanian|ca cat Catalan|eu baq eus Basque|gl glg Galician|cy wel cym Welsh|
ga gle Irish|af afr Afrikaans|sw swa Swahili|zu zul Zulu|xh xho Xhosa|ka geo kat Georgian|hy arm hye Armenian|az aze Azerbaijani|kk kaz Kazakh|uz uzb Uzbek|la lat Latin|
ne nep Nepali|si sin Sinhala|bo tib bod Tibetan|rm roh Romansh|lb ltz Luxembourgish|yi yid Yiddish"""
KNOWN = {code: (codes[0], name) for *codes, name in (entry.split() for entry in CODES.split("|")) for code in codes}
BY_NAME = {name.lower(): code for code, name in KNOWN.values()} | {"flemish": "nl", "mandarin": "zh", "cantonese": "zh", "farsi": "fa", "filipino": "tl"}
PLACES = {"es-419": "Latin America", "es-mx": "Latin America", "es-es": "Spain", "pt-br": "Brazil", "pt-pt": "Portugal", "fr-ca": "Canada", "fr-fr": "France"}
IN_TITLE = (("es", r"latin|mexic|am[eé]rica", "Latin America"), ("es", r"spain|castil|españa|european", "Spain"), ("pt", r"brazil|brasil", "Brazil"), ("pt", r"portugal|european|iberian", "Portugal"),
            ("fr", r"canad|qu[eé]b|vfq", "Canada"), ("fr", r"france|parisian|vff|european", "France"))
FORMATS = {"A_TRUEHD": "TrueHD", "A_MLP": "MLP", "A_DTS": "DTS", "A_EAC3": "DD+", "A_AC3": "DD", "A_AAC": "AAC", "A_FLAC": "FLAC", "A_OPUS": "Opus", "A_VORBIS": "Vorbis", "A_PCM": "PCM",
           "A_MPEG/L3": "MP3", "A_MPEG/L2": "MP2", "A_ALAC": "ALAC"}
DESCRIBED = re.compile(r"descri|\bad\b", re.I)
INSIDE = {"zh": ("zh-Hant-TW", "Chinese (Traditional)"), "en": ("en", "")}  # label and title of a subtitle file that is put into a video


def base(code):
    """The language of a code without its region: en for eng and en-US. Empty if a label doesn't say one."""
    return KNOWN.get((code or "").lower().replace("_", "-").split("-")[0], ("", ""))[0]


def by_name(name):
    """The same for a name as Sonarr and Radarr give it, such as Portuguese (Brazil)."""
    return BY_NAME.get(re.sub(r"\s*\(.*", "", name or "").strip().lower(), "")


def region(code, language, title):
    place = PLACES.get((code or "").lower())
    return place or next((name for of, sign, name in IN_TITLE if of == language and re.search(sign, title, re.I)), "")


def sound_format(track):
    """Such as TrueHD Atmos 7.1, by what the file says about a track."""
    name = next((name for codec, name in FORMATS.items() if track.codec.startswith(codec)), track.codec.replace("A_", ""))
    if name == "DTS":
        more = re.search(r"DTS[-: ]?X|DTS[- ]?HD(?:[- ]?(?:MA|Master|HRA?|High))?|\bMA\b", track.name, re.I)
        name = "DTS:X" if more and re.search("X", more[0], re.I) else "DTS-HD MA" if more and re.search("M", more[0], re.I) else "DTS-HD" if more else "DTS"
    if re.search("atmos", track.name, re.I):
        name += " Atmos"
    return f"{name} { {1: '1.0', 2: '2.0', 3: '3.0', 6: '5.1', 7: '6.1', 8: '7.1'}.get(track.channels, f'{track.channels} ch') }"


def read(path):
    """All tracks of an .mkv: [{number, kind, language, label, ...}] in the order of the file. Only its first part is read."""
    found, nth = [], 0
    with Mkv(path, brief=True) as video:
        for track in video.tracks:
            # Matroska takes a missing label for English, but a file without one was just not labelled
            given = track.label["ietf"] or track.label["language"] or ""
            one = {"number": track.number, "labelled": bool(given), "kind": {SOUND: "sound", SUBTITLE: "subtitle", PICTURE: "picture"}.get(track.kind, "")}
            language = base(given)
            if track.kind == SOUND:
                more = " · ".join(filter(None, (sound_format(track), "Commentary" if track.commentary or COMMENTARY.search(track.name) else "Described" if DESCRIBED.search(track.name) else "")))
                one.update(language=language, name=KNOWN[language][1] if language else "No label", more=more, default=track.default, original=track.original)
            elif track.kind == SUBTITLE:
                kind, forced, sdh = classify(track.language, track.name) if given else "", is_forced(track.name, track.forced), track.hearing_impaired or bool(SDH.search(track.name))
                place = region(given, language, track.name)
                name = {"zh": "Chinese (Traditional)", "simplified": "Chinese (Simplified)", "cantonese": "Cantonese", "check": "Chinese, not clear which"}.get(kind) or (
                    KNOWN[language][1] + (f" ({place})" if place else "") if language else "No label")
                one.update(nth=nth, language=language, chinese=kind if kind in ("zh", "simplified", "cantonese", "check") else "", forced=forced, sdh=sdh,
                           name=name, more="forced" if forced else "SDH" if sdh else "commentary" if COMMENTARY.search(track.name) else "")
                nth += 1
            found.append(one)
    return found


def key(track):
    """What a track is called on the page. Tracks with the same name are handled together, also those of other episodes."""
    if track["kind"] not in ("sound", "subtitle"):
        return ""
    return f"{track['kind']}: {track['name']}" + (f" · {track['more']}" if track["kind"] == "sound" else f" ({track['more']})" if track["more"] else "")


def learned(tracks, known):
    """The same tracks, where the app knows by the words which Chinese one without a clear label is."""
    names = {"traditional": ("zh", "Chinese (Traditional)"), "simplified": ("simplified", "Chinese (Simplified)"), "cantonese": ("cantonese", "Cantonese")}
    return [{**one, **dict(zip(("chinese", "name"), names[known.get(str(one["nth"]))]))} if one.get("chinese") == "check" and known.get(str(one["nth"])) in names else one for one in tracks]


def stays(tracks, original):
    """The sound that can't be removed: all of it in the original language, or, if that isn't known or not there, the only one there is."""
    sounds = [one for one in tracks if one["kind"] == "sound"]
    ours = [one["number"] for one in sounds if original and one["language"] == original or one["original"]]
    return set(ours) if ours or len(sounds) != 1 else {sounds[0]["number"]}


def suggested(tracks, original, lines=()):
    """The numbers of the tracks that can go: sound that is neither original nor English, and subtitles that are neither English nor Traditional Chinese.

    original: the language it was made in, or empty if nobody knows, and then no sound is suggested. lines: how many lines each subtitle has, if known.
    """
    found = set()
    sounds = [one for one in tracks if one["kind"] == "sound"]
    if original and any(one["language"] == original for one in sounds):
        found |= {one["number"] for one in sounds if one["language"] not in (original, "en", "") and not one["original"]}
    subtitles, count = [one for one in tracks if one["kind"] == "subtitle"], dict(enumerate(lines))
    most = max([count.get(one["nth"]) or 0 for one in subtitles], default=0)
    # a track with a few lines is one for foreign parts whose label doesn't say so
    full = any(one["language"] == "en" and not one["more"] and (not count.get(one["nth"]) or count[one["nth"]] * 4 >= most) for one in subtitles)
    for one in subtitles:
        if one["chinese"]:
            goes = one["chinese"] not in ("zh", "check")
        elif one["language"] == "en":
            goes = one["more"] == "forced" or one["more"] == "SDH" and full
        else:
            goes = bool(one["language"])
        if goes:
            found.add(one["number"])
    return found


def chosen(tracks, names, fixed, english=False):
    """The numbers of the tracks with these names that go from one video. english: whether an English subtitle is put into it."""
    plain = english or "subtitle: English" in names or any(key(one) == "subtitle: English" for one in tracks)
    # an episode without ordinary English keeps the one with sound descriptions, unless no English is wanted at all
    return {one["number"] for one in tracks if key(one) in names and one["number"] not in fixed and (plain or not (one.get("sdh") and one["language"] == "en"))}


def plays_first(tracks):
    """The sound that a player starts with, or None without sound."""
    sounds = [one for one in tracks if one["kind"] == "sound"]
    return next((one for one in sounds if one["default"]), sounds[0] if sounds else None)


def first_after(tracks, gone, original):
    """The number of the sound that has to become the default because the one before it goes, or None."""
    now, left = plays_first(tracks), [one for one in tracks if one["kind"] == "sound" and one["number"] not in gone]
    if not now or now["number"] not in gone or not left:
        return None
    return min(left, key=lambda one: (one["language"] != original, one["language"] != "en", "Commentary" in one["more"] or "Described" in one["more"]))["number"]


def places(path):
    """{number of a track: how mkvmerge counts it}"""
    result = subprocess.run(["mkvmerge", "-J", path], capture_output=True, stdin=subprocess.DEVNULL, timeout=600)
    return {track["properties"]["number"]: track["id"] for track in json.loads(result.stdout)["tracks"]}


def arguments(path, target, tracks, gone, first, added=()):
    """What mkvmerge has to do to write a video without some tracks. added: (language, file) of subtitles that come after the others."""
    ids, found = places(path), ["--output", target]
    for kind, option, none in (("sound", "--audio-tracks", "--no-audio"), ("subtitle", "--subtitle-tracks", "--no-subtitles")):
        left = [str(ids[one["number"]]) for one in tracks if one["kind"] == kind and one["number"] not in gone]
        found += [option, ",".join(left)] if left else [none]
    if first is not None:
        for one in tracks:
            if one["kind"] == "sound" and one["number"] not in gone:
                found += ["--default-track-flag", f"{ids[one['number']]}:{'yes' if one['number'] == first else 'no'}"]
    order = [f"0:{ids[one['number']]}" for one in tracks if one["number"] in ids and one["number"] not in gone] + [f"{n}:0" for n, _ in enumerate(added, 1)]
    found += ["--track-order", ",".join(order), path]
    for language, file in added:  # players shouldn't show it unless somebody picks it
        found += ["--language", f"0:{INSIDE[language][0]}", "--track-name", f"0:{INSIDE[language][1]}", "--default-track-flag", "0:no", *(["--sub-charset", "0:UTF-8"] if file.endswith(".srt") else []), file]
    return found


def hashes(run, path, wanted):
    """The size and a fingerprint of the content of some streams, by their place in the file."""
    text = run(["-i", "file:" + path, *(part for n in wanted for part in ("-map", f"0:{n}")), "-c", "copy", "-copy_unknown", "-f", "streamhash", "-hash", "md5", "-"]).decode()
    return [tuple(part.strip() for part in line.split(",")[1:]) for line in text.split("\n") if line[:1].isdigit()]  # (size, hash)


def same(old, new):
    """Whether these are the same tracks, in the same order. A track without any label may have got one."""
    def about(one, whole):
        return {name: value for name, value in one.items() if name not in ("number", "nth", "default", "labelled") and (whole or name in ("kind", "more", "forced", "sdh"))}
    return len(old) == len(new) and all(about(a, a["labelled"]) == about(b, a["labelled"]) for a, b in zip(old, new))


def words(tracks, gone):
    """The removed tracks in a few words: French, German and 33 more"""
    names = list(dict.fromkeys(key(one).split(": ", 1)[1] for one in tracks if one["number"] in gone))
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def room(folder, size):
    """Whether a second copy fits on the disk while it is written and compared."""
    info = os.statvfs(folder)
    return info.f_bavail * info.f_frsize > size + (1 << 30)
