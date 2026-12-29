"""Compares a subtitle with the voices in a video: when a line appears after a pause, somebody should start talking.

That one measure shows every way in which a subtitle can be off. The same difference everywhere is another start, a growing one another
speed, and one that jumps is another length of the breaks for adverts, which every web service cuts in its own way. So the lines are
divided into sections that each have their own shift. A subtitle of something else never comes near, however many sections it gets.
"""
import base64
import zlib

import numpy

RATE = 50          # loudness is measured this many times a second
SCALE = 28         # and kept as one byte
SPEEDS = {"": 1.0, "25 fps": 25 / (24000 / 1001), "24 fps": 24 / (24000 / 1001),
          "slower than 25 fps": (24000 / 1001) / 25, "slower than 24 fps": (24000 / 1001) / 24}
AROUND = 45        # seconds that a section can be from the shift that suits the whole best
FARTHEST = 600     # largest shift considered
STEP = 0.04
FEWEST = 40        # lines after a pause that are needed to say anything
SECTION = 12       # and in each section
JUMP = 6.0         # what another section has to gain, in lines that start exactly with a voice
CLEAR = 0.65       # right subtitles reach 0.8 to 1.3, wrong ones at most 0.45
CLEAR_REST = 0.45  # the same for lines that were left out when the sections were made: wrong ones reach 0.25
OFF = 0.35         # seconds that a group of lines may be off in the end
HEARD = 0.3        # how clearly the voices of a group have to start
MOST = 12          # sections
PIECE = 120        # seconds of a piece that is only listened to for checking the subtitle inside the video
OUT = 0.75         # seconds that this one may be off


def pack(levels):
    return base64.b64encode(zlib.compress(numpy.clip(numpy.round(levels * SCALE), 0, 255).astype("uint8").tobytes(), 6)).decode()


def unpack(text):
    return numpy.frombuffer(zlib.decompress(base64.b64decode(text)), "uint8").astype("float64") / SCALE


def rises(voice):
    """How clearly somebody starts talking at every moment: the next 0.3 s against the 0.3 s before."""
    wide, total = 15, numpy.concatenate([[0], numpy.cumsum(voice)])
    at, found = numpy.arange(wide, len(voice) - wide), numpy.zeros(len(voice))
    found[at] = (total[at + wide] - 2 * total[at] + total[at - wide]) / wide
    return numpy.convolve(numpy.clip(found, -1.5, 1.5), numpy.ones(5) / 5, "same")  # a line may be a little early or late


def look_up(rise, times):
    at = numpy.round(times * RATE).astype(int)
    return numpy.where((at >= 0) & (at < len(rise)), rise[numpy.clip(at, 0, len(rise) - 1)], 0.0)


def after_pause(lines, least=0.5):
    """The starts of lines that don't follow another one at once."""
    found, last = [], -9
    for start, end, *_ in lines:
        if start - last >= least:
            found.append(start)
        last = max(last, end)
    return numpy.array(found)


def nearest(rise, starts):
    """The one shift that suits all lines best."""
    marks, size = numpy.zeros(len(rise)), 1
    numpy.add.at(marks, numpy.clip(numpy.round(starts * RATE).astype(int), 0, len(rise) - 1), 1)
    while size < 2 * len(rise):
        size *= 2
    score = numpy.fft.irfft(numpy.fft.rfft(rise, size) * numpy.conj(numpy.fft.rfft(marks, size)), size)
    far = min(FARTHEST * RATE, len(rise) - 1)
    score = numpy.concatenate([score[-far:], score[:far + 1]])
    return (int(score.argmax()) - far) / RATE


def divide(rise, starts, middle):
    """(average score, [(number of its first line, shift)]) of the best way to divide the lines into sections."""
    shifts, count = numpy.arange(middle - AROUND, middle + AROUND, STEP), len(starts)
    run = numpy.concatenate([numpy.zeros((len(shifts), 1)), numpy.cumsum(numpy.stack([look_up(rise, starts + shift) for shift in shifts]), 1)], 1)
    best, came, chosen = numpy.full(count + 1, -1e9), numpy.zeros(count + 1, int), numpy.zeros(count + 1, int)
    best[0] = JUMP  # the first section costs nothing
    open_, since = numpy.full(len(shifts), -1e9), numpy.zeros(len(shifts), int)
    for end in range(SECTION, count + 1):
        begin = end - SECTION
        new = best[begin] - JUMP - run[:, begin]
        better = new > open_
        open_[better], since[better] = new[better], begin
        total = open_ + run[:, end]
        top = int(total.argmax())
        best[end], came[end], chosen[end] = total[top], since[top], top
    sections, end = [], count
    while end > 0:
        sections.insert(0, (int(came[end]), round(float(shifts[chosen[end]]), 3)))
        end = came[end]
    same = [section for i, section in enumerate(sections) if not i or abs(section[1] - sections[i - 1][1]) > 0.12]
    return float(best[count]) / count, same


def divided(rise, starts):
    """The best of all speeds: (score, speed name, sections)"""
    found = []
    for name, speed in SPEEDS.items():
        middle = nearest(rise, starts * speed)
        for one in {middle, 0.0} if abs(middle) > 5 else {middle}:
            score, sections = divide(rise, starts * speed, one)
            found.append((score, name, sections))
    return max(found, key=lambda one: one[0])


def left_out(rise, starts):
    """Make the sections with every second line only, and see whether the others start with a voice as well."""
    _, name, sections = divided(rise, starts[::2])
    rest, firsts = starts[1::2], [starts[::2][number] for number, _ in sections]
    at = numpy.clip(numpy.searchsorted(firsts, rest, "right") - 1, 0, None)
    return float(look_up(rise, rest * SPEEDS[name] + numpy.array([shift for _, shift in sections])[at]).mean())


def settle(rise, quiet, lines, starts, speed, sections):
    """Which line is the first after each jump. The voices often leave a choice of a few; the break itself is silent, or else it is the longest pause."""
    every, sections = numpy.array([start for start, *_ in lines]), list(sections)
    ends = numpy.maximum.accumulate(numpy.array([end for _, end, *_ in lines]))
    for i in range(1, len(sections)):
        low, high = sections[i - 1][0] + 1, sections[i + 1][0] if i + 1 < len(sections) else len(starts)
        before, after = sections[i - 1][1], sections[i][1]
        left = numpy.concatenate([[0], numpy.cumsum(look_up(rise, starts * speed + before))])
        right = numpy.concatenate([[0], numpy.cumsum(look_up(rise, starts * speed + after))])
        total, best = left[:-1] + right[-1] - right[:-1], None
        for number in range(low, high):
            if total[number] < total[low:high].max() - 1.5:
                continue
            line = int(numpy.searchsorted(every, starts[number] - 1e-6))
            begin, end = ends[line - 1] * speed + before, starts[number] * speed + after
            silent = max((min(b, end + 0.1) - max(a, begin - 0.1) for a, b in quiet), default=0)
            silent = min(silent, 2) if silent >= 0.3 else 0
            rank = (silent, total[number] if silent else end - begin)
            if best is None or rank > best[0]:
                best = (rank, number)
        sections[i] = (best[1], after)
    return sections


def groups(voice, lines, each=14):
    """The check at the end: small groups of lines, each with how much later than its lines the voices start. [(start, end, lines, seconds, how clear, fits)]"""
    rows, last, found, wide = [], -9, [], 12
    for start, end, *_ in lines:
        at = int(round(start * RATE))
        if start - last >= 0.7 and at >= 3 * RATE and at + 3 * RATE < len(voice):
            rows.append((start, voice[at - 3 * RATE:at + 3 * RATE]))
        last = max(last, end)
    for i in range(0, len(rows), each):
        group = rows[i:i + each]
        if len(group) < each // 2:
            continue
        total = numpy.concatenate([[0], numpy.cumsum(numpy.mean([one for _, one in group], 0))])
        at = numpy.arange(2 * wide, 6 * RATE - 2 * wide)
        step = (total[at + 2 * wide] - 2 * total[at] + total[at - 2 * wide]) / (2 * wide)
        top = int(step.argmax())
        near = float(step[abs(at / RATE - 3) <= OFF].max())  # in noise any moment may be a little better, which says nothing
        found.append((float(group[0][0]), float(group[-1][0]), len(group), round(float(at[top]) / RATE - 3, 2), round(float(step[top]), 2), near >= max(HEARD, 0.8 * float(step[top]))))
    return found


def best_spots(lines):
    """Where pieces are worth listening to: [[start of the best one, of the second best]] near the start, the middle and the end."""
    starts, found = after_pause(lines, 0.7), []
    if not len(starts):
        return []
    for low, high in ((0.03, 0.30), (0.36, 0.64), (0.70, 0.94)):
        ranked = sorted(((int(((starts >= at) & (starts < at + PIECE)).sum()), -at) for at in starts if max(5, low * starts[-1]) <= at <= high * starts[-1]), reverse=True)
        chosen = []
        for _, at in ranked:
            if len(chosen) < 2 and all(abs(-at - other) >= PIECE for other in chosen):
                chosen.append(float(-at))
        found.append(chosen)
    return found


def piece(voice, lines):
    """How many seconds later than the lines of one piece the voices start, or None if that isn't clear."""
    rows = [voice[int(at * RATE) - 3 * RATE:int(at * RATE) + 3 * RATE] for at in after_pause(lines, 0.7) if at >= 3.1 and (at + 3.1) * RATE < len(voice)]
    if len(rows) < 8:
        return None
    wide, total = 12, numpy.concatenate([[0], numpy.cumsum(numpy.mean(rows, 0))])
    at = numpy.arange(2 * wide, 6 * RATE - 2 * wide)
    step = (total[at + 2 * wide] - 2 * total[at] + total[at - 2 * wide]) / (2 * wide)
    top = int(step.argmax())
    if step[top] < 0.6 or step[abs(at - at[top]) > RATE // 2].max() > 0.6 * step[top]:
        return None
    return float(at[top]) / RATE - 3


def fit(reference, lines):
    """How to change the times of a subtitle so that it goes with the voices, or None if that leaves any doubt.

    reference: with 'voice' and 'quiet' from reference.from_sound(). Returns {speed, speed_name, shift, jumps, score, groups}.
    """
    lines = sorted((line for line in lines if line[1] > line[0]), key=lambda line: line[0])
    starts = after_pause(lines)
    if len(starts) < FEWEST:
        return None
    voice = unpack(reference["voice"])
    if len(voice) < 60 * RATE:
        return None
    rise = rises(voice)
    score, name, sections = divided(rise, starts)
    if score < CLEAR or len(sections) > MOST or left_out(rise, starts) < CLEAR_REST:
        return None
    speed = SPEEDS[name]
    sections = settle(rise, reference.get("quiet", []), lines, starts, speed, sections)
    found = {"speed": speed, "speed_name": name, "shift": sections[0][1], "jumps": [[round(float(starts[number]), 3), shift] for number, shift in sections[1:]], "score": round(score, 2)}
    change = Change(found)
    found["groups"] = groups(voice, [(change(a), change.end(b)) for a, b, *_ in lines])
    return found if holds([group[5] for group in found["groups"]]) else None


def holds(fits):
    """Whether the groups that fit leave no doubt. Loud music may drown one here and there, but two in a row could be another scene."""
    return len(fits) >= 4 and fits.count(False) <= max(1, len(fits) // 6) and not any(not a and not b for a, b in zip(fits, fits[1:]))


class Change:
    """Turns the times of a download into those of the video. found: anything with speed, shift and jumps."""
    def __init__(self, found):
        self.speed, self.sections = found.get("speed", 1), [(float("-inf"), found.get("shift", 0)), *map(tuple, found.get("jumps") or [])]

    def __call__(self, when):
        return when * self.speed + next(shift for at, shift in reversed(self.sections) if when >= at - 0.0005)

    def end(self, when):
        """A line that lasts until the next one starts belongs to what came before a jump."""
        return self(when - 0.002) + 0.002 * self.speed

    def largest(self, length):
        """How far the times are moved at most, in seconds."""
        edges = [0, length, *(at for at, _ in self.sections[1:]), *(at - 0.01 for at, _ in self.sections[1:])]
        return max(abs(self(when) - when) for when in edges)
