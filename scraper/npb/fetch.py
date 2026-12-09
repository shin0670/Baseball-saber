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
       "三振": "SO", "暴投": "WP", "ボーク": "BK", "失点": "R", "自責点": "ER", "先発": "GS"}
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


def parse_tables(html):
    p = Tables()
    p.feed(html)
    return p.tables


def head_index(row):
    """header cells -> list of (name, start index in data rows, width)."""
    out, i = [], 0
    for text, _, span in row:
        out.append((text.replace(" ", ""), i, span))
        i += span
    return out


def stat_rows(table, wanted):
    """-> list of (name, playerId, {col: value}) from a table whose header contains '選手' (player)."""
    rows = [r for r in table["rows"] if r]
    hi = next((i for i, r in enumerate(rows) if any(c[0].replace(" ", "") == "選手" for c in r)), None)
    if hi is None:
        return []
    head = head_index(rows[hi])
    name_at = next(s for t, s, _ in head if t == "選手")
    out = []
    for r in rows[hi + 1:]:
        flat = []
        for text, href, span in r:
            flat.append((text, href))
            flat += [("", None)] * (span - 1)
        if len(flat) <= name_at or not flat[name_at][0] or flat[name_at][0] in ("計", "合計", "チーム計"):
            continue
        name, href = flat[name_at]
        name = name.lstrip("*+ ").replace("　", " ").strip()
        m = re.search(r"/players/(\d+)", href or "")
        pid = m.group(1) if m else "npb-" + name.replace(" ", "")
        vals = {}
        for t, s, w in head:
            col = wanted.get(t)
            if not col or s >= len(flat):
                continue
            v = " ".join(flat[k][0] for k in range(s, min(s + w, len(flat))) if flat[k][0])
            vals[col] = v.replace(",", "") if col == "IP" else v.replace(",", "").replace(" ", "")
        out.append((name, pid, vals))
    return out


def ip_str(v):
    """'123.1' / '123 .1' / '123 1' / '123 1/3' / '123+' -> '123 1/3' (what process.ip_outs reads)."""
    v = str(v or "0").replace("+", "").replace(" .", ".").strip()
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
    """regular-season game pages from the monthly schedules: (path, home code, away code)."""
    seen = {}
    for mm in range(3, 12):
        html = fetch(f"{SITE}/games/{y}/schedule_{mm:02d}_detail.html")
        if not html:
            continue
        for path, home, away in re.findall(rf"(/scores/{y}/\d{{4}}/([a-z]+)-([a-z]+)-\d+/)", html):
            seen[path] = (home, away)
    return [(p, h, a) for p, (h, a) in sorted(seen.items())]


def box_pitchers(html):
    """-> [away block, home block]; block = list of (playerId, outs, ER, R, pitches) in pitching order."""
    blocks = []
    for t in parse_tables(html):
        rows = [r for r in t["rows"] if r]
        hi = next((i for i, r in enumerate(rows)
                   if any(c[0].replace(" ", "") == "投手" for c in r) and any("投球回" in c[0] for c in r)), None)
        if hi is None:
            continue
        head = head_index(rows[hi])
        col = {t_: (s_, w_) for t_, s_, w_ in head}
        cur = []
        for r in rows[hi + 1:]:
            flat = []
            for text, href, span in r:
                flat.append((text, href))
                flat += [("", None)] * (span - 1)

            def val(h):
                if h not in col:
                    return ""
                s_, w_ = col[h]
                return " ".join(flat[k][0] for k in range(s_, min(s_ + w_, len(flat))) if flat[k][0])

            name = flat[col["投手"][0]] if col["投手"][0] < len(flat) else ("", None)
            if "計" in name[0]:
                if cur:
                    blocks.append(cur)
                cur = []
                continue
            m = re.search(r"/players/(\d+)", name[1] or "")
            if not m:
                continue
            outs = ip_outs(ip_str(val("投球回")))
            cur.append((m.group(1), outs, num(val("自責点")), num(val("失点")), num(val("投球数"))))
        if cur:
            blocks.append(cur)
    return blocks


def num(v):
    try:
        return int(re.sub(r"[^\d]", "", str(v)) or 0)
    except ValueError:
        return 0


def ip_outs(s):
    whole, _, frac = s.partition(" ")
    return int(whole or 0) * 3 + (int(frac[0]) if frac else 0)


def box_season(y, codes):
    """totals per (team, full name) plus park runs; None when box scores are missing for this season."""
    # only games between this season's clubs: the schedule also lists the All-Star games (cl-pl)
    games = [g for g in game_urls(y) if g[1] in codes and g[2] in codes]
    if not games:
        print(f"[{y}] 경기 일정/박스스코어 없음 — 선발은 추정값을 써요", flush=True)
        return None

    # games already read in an earlier run are kept in data/npb/_box_<year>.json, so the daily update
    # only opens new games instead of all ~860 pages again
    cache_file = os.path.join(OUT, f"_box_{y}.json")
    cache = json.load(open(cache_file, encoding="utf-8")) if os.path.exists(cache_file) else {}

    def one(g):
        path, home, away = g
        if len(cache.get(path, [])) == 2:
            return g, cache[path]
        html = fetch(SITE + path + "box.html")
        try:
            return g, (box_pitchers(html) if html else [])
        except Exception as e:  # noqa: BLE001 — one odd page must not stop the season
            warnings.append(f"{path}: {e}")
            return g, []

    with ThreadPoolExecutor(BOX_THREADS) as ex:
        res = list(ex.map(one, games))
    cache = {g[0]: blocks for g, blocks in res if len(blocks) == 2}
    json.dump(cache, open(cache_file, "w", encoding="utf-8"), separators=(",", ":"))
    tot = {}       # (team, name) -> [GS, QS, NP]
    park = {}
    ok = 0
    for (path, home, away), blocks in res:
        if len(blocks) != 2:
            continue  # rained out / not played / page layout we can't read
        ok += 1
        runs = sum(p[3] for b in blocks for p in b)
        for tm, b in ((away, blocks[0]), (home, blocks[1])):
            for i, (pid, outs, er, r, np_) in enumerate(b):
                key = (tm, player_name(pid))
                v = tot.setdefault(key, [0, 0, 0])
                v[2] += np_
                if i == 0:
                    v[0] += 1
                    v[1] += int(outs >= 18 and er <= 3)
        for tm, ishome in ((home, True), (away, False)):
            v = park.setdefault(tm, [0, 0, 0, 0])
            if ishome:
                v[0] += 1; v[1] += runs
            else:
                v[2] += 1; v[3] += runs
    share = ok / len(games)
    print(f"[{y}] 박스스코어 {ok}/{len(games)}경기 읽음 ({share:.0%})", flush=True)
    if share < BOX_MIN_SHARE:
        warnings.append(f"{y}: box scores read {ok}/{len(games)} — not used")
        return None
    return {"tot": tot, "park": park}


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
            for name, pid, v in got:
                lead = [pid, c, name, tname]
                if kind == "idb1":
                    tgt["rows"].append(lead + [v.get(f, 0) for f in HB])
                else:
                    tgt["rows"].append(lead + [ip_str(v.get("IP"))] + [v.get(f, 0) for f in PB[1:]])
        html = fetch(BASE.format(y=y) + f"idf1_{c}.html")
        if html:
            for t in parse_tables(html):
                # position heading = the last position word written before this table
                hits = [(t["before"].rfind(k), v) for k, v in POS_KO.items() if k in t["before"]]
                pos = max(hits)[1] if hits else None
                if not pos:
                    continue
                for name, pid, v in stat_rows(t, FLD):
                    g = float(v.get("G") or 0)
                    df["rows"].append([pid, c, name, tname, pos, str(round(g * INN_PER_G)), v.get("G", 0), 0,
                                       v.get("PO", 0), v.get("A", 0), v.get("E", 0), v.get("DP", 0), v.get("PB", 0),
                                       v.get("SB", 0), v.get("CS", 0)])
    out = {f"hb1{y}": hb, f"pb1{y}": pb}
    if df["rows"]:
        out[f"def{y}"] = df
    box = None if NO_BOX else box_season(y, set(codes))
    if box:
        # put GS / QS / pitches into the pitching lines: match by team + full name, then by name alone
        tot = {}
        for (tm, nm), v in box["tot"].items():
            t = tot.setdefault((tm, match_key(nm)), [0, 0, 0])
            for i in range(3):
                t[i] += v[i]
        box["tot"] = tot
        by_name = {}
        for k in box["tot"]:
            by_name.setdefault(k[1], []).append(k)
        gi, qi, ni = (4 + PB.index(f) for f in ("GS", "QS", "NP"))  # row = id, team, name, team name, *PB
        matched = 0
        for r in pb["rows"]:
            key = (r[1], match_key(r[2]))
            if key not in box["tot"] and len(by_name.get(key[1], [])) == 1:
                key = by_name[key[1]][0]
            v = box["tot"].pop(key, None)
            if v:
                r[gi], r[qi], r[ni] = v
                matched += 1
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
    for y in years:
        got = season(y)
        if got is None:
            continue
        json.dump(got, open(os.path.join(OUT, f"{y}.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        done += 1
        if _names_dirty:  # save after every season so a long run that stops halfway keeps what it learned
            json.dump(_names, open(NAMES_FILE, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    meta = {"scrapedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "errors": errors[:50], "warnings": warnings[:100], "source": "npb.jp"}
    json.dump(meta, open(os.path.join(OUT, "_meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"저장: {os.path.normpath(OUT)}/ · 시즌 {done}개 · 실패 {len(errors)}개")


if __name__ == "__main__":
    main()
