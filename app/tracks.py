"""Rules for telling subtitle tracks apart. Labels are often wrong, so for text subtitles the words decide."""
import re

# text subtitles, by the names used by ffmpeg, with the file type they are saved as
TEXT = {"subrip": "srt", "srt": "srt", "mov_text": "srt", "webvtt": "srt", "ass": "ass", "ssa": "ass"}
PICTURE = "hdmv_pgs_subtitle"

CANTONESE = re.compile(r"hong ?kong|canton|香港|粵|粤|\bhk\b|\byue\b", re.I)
SIMPLIFIED = re.compile(r"simpl|简|簡體|簡中|\bchs\b|hans\b|\bcn\b|mainland", re.I)
TRADITIONAL = re.compile(r"tradition|繁|\bcht\b|hant\b|taiwan|台灣|臺灣|\btw\b", re.I)
SDH = re.compile(r"\bsdh\b|\bcc\b|hearing", re.I)
COMMENTARY = re.compile(r"comment|評論|解說", re.I)
# Characters that exist in only one of the two scripts, and characters used only in written Cantonese.
ONLY_SIMPLIFIED = set("这说们时会对为来个没过还动问间头见学现长开关东车门让认识谁请话谢爱钱样")
ONLY_TRADITIONAL = set("這說們時會對為來個沒過還動問間頭見學現長開關東車門讓認識誰請話謝愛錢樣")
ONLY_CANTONESE = set("嘅喺咗唔哋嘢啲冇嗰佢咁嚟")
# Mainland wording: two of these hint that a text was converted from Simplified. Tried on 344 Taiwanese subtitles, so words that those use as well
# (網絡, 手機號, 咱們, 項目, 水平) aren't in it.
MAINLAND = ("視頻", "音頻", "軟件", "硬件", "互聯網", "信息", "短信", "質量", "屏幕", "鼠標", "打印", "出租車", "打車", "公交車", "激光", "導彈", "公安", "哥們", "沒門兒", "咱倆",
            "程序員", "數據庫", "智能手機", "充電寶", "西紅柿", "創可貼", "方便麵", "服務器", "攝像頭", "立交橋", "後備箱", "靠譜", "牛逼", "傻逼", "忽悠", "給力", "默認", "激活",
            "登錄", "賬號", "賬戶", "綁定", "優盤", "U盤", "寬帶", "幻燈片", "運營", "反饋", "貓膩", "磨嘰", "估摸", "早上好")
TAIWANESE = ("影片", "軟體", "硬體", "網路", "品質", "計程車", "訊息", "簡訊", "螢幕", "滑鼠", "列印", "雷射", "飛彈", "程式", "資料庫", "伺服器", "帳號", "帳戶", "登入", "隨身碟")


def classify(language, title):
    """Return en, zh (Traditional), check (Chinese, not labelled), or a reason to skip."""
    language, title = (language or "").lower().replace("_", "-"), title or ""
    if language in ("eng", "en") or language.startswith("en-"):
        return "en"
    if language.startswith("yue") or re.fullmatch(r"(zh|cmn)(-hant)?-(hk|mo)", language):
        return "cantonese"
    if language == "chs" or re.fullmatch(r"(zh|cmn)-(hans(-\w+)?|cn|sg)", language):
        return "simplified"
    labelled = language == "cht" or re.fullmatch(r"(zh|cmn)-(hant(-tw)?|tw)", language)
    if labelled or language in ("chi", "zho", "zh", "cmn"):
        if CANTONESE.search(title):
            return "cantonese"
        simplified, traditional = SIMPLIFIED.search(title), TRADITIONAL.search(title)
        if simplified and not traditional:
            return "simplified"
        if labelled or (traditional and not simplified):
            return "zh"
        return "check"
    return "other"


def is_forced(title, flag):
    """Some full SDH tracks carry the forced flag by mistake, so for those only the title counts."""
    if "forced" in title.lower() or title.strip().lower() == "off":  # "Off" = only the foreign-language parts
        return True
    return bool(flag) and not SDH.search(title)


def script_of(text):
    """Decide from the subtitle text itself: traditional, simplified, cantonese or unsure."""
    simplified = sum(c in ONLY_SIMPLIFIED for c in text)
    traditional = sum(c in ONLY_TRADITIONAL for c in text)
    if simplified + traditional < 30:
        return "unsure"
    if traditional >= 10 * max(1, simplified):
        return "cantonese" if sum(c in ONLY_CANTONESE for c in text) > traditional * 0.1 else "traditional"
    return "simplified" if simplified >= 10 * max(1, traditional) else "unsure"


def pick(tracks):
    """Choose one track per language: a full one, else a hearing-impaired one, never a few forced lines.

    Each track is a dict with forced, sdh, index, cues and unlabelled.
    """
    biggest = max((t["cues"] for t in tracks), default=0)
    good = [t for t in tracks if t["cues"] and t["cues"] * 2 >= biggest and (not t["forced"] or t["cues"] >= 200)]
    return min(good, key=lambda t: (t["forced"], t["sdh"], t["unlabelled"], t["index"]), default=None)
