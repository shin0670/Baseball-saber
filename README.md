# BaseballSaber

KBO · MLB · NPB 선수 기록과 세이버 지표(wOBA, wRC+, FIP, WAR 등)를 한곳에서 보는 사이트예요.
`kbo-saber`(KBO 세이버 기록실)를 바탕으로 리그 선택만 위에 얹었어요. 세 리그 모두 **같은 계산기**(`scraper/process.py`)로 FanGraphs 방식 지표를 직접 계산해요.

- 화면: `site/index.html` 한 파일 (HTML·CSS·JS), 헤더의 KBO / MLB / NPB 버튼으로 리그 전환
- 배포: **Vercel** (GitHub 저장소에 커밋이 올라오면 자동 배포, `vercel.json`)
- 자동 업데이트: **GitHub Actions**가 시즌 중 하루 두 번 수집 → 계산 → 커밋 (`.github/workflows/update.yml`)

## 폴더 구성

| 경로 | 내용 |
|---|---|
| `site/index.html` | 사이트 화면 전부 |
| `site/data/kbo/`, `mlb/`, `npb/` | 계산이 끝난 기록 (사이트가 읽는 파일). `연도.json` 시즌별 기록, `post.json` 포스트시즌, `index.json` 검색용 선수 목록, `meta.json` 리그 환경 — 화면에 필요한 파일만 받아요 |
| `data/kbo_raw.json` | KBO 기록실 원본 |
| `data/mlb/연도.json`, `data/npb/연도.json` | MLB·NPB 원본 (시즌마다 한 파일) |
| `data/pitch_data/올해/` | KBO 구종가치용 투구 기록 |
| `scraper/kbo/` | KBO 수집기(`scrape.mjs`)와 구종가치 코드 |
| `scraper/mlb/fetch.py` | MLB 수집기 — MLB 공식 Stats API |
| `scraper/npb/history.py` | NPB 1936~2004 — 선수 개인 페이지의 연도별 기록을 시즌별로 묶음 (fetch.py가 2005년 이전 연도에 자동으로 사용) |
| `scraper/npb/fetch.py` | NPB 수집기 — npb.jp 시즌 기록 + 경기별 박스스코어(선발·QS·투구 수·구장 보정) |
| `scraper/npb/post.py` | NPB 포스트시즌 → `data/npb/연도_post.json` (없는 시즌은 자동으로 채움) |
| `data/npb/_box_연도.json`, `_players.json` | NPB 박스스코어·선수 이름 캐시 (매일 업데이트 때 새 경기만 받으려고) |
| `data/npb/_history_players.json`, `_links.json` | NPB 선수 페이지 캐시와 선수 번호 연결표 — 동명이인을 이름이 아니라 npb.jp 선수 번호로 구분 |
| `scraper/names_ko.py` | MLB·NPB 선수 이름을 한국어로 바꿈. NPB는 선수 페이지의 공식 읽기를 조금씩 받아 씀 |
| `data/names/mlb.json`, `npb.json` | 선수 번호 → 한국어 이름표. 이름을 고치려면 여기서 그 줄만 바꾸고 `npm run calc` (NPB는 `npb_status.json`의 `fix`에 번호도 추가) |
| `scraper/process.py` | 원본 → 세이버 지표 (세 리그 공통, `--league kbo/mlb/npb`) |
| `scraper/build_all.py` | 세 리그를 한 번에 계산 |

## 처음 올리기 (한 번만)

1. **GitHub에 새 저장소** `baseball-saber` 를 만들고 이 폴더를 올려요.
   ```bash
   cd ~/baseball-saber
   git init && git add . && git commit -m "BaseballSaber 첫 버전"
   git branch -M main
   git remote add origin https://github.com/<내 아이디>/baseball-saber.git
   git push -u origin main
   ```
2. **Vercel** (vercel.com) → GitHub로 로그인 → *Add New… → Project* → `baseball-saber` 저장소 *Import*.
   설정은 `vercel.json`에 들어 있어서 그대로 *Deploy* 누르면 돼요. 주소는 `baseball-saber.vercel.app` 같은 식으로 나와요.
3. **MLB·NPB 전체 기록 처음 받기**: GitHub 저장소 → *Actions* → "기록 업데이트" → *Run workflow*
   - league `mlb`, years `1876-2026` → 한 번 (1시간 안팎 예상)
   - league `npb`, years `2005-2026` → 시즌당 15분 안팎이라 `2005-2015`, `2016-2026`처럼 나눠서 (하나 끝나고 다음 걸 실행)
   - league `npb`, years `1936-2004` → 옛 시즌 (선수 페이지 약 5천 개, 처음 한 번 30분~1시간)
   끝나면 커밋이 올라오고 Vercel이 새로 배포해요.

이후로는 시즌 중(3~11월) 매일 밤 23:40, 아침 07:10(한국시간)에 세 리그 올해 기록이 자동으로 업데이트돼요.

## 내 컴퓨터에서 실행하기

```bash
npm install                                   # 처음 한 번
npm run scrape:kbo                            # KBO 올해 기록
python3 scraper/mlb/fetch.py --years 2024-2026
python3 scraper/npb/fetch.py --years 2024-2026
npm run calc                                  # 세 리그 지표 계산
npm run serve                                 # http://localhost:8000
```

## 리그별 차이

| | KBO | MLB | NPB |
|---|---|---|---|
| 출처 | KBO 공식 기록실 | MLB Stats API | npb.jp |
| 시작 | 1982 | 1876 | 1936 (2004년 이전은 선수 개인 페이지로 만듦) |
| 수비 추정(Fld) | O (2001~) | O | X (수비 이닝이 없음, 포지션 보정만 2005~) |
| 구장 보정 | O (2001~) | O (경기 결과로 계산) | O (2005~) |
| 선발·QS·투구 수 | O | 선발·투구 수 O, QS X | 선발·QS 2005~, 투구 수 2016~ |
| 포스트시즌 | O | O | 일본시리즈 1950~, 클라이맥스시리즈 2011~ |
| 구종가치 | O (2009~) | X | X |

MLB도 FanGraphs 값을 가져오지 않고 KBO와 같은 공식으로 직접 계산해요. 그래서 FanGraphs의 실제 fWAR와는 숫자가 달라요 (특히 수비).

## 주의할 점

- 수집 로그(Actions → 해당 실행)에서 NPB `승`·`패` 합계가 크게 다르면 선수가 빠진 거고, `못 맞춤`은 선수 번호를 못 찾아 이름으로만 구분한 선수예요.
- 원본의 상대 타자 수(TBF)가 말이 안 되게 작은 투수(주로 MLB 1880년대까지와 1970년대까지의 포스트시즌)는 `process.py`의 `fix_tbf`가 추정값으로 바꿔요.
- MLB·NPB의 '통산' 순위는 전체 시즌 파일을 모두 받아서 계산해요. 그래서 처음 열 때 몇 초 걸릴 수 있어요.
- 데이터 출처 이용약관(KBO, MLB, NPB)을 공개 배포 전에 확인해 주세요. MLB Stats API 데이터는 MLB 저작물이에요.
