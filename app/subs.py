"""Reads, checks and rewrites subtitle files: SRT, ASS and picture subtitles (PGS, .sup).

A line is (start seconds, end seconds, text). Picture subtitles have no text, so theirs is None.
"""
import re
import struct
import zlib

TIME = re.compile(r"(\d+):(\d\d?):(\d\d?)[,.](\d{1,3})\s*-->\s*(\d+):(\d\d?):(\d\d?)[,.](\d{1,3})[^\n]*")
ASS_TIME = re.compile(r"^(\d+):(\d\d?):(\d\d?)[.:](\d{1,3})$")
COMMON = set("的一是我不了在你有他這这人們们來来就說说到要那也會会個个好嗎吗什麼么沒没")
# lines that advertise a website or the uploader instead of translating the film
ADVERT = re.compile(r"www\.|https?://|gamedisc|字幕網|字幕网|字幕組|字幕组|字幕製作|字幕制作|轉載|转载|學習交流|学习交流|\bSubHD\b|R3字幕|\bR3sub\b|[—-]\s*R3\s*$|(QQ|微信|加群)|官方隨行播客|各播客平台", re.I)

# who translated or timed it, as a line of its own
CREDIT = re.compile(r"[\W_]*(?:中文)?(?:字幕)?\s*(?:翻譯|翻译|譯者|译者|聽譯|听译|校對|校对|校訂|校订|時間軸|时间轴|調軸|调轴|製作|制作|後期|后期|特效|整理)\s*[:：★☆@＠]\s*[^。！？!?…]{1,30}")

# what can't be anything that somebody says in a film, so it goes wherever it is in the first half
SURE = re.compile(r"gamedisc|字幕網|字幕网|字幕組|字幕组|\bSubHD\b|R3字幕|\bR3sub\b", re.I)


# --- text ---------------------------------------------------------------------------------------
def decode(raw):
    """Text of a subtitle file. Chinese files come in several encodings, so pick the one that reads as Chinese."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    found = []
    for encoding in ("big5hkscs", "gb18030"):
        try:
            found.append(raw.decode(encoding))
        except UnicodeDecodeError:
            pass
    return max(found, key=lambda t: sum(c in COMMON for c in t)) if found else raw.decode("utf-8", "replace")


def seconds(hours, minutes, secs, fraction):
    return int(hours) * 3600 + int(minutes) * 60 + int(secs) + int(fraction.ljust(3, "0")[:3]) / 1000


def parse_srt(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    found, lines = list(TIME.finditer(text)), []
    for i, match in enumerate(found):
        body = text[match.end():found[i + 1].start() if i + 1 < len(found) else len(text)]
        if i + 1 < len(found):
            body = re.sub(r"\n[ \t]*\d+[ \t]*\n*$", "\n", body)  # the number of the next line
        body = "\n".join(part.strip() for part in body.strip().split("\n") if part.strip())
        lines.append((seconds(*match.groups()[:4]), seconds(*match.groups()[4:]), body))
    return sorted(lines, key=lambda line: line[0])


def stamp(when):
    ms = max(0, round(when * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def write_srt(lines):
    kept = [(a, b, t) for a, b, t in lines if t and b > a and b > 0]
    return "".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{t}\n\n" for i, (a, b, t) in enumerate(kept, 1)).encode()


def ass_rows(text):
    """Yield (row number, fields, start, end, words) for the spoken lines of an ASS file."""
    order = ["layer", "start", "end", "style", "name", "marginl", "marginr", "marginv", "effect", "text"]
    events = False
    for row, line in enumerate(text.split("\n")):
        if line.strip().startswith("["):
            events = line.strip().lower() == "[events]"
        elif events and line.lower().startswith("format:"):
            order = [f.strip().lower() for f in line[7:].split(",")]
        elif events and line.startswith("Dialogue:"):
            fields = line[9:].split(",", len(order) - 1)
            if len(fields) == len(order):
                a, b = (ASS_TIME.match(fields[order.index(n)].strip()) for n in ("start", "end"))
                if a and b:
                    yield row, order, fields, seconds(*a.groups()), seconds(*b.groups())


def parse_ass(text):
    lines = []
    for _, order, fields, start, end in ass_rows(text.replace("\r", "")):
        words = fields[order.index("text")]
        if re.search(r"\{[^}]*\\p[1-9]", words):  # a drawing, whose text is a list of points
            continue
        words = re.sub(r"\{[^}]*\}", "", words).replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
        words = "\n".join(part.strip() for part in words.split("\n") if part.strip())
        if words:
            lines.append((start, end, words))
    return sorted(dict.fromkeys(lines), key=lambda line: line[0])  # an effect may be the same line several times


# --- picture subtitles --------------------------------------------------------------------------
PALETTE, OBJECT, COMPOSITION, END = 0x14, 0x15, 0x16, 0x80


def segments(data):
    """Parts of one picture-subtitle block as stored in an mkv: (kind, content)."""
    at = 0
    while at + 3 <= len(data):
        kind, size = data[at], int.from_bytes(data[at + 1:at + 3], "big")
        yield kind, data[at + 3:at + 3 + size]
        at += 3 + size


class PictureLines:
    """Turns picture-subtitle blocks, in order, into lines. A fade is many blocks but still one line."""

    def __init__(self):
        self.lines, self.start = [], None

    def add(self, when, block):
        shown = len(block) > 13 and block[0] == COMPOSITION and block[13] > 0
        if shown and self.start is not None and (block[11] & 0x80 or block[10] == 0x40):
            return  # only the colours changed, or the same picture is repeated
        if self.start is not None and when > self.start:
            self.lines.append((self.start, when, None))
        self.start = when if shown else None

    def finish(self):
        if self.start is not None:
            self.lines.append((self.start, self.start + 3, None))
            self.start = None
        return self.lines


def sup_sets(raw):
    """Group a .sup file into (seconds, block), with blocks in the same form as in an mkv."""
    at, block, when = 0, b"", 0.0
    while at + 13 <= len(raw):
        if raw[at:at + 2] != b"PG":
            raise ValueError("not a picture subtitle file")
        pts, _, kind, size = struct.unpack(">IIBH", raw[at + 2:at + 13])
        if kind == COMPOSITION:
            when, block = pts / 90000, b""
        block += raw[at + 10:at + 13 + size]
        at += 13 + size
        if kind == END:
            yield when, block
            block = b""


def parse_sup(raw):
    """Lines of a .sup file, without text."""
    found = PictureLines()
    for when, block in sup_sets(raw):
        found.add(when, block)
    return found.finish()


def retime_sup(raw, change):
    out, at = bytearray(raw), 0
    while at + 13 <= len(raw):
        pts, dts, _, size = struct.unpack(">IIBH", raw[at + 2:at + 13])
        new = max(0, round(change(pts / 90000) * 90000))
        # the decoding time is optional; keep its distance to the display time when it's there
        struct.pack_into(">II", out, at + 2, new, max(0, new - (pts - dts)) if dts else 0)
        at += 13 + size
    return bytes(out)


def from_zero(raw):
    """Plex takes the first entry of a .sup file as the start of the film, so there has to be one at 0:00. It shows nothing."""
    if len(raw) < 24 or raw[:2] != b"PG" or raw[10] != COMPOSITION or struct.unpack(">I", raw[2:6])[0] == 0:
        return raw
    size = raw[13:17]  # width and height of the picture it belongs to
    part = lambda kind, body: b"PG" + bytes(8) + struct.pack(">BH", kind, len(body)) + body
    return part(COMPOSITION, size + b"\x10\0\0\x80\0\0\0") + part(END, b"") + raw


def picture(blocks):
    """PNG of what one or more blocks (oldest first) put on screen, or None."""
    palette, objects, wanted, opened = {}, {}, [], None
    for block in blocks:
        for kind, b in segments(block):
            if kind == PALETTE:
                for i in range(2, len(b) - 4, 5):
                    palette[b[i]] = b[i + 1:i + 5]
            elif kind == OBJECT and len(b) > 4:
                if b[3] & 0x80 and len(b) > 11:
                    opened = b[:2]
                    objects[opened] = [int.from_bytes(b[7:9], "big"), int.from_bytes(b[9:11], "big"), b[11:]]
                elif opened == b[:2]:
                    objects[opened][2] += b[4:]
            elif kind == COMPOSITION and len(b) > 10:
                wanted, at = [], 11
                for _ in range(b[10]):
                    if at + 8 <= len(b):
                        wanted.append(b[at:at + 2])
                        at += 16 if b[at + 3] & 0x80 else 8
    drawn = [objects[i] for i in wanted if i in objects and 0 < objects[i][0] <= 4096 and 0 < objects[i][1] <= 2160]
    if not drawn:
        return None
    colours = {}
    for i, (y, cr, cb, alpha) in palette.items():
        y, cr, cb = 1.164 * (y - 16), cr - 128, cb - 128
        rgb = (y + 1.793 * cr, y - 0.213 * cb - 0.533 * cr, y + 2.112 * cb)
        colours[i] = bytes(min(255, max(0, round(c))) for c in rgb) + bytes([alpha])
    clear, across, rows = bytes(4), max(w for w, _, _ in drawn), []
    for wide, high, data in drawn:
        row, at, made = bytearray(), 0, 0
        while at < len(data) and made < high:
            colour, run = data[at], 1
            at += 1
            if colour == 0 and at < len(data):
                flags = data[at]
                at += 1
                if flags == 0:  # end of this row
                    rows.append(b"\0" + bytes(row[:wide * 4]).ljust(across * 4, b"\0"))
                    row, made = bytearray(), made + 1
                    continue
                run = flags & 0x3F
                if flags & 0x40 and at < len(data):
                    run, at = run << 8 | data[at], at + 1
                if flags & 0x80 and at < len(data):
                    colour, at = data[at], at + 1
            if len(row) < wide * 4:
                row += colours.get(colour, clear) * min(run, wide)
    if not rows:
        return None

    def chunk(name, content):
        return struct.pack(">I", len(content)) + name + content + struct.pack(">I", zlib.crc32(name + content))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", across, len(rows), 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


# --- any kind -----------------------------------------------------------------------------------
def parse(raw, kind):
    """Lines of a subtitle file of kind srt, ass, ssa or sup."""
    if kind == "sup":
        return parse_sup(raw)
    text = decode(raw)
    return parse_ass(text) if kind in ("ass", "ssa") else parse_srt(text)


def rewrite(raw, kind, change, keep=()):
    """The same subtitle with every time passed through change, a voices.Change, without adverts and marks of whoever made it. Text always becomes SRT, because
    many players can't draw ASS, and a server then has to convert the whole video."""
    if kind == "sup":
        return from_zero(retime_sup(raw, change))
    lines = parse(raw, kind)
    marks = marked(lines) - set(keep) if keep is not None else set()
    return write_srt([(change(a), change.end(b), t) for i, (a, b, t) in enumerate(lines) if i not in marks])


def adverts(lines):
    """[(seconds, words, numbers of its lines)] of what marked() finds. One that is typed letter by letter counts once, as a whole."""
    found = []
    for i in sorted(marked(lines)):
        start, words = lines[i][0], (lines[i][2] or "").strip()
        if found and words.startswith(found[-1][1]) and start - lines[found[-1][2][-1]][0] < 2:
            found[-1][1] = words
            found[-1][2].append(i)
        else:
            found.append([start, words, [i]])
    return found


def marked(lines):
    """The numbers of the lines that advertise a website or name whoever made the file, also when they are typed letter by letter."""
    found = {i for i, (start, _, words) in enumerate(lines) if is_advert(words, start, lines)}
    for i in sorted(found):
        while i > 0 and lines[i - 1][2] != lines[i][2] and lines[i][2].startswith(lines[i - 1][2]) and lines[i][0] - lines[i - 1][0] < 2:
            i -= 1
            found.add(i)
    return found


def is_advert(words, start, lines):
    """Near the start or the end anything that looks like one, so a website named in the film itself stays. In the rest of the first half only what is sure."""
    words, last = (words or "").strip(), lines[-1][0]
    if start < 120 or start > last - 180:
        # after the last line, the name of the translator disturbs nobody and may stay
        return bool(ADVERT.search(words) or start < 120 and CREDIT.fullmatch(words))
    return start < last / 2 and bool(SURE.search(words) or "字幕" in words and CREDIT.fullmatch(words))
