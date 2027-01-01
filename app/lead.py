"""How long before the voice the lines of a subtitle appear, and what that means for its timing.

On Blu-rays the lines appear 0 to 0.22 s before somebody starts talking. So a subtitle in that range is right and stays exactly as it is,
and any other is moved as a whole. Only lines after a silence are used, because nothing else tells when a line should start: averaged over
many of them, the voices begin at one clear moment, while music and noise cancel out.

A few short pieces of the sound are enough for that. Whether the breaks for adverts are the same, as they may not be in a series, shows the
subtitle inside the video: it is made for exactly this version, even if all of it is a little early. Only if that leaves a doubt, or the pieces
don't agree with each other, all of the sound is listened to. Another frame rate is corrected, other breaks are for the user to decide.
"""
import numpy

from reference import from_sound, loudness
from timing import compare_lines
from voices import RATE, Change, after_pause, fit, unpack

EARLIEST, LATEST = 0.25, 0.0  # seconds before the voice between which a line should appear
SPARE = 0.05       # as much as the measurement may be off
MIDDLE = 0.15      # where a subtitle goes that has to be moved
SILENCE = 2        # seconds without a line before one that counts
PIECES, LONG = 10, 120
AROUND = 2         # seconds that are looked at before and after the start of a line
FEWEST = 20        # lines that are needed to say anything
EXACT = 0.06       # how far the result may vary when other lines are picked
CLEAR = 0.5        # how clearly the voices of each piece have to begin at the same moment as in the others. Right ones reach 0.6 to 3, others mostly 0.3
GROUP = 12         # lines that are compared together with the subtitle inside the video
DRIFT = 1.0        # seconds from start to end that count as another speed. Real ones are 7 s or more in a film; less is only how two translators work
SLOW = 0.375       # seconds by which a subtitle for a film may run ahead or behind until the end before another one is preferred. Good ones stay below 0.32
SAME = 0.25        # parts whose difference is smaller than this are one


def edged(change, length):
    """Whether the user has to decide about a change: other breaks for adverts, or a drift that isn't one of the usual frame rates."""
    return bool(change.get("jumps")) or not change.get("speed_name") and abs(change.get("speed", 1) - 1) * length >= DRIFT


def words(change):
    """What was done to the times of a subtitle. Empty if nothing was."""
    speed, shift, jumps = change.get("speed", 1), change.get("shift", 0), change.get("jumps")
    if jumps:
        return f"{len(jumps)} break{'' if len(jumps) == 1 else 's'} adjusted"
    if abs(speed - 1) > 1e-5:
        return "speed adjusted"
    return f"moved {abs(shift):.{1 if abs(shift) >= 0.095 else 2}f} s {'earlier' if shift < 0 else 'later'}" if abs(shift) >= 0.005 else ""


def tuned(change, shifts):
    """The same change with what the user chose for each part."""
    if len(shifts) != 1 + len(change["jumps"]) or not all(abs(shift) <= 600 for shift in shifts):
        raise ValueError("another number of parts")
    return {**change, "shift": shifts[0], "jumps": [[at, shift] for (at, _), shift in zip(change["jumps"], shifts[1:])]}


def firsts(lines):
    """The starts of the lines that come after a silence."""
    found, end = [], -99
    for start, stop, *_ in sorted((line[0], line[1]) for line in lines):
        if start - end >= SILENCE:
            found.append(start)
        end = max(end, stop)
    return numpy.array(found)


def spots(starts):
    """Where to listen: in each tenth of the video the piece in which most of these lines start."""
    edges, found = numpy.linspace(max(60, starts[0]), starts[-1], PIECES + 1), []
    for low, high in zip(edges, edges[1:]):
        here = starts[(starts >= low) & (starts < high)]
        if len(here):
            found.append(float(max(here, key=lambda at: ((starts >= at) & (starts < at + LONG - 5)).sum())) - AROUND - 0.5)
    return found


def around(voice, starts, begin=0):
    """[(start, how loud the voices are around it)]"""
    reach, found = AROUND * RATE, []
    for start in starts:
        at = int(round((start - begin) * RATE))
        if reach <= at <= len(voice) - reach:
            found.append((float(start), voice[at - reach:at + reach]))
    return found


def steps(rows):
    """(moments around the start of a line, how clearly the voices begin at each)"""
    wide, total = 12, numpy.concatenate([[0], numpy.cumsum(numpy.mean(rows, 0))])
    at = numpy.arange(2 * wide, 2 * AROUND * RATE - 2 * wide)
    return at / RATE - AROUND, (total[at + 2 * wide] - 2 * total[at] + total[at - 2 * wide]) / (2 * wide)


def rise(rows):
    """Seconds until the voices begin."""
    at, step = steps(rows)
    return float(at[int(step.argmax())])


def told(found, least=FEWEST):
    """How long before the voices these lines appear, or None if they don't tell."""
    if len(found) < least:
        return None
    rows, chance = numpy.array([row for _, row in found]), numpy.random.default_rng(1)
    if numpy.std([rise(rows[chance.integers(0, len(rows), len(rows))]) for _ in range(100)]) > EXACT:
        return None
    return rise(rows)


def agree(pieces, lead):
    """Whether every piece says the same by itself. If one doesn't, the breaks for adverts may differ, even if that is only near the end."""
    for piece in pieces:
        if len(piece) >= 4:
            at, step = steps([row for _, row in piece])
            if step[abs(at - lead) <= 0.2].max() < max(CLEAR, 0.95 * step.max()):
                return False
    return True


def begin_together(theirs, ours, shifts):
    """How many of our lines start with one of theirs, for each of these shifts."""
    times = ours + shifts[:, None]
    after = numpy.clip(numpy.searchsorted(theirs, times), 1, len(theirs) - 1)
    return numpy.clip(1 - numpy.minimum(abs(theirs[after] - times), abs(theirs[after - 1] - times)) / 0.2, 0, 1).sum(1)


def confirmed(inside, lines, change):
    """Whether the subtitle inside the video goes better with these breaks than without any. A few lines in a noisy part can seem to be anywhere by the voices alone."""
    theirs, starts, shifts, moved = after_pause(inside["lines"]), after_pause(lines), numpy.arange(-3, 3.01, 0.05), Change(change)
    parted = begin_together(theirs, numpy.array([moved(at) for at in starts]), shifts).max()
    return parted >= max(begin_together(theirs, starts + shift, shifts).max() for shift in (change["shift"], *(shift for _, shift in change["jumps"]))) + 1


def drifts(inside, lines):
    """By how many seconds a subtitle slowly leaves the one inside the video until the end, as one from another edition of a disc does. 0 if that is too little to matter, or can't be told."""
    theirs, ours, shifts = after_pause(inside["lines"]), after_pause(lines), numpy.arange(-3, 3.01, 0.05)
    if len(theirs) < 2 or len(ours) < 6 * GROUP:
        return 0.0
    off = []
    for some in numpy.array_split(ours, 6):
        near = begin_together(theirs, some, shifts)
        if near.max() < 0.2 * len(some):
            return 0.0
        off.append(float(shifts[near.argmax()]))
    far = (off[4] + off[5] - off[0] - off[1]) / 2
    return round(far, 1) if abs(far) >= SLOW else 0.0


def same_breaks(inside, lines):
    """Whether a subtitle has its breaks for adverts where the one inside the video has them. inside: what reference.reference() returned.

    First roughly, then by groups of lines after a pause: do they start with those inside at the same shift as all the others?"""
    found = compare_lines(inside, lines)
    if found["verdict"] != "fits" or found["uneven"] or any(part["state"] == "shift" for part in found["parts"]):
        return False
    theirs, ours = after_pause(inside["lines"]), after_pause(lines) * found["speed"] + found["shift"]
    if len(theirs) < 2 or len(ours) < GROUP:
        return False
    shifts = numpy.arange(-12, 12.01, 0.05)
    for start in [*range(0, len(ours) - GROUP, GROUP), len(ours) - GROUP]:
        near = begin_together(theirs, ours[start:start + GROUP], shifts)
        if near.max() - near[abs(shifts) <= 0.3].max() >= 0.15 * GROUP and abs(shifts[near.argmax()]) > 0.35:
            return False
    return True


def fine(lead):
    return LATEST - SPARE <= lead <= EARLIEST + SPARE


def simple(lead):
    """What to do with a subtitle that is off by the same everywhere."""
    lead = round(lead, 2)
    shift = 0.0 if fine(lead) else round(lead - MIDDLE, 2)
    return {"state": "off" if shift else "ok", "lead": lead, "change": {"speed": 1.0, "shift": shift, "jumps": []}}


def judge(path, lines, run, rough=0.0, run_all=None, series=False, inside=None):
    """What the voices say about the timing of a subtitle. run and run_all: see reference.reference(), for the pieces and for all of the sound.

    rough: seconds by which it has to be moved to come near the voices, if that is known.
    series: it may have breaks for adverts. inside(): the subtitle inside the video, which shows them, or None. Without one, all of the sound has to.
    state: ok, off (move all of it by change), speed (made for another frame rate, change corrects that), breaks (change has what each part needs), unsure.
    """
    lines = sorted((line for line in lines if line[1] > line[0]), key=lambda line: line[0])
    starts, known = firsts(lines) + rough, inside() if series and inside else None
    told_same = bool(known and known["kind"] == "lines" and same_breaks(known, lines))
    if len(starts) >= FEWEST and (told_same or not series):
        found, pieces, more = [], [], after_pause(lines, 0.7) + rough  # one piece has few lines after a silence, so shorter pauses count there
        for begin in spots(starts):
            voice = numpy.log10(loudness(path, run, max(0, begin), LONG)[:, 0] + 30)
            found += around(voice, starts[(starts >= begin) & (starts < begin + LONG)], max(0, begin))
            pieces.append(around(voice, more[(more >= begin) & (more < begin + LONG)], max(0, begin)))
        lead = told(found)
        if lead is not None and agree(pieces, lead):
            return simple(rough + lead)
    sound = from_sound(path, run_all or run)
    found = whole(sound, lines)
    if found["state"] == "breaks" and (told_same or not series):  # a film has no breaks for adverts, so they are rather a mistake
        known = known or inside and inside()  # for a film only now, as reading it takes a while
        if known and known["kind"] == "lines" and not confirmed(known, lines, found["change"]):
            lead = told(around(unpack(sound["voice"]), firsts(lines)))
            found = {"state": "unsure"} if lead is None else simple(lead)
    return found


def loose(found):
    """For lines that somebody set without much care: right on average, and no part of the video is anywhere else. Then there is nothing to correct."""
    lead, count = told(found), min(10, len(found) // 12)
    parts = [rise([row for _, row in found[len(found) * n // count:len(found) * (n + 1) // count]]) for n in range(count)] if count >= 5 else []
    return simple(lead) if parts and lead is not None and fine(lead) and all(abs(part - lead) <= 0.5 for part in parts) else {"state": "unsure"}


def whole(sound, lines):
    """The same by all of the sound, which also shows another speed and other breaks."""
    lines = sorted((line for line in lines if line[1] > line[0]), key=lambda line: line[0])
    found, voice, starts = fit(sound, lines), unpack(sound["voice"]), firsts(lines)
    if not found:
        return loose(around(voice, starts))
    change = Change(found)
    every = around(voice, [change(at) for at in starts])
    lead = told(every)
    if lead is None:
        return {"state": "unsure"}
    edges, parts = [float("-inf"), *(at for at, _ in found["jumps"]), float("inf")], []
    for (low, high), shift in zip(zip(edges, edges[1:]), [found["shift"], *(shift for _, shift in found["jumps"])]):
        own = told(around(voice, [change(at) for at in starts if low - 0.0005 <= at < high - 0.0005]))
        shift += own if own is not None and abs(own - lead) <= 0.3 else lead
        if not parts or abs(shift - parts[-1][1]) > SAME:
            parts.append((low, shift))
    if abs(found["speed"] - 1) * lines[-1][1] < DRIFT and len(parts) == 1:
        return simple(found["shift"] + lead)
    drifts = abs(found["speed"] - 1) > 1e-6
    parts = [(at, 0.0 if fine(shift) and not drifts else round(shift - MIDDLE, 2)) for at, shift in parts]  # a part that is right stays as it is
    change = {"speed": found["speed"], "shift": parts[0][1], "jumps": [[at, shift] for at, shift in parts[1:]]}
    return {"state": "breaks" if len(parts) > 1 else "speed", "lead": round(lead, 2), "change": change, "ends": [round(Change(change)(at) - at, 1) for at in (lines[0][0], lines[-1][0])]}
