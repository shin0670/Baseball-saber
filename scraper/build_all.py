"""세 리그 원본 → 사이트 파일(site/data/<리그>/) 계산. 원본이 아직 없는 리그는 건너뛰어요.

  python3 scraper/build_all.py            # 전부
  python3 scraper/build_all.py mlb npb    # 고른 리그만
"""
import os, subprocess, sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
RAW = {"kbo": "data/kbo_raw.json", "mlb": "data/mlb", "npb": "data/npb"}
fail = False
for lg in sys.argv[1:] or RAW:
    src = os.path.join(ROOT, RAW[lg])
    if not os.path.exists(src) or (os.path.isdir(src) and not any(f[0].isdigit() for f in os.listdir(src))):
        print(f"[{lg}] 원본 없음 — 건너뜀 (먼저 수집을 돌려 주세요)")
        continue
    print(f"[{lg}] 계산 중…", flush=True)
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scraper", "process.py"), src,
                        os.path.join(ROOT, "site", "data", lg), "--league", lg])
    fail |= r.returncode != 0
sys.exit(1 if fail else 0)
