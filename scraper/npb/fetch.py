"""NPB 기록 수집기 — NPB 공식 기록 페이지(npb.jp/bis/연도/stats/)에서 팀별 개인 타격·투구·수비 표를 받아서
KBO 원본과 같은 모양으로 시즌마다 data/npb/연도.json 에 저장해요.

  python3 scraper/npb/fetch.py                  # 올해 시즌만
  python3 scraper/npb/fetch.py --years 2015-2026
  python3 scraper/npb/fetch.py --all            # 1950년부터 시도 (페이지가 없는 해는 건너뜀)
  python3 scraper/npb/fetch.py --no-box         # 경기별 박스스코어는 건너뛰기 (빠르지만 선발·QS·투구수·구장보정 없음)

시즌 합계 페이지에는 선발 등판 수가 없어서, 정규시즌 경기마다 박스스코어(npb.jp/scores/…/box.html)를 읽어
선발(각 팀 첫 투수)·퀄리티스타트·투구 수·구장 보정용 점수를 모아요. 시즌당 경기 페이지 약 860개라 시간이 걸려요.

표준 라이브러리만 써요. 표는 일본어 머리글(試合, 打席 …)을 보고 열을 찾기 때문에 열 순서가 바뀌어도 괜찮아요.
주의: 이 코드는 npb.jp 에 직접 접속해 보지 못한 채 작성했어요. 첫 실행 로그에서 "표를 못 찾음"이 나오면
그 해 페이지 구조가 예상과 다른 거라 parse 부분을 고쳐야 해요.
"""
import json, os, re, sys, time, datetime, unicodedata
import importlib.util
import types
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

BASE = "https://npb.jp/bis/{y}/stats/"
SITE = "https://npb.jp"
BOX_THREADS = 3       # a few pages at a time, each worker still pauses between requests
BOX_MIN_SHARE = 0.9   # use box-score totals only when at least 90% of listed games were read
OUT = os.path.join(os.path.dirname(__file__), "..", "..", "data", "npb")  # data/npb/연도.json
FIRST = 1950

TEAM_KO = {"g": "요미우리", "t": "한신", "c": "히로시마", "db": "DeNA", "s": "야쿠르트", "d": "주니치",
           "h": "소프트뱅크", "f": "닛폰햄", "m": "롯데", "l": "세이부", "e": "라쿠텐", "b": "오릭스",
           "bs": "오릭스", "bu": "긴테쓰", "yb": "요코하마"}
POS_KO = {"投手": "투수", "捕手": "포수", "一塁手": "1루수", "二塁手": "2루수", "三塁手": "3루수", "遊撃手": "유격수",
          "外野手": "외야수"}

# Japanese header -> our column name
BAT = {"試合": "G", "打席": "PA", "打数": "AB", "得点": "R", "安打": "H", "二塁打": "2B", "三塁打": "3B",
       "本塁打": "HR", "塁打": "TB", "打点": "RBI", "盗塁": "SB", "盗塁刺": "CS", "犠打": "SAC", "犠飛": "SF",
       "四球": "BB", "故意四": "IBB", "死球": "HBP", "三振": "SO", "併殺打": "GDP"}
PIT = {"登板": "G", "勝利": "W", "敗北": "L", "セーブ": "SV", "ホールド": "HLD", "完投": "CG", "完封勝": "SHO",
       "打者": "TBF", "投球回": "IP", "安打": "H", "本塁打": "HR", "四球": "BB", "故意四": "IBB", "死球": "HBP",
       "三振": "SO", "暴投": "WP", "ボーク": "BK", "失点": "R", "自責点": "ER", "先発": "GS",
       "ホール": "HLD"}  # older pages write ホールド as ホ｜ル
FLD = {"試合": "G", "刺殺": "PO", "補殺": "A", "失策": "E", "併殺": "DP", "捕逸": "PB",
       "企図数": "SBA", "許盗塁": "SB", "盗塁刺": "CS"}
HB = ["G", "PA", "AB", "R", "H", "2B", "3B", "HR", "TB", "RBI", "SAC", "SF", "BB", "IBB", "HBP", "SO", "GDP", "SB", "CS"]
PB = ["IP", "G", "W", "L", "SV", "HLD", "H", "HR", "BB", "HBP", "SO", "R", "ER", "CG", "SHO", "TBF", "IBB", "WP", "BK", "GS",
      "QS", "NP"]
DF = ["POS", "IP", "G", "GS", "PO", "A", "E", "DP", "PB", "SB", "CS"]
INN_PER_G = 7.5  # NPB fielding has no innings: games x 7.5 as a rough estimate (only used for positional share)

errors, warnings = [], []
NO_BOX = False


def fetch(url):
    for a in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 BaseballSaber/1.0"})
            with urllib.request.urlopen(req, timeout=40) as r:
                raw = r.read()
                cs = r.headers.get_content_charset()
            if not cs:
                m = re.search(rb'charset=["\']?([\w-]+)', raw[:2000])
                cs = m.group(1).decode() if m else "utf-8"
            time.sleep(0.4)  # be polite: one request at a time
            return raw.decode(cs, errors="replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if a == 2:
                errors.append(f"{url}: {e}")
        except Exception as e:  # noqa: BLE001
            if a == 2:
                errors.append(f"{url}: {e}")
        time.sleep(2 * (a + 1))
    return None


class Tables(HTMLParser):
    """Every <table> as rows of cells; a cell = (text, href, colspan). Also remembers the text before each table."""

    def __init__(self):
        super().__init__()
        self.tables, self.stack, self.text_before = [], [], []
        self.cell = None
        self.recent = ""

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == "table":
            self.stack.append({"rows": [], "before": self.recent.strip()[-40:]})
        elif tag == "tr" and self.stack:
            self.stack[-1]["rows"].append([])
        elif tag in ("td", "th") and self.stack:
            self.cell = ["", None, int(a.get("colspan") or 1)]
        elif tag == "a" and self.cell is not None and a.get("href"):
            self.cell[1] = a["href"]

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None and self.stack:
            if not self.stack[-1]["rows"]:
                self.stack[-1]["rows"].append([])
            self.stack[-1]["rows"][-1].append((re.sub(r"\s+", " ", self.cell[0]).strip(), self.cell[1], self.cell[2]))
            self.cell = None
        elif tag == "table" and self.stack:
            self.tables.append(self.stack.pop())
            self.recent = ""

    def handle_data(self, d):
        if self.cell is not None:
            self.cell[0] += d
        else:
            self.recent = (self.recent + d)[-200:]


def flat_innings(html):
    """box scores put innings in a little table inside the cell (<th>5</th><td>.2</td>): turn it into plain
    text '5 .2', else the cell is lost and every later column moves one to the left (hits read as innings)."""
    def one(m):
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>|&nbsp;", " ", m.group(0))).strip()
        return f" {t} " if re.fullmatch(r"\d*\s*(\.\s*\d|\+)?", t) else m.group(0)
    return re.sub(r"<table\b[^>]*>(?:(?!<table\b).)*?</table>", one, html, flags=re.S | re.I)


def parse_tables(html):
    html = flat_innings(html)
    p = Tables()
    p.feed(html)
    return p.tables


def head_text(t):
    """header label as one word: '勝 利' -> '勝利', 'セ｜ブ' -> 'セーブ'."""
    return re.sub(r"\s+", "", t).replace("｜", "ー")


NAME_HEADS = {"選手", "投手", "打者"}


def head_index(row):
    """header cells -> list of (name, start index in data rows, width).
    An unlabeled cell right after 投球回/投回 is the innings fraction column (older pages) and joins it."""
    out, i = [], 0
    for text, _, span in row:
        t = head_text(text)
        if not t and out and out[-1][0] in ("投球回", "投回"):
            out[-1] = (out[-1][0], out[-1][1], out[-1][2] + span)
        else:
            out.append((t, i, span))
        i += span
    return out


def is_head(row):
    return any(head_text(c[0]) in NAME_HEADS or re.fullmatch(r"【.+】", head_text(c[0])) for c in row)


def stat_rows(table, wanted):
    """-> list of (name, playerId, {col: value}, position or None).
    A header row names the player column (選手 / 投手 / 打者, or 【一塁手】 on fielding pages, which also gives
    the position for the rows under it); a table may hold several header rows."""
    out = []
    head = name_at = pos = None
    for r in (r for r in table["rows"] if r):
        if is_head(r):
            new = head_index(r)
            # later 【二塁手】 rows on old fielding pages leave the stat labels blank: keep the first labels
            if head and not any(t and t not in NAME_HEADS and not t.startswith("【") for t, _, _ in new):
                new = [(t2 if t2 and (t2 in NAME_HEADS or t2.startswith("【")) else t1, s1, w1)
                       for (t1, s1, w1), (t2, _, _) in zip(head, new)]
            head = new
            for t, s_, w in head:
                if t in NAME_HEADS or re.fullmatch(r"【.+】", t):
                    name_at = s_ + w - 1  # 【一塁手】 spans the mark column and the name column
                    m = re.fullmatch(r"【(.+)】", t)
                    pos = POS_KO.get(m.group(1)) if m else pos
                    break
            continue
        if head is None:
            continue
        flat = []
        for text, href, span in r:
            flat.append((text, href))
            flat += [("", None)] * (span - 1)
        if len(flat) <= name_at or not flat[name_at][0] or "計" in flat[name_at][0]:
            continue
        name, href = flat[name_at]
        name = name.lstrip("*+ ").replace("\u3000", " ").strip()
        m = re.search(r"/players/(\d+)", href or "")
        pid = m.group(1) if m else "npb-" + name.replace(" ", "")
        vals = {}
        for t, s_, w in head:
            col = wanted.get(t)
            if not col or s_ >= len(flat):
                continue
            v = " ".join(flat[k][0] for k in range(s_, min(s_ + w, len(flat))) if flat[k][0])
            vals[col] = v.replace(",", "") if col == "IP" else v.replace(",", "").replace(" ", "")
        out.append((name, pid, vals, pos))
    return out


def ip_str(v):
    """'123.1' / '123 .1' / '123 1' / '123 1/3' / '123+' -> '123 1/3' (what process.ip_outs reads)."""
    v = str(v or "0").replace("+", "").replace(" .", ".").strip()
    if v.startswith("."):
        v = "0" + v
    m = re.match(r"^(\d+)(?:[ .](\d)(?:/3)?)?$", v)
    if not m:
        m2 = re.match(r"^(\d)/3$", v)
        return f"0 {m2.group(1)}/3" if m2 else "0"
    frac = m.group(2)
    return m.group(1) + (f" {frac}/3" if frac and frac != "0" else "")


def table(fields):
    return {"head": ["_", "_", "_"] + fields, "teams": [], "rows": []}

# ---------- box scores: starters, quality starts, pitch counts, park runs ----------
NAMES_FILE = os.path.join(OUT, "_players.json")  # player id -> full name, kept between runs
_names, _names_dirty = {}, False


def norm(name):
    return re.sub(r"[\s　*+]", "", name or "")


def match_key(name):
    """name form both pages agree on: player pages write foreigners as 'Ｔ．バウアー', season tables as 'バウアー'."""
    n = unicodedata.normalize("NFKC", norm(name))
    return re.sub(r"^([A-Za-z]+\.)+", "", n)


def player_name(pid):
    """full name from the player page title: '井上 温大（読売ジャイアンツ） | 個人年度別成績 | NPB.jp …'"""
    global _names_dirty
    if pid in _names:
        return _names[pid]
    html = fetch(f"{SITE}/bis/players/{pid}.html") or ""
    m = re.search(r"<title>\s*([^<（(|]+)", html)
    _names[pid] = norm(m.group(1)) if m else ""
    _names_dirty = True
    return _names[pid]


def game_urls(y):
    """regular-season game pages -> list of paths.
    2016~: monthly schedules link /scores/<y>/<mmdd>/<home>-<away>-<n>/ (box score at …/box.html)
    2005~2015: monthly calendars link /bis/<y>/games/s<digits>.html (one page per game, box score included)"""
    seen = set()
    for mm in range(3, 12):
        html = fetch(f"{SITE}/games/{y}/schedule_{mm:02d}_detail.html")
        if html:
            seen.update(re.findall(rf"/scores/{y}/\d{{4}}/[a-z]+-[a-z]+-\d+/", html))
    if not seen:
        for mm in range(3, 12):
            html = fetch(f"{SITE}/bis/{y}/calendar/index_{mm:02d}.html")
            if html:
                seen.update(re.findall(rf"/bis/{y}/games/s\d+\.html", html))
    return sorted(seen)


def pitcher_tables(html, name_head):
    """box-score pitcher tables in page order -> list of rows (name cell, href, {header: text})."""
    out = []
    for t in parse_tables(html):
        rows = [r for r in t["rows"] if r]
        hi = next((i for i, r in enumerate(rows) if any(head_text(c[0]) in ("投球回", "投回") for c in r)
                   and any(head_text(c[0]).startswith("自責") for c in r)), None)
        if hi is None:
            continue
        head = head_index(rows[hi])
        name_at = next((s_ for t_, s_, _ in head if t_ == name_head), 1)  # old pages: unlabeled 2nd column
        block = []
        for r in rows[hi + 1:]:
            flat = []
            for text, href, span in r:
                flat.append((text, href))
                flat += [("", None)] * (span - 1)
            if name_at >= len(flat):
                continue
            vals = {t_: " ".join(flat[k][0] for k in range(s_, min(s_ + w_, len(flat))) if flat[k][0])
                    for t_, s_, w_ in head}
            block.append((flat[name_at][0], flat[name_at][1], vals))
        out.append(block)
    return out


def parse_box_new(html, path):
    """2016~ box.html -> {"h", "a", "runs", "b": [away block, home block]}; block item = [key, outs, ER, R, pitches]."""
    home, away = re.search(r"/([a-z]+)-([a-z]+)-\d+/$", path).groups()
    blocks, cur = [], []
    for table in pitcher_tables(html, "投手"):
        for name, href, v in table:
            if "計" in name:  # team total ends one club's pitchers
                if cur:
                    blocks.append(cur)
                cur = []
                continue
            m = re.search(r"/players/(\d+)", href or "")
            if m:
                cur.append(["id:" + m.group(1), ip_outs(ip_str(v.get("投球回"))), num(v.get("自責点")),
                            num(v.get("失点")), num(v.get("投球数"))])
        if cur:
            blocks.append(cur)
            cur = []
    if len(blocks) != 2:
        return None
    return {"h": home, "a": away, "runs": sum(p[3] for b in blocks for p in b), "b": blocks, "v": 4}


def parse_box_old(html):
    """2005~2015 game page, pitchers by short name (no player links, no pitch counts).
    Clubs come from the flag images: flag<year>_<code>_1m marks the batting/pitching sections, visiting club
    first (same order as the pitcher tables). The score board flags (_1l) list the winner first, not the home club."""
    if "公式戦" not in (re.search(r"<title>([^<]*)", html) or [None, ""])[1]:
        return {"skip": True}  # all-star game, Japan Series, …
    sides = re.findall(r"flag\d{4}_([a-z]+)_1m\.", html)[:2]  # [visitor, home]
    runs = [int(x) for x in re.findall(r'class="gmboxrun"[^>]*>\s*(\d+)', html)]
    tables = [b for b in pitcher_tables(html, None) if b]
    if len(sides) < 2 or len(runs) < 2 or len(tables) != 2:
        return None
    blocks = [[["nm:" + re.sub(r"^[●○ＨＳHS\s]+", "", n).strip(), ip_outs(ip_str(v.get("投回"))), num(v.get("自責")), 0, 0]
               for n, _, v in t if n.strip()] for t in tables]
    # "12回戦" = 12th meeting of these two clubs; the count starts again at 1 in the playoffs / Climax Series /
    # Japan Series, which the old pages also label 公式戦
    n = re.search(r'class="gmdivnumber"[^>]*>\s*(\d+)回戦', html)
    return {"h": sides[1], "a": sides[0], "runs": runs[0] + runs[1], "b": blocks, "v": 3,
            "n": int(n.group(1)) if n else None}


def num(v):
    try:
        return int(re.sub(r"[^\d]", "", str(v)) or 0)
    except ValueError:
        return 0


def ip_outs(s):
    whole, _, frac = s.partition(" ")
    return int(whole or 0) * 3 + (int(frac[0]) if frac else 0)


def short_hits(block, names):
    """how many short box-score names ('石川', '田中浩') fit one of these full names"""
    n = 0
    for key, *_ in block:
        short = match_key(key[3:])
        n += any(k == short or k.startswith(short) for k in names)
    return n


CENTRAL = {"g", "t", "c", "d", "s", "db", "yb"}


def not_league(res):
    """paths of games in [(path, game)] that do not count for the regular season:
    - playoffs / Climax Series: the meeting number of the two clubs starts again at 1 after twenty-odd meetings
    - Japan Series: clubs of different leagues from October on (interleague play is over by July)
    - called-off games (2016~): the replay has the same meeting number, only the last one counts"""
    def day(p):
        return p.split("/")[3] if p.startswith("/scores/") else re.search(r"/s\d{4}(\d{4})", p).group(1)

    top, post_pairs, seen, out = {}, set(), {}, []
    for p, g in sorted(((p, g) for p, g in res if g and not g.get("skip")), key=lambda x: (day(x[0]), x[0])):
        pair = frozenset((g["h"], g["a"]))
        new = p.startswith("/scores/")
        n = int(re.search(r"-(\d+)/$", p).group(1)) if new else g.get("n")
        japan = day(p) >= "1001" and (g["h"] in CENTRAL) != (g["a"] in CENTRAL)
        if japan or pair in post_pairs or (n is not None and top.get(pair, 0) - n >= 10):
            post_pairs.add(pair)
            out.append(p)
            continue
        if n is not None:
            top[pair] = max(n, top.get(pair, 0))
            if new and (pair, n) in seen:
                out.append(seen[(pair, n)])
            seen[(pair, n)] = p
    return out


def box_season(y, codes, names_by_team=None):
    """GS / QS / pitches per (team, player key) plus park runs; None when box scores are missing for this season.
    player key = 'id:<number>' (2016~, full name looked up later) or 'nm:<short name>' (2005~2015)."""
    games = [g for g in game_urls(y)  # 2016~ paths name both clubs: drop all-star games (cl-pl) before fetching
             if not g.startswith("/scores/") or set(re.search(r"/([a-z]+)-([a-z]+)-\d+/$", g).groups()) <= codes]
    if not games:
        print(f"[{y}] 경기 일정/박스스코어 없음 — 선발은 추정값을 써요", flush=True)
        return None

    # games already read in an earlier run are kept in data/npb/_box_<year>.json, so the daily update
    # only opens new games instead of all ~860 pages again
    cache_file = os.path.join(OUT, f"_box_{y}.json")
    cache = json.load(open(cache_file, encoding="utf-8")) if os.path.exists(cache_file) else {}
    for k, v in list(cache.items()):  # first cache format: [away block, home block] with bare player ids
        if isinstance(v, list):
            home, away = re.search(r"/([a-z]+)-([a-z]+)-\d+/$", k).groups()
            b = [[["id:" + p[0]] + p[1:] for p in blk] for blk in v]
            cache[k] = {"h": home, "a": away, "runs": sum(p[3] for blk in b for p in blk), "b": b}

    def one(path):
        c = cache.get(path)
        # old-format games read before the meeting number was kept: September on may be postseason, read again
        late = path.startswith("/bis/") and re.search(r"/s\d{4}(\d{2})", path) and int(re.search(
            r"/s\d{4}(\d{2})", path).group(1)) >= 9
        new = path.startswith("/scores/")
        wrong = new and c and c.get("v") != 4  # read before flat_innings(): hits stored as innings, no earned runs
        if c and not wrong and not (late and not c.get("skip") and "n" not in c):
            return path, c
        html = fetch(SITE + path + ("box.html" if new else ""))
        try:
            return path, (parse_box_new(html, path) if new else parse_box_old(html)) if html else None
        except Exception as e:  # noqa: BLE001 — one odd page must not stop the season
            warnings.append(f"{path}: {e}")
            return path, None

    with ThreadPoolExecutor(BOX_THREADS) as ex:
        res = [(p, g) for p, g in ex.map(one, games)]
    # games read before the fix took home/visitor from the score board (winner first): set the sides again by
    # which club's pitchers the names belong to, instead of opening every page again
    for p, g in res:
        if g and p.startswith("/bis/") and not g.get("skip") and not g.get("v") and names_by_team:
            a, h = g["a"], g["h"]
            keep = short_hits(g["b"][0], names_by_team.get(a, [])) + short_hits(g["b"][1], names_by_team.get(h, []))
            swap = short_hits(g["b"][0], names_by_team.get(h, [])) + short_hits(g["b"][1], names_by_team.get(a, []))
            if swap > keep:
                g["a"], g["h"] = h, a
            g["v"] = 2
    json.dump({p: g for p, g in res if g}, open(cache_file, "w", encoding="utf-8"),
              ensure_ascii=False, separators=(",", ":"))
    for p in not_league(res):
        next(g for q, g in res if q == p)["post"] = True
    n_post = sum(1 for _, g in res if g and g.get("post"))
    res = [(p, g) for p, g in res if not (g and g.get("post"))]
    # only games between this season's clubs (the schedules also list all-star games, cl-pl)
    played = [g for _, g in res if g and not g.get("skip") and g["h"] in codes and g["a"] in codes]
    tot, park = {}, {}
    for g in played:
        for tm, b in ((g["a"], g["b"][0]), (g["h"], g["b"][1])):
            for i, (key, outs, er, r, np_) in enumerate(b):
                v = tot.setdefault((tm, key), [0, 0, 0])
                v[2] += np_
                if i == 0:
                    v[0] += 1
                    v[1] += int(outs >= 18 and er <= 3)
        for tm, ishome in ((g["h"], True), (g["a"], False)):
            v = park.setdefault(tm, [0, 0, 0, 0])
            if ishome:
                v[0] += 1; v[1] += g["runs"]
            else:
                v[2] += 1; v[3] += g["runs"]
    # old calendars also link non-league games (all-star, Japan Series): count only parsed league games
    listed = len([1 for p, g in res if g is None or (not g.get("skip") and g["h"] in codes and g["a"] in codes)])
    share = len(played) / max(1, listed)
    print(f"[{y}] 박스스코어 {len(played)}/{listed}경기 읽음 ({share:.0%})"
          + (f" · 포스트시즌·취소 {n_post}경기 제외" if n_post else ""), flush=True)
    if share < BOX_MIN_SHARE:
        warnings.append(f"{y}: box scores read {len(played)}/{listed} — not used")
        return None
    return {"tot": tot, "park": park, "outs": sum(p[1] for g in played for b in g["b"] for p in b)}


def season(y):
    idx = fetch(BASE.format(y=y))
    if not idx:
        print(f"[{y}] 기록 페이지 없음 — 건너뜀", flush=True)
        return None
    codes = sorted(set(re.findall(r"idb1_([a-z]+)\.html", idx)))
    if not codes:
        print(f"[{y}] 팀별 개인 기록 링크를 못 찾음 — 건너뜀", flush=True)
        warnings.append(f"{y}: no idb1_ links on index")
        return None
    hb, pb, df = table(HB), table(PB), table(DF)
    for c in codes:
        tname = TEAM_KO.get(c, c.upper())
        for kind, wanted, tgt in (("idb1", BAT, hb), ("idp1", PIT, pb)):
            html = fetch(BASE.format(y=y) + f"{kind}_{c}.html")
            if not html:
                warnings.append(f"{y} {kind}_{c}: page missing")
                continue
            got = []
            for t in parse_tables(html):
                got += stat_rows(t, wanted)
            if not got:
                warnings.append(f"{y} {kind}_{c}: 표를 못 찾음")
            for name, pid, v, _ in got:
                lead = [pid, c, name, tname]
                if kind == "idb1":
                    tgt["rows"].append(lead + [v.get(f, 0) for f in HB])
                else:
                    tgt["rows"].append(lead + [ip_str(v.get("IP"))] + [v.get(f, 0) for f in PB[1:]])
        html = fetch(BASE.format(y=y) + f"idf1_{c}.html")
        if html:
            for t in parse_tables(html):
                # position: a 【一塁手】 header row inside the table (2005~2024 pages),
                # or else the last position word written before the table
                hits = [(t["before"].rfind(k), v) for k, v in POS_KO.items() if k in t["before"]]
                before_pos = max(hits)[1] if hits else None
                for name, pid, v, row_pos in stat_rows(t, FLD):
                    pos = row_pos or before_pos
                    if not pos:
                        continue
                    g = float(v.get("G") or 0)
                    df["rows"].append([pid, c, name, tname, pos, str(round(g * INN_PER_G)), v.get("G", 0), 0,
                                       v.get("PO", 0), v.get("A", 0), v.get("E", 0), v.get("DP", 0), v.get("PB", 0),
                                       v.get("SB", 0), v.get("CS", 0)])
    out = {f"hb1{y}": hb, f"pb1{y}": pb}
    if df["rows"]:
        out[f"def{y}"] = df
    names_by_team = {}
    for r in pb["rows"]:
        names_by_team.setdefault(r[1], []).append(match_key(r[2]))
    box = None if NO_BOX else box_season(y, set(codes), names_by_team)
    if box:
        # put GS / QS / pitches into the pitching lines
        #   'id:' keys: full name from the player page -> same team + same name, else the only pitcher with that name
        #   'nm:' keys: short box-score name ('石川', '田中浩') -> the one pitcher on that team whose name starts so
        gi, qi, ni = (4 + PB.index(f) for f in ("GS", "QS", "NP"))  # row = id, team, name, team name, *PB
        rows_by_team, rows_by_name = {}, {}
        for r in pb["rows"]:
            r[gi] = r[qi] = r[ni] = 0
            rows_by_team.setdefault(r[1], []).append(r)
            rows_by_name.setdefault(match_key(r[2]), []).append(r)

        def common(a, b):
            """length of the longest run of characters both names share"""
            best = 0
            for i in range(len(a)):
                for j in range(i + best + 1, len(a) + 1):
                    if a[i:j] in b:
                        best = j - i
                    else:
                        break
            return best

        def renamed(team, nm):
            """player pages show the current registered name (金子千尋, 博志), season tables the name used then
            (金子弌大, 鈴木博志): the one pitcher on the team sharing the most characters (at least 2,
            or a one-word name wholly inside the other)"""
            scored = []
            for r in team:
                k = match_key(r[2])
                sc = common(nm, k)
                if sc >= 2 or (sc and (k in nm or nm in k)):
                    scored.append((sc, r))
            if not scored:
                return []
            top = max(sc for sc, _ in scored)
            return [r for sc, r in scored if sc == top]

        # player numbers found by history.link() in an earlier run: (club, number) -> name in this season's tables
        lf = os.path.join(OUT, "_links.json")
        known = json.load(open(lf, encoding="utf-8")).get(str(y), {}) if os.path.exists(lf) else {}
        known = {(k.split("|", 1)[0], pid): k.split("|", 1)[1] for k, pid in known.items()}

        def find(tm, key):
            kind, val = key.split(":", 1)
            team = rows_by_team.get(tm, [])
            if kind == "id" and (tm, val) in known:
                hit = [r for r in team if r[2] == known[(tm, val)]]
                if len(hit) == 1:
                    return hit[0]
            if kind == "id":
                full = player_name(val)
                exact = unicodedata.normalize("NFKC", norm(full))  # keeps initials: Ｋ．ジョンソン ≠ ＤＪ．ジョンソン
                hit = [r for r in team if unicodedata.normalize("NFKC", norm(r[2])) == exact]
                nm = match_key(full)
                hit = hit or [r for r in team if match_key(r[2]) == nm] or rows_by_name.get(nm, [])
                if not hit:
                    hit = renamed(team, nm)
            else:
                short = match_key(val)
                hit = [r for r in team if match_key(r[2]) == short]
                if not hit:
                    hit = [r for r in team if match_key(r[2]).startswith(short)
                           and short.startswith(match_key(r[2].split(" ")[0]))]
            return hit[0] if len(hit) == 1 else None

        outs = sum(ip_outs(str(r[4 + PB.index("IP")])) for r in pb["rows"])
        print(f"[{y}] 이닝 확인: 박스스코어 {box['outs'] // 3} · 시즌 기록 {outs // 3}", flush=True)
        if abs(box["outs"] - outs) > 0.01 * outs:
            warnings.append(f"{y}: box-score innings {box['outs'] // 3} != season innings {outs // 3}")
        left, hit_rows = {}, set()
        for (tm, key), v in box["tot"].items():
            r = find(tm, key)
            if r is None:
                if v[0]:
                    left[(tm, key)] = v
                continue
            r[gi] += v[0]; r[qi] += v[1]; r[ni] += v[2]
            hit_rows.add(id(r))
        matched = len(hit_rows)
        box["tot"] = left
        left = [k for k, v in box["tot"].items() if v[0]]
        if left:
            warnings.append(f"{y}: starters not matched to a pitcher line: {left[:10]}")
        print(f"[{y}] 선발·QS·투구수 연결: 투수 {matched}명 · 못 맞춘 선발 투수 {len(left)}명", flush=True)
        out[f"park{y}"] = box["park"]
    print(f"[{y}] 팀 {len(codes)} · 타자 {len(hb['rows'])} · 투수 {len(pb['rows'])} · 수비 {len(df['rows'])}",
          flush=True)
    return out if hb["rows"] and pb["rows"] else None


def main():
    this_year = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).year
    args = sys.argv[1:]
    years = [this_year]
    if "--all" in args:
        years = list(range(FIRST, this_year + 1))
    if "--years" in args:
        a, _, b = args[args.index("--years") + 1].partition("-")
        years = list(range(int(a), int(b or a) + 1))
    global NO_BOX, _names
    NO_BOX = "--no-box" in args
    os.makedirs(OUT, exist_ok=True)
    if os.path.exists(NAMES_FILE):
        _names = json.load(open(NAMES_FILE, encoding="utf-8"))
    done = 0
    old = [y for y in years if y < 2005]
    spec = importlib.util.spec_from_file_location("npb_history", os.path.join(os.path.dirname(
        os.path.abspath(__file__)), "history.py"))
    hist = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hist)
    hist.F = types.SimpleNamespace(**globals())  # share this run's folder, request pacing and warning lists
    if old:  # no season pages before 2005: build those seasons from the player pages (history.py)
        done += hist.build(old)
        years = [y for y in years if y >= 2005]
    for y in years:
        got = season(y)
        if got is None:
            continue
        json.dump(got, open(os.path.join(OUT, f"{y}.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        done += 1
        if _names_dirty:  # save after every season so a long run that stops halfway keeps what it learned
            json.dump(_names, open(NAMES_FILE, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    hist.link(years)  # season tables have no player numbers: find them on the player pages
    spec = importlib.util.spec_from_file_location("npb_post", os.path.join(os.path.dirname(
        os.path.abspath(__file__)), "post.py"))
    post = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(post)
    post.F, post.H = hist.F, hist
    post.collect(old + years)
    meta = {"scrapedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "errors": errors[:50], "warnings": warnings[:100], "source": "npb.jp"}
    json.dump(meta, open(os.path.join(OUT, "_meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"저장: {os.path.normpath(OUT)}/ · 시즌 {done}개 · 실패 {len(errors)}개")
    # official name readings for the Korean names, a part of the players each run (never fails the season update)
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
        import names_ko
        names_ko.fetch(1500)
    except Exception as e:  # noqa: BLE001
        print(f"이름 읽기는 건너뜀: {e}")


if __name__ == "__main__":
    main()
