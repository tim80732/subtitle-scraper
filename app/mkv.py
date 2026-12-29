"""Finds subtitles through a Matroska (.mkv) file's own index, without reading the whole video.

Files made with mkvmerge note the exact position of every subtitle line. Reading just those spots takes seconds,
where reading a 70 GB film from start to end takes many minutes. Callers fall back to ffmpeg on NotIndexed.
"""
import struct
import zlib

SEEK_HEAD, INFO, TRACKS, CLUSTER, CUES, TAGS = 0x114D9B74, 0x1549A966, 0x1654AE6B, 0x1F43B675, 0x1C53BB6B, 0x1254C367
SUBTITLE = 0x11
LIMIT = 64 << 20  # no index, tag or subtitle element is anywhere near this big


class NotIndexed(Exception):
    """This file can't be read by its index; read it the normal way instead."""


def vint(data, at, keep_marker=False):
    """Matroska's variable-length number. Returns (value, next position); value None means 'unknown size'."""
    if at >= len(data) or not data[at]:
        raise NotIndexed("damaged element")
    length = 9 - data[at].bit_length()
    if at + length > len(data):
        raise NotIndexed("cut-off element")
    value = int.from_bytes(data[at:at + length], "big")
    if not keep_marker:
        value &= (1 << 7 * length) - 1
        if value == (1 << 7 * length) - 1:
            value = None
    return value, at + length


def children(data):
    at = 0
    while at < len(data):
        ident, at = vint(data, at, True)
        size, at = vint(data, at)
        if size is None or at + size > len(data):
            raise NotIndexed("damaged element")
        yield ident, data[at:at + size]
        at += size


def number(data):
    return int.from_bytes(data, "big")


def text(data):
    return data.rstrip(b"\0").decode("utf-8", "replace")


class Track:
    def __init__(self, data):
        self.number = self.uid = self.kind = 0
        self.codec, self.language, self.name, self.private = "", "eng", "", b""  # eng is Matroska's own default
        self.forced = self.hearing_impaired = self.original = self.commentary = False
        self.default, self.channels = True, 0  # default is Matroska's own default for that too
        self.compression, self.prefix, self.frames, self.cues = None, b"", None, []
        self.label = {"name": None, "language": None, "ietf": None}  # exactly as in the file; None: not there
        precise = ""
        for ident, value in children(data):
            if ident == 0xD7:
                self.number = number(value)
            elif ident == 0x73C5:
                self.uid = number(value)
            elif ident == 0x83:
                self.kind = number(value)
            elif ident == 0x86:
                self.codec = text(value)
            elif ident == 0x22B59C:
                self.language = self.label["language"] = text(value)
            elif ident == 0x22B59D:
                precise = self.label["ietf"] = text(value)
            elif ident == 0x55AA:
                self.forced = bool(number(value))
            elif ident == 0x55AB:
                self.hearing_impaired = bool(number(value))
            elif ident == 0x88:
                self.default = bool(number(value))
            elif ident == 0x55AE:
                self.original = bool(number(value))
            elif ident == 0x55AF:
                self.commentary = bool(number(value))
            elif ident == 0xE1:
                self.channels = number(dict(children(value)).get(0x9F, b"\1"))
            elif ident == 0x536E:
                self.name = self.label["name"] = text(value)
            elif ident == 0x63A2:
                self.private = value
            elif ident == 0x6D80:
                self.encodings(value)
        if precise.lower().startswith(("zh", "cmn", "yue")):  # newer label that can tell Taiwan from Hong Kong
            self.language = precise

    def encodings(self, data):
        found = [dict(children(value)) for ident, value in children(data) if ident == 0x6240]
        if not found:
            return
        one = found[0]
        if len(found) > 1 or number(one.get(0x5033, b"\0")) != 0 or not number(one.get(0x5032, b"\1")) & 1:
            self.compression = "unsupported"
            return
        packed = dict(children(one.get(0x5034, b"")))
        self.compression = {0: "zlib", 3: "prefix"}.get(number(packed.get(0x4254, b"\0")), "unsupported")
        self.prefix = packed.get(0x4255, b"")

    def unpack(self, frame, first=0):
        """The subtitle itself; with first, only about its first bytes (the frame may then be cut off)."""
        if self.compression is None:
            return frame
        if self.compression == "zlib":
            try:
                return zlib.decompressobj().decompress(frame, first) if first else zlib.decompress(frame)
            except zlib.error as error:
                raise NotIndexed(f"damaged subtitle: {error}") from None
        if self.compression == "prefix":
            return self.prefix + frame
        raise NotIndexed("packed in a way this app can't read")

    @property
    def complete(self):
        """True when the index is known to list every subtitle in this track."""
        return bool(self.cues) and self.frames == len(self.cues)


class Mkv:
    def __init__(self, path, brief=False):
        """brief: only what the tracks are, without the index of the subtitles."""
        self.file = open(path, "rb", buffering=0)
        try:
            self.open(brief)
        except (IndexError, struct.error, OverflowError) as error:
            self.close()
            raise NotIndexed(f"not a readable mkv: {error}") from None
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.file.close()

    def bytes_at(self, position, size):
        self.file.seek(position)
        data = b""
        while len(data) < size:
            more = self.file.read(size - len(data))
            if not more:
                break
            data += more
        return data

    def element(self, position, first=4096):
        """Read one whole element: (ident, content)."""
        data = self.bytes_at(position, first)
        ident, at = vint(data, 0, True)
        size, at = vint(data, at)
        if size is None or size > LIMIT:
            raise NotIndexed("unexpected element size")
        if at + size > len(data):
            data += self.bytes_at(position + len(data), at + size - len(data))
        if at + size > len(data):
            raise NotIndexed("the file ends too early")
        return ident, data[at:at + size]

    def header(self, position):
        """(ident, size, where the content starts) without reading the content."""
        data = self.bytes_at(position, 12)
        ident, at = vint(data, 0, True)
        size, at = vint(data, at)
        return ident, size, position + at

    def open(self, brief):
        ident, size, start = self.header(0)
        if ident != 0x1A45DFA3 or size is None:
            raise NotIndexed("not an mkv file")
        ident, _, self.base = self.header(start + size)
        if ident != 0x18538067:
            raise NotIndexed("not an mkv file")
        places, queue, position = {}, [], self.base
        for _ in range(64):  # the parts before the first cluster
            ident, size, start = self.header(position)
            if ident == CLUSTER or size is None:
                break
            if ident == SEEK_HEAD:
                queue.append(position)
            places.setdefault(ident, position)
            position = start + size
        seen = set()
        while queue:
            place = queue.pop()
            if place in seen:
                continue
            seen.add(place)
            ident, data = self.element(place)
            if ident != SEEK_HEAD:
                continue
            for kind, value in children(data):
                if kind != 0x4DBB:
                    continue
                entry = dict(children(value))
                target, where = number(entry.get(0x53AB, b"\0")), self.base + number(entry.get(0x53AC, b"\0"))
                if target == SEEK_HEAD:
                    queue.append(where)
                places.setdefault(target, where)
        if TRACKS not in places:
            raise NotIndexed("no track list")
        self.scale, self.duration = 1_000_000, None
        if INFO in places:
            for ident, value in children(self.part(places, INFO)):
                if ident == 0x2AD7B1:
                    self.scale = number(value) or 1_000_000
                elif ident == 0x4489:
                    self.duration = struct.unpack(">f" if len(value) == 4 else ">d", value)[0]
        if self.duration is not None:
            self.duration *= self.scale / 1e9
        self.tracks = [Track(value) for ident, value in children(self.part(places, TRACKS)) if ident == 0xAE]
        if TAGS in places and not brief:
            self.read_tags(self.part(places, TAGS))
        if CUES in places and not brief:
            self.read_cues(self.part(places, CUES))

    def part(self, places, wanted):
        ident, data = self.element(places[wanted], 1 << 16)
        if ident != wanted:
            raise NotIndexed("the index points to the wrong place")
        return data

    def read_tags(self, data):
        """mkvmerge notes how many subtitles each track has, which shows whether the index is complete."""
        by_uid = {t.uid: t for t in self.tracks}
        for ident, tag in children(data):
            if ident != 0x7373:
                continue
            uid, count = None, None
            for kind, value in children(tag):
                if kind == 0x63C0:
                    uid = number(dict(children(value)).get(0x63C5, b"\0"))
                elif kind == 0x67C8:
                    pair = dict(children(value))
                    if text(pair.get(0x45A3, b"")) == "NUMBER_OF_FRAMES" and text(pair.get(0x4487, b"")).isdigit():
                        count = int(text(pair[0x4487]))
            if uid in by_uid and count is not None:
                by_uid[uid].frames = count

    def read_cues(self, data):
        by_number = {t.number: t for t in self.tracks if t.kind == SUBTITLE}
        for ident, point in children(data):
            if ident != 0xBB:
                continue
            when = 0
            for kind, value in children(point):
                if kind == 0xB3:
                    when = number(value)
                elif kind == 0xB7:
                    place = dict(children(value))
                    track = by_number.get(number(place.get(0xF7, b"\0")))
                    if track and 0xF0 in place:  # position of the subtitle itself, not just of its cluster
                        track.cues.append((when, number(place.get(0xF1, b"\0")), number(place[0xF0])))
        for track in by_number.values():
            track.cues.sort()

    def blocks(self, track, head=None, cues=None):
        """Yield (start seconds, duration seconds or None, content) for every subtitle in the index, or just some cues.

        With head, only about that many bytes of each are read, which is enough to see what a picture subtitle does.
        """
        starts = {}
        for when, cluster, relative in track.cues if cues is None else cues:
            if cluster not in starts:
                ident, _, start = self.header(self.base + cluster)
                if ident != CLUSTER:
                    raise NotIndexed("the index points to the wrong place")
                starts[cluster] = start
            position = starts[cluster] + relative
            if head:
                data = self.bytes_at(position, head)
                ident, at = vint(data, 0, True)
                size, at = vint(data, at)
                content = data[at:at + size] if size is not None else data[at:]
            else:
                ident, content = self.element(position)
            duration = None
            if ident == 0xA0:  # block group: the block, then its duration
                block, at = None, 0
                while at < len(content):
                    kind, at = vint(content, at, True)
                    size, at = vint(content, at)
                    if size is None:
                        raise NotIndexed("damaged element")
                    if kind == 0xA1:
                        block = content[at:at + size]
                    elif kind == 0x9B:
                        duration = number(content[at:at + size]) * self.scale / 1e9
                    at += size
            elif ident == 0xA3:
                block = content
            else:
                raise NotIndexed("the index points to the wrong place")
            if not block:
                raise NotIndexed("a subtitle is missing")
            owner, at = vint(block, 0)
            if owner != track.number or block[at + 2] & 0x06:  # another track's block, or several packed together
                raise NotIndexed("the index points to the wrong place")
            yield when * self.scale / 1e9, duration, block[at + 3:]
