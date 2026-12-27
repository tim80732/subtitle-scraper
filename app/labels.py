"""Reads and corrects what a subtitle track inside an .mkv says about its own language. Nothing else in the video changes.

The label is a few bytes at the start of the file, so this takes a moment even for a film of 80 GB.
"""
import subprocess

from mkv import SUBTITLE, Mkv, NotIndexed

NAMES = {"traditional": ("Chinese (Traditional)", "zh-Hant"), "simplified": ("Chinese (Simplified)", "zh-Hans"), "cantonese": ("Chinese (Hong Kong)", "zh-HK")}


class Unwritable(Exception):
    """The label couldn't be changed. The text says why."""


def label_for(kind):
    name, ietf = NAMES[kind]
    return {"name": name, "language": "chi", "ietf": ietf}


def words(label):
    """A label in words: its name, or what its language says."""
    return label["name"] or ("Chinese, no name" if (label["language"] or label["ietf"] or "").lower().startswith(("chi", "zh", "zho", "cmn")) else "No name")


def outline(video):
    """Everything about a video that must stay the same, as [(number, …)] for each track."""
    return [(t.number, t.uid, t.kind, t.codec, t.private, t.forced, t.hearing_impaired, t.compression, t.prefix, t.frames, t.cues) for t in video.tracks], video.duration


def current(path):
    """[label of each subtitle track], as it is in the file."""
    with Mkv(path) as video:
        return [t.label for t in video.tracks if t.kind == SUBTITLE]


def write(path, wanted):
    """Give subtitle tracks another label: {nth: {name, language, ietf}}, with None for a part that shouldn't be there. Checks the result."""
    with Mkv(path) as video:
        before, tracks = outline(video), [t for t in video.tracks if t.kind == SUBTITLE]
        others = [t.label for t in video.tracks]
    arguments = []
    for nth, label in sorted(wanted.items()):
        others[[number for number, *_ in before[0]].index(tracks[nth].number)] = label
        arguments += ["--edit", f"track:@{tracks[nth].number}"]
        for name, value in (("name", label["name"]), ("language", label["language"]), ("language-ietf", label["ietf"])):
            # setting the language also sets the newer kind, so that one comes last
            arguments += ["--delete", name] if value is None else ["--set", f"{name}={value}"]
    try:
        result = subprocess.run(["mkvpropedit", path, *arguments], capture_output=True, stdin=subprocess.DEVNULL, timeout=600)
    except subprocess.TimeoutExpired:
        raise Unwritable("changing the label took too long") from None
    if result.returncode:
        text = " ".join(result.stdout.decode(errors="replace").split())
        raise Unwritable("the label couldn't be changed: " + (text[text.find("Error:") + 6:].strip()[:200] if "Error:" in text else text[-200:]))
    try:
        with Mkv(path) as video:
            after, labels = outline(video), [t.label for t in video.tracks]
    except NotIndexed as error:
        raise Unwritable(f"the video can't be read after changing its label ({error})") from None
    if after != before or labels != others:
        raise Unwritable("the video looks different after changing its label")