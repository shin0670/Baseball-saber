"""NPB 기록 수집기 — NPB 공식 기록 페이지(npb.jp/bis/연도/stats/)에서 팀별 개인 타격·투구·수비 표를 받아서
KBO 원본과 같은 모양으로 시즌마다 data/npb/연도.json 에 저장해요.

  python3 scraper/npb/fetch.py                  # 올해 시즌만
  python3 scraper/npb/fetch.py --years 2015-2026
  python3 scraper/npb/fetch.py --all            # 1950년부터 시도 (페이지가 없는 해는 건너뜀)

표준 라이브러리만 써요. 표는 일본어 머리글(試合, 打席 …)을 보고 열을 찾기 때문에 열 순서가 바뀌어도 괜찮아요.
주의: 이 코드는 npb.jp 에 직접 접속해 보지 못한 채 작성했어요. 첫 실행 로그에서 "표를 못 찾음"이 나오면
그 해 페이지 구조가 예상과 다른 거라 parse 부분을 고쳐야 해요.
"""
import json, os, re, sys, time, datetime
import urllib.request
from html.parser import HTMLParser

BASE = "https://npb.jp/bis/{y}/stats/"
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
PB = ["IP", "G", "W", "L", "SV", "HLD", "H", "HR", "BB", "HBP", "SO", "R", "ER", "CG", "SHO", "TBF", "IBB", "WP", "BK", "GS"]
DF = ["POS", "IP", "G", "GS", "PO", "A", "E", "DP", "PB", "SB", "CS"]
INN_PER_G = 7.5  # NPB fielding has no innings: games x 7.5 as a rough estimate (only used for positional share)

errors, warnings = [], []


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
    os.makedirs(OUT, exist_ok=True)
    done = 0
    for y in years:
        got = season(y)
        if got is None:
            continue
        json.dump(got, open(os.path.join(OUT, f"{y}.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        done += 1
    meta = {"scrapedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "errors": errors[:50], "warnings": warnings[:100], "source": "npb.jp"}
    json.dump(meta, open(os.path.join(OUT, "_meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"저장: {os.path.normpath(OUT)}/ · 시즌 {done}개 · 실패 {len(errors)}개")


if __name__ == "__main__":
    main()
