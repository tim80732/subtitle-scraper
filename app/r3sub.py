"""Finds and downloads subtitles on r3sub.com: slowly, one request at a time, and openly as this app.

A page that wants to see a human stops the search. This app never tries to get around such a check.
"""
import html
import http.client
import http.cookiejar
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

SITE = "https://r3sub.com"
AGENT = "Subtitle-Scraper/1.0 (personal tool)"
PAUSE = 5              # seconds between two requests
BIGGEST = 200 << 20    # no subtitle download is anywhere near this big
FRESH = 1800           # seconds that a page is used again, for the next season or episode of the same show
SOURCES = {"4K藍光原碟": "4K Blu-ray", "藍光原碟": "Blu-ray", "台灣官方譯本": "Official Taiwanese translation",
           "官方譯本": "Official translation", "官譯DIY": "Official translation, retimed", "iTunes官方": "iTunes",
           "Netflix官方": "Netflix", "Disney官方": "Disney+", "Amazon官方": "Amazon", "AppleTV": "Apple TV",
           "CatchPlay官方": "CatchPlay", "friDay官方": "friDay", "GooglePlay": "Google Play", "YouTube": "YouTube",
           "HBOGO": "HBO", "台灣電影院版": "Taiwanese cinema version", "KKTV": "KKTV", "Fox官方": "Fox", "myVideo": "myVideo", "Viu官方": "Viu",
           "R3DVD": "DVD", "R2DVD": "DVD", "R1DVD": "DVD", "R3DVD DIY": "DVD", "個人翻譯": "Personal translation",
           "字幕組翻譯": "Fan group translation", "中國官方譯本": "Official mainland translation", "其他": "Other source"}
NUMERALS = {c: i for i, c in enumerate("零一二三四五六七八九十")}


class Blocked(Exception):
    """The site wants a human check, or asks us to slow down. wait: seconds to leave it alone. search: even searching is refused."""

    def __init__(self, why, wait=6 * 3600, search=False):
        super().__init__(why)
        self.wait, self.search = wait, search


def refusal(address, code=0, challenge=False, after=""):
    """What the site means by an error page: only browsers may come in, a break, or a plain no."""
    page = {"/search.php": "search", "/show.php": "subtitle"}.get(address.split("?")[0], "download") + " pages"
    search = page == "search pages"
    if challenge:
        return Blocked(f"r3sub only lets browsers open its {page} right now", search=search)
    if code == 429:
        return Blocked(f"r3sub asks for a break on its {page}", min(24 * 3600, max(600, int(after))) if after.isdigit() else 3600, search)
    return Blocked(f"r3sub refuses its {page} right now (error {code})", search=search)


class Unreachable(Exception):
    """The site is down, or this server has no internet."""


class Failed(Exception):
    """The site answered in a way this app doesn't understand."""


def numeral(text):
    """12, 十二 or 二十 as a number."""
    if text.isdigit():
        return int(text)
    tens, _, ones = text.rpartition("十")
    if "十" in text:
        return (NUMERALS.get(tens, 1) if tens else 1) * 10 + (NUMERALS.get(ones, 0) if ones else 0)
    return NUMERALS.get(text, 0)


def seasons(title):
    """Season numbers named in a title such as 曼達洛人 第一季~第二季. Empty when none are named."""
    found, n = set(), r"(\d{1,2}|[一二三四五六七八九十]{1,3})"
    joined = r"\s*(?:~|～|-|–|—|至|到|、|,|&|\+)\s*"
    for first, last in re.findall(rf"第?\s*{n}\s*季?{joined}第?\s*{n}\s*季", title):
        found.update(range(numeral(first), numeral(last) + 1))
    for one in re.findall(rf"第\s*{n}\s*季", title):
        found.add(numeral(one))
    for first, last in re.findall(r"\bS(\d{1,2})\s*[-~]\s*S?(\d{1,2})\b", title, re.I):
        found.update(range(int(first), int(last) + 1))
    for one in re.findall(r"\b(?:Season\s*|S)(\d{1,2})\b", title, re.I):
        found.add(int(one))
    return {s for s in found if 0 < s < 60}


def words(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def parse_search(page):
    """(results, number of pages)"""
    found = []
    for block in page.split('<div class="movie movie--preview')[1:]:
        head = re.search(r'show\.php\?id=(\w+)" class="movie__title[^>]*>(.*?)</a>', block, re.S)
        if not head:
            continue
        original = re.search(r'movie__option">(.*?)</p>', block, re.S)
        original = words(original[1]) if original else ""
        year = re.search(r"\((\d{4})\)\s*$", original)
        imdb = re.search(r"title/(tt\d+)", block)
        tags = [(style, words(tag)) for style, tag in re.findall(r'<span class="btn-text btn--(\w+)">(?:<a[^>]*>)?([^<]+)', block)]
        title = words(head[2])
        found.append({"id": head[1], "title": title, "name": re.sub(r"\s*\(\d{4}\)\s*$", "", original),
                      "year": int(year[1]) if year else None, "imdb": imdb[1] if imdb else "",
                      "languages": [tag for style, tag in tags if style == "shine"],
                      "kinds": [tag.upper() for style, tag in tags if style == "warning"],
                      # only the first: the last result is followed by the site's own filter buttons
                      "source": next((tag for style, tag in tags if style in ("danger", "info", "success")), ""),
                      "seasons": sorted(seasons(title))})
    pages = re.search(r"共\s*(?:<[^>]+>|&nbsp;|\s)*(\d+)(?:<[^>]+>|&nbsp;|\s)*頁", page)
    return found, int(pages[1]) if pages else 1


def parse_show(page):
    """The names of the files inside the download, and the form that starts it."""
    form = None
    for candidate in re.findall(r'<form[^>]*action="/?download\.php".*?</form>', page, re.S):
        fields = dict(re.findall(r'<input name="(\w+)" type="hidden" value="([^"]*)"', candidate))
        if fields.get("lang") == "zh":
            form = {k: html.unescape(v) for k, v in fields.items()}
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", page)
    start, end = text.find("檔案內容"), text.find('id="commentForm"')
    listed = [words(part) for part in re.split(r"<[^>]+>", text[start:end])] if 0 <= start < end else []
    names = [n for n in listed if re.search(r"\.(srt|ass|ssa|sup|sub|idx|vtt|zip|rar|7z)$", n, re.I)]
    return names, form


class R3sub:
    def __init__(self, pause=PAUSE):
        self.pause, self.last, self.lock, self.kept = pause, 0.0, threading.Lock(), {}
        self.forget()

    def forget(self):
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def ask(self, address, fields=None, referer=None):
        """One request. fields: send these as a form."""
        headers, body = {"User-Agent": AGENT, "Accept-Language": "zh-TW,zh;q=0.9"}, None
        if referer:
            headers["Referer"] = SITE + referer
        if fields is not None:
            line = uuid.uuid4().hex
            parts = [f'--{line}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields.items()]
            body = ("".join(parts) + f"--{line}--\r\n").encode()
            headers["Content-Type"] = f"multipart/form-data; boundary={line}"
        with self.lock:
            time.sleep(max(0.0, self.last + self.pause - time.monotonic()))
            try:
                with self.opener.open(urllib.request.Request(SITE + address, body, headers), timeout=60) as answer:
                    data = answer.read(BIGGEST + 1)
            except urllib.error.HTTPError as error:
                if error.code in (403, 429, 503):
                    raise refusal(address, error.code, error.headers.get("cf-mitigated") == "challenge", error.headers.get("Retry-After") or "") from None
                if error.code >= 500:
                    raise Unreachable("r3sub has a problem right now") from None
                raise Failed(f"r3sub answered with error {error.code}") from None
            except (OSError, http.client.HTTPException) as error:
                raise Unreachable(f"r3sub can't be reached: {getattr(error, 'reason', error)}") from None
            finally:
                self.last = time.monotonic()
        if len(data) > BIGGEST:
            raise Failed("the download is far too big for a subtitle")
        return data

    def page(self, address, fields=None, referer=None):
        text = self.ask(address, fields, referer).decode("utf-8", "replace")
        if re.search(r"challenge-platform/h/|cf-turnstile|<title>\s*Just a moment", text) and "movie__title" not in text and "commentForm" not in text:
            raise refusal(address, challenge=True)
        return text

    def once(self, what, ask):
        """The answer from a moment ago if there is one, otherwise a new one."""
        self.kept = {key: (at, answer) for key, (at, answer) in self.kept.items() if time.monotonic() - at < FRESH}
        if what not in self.kept:
            self.kept[what] = (time.monotonic(), ask(what[1]))
        return self.kept[what][1]

    def search(self, query):
        return self.once(("search", query), self.search_site)

    def look(self, ident):
        """File names in a download, without downloading it, and the form that starts the download."""
        return self.once(("look", ident), self.look_on_site)

    def search_site(self, query, most_pages=3):
        address = "/search.php?s=" + urllib.parse.quote(query)
        page = self.page(address)
        found, pages = parse_search(page)
        if not found and "R3" not in page:
            raise Failed("r3sub's search page looks different now")
        for number in range(2, min(pages, most_pages) + 1):
            found += parse_search(self.page(f"{address}&type=movie&p={number}", referer=address))[0]
        return list({r["id"]: r for r in found}.values())

    def look_on_site(self, ident):
        names, form = parse_show(self.page(f"/show.php?id={urllib.parse.quote(ident)}"))
        if not form:
            raise Failed("r3sub's download page looks different now")
        return names, form

    def download(self, ident, form):
        """The file itself. form: what look() returned just before."""
        fields = {"id": form.get("id", ident), "lang": "zh", "filename": re.sub(r"[^\x20-\x7e]", "_", form.get("filename", ""))}
        page = self.page("/download.php", fields, f"/show.php?id={ident}")
        step = re.search(r'<form[^>]*action="(/jpdown\w*\.php)".*?</form>', page, re.S)
        if not step:
            raise Failed("r3sub's download page looks different now")
        fields = dict(re.findall(r'<input name="(\w+)" type="hidden" value="([^"]*)"', step[0]))
        data = self.ask(step[1], fields, "/download.php")
        if len(data) < 50 or data.lstrip()[:15].lower().startswith((b"<!doctype", b"<html", b"<script")):
            raise Failed("r3sub sent a page instead of the subtitle")
        return data
