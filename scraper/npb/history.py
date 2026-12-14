"""NPB 옛 시즌(1936~2004) 수집 — 선수 개인 페이지를 모아서 시즌별로 다시 묶어요.

npb.jp 의 시즌 기록 페이지(/bis/연도/stats/)는 2005년부터만 있어요. 그 전 시즌은
'전체 선수 목록'(/bis/players/all/index_*.html, 가나별 44쪽)에서 2004년 이전에 데뷔한 선수를 찾고,
선수 페이지(/bis/players/번호.html)의 연도별 타격·투구 표를 시즌별로 묶어 data/npb/연도.json 을 만들어요.

  python3 scraper/npb/history.py                    # 1936-2004 전부
  python3 scraper/npb/history.py --years 1950-2004

fetch.py 에서 2005년 이전 연도를 주면 이 파일을 대신 써요 (Actions 에서 league npb, years 1950-2004).

한계: 선수 페이지에 수비 기록이 없어서 포지션 보정이 빠지고, 박스스코어가 없어서 선발은 추정·구장 보정 없음.
선수 이름은 지금 등록명이에요 (예: 그 시즌엔 다른 이름이었던 선수도 현재 이름으로 나와요).
받은 선수 페이지는 data/npb/_history_players.json 에 저장해 두고 다음 실행에서 다시 받지 않아요.
"""
import json, os, re, sys, datetime
import importlib.util
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("npb_fetch", os.path.join(HERE, "fetch.py"))
F = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(F)

SITE = F.SITE
FIRST, LAST = 1936, 2004
THREADS = 3
CACHE = os.path.join(F.OUT, "_history_players.json")

# team names as the player pages write them (spaces removed) -> Korean
TEAM_KO = {
    "読売": "요미우리", "巨人": "요미우리", "東京巨人": "요미우리",
    "阪神": "한신", "大阪": "오사카(한신)", "大阪タイガース": "오사카(한신)",
    "中日": "주니치", "名古屋": "나고야(주니치)", "産業": "산업(주니치)", "中部日本": "주부닛폰(주니치)",
    "広島": "히로시마", "広島東洋": "히로시마",
    "大洋": "다이요", "大洋漁業": "다이요", "洋松": "요쇼", "大洋松竹": "다이요쇼치쿠", "横浜": "요코하마",
    "国鉄": "국철", "サンケイ": "산케이", "アトムズ": "아톰즈", "ヤクルト": "야쿠르트",
    "西鉄": "니시테쓰", "西日本": "니시닛폰", "太平洋": "다이헤이요", "クラウン": "크라운", "西武": "세이부",
    "南海": "난카이", "近畿日本": "긴키닛폰(난카이)", "グレートリング": "그레이트링(난카이)", "ダイエー": "다이에",
    "阪急": "한큐", "オリックス": "오릭스",
    "近鉄": "긴테쓰",
    "毎日": "마이니치", "大毎": "다이마이", "東京": "도쿄", "ロッテ": "롯데",
    "東映": "도에이", "日拓": "닛타쿠", "日拓ホーム": "닛타쿠", "日本ハム": "닛폰햄", "東急": "도큐", "急映": "규에이",
    "松竹": "쇼치쿠", "大陽": "다이요(쇼치쿠)", "太陽": "다이요(쇼치쿠)",
    "大映": "다이에이", "金星": "긴세이", "高橋": "다카하시", "トンボ": "돔보", "ゴールドスター": "골드스타",
    "翼": "쓰바사", "大洋軍": "다이요군", "セネタース": "세네터스", "イーグルス": "이글스", "黒鷲": "구로와시",
    "ライオン": "라이언", "朝日": "아사히", "パシフィック": "퍼시픽", "大和": "야마토", "西鉄軍": "니시테쓰군",
    "タイガース": "타이거스(한신)", "金鯱": "긴샤치", "横浜大洋": "요코하마 다이요", "福岡ダイエー": "다이에",
    "千葉ロッテ": "롯데", "大阪近鉄": "긴테쓰", "北海道日本ハム": "닛폰햄", "大東京": "다이도쿄",
}

BAT = {k: v for k, v in F.BAT.items() if k != "故意四"}
PIT = {"登板": "G", "勝利": "W", "敗北": "L", "セーブ": "SV", "H": "HLD", "完投": "CG", "完封勝": "SHO",
       "打者": "TBF", "投球回": "IP", "安打": "H", "本塁打": "HR", "四球": "BB", "死球": "HBP", "三振": "SO",
       "暴投": "WP", "ボーク": "BK", "失点": "R", "自責点": "ER"}


def player_list():
    """[(player id, debut year)] for everyone who first played in 2004 or earlier."""
    idx = F.fetch(f"{SITE}/bis/players/all/index.html") or ""
    out = {}
    for sub in sorted(set(re.findall(r"index_[a-z]+\.html", idx))):
        html = F.fetch(f"{SITE}/bis/players/all/{sub}") or ""
        for pid, debut in re.findall(r'/bis/players/(\d+)\.html"[^>]*>.*?(\d{4})年\s*公式戦初出場', html, re.S):
            if int(debut) <= LAST:
                out[pid] = int(debut)
    return sorted(out.items())


def season_table(html, tid, wanted):
    """yearly rows of the tablefix_b / tablefix_p table -> [(year, team, {col: value})]."""
    # innings sit in a little table of their own: <table class="table_inning"><th>262</th><td>.1</td></table>
    html = re.sub(r'<table class="table_inning">.*?<th>\s*(\d*)\s*</th>\s*<td>\s*([.\d]*)\s*</td>.*?</table>',
                  r"\1 \2", html, flags=re.S)
    m = re.search(rf'<table id="{tid}".*?<thead>(.*?)</thead>(.*?)</table>', html, re.S)
    if not m:
        return []
    heads = [F.head_text(re.sub(r"<[^>]+>", "", h)) for h in re.findall(r"<th[^>]*>(.*?)</th>", m.group(1), re.S)]
    body = m.group(2)
    out = []
    for row in re.findall(r'<tr class="registerStats">(.*?)</tr>', body, re.S):
        cells = [re.sub(r"<[^>]+>|&nbsp;", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        # 1936~1938 were played in halves ('1936春夏', '1936秋'): keep the year, halves are added up in build()
        ym = re.match(r"(\d{4})", cells[0]) if len(cells) >= 2 else None
        if not ym:
            continue
        vals = {}
        for h, c in zip(heads, cells):
            col = wanted.get(h)
            if col:
                vals[col] = c if col == "IP" else c.replace(",", "").replace(" ", "")
        out.append((int(ym.group(1)), re.sub(r"\s+", "", cells[1]), vals))
    return out


def read_player(pid):
    html = F.fetch(f"{SITE}/bis/players/{pid}.html")
    if not html:
        return None
    t = re.search(r"<title>\s*([^<（(|]+)", html)
    name = re.sub(r"\s+", " ", (t.group(1) if t else "").replace("　", " ")).strip()
    return {"v": 2, "name": name,
            "bat": [r for r in season_table(html, "tablefix_b", BAT) if r[0] <= LAST],
            "pit": [r for r in season_table(html, "tablefix_p", PIT) if r[0] <= LAST]}


def num(v):
    try:
        return float(v or 0)
    except ValueError:
        return 0.0


def merged(rows, y):
    """one line per team for season y; the two halves of 1936~1938 are added together (innings via outs)."""
    out = {}
    for yy, tm, v in rows:
        if yy != y:
            continue
        o = out.setdefault(tm, {"_outs": 0})
        for k, x in v.items():
            if k == "IP":
                o["_outs"] += F.ip_outs(F.ip_str(x))
            else:
                o[k] = num(o.get(k)) + num(x)
    for o in out.values():
        outs = o.pop("_outs")
        o["IP"] = f"{outs // 3}" + (f" {outs % 3}/3" if outs % 3 else "")
        for k in list(o):
            if k != "IP" and float(o[k]).is_integer():
                o[k] = int(o[k])
    return out


def build(years):
    years = [y for y in years if FIRST <= y <= LAST]
    if not years:
        return 0
    cache = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
    plist = player_list()
    # first version skipped the split seasons of 1936~1938: read those early players again
    todo = [pid for pid, debut in plist
            if debut <= max(years) and (pid not in cache or (debut <= 1938 and cache[pid].get("v") != 2))]
    print(f"[옛 시즌] 2004년 이전 데뷔 선수 {len(plist)}명 · 새로 받을 페이지 {len(todo)}개", flush=True)

    def one(pid):
        try:
            return pid, read_player(pid)
        except Exception as e:  # noqa: BLE001
            F.warnings.append(f"player {pid}: {e}")
            return pid, None

    with ThreadPoolExecutor(THREADS) as ex:
        for i, (pid, got) in enumerate(ex.map(one, todo), 1):
            if got:
                cache[pid] = got
            if i % 500 == 0:
                print(f"  선수 페이지 {i}/{len(todo)}", flush=True)
                json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))

    done = 0
    for y in years:
        hb, pb = F.table(F.HB), F.table(F.PB)
        teams = set()
        for pid, p in cache.items():
            # same id form as the 2005~ season tables (they have no player numbers): careers join up across 2004/05
            key = "npb-" + p["name"].replace(" ", "")
            for tm, v in merged(p["bat"], y).items():
                teams.add(tm)
                hb["rows"].append([key, tm, p["name"], TEAM_KO.get(tm, tm)] + [v.get(f, 0) for f in F.HB])
            for tm, v in merged(p["pit"], y).items():
                teams.add(tm)
                pb["rows"].append([key, tm, p["name"], TEAM_KO.get(tm, tm), v["IP"]] + [v.get(f, 0) for f in F.PB[1:]])
        if not hb["rows"] or not pb["rows"]:
            print(f"[{y}] 기록 없음 — 건너뜀", flush=True)
            continue
        json.dump({f"hb1{y}": hb, f"pb1{y}": pb}, open(os.path.join(F.OUT, f"{y}.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, separators=(",", ":"))
        unknown = sorted(t for t in teams if t not in TEAM_KO)
        print(f"[{y}] 팀 {len(teams)} · 타자 {len(hb['rows'])} · 투수 {len(pb['rows'])}"
              + (f" · 한글 이름 없는 팀: {', '.join(unknown)}" if unknown else ""), flush=True)
        done += 1
    return done


if __name__ == "__main__":
    args = sys.argv[1:]
    ys = list(range(FIRST, LAST + 1))
    if "--years" in args:
        a, _, b = args[args.index("--years") + 1].partition("-")
        ys = list(range(int(a), int(b or a) + 1))
    os.makedirs(F.OUT, exist_ok=True)
    n = build(ys)
    meta = {"scrapedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "errors": F.errors[:50], "warnings": F.warnings[:100], "source": "npb.jp"}
    json.dump(meta, open(os.path.join(F.OUT, "_meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"저장: 옛 시즌 {n}개 · 실패 {len(F.errors)}개")
