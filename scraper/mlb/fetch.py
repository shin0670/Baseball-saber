"""MLB 기록 수집기 — MLB 공식 Stats API (statsapi.mlb.com) 에서 받아서
KBO 원본과 같은 모양으로 시즌마다 data/mlb/연도.json 에 저장해요. 그래야 scraper/process.py 하나로 세 리그를 계산할 수 있어요.

  python3 scraper/mlb/fetch.py                  # 올해 시즌만 다시 받아서 합치기
  python3 scraper/mlb/fetch.py --years 2015-2026
  python3 scraper/mlb/fetch.py --all            # 1876년부터 전부 (오래 걸려요)

표준 라이브러리만 써요 (pip 설치 필요 없음).
받는 것: 팀별 타격·투구·수비 시즌 기록, 포스트시즌 타격·투구, 정규시즌 경기 결과(구장 보정용).
"""
import json, os, re, sys, time, datetime
import urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

API = "https://statsapi.mlb.com/api/v1"
OUT = os.path.join(os.path.dirname(__file__), "..", "..", "data", "mlb")  # data/mlb/연도.json
FIRST = 1876
THREADS = 8

POS_KO = {"P": "투수", "C": "포수", "1B": "1루수", "2B": "2루수", "3B": "3루수", "SS": "유격수",
          "LF": "좌익수", "CF": "중견수", "RF": "우익수", "DH": "지명타자"}
# postseason series code (gameType) -> first season it existed
POST = {"F": 2012, "D": 1981, "L": 1969, "W": 1903}

HB = ["G", "PA", "AB", "R", "H", "2B", "3B", "HR", "TB", "RBI", "SAC", "SF", "BB", "IBB", "HBP", "SO", "GDP", "SB", "CS"]
HB_API = ["gamesPlayed", "plateAppearances", "atBats", "runs", "hits", "doubles", "triples", "homeRuns", "totalBases",
          "rbi", "sacBunts", "sacFlies", "baseOnBalls", "intentionalWalks", "hitByPitch", "strikeOuts",
          "groundIntoDoublePlay", "stolenBases", "caughtStealing"]
PB = ["IP", "G", "W", "L", "SV", "HLD", "H", "HR", "BB", "HBP", "SO", "R", "ER",
      "CG", "SHO", "QS", "BSV", "TBF", "NP", "IBB", "WP", "BK", "GS"]
PB_API = [None, "gamesPitched", "wins", "losses", "saves", "holds", "hits", "homeRuns", "baseOnBalls", "hitBatsmen",
          "strikeOuts", "runs", "earnedRuns", "completeGames", "shutouts", None, "blownSaves", "battersFaced",
          "numberOfPitches", "intentionalWalks", "wildPitches", "balks", "gamesStarted"]
DF = ["POS", "IP", "G", "GS", "PO", "A", "E", "DP", "PB", "SB", "CS"]
DF_API = [None, None, "gamesPlayed", "gamesStarted", "putOuts", "assists", "errors", "doublePlays", "passedBall",
          "stolenBases", "caughtStealing"]
# postseason tables (same column names process.py reads for KBO postseason)
PH = ["G", "PA", "AB", "H", "2B", "3B", "HR", "RBI", "SB", "CS", "BB", "HBP", "SO", "GDP", "E"]
PH_API = ["gamesPlayed", "plateAppearances", "atBats", "hits", "doubles", "triples", "homeRuns", "rbi", "stolenBases",
          "caughtStealing", "baseOnBalls", "hitByPitch", "strikeOuts", "groundIntoDoublePlay", None]
PP = ["IP", "G", "W", "L", "SV", "HLD", "CG", "SHO", "H", "HR", "BB", "HBP", "SO", "R", "ER", "TBF"]
PP_API = [None, "gamesPitched", "wins", "losses", "saves", "holds", "completeGames", "shutouts", "hits", "homeRuns",
          "baseOnBalls", "hitBatsmen", "strikeOuts", "runs", "earnedRuns", "battersFaced"]

errors = []


def get(path, **q):
    url = f"{API}/{path}?{urllib.parse.urlencode(q)}"
    for a in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "BaseballSaber/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001
            if a == 3:
                errors.append(f"{url}: {e}")
                return None
            time.sleep(2 * (a + 1))


def ip_str(v):
    """'123.1' (API) -> '123 1/3' (KBO style, what process.ip_outs reads)."""
    if v in (None, ""):
        return "0"
    whole, _, frac = str(v).partition(".")
    return whole + (f" {int(frac)}/3" if frac and int(frac) else "")


def cells(stat, keys):
    return [stat.get(k, 0) if k else 0 for k in keys]


def splits(data):
    if not data:
        return []
    out = []
    for s in data.get("stats", []):
        out += s.get("splits", [])
    return out


def table(fields):
    return {"head": ["_", "_", "_"] + fields, "teams": [], "rows": []}


def season(y):
    teams = (get("teams", sportId=1, season=y) or {}).get("teams", [])
    teams = [t for t in teams if t.get("sport", {}).get("id", 1) == 1]
    if not teams:
        print(f"[{y}] 팀 목록 없음 — 건너뜀")
        return None
    code = {t["id"]: t.get("abbreviation") or t.get("teamCode", str(t["id"])).upper() for t in teams}

    def team_group(arg):
        t, group = arg
        return t["id"], group, get("stats", stats="season", group=group, season=y, sportId=1, teamId=t["id"],
                                   playerPool="ALL", gameType="R", limit=1000)

    jobs = [(t, g) for t in teams for g in ("hitting", "pitching", "fielding")]
    with ThreadPoolExecutor(THREADS) as ex:
        res = list(ex.map(team_group, jobs))

    hb, pb, df = table(HB), table(PB), table(DF)
    for tid, group, data in res:
        tm = code[tid]
        for sp in splits(data):
            st, pl = sp.get("stat", {}), sp.get("player", {})
            if sp.get("team", {}).get("id", tid) != tid or not pl.get("id"):
                continue
            lead = [str(pl["id"]), tm, pl.get("fullName", ""), tm]
            if group == "hitting":
                hb["rows"].append(lead + cells(st, HB_API))
            elif group == "pitching":
                pb["rows"].append(lead + [ip_str(st.get("inningsPitched"))] + cells(st, PB_API[1:]))
            else:
                pos = POS_KO.get(sp.get("position", {}).get("abbreviation", ""), "")
                if pos:
                    df["rows"].append(lead + [pos, ip_str(st.get("innings"))] + cells(st, DF_API[2:]))
    # hb1/pb1 hold every column; process.py reads hb2/run/pb2 from them when those keys are missing
    out = {f"hb1{y}": hb, f"def{y}": df, f"pb1{y}": pb}

    # park factor input: runs scored in each team's home games vs away games
    sch = get("schedule", sportId=1, season=y, gameType="R", startDate=f"{y}-01-01", endDate=f"{y}-12-31")
    park = {}
    for d in (sch or {}).get("dates", []):
        for g in d.get("games", []):
            if g.get("status", {}).get("abstractGameState") != "Final":
                continue
            a, h = g["teams"]["away"], g["teams"]["home"]
            if "score" not in a or "score" not in h:
                continue
            runs = a["score"] + h["score"]
            for side, home in ((h, True), (a, False)):
                tm = code.get(side["team"]["id"])
                if not tm:
                    continue
                v = park.setdefault(tm, [0, 0, 0, 0])
                if home:
                    v[0] += 1; v[1] += runs
                else:
                    v[2] += 1; v[3] += runs
    if park:
        out[f"park{y}"] = park

    # postseason
    for s, first in POST.items():
        if y < first:
            continue
        for group, key, fields, api in (("hitting", "ph", PH, PH_API), ("pitching", "pp", PP, PP_API)):
            data = get("stats", stats="season", group=group, season=y, sportId=1, playerPool="ALL",
                       gameType=s, limit=2000)
            t = table(fields)
            for sp in splits(data):
                st, pl, tid = sp.get("stat", {}), sp.get("player", {}), sp.get("team", {}).get("id")
                if not pl.get("id") or tid not in code:
                    continue
                lead = [str(pl["id"]), code[tid], pl.get("fullName", ""), code[tid]]
                if key == "pp":
                    t["rows"].append(lead + [ip_str(st.get("inningsPitched"))] + cells(st, api[1:]))
                else:
                    t["rows"].append(lead + cells(st, api))
            if t["rows"]:
                out[f"{key}{y}_{s}"] = t
    print(f"[{y}] 팀 {len(teams)} · 타자 {len(hb['rows'])} · 투수 {len(pb['rows'])} · 수비 {len(df['rows'])}"
          f" · 구장 {'O' if park else 'X'}", flush=True)
    return out


def main():
    this_year = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-5))).year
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
            "errors": errors[:50], "source": "statsapi.mlb.com"}
    json.dump(meta, open(os.path.join(OUT, "_meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"저장: {os.path.normpath(OUT)}/ · 시즌 {done}개 · 실패 {len(errors)}개")


if __name__ == "__main__":
    main()
