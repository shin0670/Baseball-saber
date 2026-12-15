"""NPB 옛 시즌(1936~2004) 수집 — 선수 개인 페이지를 모아서 시즌별로 다시 묶어요.

npb.jp 의 시즌 기록 페이지(/bis/연도/stats/)는 2005년부터만 있어요. 그 전 시즌은
'전체 선수 목록'(/bis/players/all/index_*.html, 가나별 44쪽)에서 선수를 모두 찾고,
선수 페이지(/bis/players/번호.html)의 연도별 타격·투구 표를 시즌별로 묶어 data/npb/연도.json 을 만들어요.

  python3 scraper/npb/history.py                    # 1936-2004 전부
  python3 scraper/npb/history.py --years 1950-2004

fetch.py 에서 2005년 이전 연도를 주면 이 파일을 대신 써요 (Actions 에서 league npb, years 1950-2004).

한계: 선수 페이지에 수비 기록이 없어서 포지션 보정이 빠지고, 박스스코어가 없어서 선발은 추정·구장 보정 없음.
선수 이름은 지금 등록명이에요 (예: 그 시즌엔 다른 이름이었던 선수도 현재 이름으로 나와요).
받은 선수 페이지는 data/npb/_history_players.json 에 저장해 두고 다음 실행에서 다시 받지 않아요.

선수 구분은 이름이 아니라 npb.jp 선수 번호로 해요 (동명이인이 많음). 2005년 이후 시즌 표에는 번호가 없고
외국인은 성만 적혀 있어서, link() 가 선수 페이지의 연도·팀·이름·성적과 맞춰 번호를 붙여요.
"""
import json, os, re, sys, datetime, unicodedata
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
LINKS = os.path.join(F.OUT, "_links.json")  # {year: {"team|name": player id}} found by link()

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
    """{player id: debut year, or None for players still active} for everyone on the all-players pages.
    Active players show number/position/club instead of a debut year, so each entry is read only up to the
    next link: searching further would take the next player's debut year and lose that player."""
    idx = F.fetch(f"{SITE}/bis/players/all/index.html") or ""
    out = {}
    for sub in sorted(set(re.findall(r"index_[a-z]+\.html", idx))):
        html = F.fetch(f"{SITE}/bis/players/all/{sub}") or ""
        parts = re.split(r'/bis/players/(\d+)\.html"', html)
        for pid, text in zip(parts[1::2], parts[2::2]):
            m = re.search(r"(\d{4})年\s*公式戦初出場", text)
            out[pid] = int(m.group(1)) if m else out.get(pid)
    return out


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
    return {"v": 3, "name": name, "bat": season_table(html, "tablefix_b", BAT),
            "pit": season_table(html, "tablefix_p", PIT)}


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


def load_cache():
    return json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}


def save(path, obj):
    json.dump(obj, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))


def stale(c, debut):
    """does this player's page have to be read (again)?"""
    if c is None:
        return True
    v = c.get("v", 1)
    if v >= 3:
        return False
    if debut and debut <= 1938 and v < 2:  # v1 skipped the split seasons of 1936~1938
        return True
    ys = [r[0] for r in c["bat"] + c["pit"]]
    return not ys or max(ys) >= 1995  # v1/v2 stopped at 2004: the career may go on


def read_pages(cache, pids):
    """read these player pages into the cache"""
    def one(pid):
        try:
            return pid, read_player(pid)
        except Exception as e:  # noqa: BLE001
            F.warnings.append(f"player {pid}: {e}")
            return pid, None

    with ThreadPoolExecutor(THREADS) as ex:
        for i, (pid, got) in enumerate(ex.map(one, pids), 1):
            if got:
                cache[pid] = got
            if i % 500 == 0:
                print(f"  선수 페이지 {i}/{len(pids)}", flush=True)
                save(CACHE, cache)
    if pids:
        save(CACHE, cache)


def read_new(cache):
    """read every listed player whose page is not in the cache yet"""
    plist = player_list()
    todo = [pid for pid, debut in sorted(plist.items()) if stale(cache.get(pid), debut)]
    print(f"[선수 목록] {len(plist)}명 · 새로 받을 페이지 {len(todo)}개", flush=True)
    read_pages(cache, todo)


# 2005~: club as the player pages write it -> club code of the season tables (old codes bs, yb count as b, db)
CLUB = [("読売", "g"), ("阪神", "t"), ("広島", "c"), ("横浜", "db"), ("DeNA", "db"), ("ヤクルト", "s"), ("中日", "d"),
        ("ソフトバンク", "h"), ("日本ハム", "f"), ("ロッテ", "m"), ("西武", "l"), ("楽天", "e"), ("オリックス", "b")]
KANJI = str.maketrans("髙﨑濵濱澤", "高崎浜浜沢")  # the same surname is written both ways
SAME = {"bs": "b", "yb": "db"}


def club(tm):
    tm = unicodedata.normalize("NFKC", tm)
    return next((c for k, c in CLUB if k in tm), tm)


def line(kind, v):
    """numbers that tell one season line from another"""
    if kind == "hb1":
        return tuple(int(num(v.get(k))) for k in ("G", "AB", "H", "2B", "HR", "RBI", "SO"))
    return (F.ip_outs(F.ip_str(v.get("IP"))),) + tuple(int(num(v.get(k))) for k in ("G", "H", "SO", "ER"))


def size(kind, v):
    """at-bats or outs: how much a line proves"""
    return v[1] if kind == "hb1" else v[0]


def match(d, y, cache, links):
    """-> ({(club code, name): player id}, [(code, name) without a player])"""
    people = {}  # club -> [(id, page name, {table: line})]
    for pid, p in cache.items():
        by = {}
        for kind, rows in (("hb1", p["bat"]), ("pb1", p["pit"])):
            if any(r[0] == y for r in rows):
                for tm, v in merged(rows, y).items():
                    by.setdefault(club(tm), {})[kind] = line(kind, v)
        for c, ls in by.items():
            people.setdefault(c, []).append((pid, p["name"], ls))
    want = {}
    for kind in ("hb1", "pb1"):
        t = d[f"{kind}{y}"]
        for r in t["rows"]:
            if not r[0].isdigit():
                want.setdefault((r[1], r[2]), {})[kind] = line(kind, dict(zip(t["head"][3:], r[4:])))
    full = lambda n: unicodedata.normalize("NFKC", F.norm(n)).translate(KANJI)  # noqa: E731
    found, left = {}, []
    for (c, name), ls in want.items():
        score = {}
        for pid, pname, pl in people.get(SAME.get(c, c), []):
            same = sum(1 for k, v in ls.items() if pl.get(k) == v and size(k, v) >= (5 if k == "hb1" else 3))
            s = 2 if full(pname) == full(name) else 1 if F.match_key(pname) == F.match_key(name) else 0
            if not s:  # other name (registered name changed): only a long enough line is proof
                same = sum(1 for k, v in ls.items() if pl.get(k) == v and size(k, v) >= 20)
            s += 4 * same
            if s:
                score[pid] = s
        top = [pid for pid, s in score.items() if s == max(score.values())]
        if len(top) == 1:
            found[(c, name)] = top[0]
        else:
            left.append((c, name))
    # one person cannot be two names of the same club: keep neither, better unlinked than wrong
    seen = {}
    for k, pid in found.items():
        seen.setdefault((k[0], pid), []).append(k)
    for ks in seen.values():
        if len(ks) > 1:
            left += ks
            for k in ks:
                del found[k]
    # still left: mostly players who changed their registered name. Look only at this club's players nobody took:
    # the one who had this name in another season, else the only one with exactly the same line
    alias = {}
    for m in links.values():
        for k, pid in m.items():
            alias.setdefault(full(k.split("|", 1)[1]), set()).add(pid)
    taken = {(r[1], r[0]) for kind in ("hb1", "pb1") for r in d[f"{kind}{y}"]["rows"]}
    taken |= {(c, pid) for (c, _), pid in found.items()}
    pick = {}
    for c, name in left:
        pool = [(pid, pl) for pid, _, pl in people.get(SAME.get(c, c), []) if (c, pid) not in taken]
        hit = [pid for pid, _ in pool if pid in alias.get(full(name), ())]
        hit = hit or [pid for pid, pl in pool if pl == want[(c, name)]]
        if len(hit) == 1:
            pick.setdefault((c, hit[0]), []).append(name)
    for (c, pid), names in pick.items():
        if len(names) == 1:
            found[(c, names[0])] = pid
            left.remove((c, names[0]))
    return found, left


def link(years):
    """put npb.jp player numbers into the 2005~ season files. Seasons never linked before are done as well."""
    links = json.load(open(LINKS, encoding="utf-8")) if os.path.exists(LINKS) else {}
    have = [int(f[:4]) for f in os.listdir(F.OUT) if re.fullmatch(r"\d{4}\.json", f)]
    todo = sorted(y for y in have if y > LAST)
    if not todo:
        return
    cache, listed = load_cache(), False
    for y in todo:
        path = os.path.join(F.OUT, f"{y}.json")
        d = json.load(open(path, encoding="utf-8"))
        if all(r[0].isdigit() for k in ("hb1", "pb1") for r in d[f"{k}{y}"]["rows"]):
            continue
        online = y in years or str(y) not in links  # a season already tried: no page reading, only match again
        known = links.get(str(y), {})
        found, left = match(d, y, cache, links)
        left = [k for k in left if "|".join(k) not in known]
        if left and online and not listed:  # players not seen before
            read_new(cache)
            listed = True
            found, left = match(d, y, cache, links)
        if left and online:  # known players whose page was read before they played this season (for this club)
            keys = {F.match_key(n) for c, n in left if f"{c}|{n}" not in known}
            again = [pid for pid, p in cache.items() if F.match_key(p["name"]) in keys]
            read_pages(cache, again)
            found, left = match(d, y, cache, links)
        for k in left:
            pid = known.get("|".join(k))
            if pid and pid not in {v for q, v in found.items() if q[0] == k[0]}:
                found[k] = pid
        left = [k for k in left if k not in found]
        for t in (f"hb1{y}", f"pb1{y}", f"def{y}"):
            for r in d.get(t, {}).get("rows", []):
                pid = found.get((r[1], r[2]))
                if pid:
                    r[0] = pid
                    full = cache[pid]["name"] if pid in cache else r[2]
                    if F.match_key(full) == F.match_key(r[2]):
                        r[2] = full  # 'ロメロ' -> 'Ｅ．ロメロ'
        save(path, d)
        links[str(y)] = {**known, **{"|".join(k): v for k, v in found.items()}}
        save(LINKS, links)
        print(f"[{y}] 선수 번호 연결 {len(found)}명 · 못 맞춤 {len(left)}명"
              + (": " + ", ".join(n for _, n in left[:10]) if left else ""), flush=True)
        if left and online:
            F.warnings.append(f"{y}: no player number for {left[:20]}")


def build(years):
    years = [y for y in years if FIRST <= y <= LAST]
    if not years:
        return 0
    cache = load_cache()
    read_new(cache)

    done = 0
    for y in years:
        hb, pb = F.table(F.HB), F.table(F.PB)
        teams = set()
        for pid, p in cache.items():
            key = pid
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
        w, l_ = (sum(num(r[4 + F.PB.index(k)]) for r in pb["rows"]) for k in ("W", "L"))
        if abs(w - l_) > 2:  # every win is somebody's loss: a gap means players are missing
            F.warnings.append(f"{y}: wins {w:.0f} != losses {l_:.0f}")
        print(f"[{y}] 팀 {len(teams)} · 타자 {len(hb['rows'])} · 투수 {len(pb['rows'])}"
              + f" · 승 {w:.0f} 패 {l_:.0f}"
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
    link([])
    meta = {"scrapedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "errors": F.errors[:50], "warnings": F.warnings[:100], "source": "npb.jp"}
    json.dump(meta, open(os.path.join(F.OUT, "_meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"저장: 옛 시즌 {n}개 · 실패 {len(F.errors)}개")
