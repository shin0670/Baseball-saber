"""선수 이름 한국어 표기 (MLB·NPB).

process.py 가 계산할 때 이 파일의 korean() 을 불러서 이름을 바꿔요. 원래 이름은 검색용으로 index.json 에 남겨요.

  data/names/mlb.json         선수 번호 → 한국어 이름
  data/names/npb.json         선수 번호 → 한국어 이름
  data/names/npb_status.json  fix: 손으로 확인한 이름(그대로 씀), check: 읽기를 추정한 이름(공식 읽기를 먼저 받을 대상)
  data/names/npb_kana.json    npb.jp 선수 페이지의 공식 읽기 (아래 fetch 가 채움)
  data/names/en_words.json    영어 이름 단어 → 한국어 (표에 없는 새 MLB 선수용)

이름이 마음에 안 들면 mlb.json / npb.json 에서 그 선수 줄만 고치면 돼요.
(NPB 는 npb_status.json 의 fix 에 번호를 넣어야 공식 읽기로 다시 덮이지 않아요.)

  python3 scraper/names_ko.py fetch              # NPB 공식 읽기 받기 (한 번에 1500명까지)
  python3 scraper/names_ko.py fetch --limit 200
"""
import html as H
import json, os, re, sys, unicodedata

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DIR = os.path.join(ROOT, "data", "names")
SUFFIX = {"jr.": "주니어", "jr": "주니어", "sr.": "시니어", "ii": "2세", "iii": "3세", "iv": "4세"}


def read(name, default=None):
    try:
        with open(os.path.join(DIR, name), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {} if default is None else default


# ---------- 일본어 읽기 → 한글 (외래어 표기법) ----------
# 가나 + 한글, 뒤 글자가 있으면 (말머리가 아닐 때, 말머리일 때)
_TABLE = """
ア아 イ이 ウ우 エ에 オ오 カ카가 キ키기 ク쿠구 ケ케게 コ코고 サ사 シ시 ス스 セ세 ソ소 タ타다 チ치지 ツ쓰
テ테데 ト토도 ナ나 ニ니 ヌ누 ネ네 ノ노 ハ하 ヒ히 フ후 ヘ헤 ホ호 マ마 ミ미 ム무 メ메 モ모 ヤ야 ユ유
ヨ요 ラ라 リ리 ル루 レ레 ロ로 ワ와 ヲ오 ヰ이 ヱ에 ガ가 ギ기 グ구 ゲ게 ゴ고 ザ자 ジ지 ズ즈 ゼ제 ゾ조
ダ다 ヂ지 ヅ즈 デ데 ド도 バ바 ビ비 ブ부 ベ베 ボ보 パ파 ピ피 プ푸 ペ페 ポ포 ヴ부 キャ캬갸 キュ큐규
キョ쿄교 シャ샤 シュ슈 ショ쇼 チャ차자 チュ추주 チョ초조 ニャ냐 ニュ뉴 ニョ뇨 ヒャ햐 ヒュ휴 ヒョ효 ミャ먀
ミュ뮤 ミョ묘 リャ랴 リュ류 リョ료 ギャ갸 ギュ규 ギョ교 ジャ자 ジュ주 ジョ조 ビャ뱌 ビュ뷰 ビョ뵤 ピャ퍄
ピュ퓨 ピョ표 シェ셰 ジェ제 チェ체 ティ티 ディ디 トゥ투 ドゥ두 ファ파 フィ피 フェ페 フォ포 ウィ위 ウェ웨
ウォ워 ヴァ바 ヴィ비 ヴェ베 ヴォ보
"""
MORA = {}
for _x in _TABLE.split():
    _k = re.match("[ァ-ヶ]+", _x).group()
    _h = _x[len(_k):]
    MORA[_k] = (_h[-1], _h[0])  # (첫 글자일 때는 예사소리, 그 밖에는 거센소리)


def vowel(c):
    return (ord(c) - 0xAC00) % 588 // 28


def is_open(c):
    return (ord(c) - 0xAC00) % 28 == 0


def kana_to_ko(s):
    s = unicodedata.normalize("NFKC", s)
    s = "".join(chr(ord(c) + 96) if "ぁ" <= c <= "ゖ" else c for c in s).replace("ー", "")
    out, i, first = "", 0, True
    while i < len(s):
        if s[i] in "ンッ":
            if out and is_open(out[-1]):
                out = out[:-1] + chr(ord(out[-1]) + (4 if s[i] == "ン" else 19))
            i += 1
            continue
        k = s[i:i + 2] if s[i:i + 2] in MORA else s[i]
        if k not in MORA:
            return None
        # 장음(おう·うう·おお)은 적지 않아요. 다만 井上·堀内·福浦·妹尾처럼 새 말이 う/お로 시작하면 적어요.
        if out and is_open(out[-1]) and k in ("ウ", "オ"):
            v, rest = vowel(out[-1]), s[i + 1:]
            part = k == "ウ" and rest[:1] in ("チ", "ラ", "エ") and len(rest) <= 2 and s[i - 1] in "ノルクト" and s[:i] != "コ"
            if (k == "ウ" and (v in (12, 17) or v == 8 and not part
                              or v == 13 and not part and s[i - 1] in "ュフスクユ" and rest[:1] not in ("チ", "ラ"))
                    or k == "オ" and v == 8 and i == 1):
                i, first = i + 1, False
                continue
        out += MORA[k][0 if first else 1]
        i, first = i + len(k), False
    return out or None


def plain(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c)).lower()


def from_english(name, words):
    """표에 없는 새 선수: 아는 단어로만 바꿔요. 모르는 단어가 하나라도 있으면 None."""
    out, parts = [], name.split()
    tail = [SUFFIX[plain(p)] for p in parts if plain(p) in SUFFIX]
    parts = [p for p in parts if plain(p) not in SUFFIX]
    for i, p in enumerate(parts):
        k = plain(p)
        if re.fullmatch(r"([a-z]\.?){1,3}", k) and ("." in k or len(k) == 1):
            out.append(k.upper())
            continue
        order = ("first", "last") if i == 0 else ("last", "first")
        ko = next((words.get(t, {}).get(k) for t in order if words.get(t, {}).get(k)), None)
        if ko is None and "-" in k:
            bits = [words.get("last", {}).get(b) for b in k.split("-")]
            ko = "".join(bits) if all(bits) else None
        if ko is None:
            return None
        out.append(ko)
    return " ".join(out + tail) or None


class Korean:
    def __init__(self, league):
        self.league = league
        self.table = read(f"{league}.json")
        self.words = read("en_words.json")
        self.kana = read("npb_kana.json") if league == "npb" else {}
        self.fix = set(read("npb_status.json").get("fix", [])) if league == "npb" else set()
        self.unknown = []

    def __call__(self, pid, name):
        ko = self.table.get(pid)
        if self.league == "npb" and pid not in self.fix:
            got = self.kana.get(pid) or {}
            if got.get("kana"):
                parts = [kana_to_ko(p) for p in got["kana"].split("・")]
                if all(parts):
                    return " ".join(parts)
            if not ko and got.get("en"):
                ko = from_english(got["en"].title(), self.words)
        if not ko and self.league == "mlb":
            ko = from_english(name, self.words)
        if not ko:
            katakana = re.sub(r"^([A-Z]\.)+", "", unicodedata.normalize("NFKC", name)).strip()
            ko = kana_to_ko(katakana) if re.fullmatch("[ァ-ヶー]+", katakana) else None
        if not ko:
            self.unknown.append(name)
        return ko or name


def korean(league):
    return Korean(league) if league in ("mlb", "npb") else lambda pid, name: name


# ---------- npb.jp 공식 읽기 ----------
def parse_reading(page):
    """선수 페이지 → {"kana": "はやかわ・たかひさ"} 또는 외국인 {"en": "JOEY LUCCHESI"}. 못 찾으면 {}."""
    text = [H.unescape(t).strip() for t in re.split(r"<[^>]+>", page)]
    text = [t for t in text if t]
    for t in text:
        if re.fullmatch(r"[ぁ-ゖー]+\s*・\s*[ぁ-ゖー]+", t):
            return {"kana": re.sub(r"\s", "", t)}
    for t in text:
        m = re.fullmatch(r"[ァ-ヶー・＝=\s　．.A-Za-zＡ-Ｚ]+[（(]([A-Z][A-Z .,'\-]+)[)）]", t)
        if m:
            return {"en": m.group(1).strip()}
    return {}


def fetch(limit):
    import importlib.util
    from concurrent.futures import ThreadPoolExecutor
    spec = importlib.util.spec_from_file_location("npb_fetch", os.path.join(ROOT, "scraper", "npb", "fetch.py"))
    F = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(F)
    table, status, kana = read("npb.json"), read("npb_status.json"), read("npb_kana.json")
    fix = set(status.get("fix", []))
    players = {r[0]: (r[10] if len(r) > 10 else r[1]) for r in
               json.load(open(os.path.join(ROOT, "site", "data", "npb", "index.json"), encoding="utf-8"))}
    for p in read_raw_players():
        players.setdefault(*p)
    todo = [i for i in players if re.fullmatch(r"\d{8}", i) and i not in kana and i not in fix]
    # 새 선수 → 추정한 이름 → 나머지. 외국인은 표에 이미 있으면 받을 필요가 없어요.
    foreign = lambda i: re.fullmatch(r"[ァ-ヶー・A-Z. =]+", unicodedata.normalize("NFKC", players[i]))
    todo = [i for i in todo if not (i in table and foreign(i))]
    check = set(status.get("check", []))
    todo.sort(key=lambda i: (i in table, i not in check, i))
    todo, left = todo[:limit], max(0, len(todo) - limit)

    def one(i):
        page = F.fetch(f"{F.SITE}/bis/players/{i}.html")
        return i, parse_reading(page) if page else None
    with ThreadPoolExecutor(3) as ex:
        got = [(i, r) for i, r in ex.map(one, todo) if r is not None]
    found = sum(1 for _, r in got if r)
    print(f"[npb 이름] 확인 {len(todo)}명 · 읽기 찾음 {found}명 · 다음에 {left}명")
    if len(got) >= 20 and found < len(got) * 0.5:
        print("  읽기를 거의 못 찾았어요. 페이지 구조가 달라진 것 같아 저장하지 않아요 (parse_reading 확인).")
        return
    if got:
        kana.update(got)
        with open(os.path.join(DIR, "npb_kana.json"), "w", encoding="utf-8") as f:
            f.write("{\n" + ",\n".join(json.dumps(k) + ":" + json.dumps(v, ensure_ascii=False) for k, v in sorted(kana.items())) + "\n}\n")


def read_raw_players():
    """올해 원본에 새로 나온 선수 (아직 사이트 파일에 없을 수 있음)."""
    d = os.path.join(ROOT, "data", "npb")
    years = sorted(f for f in os.listdir(d) if re.fullmatch(r"\d{4}\.json", f))[-1:]
    for f in years:
        raw = json.load(open(os.path.join(d, f), encoding="utf-8"))
        for k, t in raw.items():
            if k[:3] in ("hb1", "pb1"):
                yield from ((r[0], r[2]) for r in t["rows"])


if __name__ == "__main__":
    if sys.argv[1:2] == ["fetch"]:
        fetch(int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 1500)
    else:
        print(__doc__)
