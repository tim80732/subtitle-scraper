"""Finds subtitles on SubHD: what its search page and the page of a subtitle show. The site asks programs to stay out of its download pages, so the
download itself is left to the user. Slowly, one request at a time, and openly as this app.
"""
import html
import http.client
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from r3sub import AGENT, seasons

SITE = "https://subhd.tv"
PAUSE = 6      # seconds between two requests
REST = 6 * 3600  # seconds to leave it alone after it refused
KINDS = {"SUP": "PGS", "SRT": "SRT", "ASS": "ASS", "SSA": "SSA"}
SOURCES = {"官方字幕": "Official", "原创翻译": "Fan translation", "精选推荐": "Fan translation", "其他来源": "", "AI校对": "Machine translation"}  # best first
# Traditional, but made for Hong Kong or for the dubbed version
OTHERS = re.compile(r"粤|粵|HKENG|(?<![a-z])(?:yue|hk)(?![a-z])|香港|普通话|普通話|国语|國語|国配|國配", re.I)


class Away(Exception):
    """SubHD can't be searched now. The text says why."""


def text_of(part):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", part))).strip()


def parse_search(page):
    """[{id, name, title, source, languages, kinds, seasons, episode}] or None if this isn't a page with results."""
    if "搜索结果" not in page and "搜索結果" not in page:
        return None
    found = []
    for block in page.split('<div class="bg-white shadow-sm rounded-3 mb-4">')[1:]:
        links = re.findall(r"""<a[^>]*href=['"]/a/(\w+)['"][^>]*>(.*?)</a>""", block, re.S)
        if not links:
            continue
        about = re.search(r'alt="([^"]*)"', block)
        tags = [text_of(tag) for tag in re.findall(r'<span class="(?:rounded )?p-1 [^"]*"[^>]*>([^<]+)</span>', block)]
        name, title = html.unescape(about[1]).strip() if about else text_of(links[0][1]), text_of(links[-1][1])
        episode = re.search(r"S(\d{1,2})[ ._-]*E(\d{1,3})", title, re.I)
        found.append({"id": links[0][0], "name": name, "title": title, "source": next((tag for tag in tags if tag in SOURCES), ""), "languages": [tag for tag in tags if tag in ("繁体", "简体", "英语", "双语")],
                      "kinds": [tag for tag in tags if tag in KINDS], "seasons": sorted(seasons(name) | seasons(title) | ({int(episode[1])} if episode else set())),
                      "episode": int(episode[2]) if episode else None})
    return found


class SubHD:
    def __init__(self, pause=PAUSE):
        self.pause, self.last, self.lock, self.until = pause, 0.0, threading.Lock(), 0.0
        self.known = {}  # {id: names of its files}

    def search(self, query, number=1):
        """(results, whether there are more pages). number: which page."""
        page = self.page("/search/" + urllib.parse.quote(query, safe="") + (f"/{number}" if number > 1 else ""))
        found = parse_search(page)
        if found is None:
            self.until = time.monotonic() + REST
            raise Away("SubHD showed another page than its results")
        return found, f'/{number + 1}">' in page

    def files(self, ident):
        """The names of the files in a download, as its page lists them. Empty if it doesn't."""
        if ident not in self.known:
            self.known[ident] = list(dict.fromkeys(html.unescape(name) for name in re.findall(r'data-filename="([^"]+)"', self.page(f"/a/{ident}"))))
        return self.known[ident]

    def page(self, path):
        with self.lock:
            if time.monotonic() < self.until:
                raise Away("SubHD was asked too much, so it is left alone for some hours")
            time.sleep(max(0.0, self.last + self.pause - time.monotonic()))
            try:
                request = urllib.request.Request(SITE + path, headers={"User-Agent": AGENT, "Accept-Language": "zh-TW,zh;q=0.9"})
                with urllib.request.urlopen(request, timeout=40) as answer:
                    return answer.read(4_000_000).decode("utf-8", "replace")
            except urllib.error.HTTPError as error:
                if error.code in (403, 429, 503):  # it wants to see a person, or a break. Never try to get around that
                    self.until = time.monotonic() + REST
                raise Away(f"SubHD answered with error {error.code}") from None
            except (OSError, http.client.HTTPException):
                raise Away("SubHD can't be reached") from None
            finally:
                self.last = time.monotonic()


def chinese_name(result):
    """What SubHD calls this film or show: 灵书妙探 of 灵书妙探 第二季 Castle. Empty if its name doesn't start with Chinese."""
    name = re.split(r"\s*第\s*[\d一二三四五六七八九十]{1,3}\s*季|\s+(?=[A-Za-z0-9])", result["name"])[0].strip()
    return name if len(re.findall(r"[\u4e00-\u9fff]", name)) > 1 else ""


def original_name(result):
    """The name after the Chinese one. Empty if that isn't in Latin letters."""
    name = re.sub(r"^.*[\u3000-\u9fff\uac00-\ud7af]", "", result["name"]).strip(" -:\uff1a")
    return name if re.search(r"[A-Za-z]", name) else ""


def season_in_chinese(number):
    """第二季, as SubHD writes it"""
    ones = "一二三四五六七八九"
    tens = ("" if number < 10 else "十" if number < 20 else ones[number // 10 - 1] + "十")
    return f"第{tens}{ones[number % 10 - 1] if number % 10 else ''}季"


def address(result):
    return f"{SITE}/a/{result['id']}"


def suitable(result):
    """Traditional Chinese, and neither from Hong Kong nor for a dubbed version."""
    return "繁体" in result["languages"] and bool(result["kinds"]) and not OTHERS.search(result["title"])