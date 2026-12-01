# 나라장터 OpenAPI 조회기 (nara)

조달청 나라장터 OpenAPI(data.go.kr)를 조회하는 로그인 기반 웹서비스.
운영: https://blog.bizone.dscloud.biz/nara/ — 집 Synology NAS, Web Station + uWSGI, **Python 3.9.14**.
로컬 `D:\projects\web` 은 NAS `web` 공유 폴더의 사본이다 (자동 동기화 아님).

## 구조

```
web/blog/
  wsgi.py            Web Station 진입점(application). /nara/* → nara_app.handle(), 그 외 정적 파일·/api/*
  index.html         blog 메인
  nara/
    nara_app.py      WSGI 라우터: 로그인·세션·계정·사용량 한도·API 프록시 (파일 저장 + fcntl 잠금)
    core.py          조회 핵심: Swagger 명세 수집(fetch_spec/simplify), 호출(call_api), 응답 해석(parse_response),
                     키워드/전체페이지 병합(call_all). 단독 실행용 HTTP 서버(main)도 들어 있음 — NAS에선 안 씀
    index.html       조회 화면(SPA, 바닐라 JS). "/api/x" 를 상대경로 "api/x" 로 바꿔 호출
    login.html       로그인·최초 관리자 설정
    data/            ★운영 비밀 데이터 — key.txt(인증키), users.json, sessions.json, usage.json, fails.json,
                     apis.json(등록 API 목록), specs/*.json(명세 캐시). 웹으로 절대 안 나감
    dev/             로컬 개발 도구 (NAS에 올리지 않음)
```

### 요청 흐름
- `GET /nara/`, `/nara/login` → 화면 HTML (STATIC 화이트리스트만, CSP 헤더)
- `/nara/healthz` → 상태. `/nara/api/*` → JSON. POST는 `X-Requested-With: nara` 헤더 필수(CSRF 방어)
- 로그인 없이: `setup-status`, `setup`(관리자 0명 + 내부망 IP일 때만), `login`(IP당 10분 5회 실패 시 잠금)
- 로그인 필요: `me logout specs key-status usage call password`
- 관리자: `users users/add users/delete users/reset key add remove`, `specs?refresh=1`
- `call`: 등록된 pk + 영숫자 op만 허용 → `core.call_all` → `counted_call_api`(API별 하루 1,000건 카운트) → data.go.kr
- 세션 쿠키 `NARASID`(12시간), 서버에는 sha256 해시만 저장. 비밀번호 PBKDF2-SHA256 240k

### 지켜야 할 것
- **표준 라이브러리만, Python 3.9 문법** (NAS에 패키지 설치 없음; `match`, `X | Y` 타입 등 금지)
- **NAS uWSGI 파이썬은 파일시스템·stderr 인코딩이 ASCII** — 한글 파일 경로는 str 로 열면 실패(UnicodeEncodeError) →
  `path.encode("utf-8")` 바이트 경로로 다룰 것(`bizone._fs`). 웹으로 내려줄 파일 이름은 영문으로 (blog/wsgi.py 가 한글 파일명 404)
- 인증키는 응답·로그·오류에 노출 금지 → 외부 문자열은 `core.mask()` 거칠 것
- 새 화면 파일은 `nara_app.STATIC` 에 등록해야 서빙됨. 새 API는 `_route()` 의 권한 구역(로그인 없이/로그인/관리자) 위치에 주의
- uWSGI 여러 프로세스 → 상태는 메모리 말고 `data/` 파일 + `locked()` 로
- data.go.kr 개발계정 하루 1,000건/API. **로컬 테스트 호출도 같은 한도를 쓴다** (로컬 사용량 카운트는 따로)

## 로컬 개발 환경

Python: `%LOCALAPPDATA%\Programs\python39\python.exe` (3.9.13 embeddable, PATH 미등록. `NARA_PYTHON` 으로 변경 가능)

```powershell
.\dev\test.ps1      # 자동 테스트 25개 (오프라인, data.go.kr 호출은 가짜) — 수정 후 항상 실행
.\dev\run.ps1       # 로컬 서버 http://127.0.0.1:8770/nara/  (blog/wsgi.py 를 그대로 띄움)
python dev\seed.py --reset   # dev/data 초기화
```

- 로컬 서버는 `NARA_DATA=dev/data` 를 써서 운영 `data/` 를 건드리지 않는다. seed 가 apis.json·specs·key.txt 를 복사하고
  개발 계정(devadmin 관리자 / devuser 일반)을 만든다 → 비밀번호는 `dev/data/DEV_ACCOUNT.txt`
- Claude Code 미리보기: `D:\projects\.claude\launch.json` 의 `nara-local`
- 테스트 추가: `dev/tests/test_nara.py` — `Client` 로 WSGI 요청, `fake_api()` 로 data.go.kr 대체, 매 테스트 임시 데이터 폴더

## 배포 (DSM File Station 수동 업로드)

```powershell
.\dev\deploy.ps1          # 테스트 → 지난 배포 이후 바뀐 파일과 업로드 위치(web/blog/...) 출력
.\dev\deploy.ps1 -Check   # 업로드 후: 운영 healthz + html 이 로컬과 같은지
.\dev\deploy.ps1 -Mark    # 확인 끝나면 배포 상태 기록 (dev/.deployed.json)
```

- **DSM 주소·업로드 방법·NAS 경로 등 운영 세부는 `dev/LOCAL_NOTES.md`** (git 제외 — 이 저장소는 GitHub 공개)
  File Station → web › blog › nara 에 덮어쓰기 업로드 (Claude in Chrome 으로는 FileStation.Upload API)
- **업로드 금지**: `nara/data/`(운영 계정·키를 덮어씀), `nara/dev/`, `__pycache__/`, `.git/`, `.gitignore`
- `.py` 변경: 업로드하면 uWSGI가 몇 초 뒤 스스로 재시작(blog `/api/health` uptime 으로 확인). html 은 즉시 반영.
  **여러 .py 를 연달아 올리면 첫 파일에서 재시작이 시작돼 뒤 파일(예: wsgi.py)이 옛 내용으로 남을 수 있음**
  (2026-12-01 실제 발생) → 마지막에 바뀐 동작을 직접 확인하고, 안 바뀌었으면 그 .py 를 한 번 더 올리면 됨
- NAS 쪽 `data/` 는 http 사용자 쓰기 권한 필요 (`healthz` 의 `writable`)

## 버전 관리 (git)

- 저장소 루트: `D:\projects\web\blog` (브랜치 `main`) → GitHub 원격 `origin` = https://github.com/whatupgo/bizone (**공개 저장소**)
  공개이므로 비밀(인증키·계정·DSM 주소/포트·NAS 내부 경로)은 커밋 금지 → 그런 메모는 `dev/LOCAL_NOTES.md`(git 제외)
  2026-12-01 공개 전 이력: 이전 커밋·deploy 태그는 `D:\projects\web\blog-history-20261201.bundle` 로 보관 후 새 이력으로 시작
  push: `git push origin main` + 새 deploy 태그는 `git push origin <태그>` (자세한 흐름은 아래 '작업 흐름')
- git: `%LOCALAPPDATA%\Programs\mingit\cmd\git.exe` (MinGit 2.56.1, PATH 미등록. `NARA_GIT` 으로 변경 가능)
- `.gitignore` 가 `data/`, `nara/data/`, `nara/dev/data/`(인증키·계정) 를 제외. 커밋 전 `git status` 로 비밀 파일 없는지 확인
- `core.autocrlf=false` — 파일을 바이트 그대로 저장 (deploy.ps1 의 해시 비교와 NAS 파일이 일치하도록)
- 태그 `deploy-YYYYMMDD-HHMM` = 그때 NAS에 올라간 상태. `deploy.ps1 -Mark` 가 자동으로 만든다.
  NAS와 차이 보기: `git diff <마지막 deploy 태그>`
- 작업 흐름: 수정 → `dev\test.ps1` → 커밋 → `git push origin main` → `dev\deploy.ps1` → File Station 업로드 → `-Check` → `-Mark`
  → `git push origin <새 deploy 태그>`. `git push --tags`/`--all` 은 쓰지 말 것(의도치 않은 태그·브랜치 공개 방지)

## bizone 자동화 (그날 입찰공고 전체 1회 수집 → 업체별 xlsx)
- 업체 조건: `web/blog/bizone/*.txt` — 작성법은 `bizone/README.txt`. 한 줄 형식 `업체 단어, 단어 -제외단어` 또는
  항목 형식(`회사:` `포함:` `제외:` `구분:` 용역/물품/공사/전체(기본 용역) `금액:` 5000만~10억)
- 로직 `nara/bizone.py` `run()`:
  1. 기간 = 지난 예약 실행 끝 ~ 지금 (`data/automate_state.json`, 처음이면 24시간, 최대 7일. 같은 날 재실행은 그날 시작 시각 유지)
  2. 업체들이 원하는 구분만 PPSSrch02 오퍼레이션으로 전체 페이지 조회(키워드 없이) → API 호출 수는 업체 수와 무관
     (2026-12-01 실측: 24시간 2,879건, 호출 5번, 12초)
  3. 원본 `data/bids/YYYYMMDD.json`(90일 보관) + `bizone/_all/YYYYMMDD_all.xlsx`, 업체별 `bizone/<업체>/YYYYMMDD_bid.xlsx`
     (공고명에서 포함/제외 비교, 대소문자·띄어쓰기 무시. 입찰마감 빠른 순. 공사 예산 bdgtAmt → 배정예산 열)
  4. 각 폴더의 지난 날짜 파일(`^\d{8}_[a-z]+\.(xlsx|csv)$`) → `backup/` 이동
- xlsx 는 표준 라이브러리(zipfile)로 직접 생성 (`write_xlsx`: 틀 고정·자동필터·링크·천단위)
- 웹: 관리자 **⚙ 자동화**(POST `api/automate`, 상태 기록 안 함 = 미리 돌려보기) / **📁 자동화 결과**
  (GET `api/automate/files`, `api/automate/file?c=업체&f=파일[&b=1]`). bizone 폴더는 blog wsgi.py 에서 **웹 차단**
- 예약: `python3 nara/bizone.py [--no-state]` (`bizone.main`) — DSM 작업 스케줄러가 평일 20:00 실행, 상태 기록.
  root 로 돌면 data 폴더 주인 권한으로 내려 실행(root 소유 파일 방지). 사용량은 사용자 `scheduler`,
  결과는 `data/automate.log` 에 JSON 한 줄씩, 마지막 콘솔 출력은 `data/automate.out`. 실패 시 종료코드 1.
  작업 스케줄러 스크립트 원문은 `dev/LOCAL_NOTES.md`
- 로컬: `python dev\bizone_export.py [--folder 경로]` (상태 기록 안 함, 사용량 카운트 안 됨, 실제 API 사용)
- 결과 폴더는 git 에서 제외(`.gitignore` `/bizone/*/`). 업체 조건 txt 도 제외(고객 정보, `bizone/README.txt` 만 커밋)

## 알려진 사항 / 개선 후보
- `nara_app.py` 의 `NARA_DATA` 환경변수 지원은 로컬 개발용으로 추가됨(2026-11-30). NAS 동작은 동일
- `index.html` 연결 실패 메시지에 PC판 문구("server.py가 실행 중인지") 남아 있음
- `users[*].ver` 필드는 쓰이지 않음 (세션 끊기는 `bump_ver` 가 세션 삭제로 처리)
- git 원격 백업 없음 (PC 디스크에만 있음)
