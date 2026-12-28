"""Finds and downloads subtitles on r3sub.com: slowly, one request at a time, and openly as this app.

A page that only lets browsers in stops the search, unless FlareSolverr is set up on the Settings page. Then that page is
opened once by FlareSolverr's browser, and the app goes on with its cookies and browser name, still one request every
5 seconds. A request to take a break (HTTP 429) is always honoured.
"""
import html
import http.client
import http.cookiejar
import json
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


def refusal(address, code=0, challenge=False, after="", solver=""):
    """What the site means by an error page: only browsers may come in, a break, or a plain no."""
    page = {"/search.php": "search", "/show.php": "subtitle"}.get(address.split("?")[0], "download") + " pages"
    search = page == "search pages"
    if challenge:
        return Blocked(f"r3sub only lets browsers open its {page} right now" + (f", and FlareSolverr {solver}" if solver else ""), search=search)
    if code == 429:
        return Blocked(f"r3sub asks for a break on its {page}", min(24 * 3600, max(600, int(after))) if after.isdigit() else 3600, search)
    return Blocked(f"r3sub refuses its {page} right now (error {code})", search=search)


class Challenge(Exception):
    """The site wants to see a browser (Cloudflare). Only used inside R3sub."""


def challenged(data):
    """A Cloudflare check page instead of r3sub's own page or file."""
    head = data[:30000].decode("utf-8", "ignore")
    return bool(re.search(r"challenge-platform/h/|cf-turnstile|<title>\s*Just a moment", head)) and "movie__title" not in head and "commentForm" not in head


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
    def __init__(self, pause=PAUSE, solver=""):
        """solver: address of FlareSolverr, for example http://flaresolverr:8191. Empty: never get past a browser check."""
        self.pause, self.last, self.lock, self.kept = pause, 0.0, threading.Lock(), {}
        self.solver, self.state = solver.rstrip("/"), "checking" if solver else "off"
        self.forget()

    def connect(self, address):
        """Use another FlareSolverr. Empty: none."""
        address = re.sub(r"/v1$", "", address.strip().rstrip("/"))
        parts = urllib.parse.urlsplit(address)
        if address and (parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment):
            raise ValueError("the address has to start with http:// or https://")
        self.solver = address
        self.forget()
        self.test()

    def test(self):
        """See if FlareSolverr answers. This asks r3sub nothing."""
        if not self.solver:
            self.state = "off"
            return
        try:
            with urllib.request.urlopen(self.solver + "/", timeout=10) as answer:
                self.state = "connected" if "FlareSolverr" in str(json.loads(answer.read(100_000)).get("msg")) else "something else answers"
        except (ValueError, AttributeError):
            self.state = "something else answers"
        except (OSError, http.client.HTTPException):
            self.state = "not reachable"

    def about(self):
        return {"address": self.solver, "state": self.state}

    def forget(self):
        self.jar, self.agent = http.cookiejar.CookieJar(), AGENT
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def wait_turn(self):
        time.sleep(max(0.0, self.last + self.pause - time.monotonic()))

    def ask(self, address, fields=None, referer=None):
        """One request, or two if FlareSolverr first has to get past a browser check. fields: send these as a form."""
        try:
            return self.request(address, fields, referer)
        except Challenge:
            if not self.solver:
                raise refusal(address, challenge=True) from None
        # A form can't be sent through FlareSolverr, and a file can't come back through it: open the page the
        # form is on instead. The cookies it gets are good for the whole site.
        why = self.clear(address if fields is None else referer or "/")
        if why:
            raise refusal(address, challenge=True, solver=why)
        try:
            return self.request(address, fields, referer)
        except Challenge:
            raise refusal(address, challenge=True, solver="got past it, but r3sub still asks") from None

    def request(self, address, fields, referer):
        headers, body = {"User-Agent": self.agent, "Accept-Language": "zh-TW,zh;q=0.9"}, None
        if referer:
            headers["Referer"] = SITE + referer
        if fields is not None:
            line = uuid.uuid4().hex
            parts = [f'--{line}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields.items()]
            body = ("".join(parts) + f"--{line}--\r\n").encode()
            headers["Content-Type"] = f"multipart/form-data; boundary={line}"
        with self.lock:
            self.wait_turn()
            try:
                with self.opener.open(urllib.request.Request(SITE + address, body, headers), timeout=60) as answer:
                    data = answer.read(BIGGEST + 1)
            except urllib.error.HTTPError as error:
                if error.code in (403, 503) and error.headers.get("cf-mitigated") == "challenge":
                    raise Challenge from None
                if error.code in (403, 429, 503):
                    raise refusal(address, error.code, after=error.headers.get("Retry-After") or "") from None
                if error.code >= 500:
                    raise Unreachable("r3sub has a problem right now") from None
                raise Failed(f"r3sub answered with error {error.code}") from None
            except (OSError, http.client.HTTPException) as error:
                raise Unreachable(f"r3sub can't be reached: {getattr(error, 'reason', error)}") from None
            finally:
                self.last = time.monotonic()
        if len(data) > BIGGEST:
            raise Failed("the download is far too big for a subtitle")
        if challenged(data):
            raise Challenge
        return data

    def clear(self, address):
        """Let FlareSolverr's browser open this page, then use its cookies and browser name. Returns why it failed, or ''."""
        # https://github.com/FlareSolverr/FlareSolverr#requestget : only the cookies (and the browser name) are used
        order = json.dumps({"cmd": "request.get", "url": SITE + address, "maxTimeout": 60000,
                            "returnOnlyCookies": True, "disableMedia": True}).encode()
        with self.lock:
            self.wait_turn()  # FlareSolverr's visit counts as a request to r3sub too
            try:
                with urllib.request.urlopen(urllib.request.Request(self.solver + "/v1", order, {"Content-Type": "application/json"}),
                                            timeout=90) as answer:
                    reply = json.loads(answer.read())
            except urllib.error.HTTPError as error:  # FlareSolverr answers 500 when it couldn't get past the check
                try:
                    reply = json.loads(error.read())
                except ValueError:
                    return f"answered with error {error.code}"
            except (OSError, ValueError, http.client.HTTPException) as error:
                return f"can't be reached at {self.solver}: {getattr(error, 'reason', error)}"
            finally:
                self.last = time.monotonic()
        solution = reply.get("solution") or {}
        if reply.get("status") != "ok" or not solution.get("cookies"):
            return f"couldn't get past it: {reply.get('message') or 'no cookies'}"
        if solution.get("status", 200) == 429:
            return "was asked for a break"
        for c in solution["cookies"]:
            domain = c.get("domain") or "r3sub.com"
            if "r3sub" not in domain:
                continue
            self.jar.set_cookie(http.cookiejar.Cookie(
                0, c["name"], c.get("value", ""), None, False, domain, True, domain.startswith("."), c.get("path") or "/", True,
                bool(c.get("secure")), int(c["expires"]) if (c.get("expires") or -1) > 0 else None, False, None, None,
                {"HttpOnly": None} if c.get("httpOnly") else {}))
        # Cloudflare's cookie is only good together with the browser name that earned it
        self.agent = solution.get("userAgent") or self.agent
        print(f"r3sub: got past a browser check with FlareSolverr ({address.split('?')[0]})", flush=True)
        return ""

    def page(self, address, fields=None, referer=None):
        return self.ask(address, fields, referer).decode("utf-8", "replace")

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
