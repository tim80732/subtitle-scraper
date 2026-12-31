"""Does a downloaded subtitle belong to this version of the video, and how must its times change to fit?

The pattern of speech and silence is like a fingerprint. Sliding one pattern along the other shows the shift;
trying a few speeds shows whether it was made for a faster or slower version. Then every part of the video is
checked on its own, which exposes a different cut: there the shift suddenly jumps.
"""
import base64

import numpy

from voices import OUT, SPEEDS, Change, fit

GRID = 10       # steps per second
FARTHEST = 600  # largest shift considered, in seconds
PAUSE = 2       # seconds of silence after which a new line should start at the same moment in every language


def pattern(lines, size, change=None):
    """1 where a line is on screen, 0 elsewhere."""
    marks = numpy.zeros(size + 1, "float32")
    for start, end, *_ in lines:
        if change:
            start, end = change(start), change(end)
        a, b = round(start * GRID), round(min(end, start + 10) * GRID)
        if b > 0 and a < size:
            marks[max(0, a):max(1, min(size, b))] = 1
    return marks[:size]


def after_pause(lines):
    """{number of a line: seconds of silence before it}, for the lines that start after a pause."""
    found, end = {}, 0
    for i, (start, stop, *_) in enumerate(lines):
        if start - end >= PAUSE:
            found[i] = start - end
        end = max(end, stop)
    return found


def together(reference, lines, change):
    """The share of lines that start with a built-in one once this change is made. Low if somebody else decided when lines start: then a small offset is only an average, and moving all of them helps some and harms others."""
    starts = numpy.array([start for start, *_ in lines]) * change["speed"] + change["shift"]
    said = numpy.sort(numpy.array([line[0] for line in reference["lines"]]))
    after = numpy.clip(numpy.searchsorted(said, starts), 1, len(said) - 1)
    off = numpy.minimum(abs(said[after] - starts), abs(said[after - 1] - starts))
    off = off[off <= 0.6]
    return float(numpy.mean(off <= 0.05)) if len(off) >= 40 else 0.0


def slide(fixed, moving, farthest):
    """How well moving fits fixed at every shift from -farthest to +farthest steps (as standard scores)."""
    size = 1
    while size < len(fixed) + len(moving) + farthest:
        size *= 2
    a = numpy.fft.rfft(fixed - fixed.mean(), size)
    b = numpy.fft.rfft(moving - moving.mean(), size)
    every = numpy.fft.irfft(a * numpy.conj(b), size)
    near = numpy.concatenate([every[-farthest:], every[:farthest + 1]])
    return (near - near.mean()) / (near.std() + 1e-9)


def best_overall(fixed, lines, size, speeds):
    """(speed name, speed, shift in seconds, strength, strength of the next best place)"""
    found = []
    for name, speed in speeds.items():
        score = slide(fixed, pattern(lines, size, lambda t: t * speed), FARTHEST * GRID)
        top = int(score.argmax())
        others = numpy.concatenate([score[:max(0, top - 3 * GRID)], score[top + 3 * GRID:]])
        found.append((float(score[top]), name, speed, (top - FARTHEST * GRID) / GRID, float(others.max())))
    strength, name, speed, shift, next_best = max(found)
    return name, speed, shift, strength, next_best


def fine_tune(reference, lines, speed, shift):
    """Line up the starts of lines: returns (speed, shift) with any slow drift taken out."""
    starts = numpy.array([a for a, *_ in lines]) * speed + shift
    pairs = []
    for at in (r[0] for r in reference):
        i = int(numpy.searchsorted(starts, at))
        near = min((starts[j] - at for j in (i - 1, i) if 0 <= j < len(starts)), key=abs, default=9)
        if abs(near) <= 1.0:
            pairs.append((at, -near))
    if len(pairs) < 20:
        return speed, shift
    pairs = numpy.array(pairs)
    # the most common difference first, so that lines split in another place don't pull the result
    counts, edges = numpy.histogram(pairs[:, 1], bins=40, range=(-1, 1))
    counts = numpy.convolve(counts, [1, 1, 1], "same")
    middle = edges[int(counts.argmax())] + 0.025
    pairs = pairs[abs(pairs[:, 1] - middle) <= 0.45]
    parts = [p for p in numpy.array_split(pairs, 8) if len(p) >= 8]
    if len(parts) < 4:
        return speed, shift + float(numpy.median(pairs[:, 1]))
    x = numpy.array([numpy.median(p[:, 0]) for p in parts])
    y = numpy.array([numpy.median(p[:, 1]) for p in parts])
    slopes = [(y[j] - y[i]) / (x[j] - x[i]) for i in range(len(x)) for j in range(i + 1, len(x)) if x[j] > x[i]]
    slope = float(numpy.median(slopes)) if slopes else 0.0
    if abs(slope) * (reference[-1][0] - reference[0][0]) < 0.2:
        slope = 0.0
    offset = float(numpy.median(y - slope * x))
    # new time = old * speed + shift, then + slope * time + offset
    return speed * (1 + slope), shift * (1 + slope) + offset


def check_parts(fixed, moving, reference, enough):
    """Check each part of the video by itself. Returns [(minute, fits, shift that would fit better)]."""
    starts, parts = [r[0] for r in reference], []
    each = max(enough, len(starts) // 20)
    reach, tolerance = 90 * GRID, round(0.7 * GRID)
    for i in range(0, len(starts), each):
        group = starts[i:i + each]
        if len(group) < enough and parts:
            continue
        low, high = max(0, int(group[0] * GRID) - 5 * GRID), min(len(fixed), int(group[-1] * GRID) + 5 * GRID)
        here = fixed[low:high] - fixed[low:high].mean()
        wide = numpy.zeros(high - low + 2 * reach, "float32")
        a, b = max(0, low - reach), min(len(moving), high + reach)
        wide[a - (low - reach):b - (low - reach)] = moving[a:b]
        total = numpy.concatenate([[0], numpy.cumsum(wide, dtype="float64")])
        length = high - low
        mean = (total[length:] - total[:-length]) / length  # share of time with a line, at every shift
        scores = numpy.correlate(wide, here, "valid")
        scores = scores / (numpy.sqrt(numpy.maximum(mean * (1 - mean), 1e-3) * length) * (numpy.sqrt((here ** 2).sum()) + 1e-9))
        now = float(scores[reach - tolerance:reach + tolerance + 1].max())
        top = int(scores.argmax())
        parts.append({"at": group[0], "end": group[-1], "now": now, "best": float(scores[top]), "shift": (reach - top) / GRID})
    return parts


def compare(reference, lines, closely=True):
    """Compare a downloaded subtitle with a video.

    With the voices if they are known, because they also show where the breaks for adverts differ. If they give no clear answer,
    with the subtitle inside the video or with how loud it is.
    closely: False for guessing among many films, where the voices would take too long.

    reference: what reference.reference() returned; lines: [(start, end, text)] of the download.
    Returns a dict with verdict 'fits', 'unsure', 'other cut' or 'no match', and speed, shift and jumps to apply. Its parts are
    all stretches that were compared, each with a state: 'match', 'shift' (fits at another shift), 'no', or, where nothing
    could be compared, 'none' (no Chinese at all) or 'few'.
    """
    lines = [line for line in lines if line[1] > line[0]]
    if len(lines) < 20:
        return {"verdict": "no match", "why": f"only {len(lines)} lines", "speed": 1.0, "shift": 0.0, "speed_name": "", "strength": 0.0,
                "next_best": 0.0, "points": 0, "good": 0, "typical": 0.0, "ends": 0.0, "missing": [], "parts": []}
    found = fit(reference, lines) if closely and reference.get("voice") else None
    if found:
        return with_voices(reference, lines, found)
    if reference["kind"] != "sound":
        result = compare_lines(reference, lines)
        if closely and reference.get("trusted") is False and result["verdict"] == "fits":  # but what it fits is out of step itself
            result["verdict"] = "unsure"
        return result
    result = compare_sound(reference, lines)
    if closely and reference.get("voice") and result["verdict"] == "fits":  # as a whole, but not from line to line
        result["verdict"] = "unsure"
    return result


def with_voices(reference, lines, found):
    """The result for a download whose lines all start with a voice."""
    change, groups = Change(found), found.pop("groups")
    there = [(change(a), change.end(b)) for a, b, *_ in lines]
    parts = [{"at": a, "end": b, "chinese": count, "shift": off, "state": "match" if fits else "no"} for a, b, count, off, _, fits in groups]
    result = {**found, "verdict": "fits", "strength": round(10 * found["score"], 1), "next_best": 0.0, "voices": True, "typical": None, "parts": parts,
              "points": len(parts), "good": sum(p["state"] == "match" for p in parts), "ends": round(max(b for _, b in there), 1), "missing": []}
    if reference["kind"] == "lines":
        result.update(coverage([tuple(r) for r in reference["lines"]], there, 1.0, 0.0, reference.get("words")))
    return result


def compare_lines(reference, lines, speeds=SPEEDS):
    spoken = [tuple(r) for r in reference["lines"]]
    last = max(spoken[-1][1], reference.get("length") or 0)
    size = int((last + 60) * GRID)
    fixed = pattern(spoken, size)
    name, speed, shift, strength, next_best = best_overall(fixed, lines, size, speeds)
    speed, shift = fine_tune(spoken, lines, speed, shift)
    moving = pattern(lines, size, lambda t: t * speed + shift)
    parts = check_parts(fixed, moving, spoken, 12)
    result = {"speed": round(speed, 6), "shift": round(shift, 3), "speed_name": name, "strength": round(strength, 1),
              "next_best": round(next_best, 1)}
    result.update(coverage(spoken, lines, speed, shift, reference.get("words")))
    begins = numpy.sort(numpy.array([a for a, *_ in lines]) * speed + shift)
    said = numpy.array([r[0] for r in spoken])
    for p in parts:
        p["english"], p["chinese"] = (int(numpy.searchsorted(s, p["end"], "right") - numpy.searchsorted(s, p["at"])) for s in (said, begins))
    everything = parts
    # a part where the download simply has no lines says nothing about its timing
    parts = [p for p in parts if not any(a <= (p["at"] + p["end"]) / 2 <= b for a, b in result["missing"])]
    # Two parts close together that agree on another shift are a real jump, however well the rest fits. One of them must
    # be clear; that the other finds the same shift by chance is unlikely, even if it is a poor match.
    better = [p["best"] >= p["now"] + 0.1 and abs(p["shift"]) > 1 for p in parts]
    broken = any(better[i] and better[j] and max(parts[i]["best"], parts[j]["best"]) >= 0.5 and abs(parts[i]["shift"] - parts[j]["shift"]) <= 0.5
                 for i in range(len(parts)) for j in range(i + 1, min(i + 3, len(parts))))
    if not reference.get("words"):
        # A picture subtitle may describe sounds, and those can't be told apart from talking. Where the download has less
        # than half as many lines, a poor match says nothing either, unless it clearly fits at another shift.
        telling = [p for p in parts if p["now"] >= 0.25 or p["best"] >= 0.4 or p["chinese"] >= 0.5 * p["english"]]
        if len(telling) >= 0.7 * len(parts):  # most of the video must still be compared
            parts = telling
    good = [p for p in parts if p["now"] >= 0.25 and (abs(p["shift"]) <= 0.5 or p["now"] >= p["best"] - 0.03)]
    # a share of a second here and there is normal, but not when whole stretches differ from each other
    steady = [sorted(p["shift"] for p in good[i:i + 3])[1] for i in range(len(good) - 2)]
    result["uneven"] = bool(steady) and max(steady) - min(steady) >= 0.6
    result.update(points=len(parts), good=len(good), typical=round(float(numpy.median([p["now"] for p in parts] or [0])), 2))
    jumped = [p for p in parts if p not in good and p["best"] >= 0.4 and p["best"] >= p["now"] + 0.1]
    for p in everything:
        p["state"] = ("match" if p in good else "shift" if p in jumped else "no") if p in parts else "few" if p["chinese"] else "none"
    result["parts"] = everything
    known = strength >= 5.5 and strength >= 1.2 * next_best  # clearly this film or episode, whatever the version
    if len(parts) >= 4 and known and not broken and len(good) >= 0.85 * len(parts):
        result["verdict"] = "fits"
    elif known and jumped:
        # it jumps where a part that fits is followed by one that doesn't, or the other way round
        fits = [p in good for p in parts]
        turn = next((i for i in range(1, len(parts)) if fits[i] != fits[i - 1]), 0)
        result.update(verdict="other cut", jump_at=round(parts[turn]["at"], 1), jump=round(jumped[0]["shift"], 1))
    else:
        result["verdict"] = "no match"
    return result


def trouble(reference, lines):
    """What is wrong with a Chinese file that is already next to the video, in words for the page. Empty if it is fine."""
    result = compare(reference, lines)
    if result["verdict"] == "other cut":
        return f"Chinese is for another version, the timing jumps at {clock(result['jump_at'])}"
    if result["verdict"] != "fits":
        return "Chinese doesn't match what is said"
    length = reference["lines"][-1][1]
    off = [t - (t * result["speed"] + result["shift"]) for t in (0, length)]  # above zero: shown too late
    if abs(off[1] - off[0]) > 1.5:
        return f"Chinese slowly drifts, {abs(off[1]):.0f} s off by the end"
    if abs(off[0]) > 1.5:
        return f"Chinese is {abs(off[0]):.0f} s too {'late' if off[0] > 0 else 'early'}"
    gap = long_gap(result["missing"], length)
    if gap and gap[1] > 0.95 * length:
        return f"Chinese stops at {clock(gap[0])}, {(gap[1] - gap[0]) / 60:.0f} min before the talking ends"
    return f"No Chinese from {clock(gap[0])} to {clock(gap[1])}" if gap else ""


def long_gap(missing, length):
    """The first stretch without Chinese that is too long to be fine, or None. length: when the talking ends."""
    # songs in the end credits often stay untranslated, so near the end only a long stretch counts
    return next((gap for gap in missing if gap[1] - gap[0] >= (480 if gap[1] > 0.95 * length else 180)), None)


def clock(when):
    return f"{int(when) // 3600}:{int(when) // 60 % 60:02}:{int(when) % 60:02}"


def compare_sound(reference, lines, speeds=SPEEDS):
    """The same without any subtitle to compare with: match the lines to the moments with louder sound."""
    bits = numpy.unpackbits(numpy.frombuffer(base64.b64decode(reference["loud"]), "uint8"))[:reference["count"]]
    fixed = numpy.repeat(bits.astype("float32"), 2)  # measured five times a second, used at ten
    size = len(fixed)
    name, speed, shift, strength, next_best = best_overall(fixed, lines, size, speeds)
    moving = pattern(lines, size, lambda t: t * speed + shift)
    parts = []
    for low in range(0, size - size // 5 + 1, size // 5):  # five parts: sound is a rougher guide than a subtitle
        score = slide(fixed[low:low + size // 5], moving[low:low + size // 5], 30 * GRID)
        top = int(score.argmax())
        parts.append({"at": low / GRID, "end": (low + size // 5) / GRID, "shift": (top - 30 * GRID) / GRID, "strength": float(score[top])})
    good = [p for p in parts if abs(p["shift"]) <= 1.0]
    for p in parts:
        p["state"] = "match" if p in good else "no"
    result = {"speed": round(speed, 6), "shift": round(shift, 3), "speed_name": name, "strength": round(strength, 1),
              "next_best": round(next_best, 1), "points": len(parts), "good": len(good), "typical": None, "parts": parts}
    end = lines[-1][1] * speed + shift
    result.update({"ends": round(end, 1), "missing": []})
    if strength >= 6 and strength >= 1.8 * next_best and len(good) >= 3:
        result["verdict"] = "fits"
    else:  # sound alone can't tell another cut from a noisy film, so leave doubtful cases to the viewer
        result["verdict"] = "unsure" if strength >= 5 and strength >= 1.4 * next_best else "no match"
    return result


def correction(sound, lines):
    """What would bring a subtitle that came inside a video in step with its voices: {speed, shift, jumps}. None if it is right or nothing clear can be said."""
    found = fit(sound, lines)
    if not found or Change(found).largest(lines[-1][1]) <= OUT:
        return None
    return {name: found[name] for name in ("speed", "shift", "jumps")}


def coverage(spoken, lines, speed, shift, words):
    """Stretches where people talk for a while but the download has nothing.

    words: the reference is text, so sound descriptions were already left out. A picture subtitle may describe many
    sounds that a translation rightly skips, so there only long stretches count.
    """
    least_lines, least_time = (20, 120) if words else (40, 300)
    starts = numpy.array(sorted(a * speed + shift for a, *_ in lines))
    ends = numpy.array(sorted(b * speed + shift for _, b, *_ in lines))
    missing, run = [], []

    def close():
        if len(run) >= least_lines and run[-1][1] - run[0][0] >= least_time:
            missing.append([round(run[0][0], 1), round(run[-1][1], 1)])
        run.clear()
    for start, end in spoken:
        # lines that began before this one ends, minus lines that were over before it began
        on_screen = numpy.searchsorted(starts, end + 1.5) - numpy.searchsorted(ends, start - 1.5)
        if on_screen > 0:
            close()
        else:
            run.append((start, end))
    close()
    return {"ends": round(float(ends[-1]), 1), "missing": missing}
