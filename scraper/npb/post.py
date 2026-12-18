"""NPB 포스트시즌 수집 — data/npb/연도_post.json

- 2011년부터: 팀별 공식 성적표 (/bis/연도/stats/idb1s1_팀.html …)  s1 = CS 퍼스트, s2 = CS 파이널, ns = 일본시리즈
  안 치른 시리즈 자리에 예전 연도 페이지가 남아 있기도 해서(2019·2020년) 제목의 연도를 확인해요.
- 1950~2010년 일본시리즈: 경기별 박스스코어(/bis/scores/nipponseries/boxscore연도_경기.html)를 더해요.
  2010년 이전 CS·플레이오프는 2루타·득점 등이 없는 페이지뿐이라 받지 않아요.

fetch.py 가 불러요. 아직 없는 시즌은 자동으로 채우고, 올해 것은 10월부터 매번 다시 받아요.
"""
import datetime, json, os, re, unicodedata
from concurrent.futures import ThreadPoolExecutor

F = H = None  # fetch.py functions and history.py module, set by fetch.main()
FIRST, TABLES_FROM = 1950, 2011
SERIES = {"s1": "1", "s2": "2", "ns": "J"}
HEAD_B = ["G", "PA", "AB", "R", "H", "2B", "3B", "HR", "RBI", "SB", "CS", "SAC", "SF", "BB", "IBB", "HBP", "SO", "GDP"]
HEAD_P = ["IP", "G", "W", "L", "SV", "HLD", "CG", "SHO", "H", "HR", "BB", "HBP", "SO", "R", "ER", "TBF"]
SAME = {"bs": "b", "yb": "db"}
KANJI = str.maketrans("髙﨑濵濱澤嶋廣邉邊萊齋齊斉", "高崎浜浜沢島広辺辺莱斎斎斎")
# names used in the old box scores of players registered under another name now (only looked up inside the club)
ALIAS = {"空谷": "11013809", "三宅秀": "91693807", "加藤秀": "61363828", "片平伸": "91393845", "山本桂": "71473863",
         "ヒデカズ": "71273889", "許": "01605111", "土谷": "31035113", "李承燁": "51455119",
         "松原": "51253841", "川口": "91393880"}


def key(name):
    return F.match_key(re.sub(r"^([A-Za-zＡ-Ｚ])・", r"\1.", name)).translate(KANJI)


def outs_ip(o):
    return f"{o // 3}" + (f" {o % 3}/3" if o % 3 else "")


# ---------- who is who ----------
class People:
    """players of one season: this season's tables first (they carry the npb.jp numbers)"""

    def __init__(self, y):
        d = json.load(open(os.path.join(F.OUT, f"{y}.json"), encoding="utf-8"))
        self.clubs = {}  # club code -> {"ko": name, "p": {id: [names, weight as batter, weight as pitcher]}}
        for kind, at in (("hb1", 1), ("pb1", 2)):
            t = d[f"{kind}{y}"]
            size = t["head"].index("PA" if at == 1 else "IP") + 1
            for r in t["rows"]:
                c = self.clubs.setdefault(r[1], {"ko": r[3], "p": {}})
                p = c["p"].setdefault(r[0], [{r[2]}, 0, 0])
                p[at] += F.num(r[size]) if at == 1 else F.ip_outs(str(r[size]))
        links = os.path.join(F.OUT, "_links.json")
        if os.path.exists(links):  # names as that season's tables had them (before a change of registered name)
            for k, pid in json.load(open(links, encoding="utf-8")).get(str(y), {}).items():
                c, name = k.split("|", 1)
                if pid in self.clubs.get(c, {}).get("p", {}):
                    self.clubs[c]["p"][pid][0].add(name)

    def find(self, club, name, pit):
        """player id for a full name or a short box-score name ('石川', '松沼博'); None when not clear"""
        want, best = key(name), []
        for pid, (names, b, p) in self.clubs[club]["p"].items():
            s = 0
            for n in names:
                full, first = key(n), key(re.split(r"[ \u3000]", n.strip())[0])
                s = max(s, 3 if full == want else 2 if full.startswith(want) and want.startswith(first) else
                        1 if len(want) >= 2 and (full.endswith(want) or want in full) else 0)
            if s:
                best.append((s, p if pit else b, pid))
        best.sort(reverse=True)
        if not best and ALIAS.get(name) in self.clubs[club]["p"]:
            return ALIAS[name]
        if not best or (len(best) > 1 and best[0][:2] == best[1][:2]):
            return None
        return best[0][2]

    def near(self, y, club, name):
        """a player without a regular-season game that year: the only one with this name at the club within 3 years"""
        self.cache = getattr(self, "cache", None) or H.load_cache()
        hit = []
        for pid, p in self.cache.items():
            full, first = key(p["name"]), key(re.split(r"[ \u3000]", p["name"].strip())[0])
            if full.startswith(key(name)) and key(name).startswith(first) and any(
                    r[1] == club and abs(r[0] - y) <= 3 for r in p["bat"] + p["pit"]):
                hit.append(pid)
        if len(hit) == 1:
            self.clubs[club]["p"][hit[0]] = [{self.cache[hit[0]]["name"]}, 0, 0]
            return hit[0]
        return None


# ---------- 2011~: official tables ----------
def official(y, people):
    out, pid_of = {}, {}
    cache = None
    for code, s in SERIES.items():
        for c, club in sorted(people.clubs.items()):
            for kind, wanted, head, tag in (("idb1", F.BAT, HEAD_B, "ph"), ("idp1", F.PIT, HEAD_P, "pp")):
                html = F.fetch(f"{F.SITE}/bis/{y}/stats/{kind}{code}_{c}.html")
                title = re.search(r"<title>\s*(\d{4})年", html or "")
                if not title or int(title.group(1)) != y:
                    break  # this club did not play (404), or a page left over from another year
                t = out.setdefault(f"{tag}{y}_{s}", F.table(head))
                for tb in F.parse_tables(html):
                    for name, _, v, _ in F.stat_rows(tb, wanted):
                        k = (c, name)
                        if k not in pid_of:
                            pid = people.find(c, name, tag == "pp")
                            if not pid:  # on the postseason roster without a regular-season game
                                cache = cache if cache is not None else H.load_cache()
                                same = [i for i, p in cache.items() if key(p["name"]) == key(name)]
                                pid = same[0] if len(same) == 1 else None
                            pid_of[k] = pid or "npb-" + F.norm(name)
                        if tag == "pp":
                            v["IP"] = F.ip_str(v.get("IP"))
                        t["rows"].append([pid_of[k], c, name, club["ko"]] + [v.get(f, 0) for f in head])
    # tables before 2025 have no holds column: take the Japan Series holds from the box scores
    pit = out.get(f"pp{y}_J")
    if pit and y < 2025:
        i = HEAD_P.index("HLD")
        held = {(r[0], SAME.get(r[1], r[1])): r[4 + i] for r in japan_series(y, people)[0].get(f"pp{y}_J", pit)["rows"]}
        for r in pit["rows"]:
            r[4 + i] = held.get((r[0], SAME.get(r[1], r[1])), 0)
    return out, [f"{c} {n}" for (c, n), p in pid_of.items() if not p.isdigit()]


# ---------- 1950~2010: Japan Series box scores ----------
def note_names(text, label):
    """'▼盗塁 大下 3、深沢 ▼…' -> [('大下', 3), ('深沢', 1)]"""
    m = re.search(rf"▼\s*{label}\s([^▼]*)", text)
    out = []
    for part in re.split("[、，]", m.group(1) if m else ""):
        q = re.match(r"^\s*(.+?)\s*(\d*)\s*$", unicodedata.normalize("NFKC", part))
        if q and q.group(1):
            out.append((q.group(1), int(q.group(2) or 1)))
    return out


def box_game(html):
    """-> [{"club": label, "bat": {name: line}, "pit": {name: line}}, …] for the two clubs, batting tables first"""
    tables = [[[F.norm(c[0]) for c in r] for r in t["rows"] if r] for t in F.parse_tables(html)]
    notes = re.sub(r"\s+", " ", re.sub(r"<[^>]+>|&nbsp;", " ", html))
    sides, club = {}, ""
    for rows in tables:
        head = rows[0] if rows else []
        if len(rows) == 1 and len(head) == 1:  # the club name stands in a little table before its numbers
            club = head[0]
        if len(rows) < 2 or "打数" not in head and "投回" not in head:
            continue
        side = sides.setdefault(club, {"club": club, "bat": {}, "pit": {}})
        if "打数" in head and "得点" in head:
            for r in rows[1:]:
                if len(r) < 9 or r[1] in ("", "計") or not r[2].isdigit():
                    continue
                ab, rr, h, rbi, bb, hbp, so = (int(x or 0) for x in r[2:9])
                res = [x for x in r[9:] if x and not x.startswith("【")]
                n = lambda pat: sum(1 for x in res if re.search(pat, x))  # noqa: E731
                sac, sf = n("犠(?!飛)"), n("犠飛")
                sf_err = n("^[左中右]犠失")  # dropped sacrifice fly
                sac, sf = sac - sf_err, sf + sf_err
                v = dict(G=1, PA=ab + bb + hbp + sac + sf + n("妨"), AB=ab, R=rr, H=h, RBI=rbi, BB=bb, HBP=hbp, SO=so,
                         SAC=sac, SF=sf, IBB=n("敬遠"), GDP=n("併打"), HR=n("本$"), SB=0, CS=0)
                v["2B"], v["3B"] = n("[２2]$"), n("[３3]$")
                side["bat"][r[1]] = v
        elif "投回" in head:
            block = [r for r in rows[1:] if len(r) >= 13 and r[1] not in ("", "計")]
            for r in block:
                np_, tbf, inn, frac, h, bb, hbp, so, rr, er = r[-10:]
                outs = int(inn or 0) * 3 + (int(frac[1]) if re.fullmatch(r"\.\d", frac) else 0)
                mark = unicodedata.normalize("NFKC", r[0])
                cg = int(len(block) == 1)
                side["pit"][r[1]] = dict(outs=outs, G=1, W=int(mark in "○〇" and mark != ""), L=int(mark == "●"),
                                         SV=int(mark == "S"), HLD=int(mark == "H"), CG=cg, SHO=int(cg and rr == "0"),
                                         H=int(h or 0), HR=0, BB=int(bb or 0), HBP=int(hbp or 0), SO=int(so or 0),
                                         R=int(rr or 0), ER=int(er or 0), TBF=int(tbf or 0))
    two = list(sides.values())
    if len(two) != 2 or not all(s["bat"] and s["pit"] for s in two):
        return None
    for s in two:  # pitchers who never batted (designated hitter) still played the game
        for name in s["pit"]:
            s["bat"].setdefault(name, dict.fromkeys([f for f in HEAD_B if f != "G"], 0) | {"G": 1})
    for label, col in (("盗塁", "SB"), ("盗塁刺", "CS")):
        for name, n in note_names(notes, label):
            hit = [s["bat"][name] for s in two if name in s["bat"]]
            if len(hit) == 1:
                hit[0][col] += n
            else:
                F.warnings.append(f"postseason box: {label} {name} ({len(hit)} players)")
    m = re.search(r"▼\s*本塁打\s([^▼]*)", notes)  # 'バース 1号（8回3点工藤）' -> home run allowed by 工藤
    who = ""
    for w, name in re.findall(r"([^\s、　）)]*)\s*\d+号\s*[（(][^）)]*?(?:\d+点|満塁)\s*([^）)]+)[）)]", m.group(1) if m else ""):
        who = w or who  # '王 1号（…）、2号（…）': the second one without the name
        hit = [s["pit"][F.norm(name)] for s in two if F.norm(name) in s["pit"]]
        if len(hit) > 1:  # the same name on both clubs: the pitcher is on the other side of the batter
            hit = [b["pit"][F.norm(name)] for a, b in (two, two[::-1]) if who in a["bat"] and a["bat"][who]["HR"]]
        if len(hit) == 1:
            hit[0]["HR"] += 1
        else:
            F.warnings.append(f"postseason box: home run off {name} ({len(hit)} pitchers)")
    return two


def japan_series(y, people):
    tot, lost, games = {"bat": {}, "pit": {}}, set(), 0
    club_of = {}
    for g in range(1, 10):
        html = F.fetch(f"{F.SITE}/bis/scores/nipponseries/boxscore{y}_{g}.html")
        two = box_game(html) if html else None
        if not two:
            if html:
                F.warnings.append(f"{y} Japan Series game {g}: box score not read")
                continue
            break
        games += 1
        for s in two:
            if s["club"] not in club_of:  # the club whose players these are
                club_of[s["club"]] = max(people.clubs, key=lambda c: sum(
                    people.find(c, n, k == "pit") is not None for k in ("bat", "pit") for n in s[k]))
            c = club_of[s["club"]]
            for k in ("bat", "pit"):
                for name, v in s[k].items():
                    pid = people.find(c, name, k == "pit" or name in s["pit"]) or people.near(y, c, name)
                    if not pid:
                        lost.add(f"{people.clubs[c]['ko']} {name}")
                        pid = "npb-" + name
                    o = tot[k].setdefault((pid, c, name), dict.fromkeys(v, 0))
                    for f, x in v.items():
                        o[f] += x
    if not games:
        return {}, []
    out = {}
    for k, tag, head in (("bat", "ph", HEAD_B), ("pit", "pp", HEAD_P)):
        t = out[f"{tag}{y}_J"] = F.table(head)
        for (pid, c, name), v in tot[k].items():
            if k == "pit":
                v["IP"] = outs_ip(v["outs"])
            names = people.clubs[c]["p"].get(pid, [[name]])[0]
            t["rows"].append([pid, c, max(names, key=len), people.clubs[c]["ko"]] + [v[f] for f in head])
    return out, sorted(lost)


# ---------- run ----------
def check(y, d):
    """every series: batters' hits, walks, strikeouts and home runs must equal what the pitchers gave up"""
    bad = []
    for k in d:
        if not k.startswith("ph"):
            continue
        s = k.split("_")[1]
        b, p = (d.get(x, {"rows": [], "head": []}) for x in (k, f"pp{y}_{s}"))
        for f in ("H", "BB", "HBP", "SO", "HR"):
            x, z = (sum(F.num(r[t["head"].index(f) + 1]) for r in t["rows"]) for t in (b, p))
            if x != z:
                bad.append(f"{s}:{f} {x}/{z}")
    return bad


def collect(years):
    """postseason files for these years and for every season that has none yet"""
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))
    have = sorted(int(f[:4]) for f in os.listdir(F.OUT) if re.fullmatch(r"\d{4}\.json", f))
    todo = [y for y in have if y >= FIRST and (y in years or not os.path.exists(os.path.join(F.OUT, f"{y}_post.json")))
            and (y < now.year or now.month >= 10)]

    def one(y):
        try:
            people = People(y)
            d, lost = (official if y >= TABLES_FROM else japan_series)(y, people)
            return y, d, lost
        except Exception as e:  # noqa: BLE001 — one odd page must not stop the run
            F.warnings.append(f"{y} postseason: {e!r}")
            return y, {}, []

    with ThreadPoolExecutor(3) as ex:
        for y, d, lost in ex.map(one, todo):
            if not d:
                print(f"[{y}] 포스트시즌 기록 없음", flush=True)
                continue
            json.dump(d, open(os.path.join(F.OUT, f"{y}_post.json"), "w", encoding="utf-8"),
                      ensure_ascii=False, separators=(",", ":"))
            bad = check(y, d)
            print(f"[{y}] 포스트시즌 타자 {sum(len(t['rows']) for k, t in d.items() if k[:2] == 'ph')}"
                  f" · 투수 {sum(len(t['rows']) for k, t in d.items() if k[:2] == 'pp')}"
                  f" · 합계 {'맞음' if not bad else '다름 ' + ', '.join(bad)}"
                  + (f" · 번호 못 찾음: {', '.join(lost)}" if lost else ""), flush=True)
            if bad or lost:
                F.warnings.append(f"{y} postseason: {bad} {lost}")
