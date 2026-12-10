# 나라장터 OpenAPI 조회기 (nara)

조달청 나라장터 OpenAPI(data.go.kr)를 조회하는 로그인 기반 웹서비스.
운영: https://blog.wonpick.dscloud.biz/nara/ — 집 Synology NAS, Web Station + uWSGI, **Python 3.9.14**.
로컬 `D:\projects\web` 은 NAS `web` 공유 폴더의 사본이다 (자동 동기화 아님).
**2026-12-06 원픽(WONPICK) 리브랜딩 + 주소 이전**: Synology DDNS `bizone.dscloud.biz` → `wonpick.dscloud.biz`(옛 이름은 반납, 리다이렉트 없음).
가상 호스트 3개 = `wonpick.dscloud.biz`(web/home) · `blog.wonpick.dscloud.biz`(web/blog) · `app.wonpick.dscloud.biz`(web/app, 가나안 페이지),
인증서 Let's Encrypt `*.wonpick.dscloud.biz`. 신청 CORS 는 옛 주소 출처도 당분간 허용.
**2026-12-08 공식 도메인 `wonpick.kr`** (등록 whois, DNS 는 같은 날 Cloudflare 무료로 이전): `@`·`www`·`blog` 모두 CNAME → wonpick.dscloud.biz,
**프록시 끔(DNS만)** — 켜면 방문자 IP 가 Cloudflare 로 바뀌어 IP 제한·관리자 내부망 판단·NAS 인증서 갱신이 깨짐.
Web Station 호스트 `wonpick.kr`·`www.wonpick.kr`(web/home) · `blog.wonpick.kr`(web/blog), 인증서 Let's Encrypt(세 주소) 따로.
코드의 대표 주소(canonical·메일·링크·SITE)는 `https://wonpick.kr`, 홈페이지는 접속한 도메인에 맞는 `blog.` 서버로 API 호출(`API_HOST`).
옛 dscloud 주소도 그대로 동작(앱은 아직 blog.wonpick.dscloud.biz). 집 IP 가 바뀌면 루트 A 레코드는 안 따라감 →
매시간 수집 끝 `domaincheck.check()` 가 DDNS IP 와 비교해 다르면 텔레그램(한 번, 복구 때 한 번, `data/domain_ip.json`). 화면·문구의 이름은 '원픽', 코드 식별자·파일 이름(bizone.py 등)은 그대로.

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

- **업로드는 `dev\nas-deploy.ps1` (2026-12-07~, Chrome·DSM 로그인 필요 없음)** — 배포 전용 DSM 계정으로 File Station API:
  백업(`/bizone-data/backup/deploy-날짜-<Label>`) → 업로드 → 내려받아 SHA-256 비교 → 로그아웃.
  `-First`(다른 모듈이 import 하는 nara 파일, 올리고 8초) `-Nara`(nara 아래) `-Site`(홈페이지 bizone-home → /web/home) `-Web`(→ /web, APK)
  예: `.\dev\nas-deploy.ps1 -First bizone.py,others.py -Nara app_api.py -Site index.html -Label lh-fix`
  계정은 사용자가 `-SetAccount` 로 직접 넣음(DPAPI 암호화, `%LOCALAPPDATA%\wonpick\nas-deploy.cred.xml`) — Claude 는 비밀번호를 보거나 입력하지 않음.
  `-Test` = 로그인·읽기만. 계정이 없거나 로그인 실패면 예전처럼 Chrome DSM 탭 방식으로.
- **DSM 주소·업로드 방법·NAS 경로 등 운영 세부는 `dev/LOCAL_NOTES.md`** (git 제외 — 이 저장소는 GitHub 공개)
  File Station → web › blog › nara 에 덮어쓰기 업로드 (Claude in Chrome 으로는 FileStation.Upload API)
- **업로드 금지**: `nara/data/`(운영 계정·키를 덮어씀), `nara/dev/`, `__pycache__/`, `.git/`, `.gitignore`
- **운영 데이터는 웹 공유 폴더 밖** (2026-12-04): NAS 기본 웹 서버(Default server)는 문서 루트가 web 전체이고 파일 권한(ACL)도
  무시해서, IP 로 직접 들어오면 web 아래 비밀 파일이 내려받아졌다. 그래서 `datadir.py` 가 web 과 나란히 있는
  `bizone-data` 공유 폴더(`nara/` = NARA_DATA, `bizone/` = NARA_PRESETS)를 우선 쓴다(없으면 예전 nara/data·bizone).
  bizone.py·nara_app.py 가 다른 import 보다 먼저 `import datadir`. **web 아래에 비밀 파일을 새로 두지 말 것.**
  새 호스트·폴더를 만들면 바깥에서 IP + 임의 Host 헤더로도 curl 해 볼 것.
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

## 회원 DB (SQLite, 2026-12-05) — 아래 글의 members.xlsx·cancels.xlsx·renewals.xlsx 는 이제 이 DB
- `memberdb.py`: 회원 폴더(NARA_PRESETS = 운영 bizone-data/bizone)의 `bizone.db` (표준 sqlite3, NAS 3.34.1 — RETURNING·STRICT·DROP COLUMN 금지).
  표 members·cancels·renewals(칸 = bizone 의 *_COLS 키, 모두 TEXT, 순서 = id) · users(함께 쓰는 사람) · meta. 쓰기는 BEGIN IMMEDIATE, 새 DB 파일은 `_own`
- `bizone._db(folder)`: 처음 한 번 예전 엑셀(없으면 txt)을 한 트랜잭션으로 옮기고 meta 'migrated' 기록, 엑셀은 `before_db/YYYYMMDD_<이름>` 으로 치움
  (여러 프로세스가 동시에 와도 한 번만). 그 뒤 엑셀을 다시 올려도 **반영 안 됨** — DB 가 원본
- 관리자 내려받기 `api/automate/file?c=&f=members.xlsx|cancels.xlsx|renewals.xlsx` = DB 에서 새로 만든 엑셀(`export_xlsx`, `_export/`), members.xlsx 는 '함께쓰는사람' 시트 포함
- 기존 함수 이름(member_rows·save_member_rows·add_member·cancel_rows·write_cancels·renewal_rows·write_renewals·load_members)은 그대로, 속만 DB

## 함께 쓰는 사람 (2026-12-05) — 연간 요금제 대표 포함 최대 3명
- `bizone.MAX_USERS={"연간":3}`, 그 외 1. 대표 = members 줄(이름·연락처·이메일), 추가 사용자 = users 표. 관심 조건은 회사 단위로 같이 씀
- `member_users(rec)`: 대표 먼저(id 'owner') + 추가 사용자 등록순, 요금제 인원 넘는 사람은 **지우지 않고 active=False(쉼)** → 다시 연간이면 돌아옴
- `find_login(bizno, phone)`: 앱 로그인은 사업자번호 + 그 사람 연락처, 인증번호는 **그 사람 이메일**로. 기기 기록에 phone 저장(예전 기록은 대표)
  `app_api.device()` 가 매 요청 사람·active 확인 → 빠지거나 쉬면 토큰 삭제(401). `_push_targets` 도 active 만. 매일 메일은 `daily_mail.recipients`(대표 + active, 중복 제거)로 한 통씩
- 앱 API(대표만, 회원당 1시간 10회 `USERS_RATE`): `POST app/users/add {name, phone, email}`, `POST app/users/remove {id}` → 응답 `member`(= me). 빼면 그 사람 기기 로그아웃(`drop_devices`, locked 밖)
  `me`/`member_info(rec, user)` 에 `users {max, annualMax, isOwner, canManage, list[가린 연락처·이메일, owner, active, me]}`·`me {name, owner, email}`
- 관리자: 회원 목록 `_users`·`_maxUsers`, `POST api/admin/members/users/add {code,name,phone,email}`·`users/remove {code,id}` (응답 users), 회원 창 '👥 함께 쓰는 사람'. 회원 삭제 시 users 도 삭제
- 홈페이지 요금제·FAQ·약관(제10조)·개인정보처리방침(항목 표)에 같은 내용

## bizone 자동화 (그날 입찰공고·사전규격 전체 1회 수집 → 회원별 xlsx)
- 회원 조건: `bizone/members.xlsx` (운영: bizone-data 공유 폴더, 예전 web/blog/bizone) 첫 시트 한 줄 = 한 업체. 열(1행 제목으로 인식):
  회원코드 | 업체명 | 포함 | 제외 | 구분(용역/물품/공사/전체, 기본 용역) | 금액(5000만~10억) | 사전규격(Y/N) | 사용(Y/N) | 메모
  둘째 시트 '작성방법'. 파일이 없으면 예전 `*.txt` 조건을 옮겨 새로 만듦(한 번만)
- 회원코드: 비면 6자리 일련번호 발급(엑셀에 적힌 코드·`data/members.json` 최댓값+1, 같은 업체명은 기존 코드 재사용)
  → 엑셀에 다시 써 넣음(`write_members`, 우리 양식으로 다시 씀 — 사용자가 추가한 다른 열·서식은 사라짐). 엑셀이 열려 있어 실패하면 경고만
- 로직 `nara/bizone.py` `run(apis=…)`:
  1. 기간 = 지난 예약 실행 끝 ~ 지금 (`data/automate_state.json`, 처음이면 24시간, 최대 7일. 같은 날 재실행은 그날 시작 시각 유지)
  2. 입찰공고(15129394 `getBidPblancListInfo*PPSSrch02`)·사전규격(15129437 `getPublicPrcureThngInfo*PPSSrch`)을
     회원들이 원하는 구분만 전체 페이지 조회(키워드 없이) → API 호출 수는 회원 수와 무관. 사용량은 `PK_HOOK` 으로 API별 카운트
     (2026-12-01 실측: 24시간 용역 1,238건 + 사전규격 용역 440건, 8초)
  3. 원본 `data/bids|prespec/YYYYMMDD.json`(90일) + `bizone/_all/YYYYMMDD_all.xlsx`·`YYYYMMDD_pre_all.xlsx`
     회원별 `bizone/<회원코드>/YYYYMMDD_<코드>.xlsx`(입찰공고, 입찰마감 순) · `YYYYMMDD_<코드>_pre.xlsx`(사전규격, 열 구성 다름, 의견마감 순)
     비교: 공고명(사전규격은 품명 prdctClsfcNoNm)에서 포함/제외, 대소문자·띄어쓰기 무시. 공사 예산 bdgtAmt → 배정예산 열
     낙찰정보(2026-12-02, 15129397 `getScsbidListSttus*PPSSrch`, `AWARD_DIV`=2 개찰일시 기준, 같은 기간·회원 구분):
     원본 `data/award/YYYYMMDD.json`, `_all/YYYYMMDD_award_all.xlsx`, 회원별 `YYYYMMDD_<코드>_award.xlsx`(최근 개찰 먼저, 금액 조건은 낙찰금액).
     API 목록에 없거나 조회 실패면 낙찰정보만 건너뛰고 경고. 실측: 24시간 용역 120건
  4. **저장 전에** 각 폴더의 지난 날짜 파일(`^\d{8}_[A-Za-z0-9_]+\.(xlsx|csv)$`, 오늘 만들 이름 제외) → `backup/` 이동 → 폴더엔 오늘 파일만(3종)
  - 오류 문구 키 가림은 `bizone._mask`(core.mask 는 키 인자가 필요 — 예전엔 빠져 API 오류 때 TypeError 났음)
- xlsx 쓰기·읽기 모두 표준 라이브러리(zipfile·ElementTree) — `write_xlsx`(여러 시트), `read_xlsx`(공유문자열·숫자·인라인)
- 웹: 관리자 **⚙ 자동화**(POST `api/automate`, 상태 기록 안 함 = 미리 돌려보기) / **📁 자동화 결과**
  (GET `api/automate/files`, `api/automate/file?c=회원코드&f=파일[&b=1]`, `c=&f=members.xlsx`). bizone 폴더는 blog wsgi.py 에서 **웹 차단**
- 예약: `python3 nara/bizone.py [--no-state]` (`bizone.main`) — DSM 작업 스케줄러가 평일 20:00 실행, 상태 기록.
  root 로 돌면 data 폴더 주인 권한으로 내려 실행(root 소유 파일 방지). 내리기 전에 `_give_root_files` 가 data/ 맨 위의 root 소유 파일
  (uWSGI 가 저장한 mail.json·fcm.json·telegram.json 등 600)을 data 주인에게 넘김 — 안 그러면 '메일 발송 미설정'·'앱 푸시 미설정'
  (2026-12-03 20:00 실제 발생).
  실행이 끝나면 `run_summary(line)` 문구를 관리자 텔레그램으로 보냄(수집 건수·회원 오류·메일 보냄/못 보냄·앱 푸시, 문제 있으면 ⚠️ 확인 필요,
  `--no-state` 는 '시험 자동 실행'). 메일 오류 알림은 이 요약 하나로 합침
- **매시간 수집** `python3 nara/bizone.py --hourly` (2026-12-04, DSM 작업 스케줄러 평일 08:00~19:00 매시간, 사용자 root, 출력 data/automate_hourly.out):
  같은 `run(scheduled=True)` — 같은 날 재실행은 그날 시작 시각(전날 저녁 끝)부터 다시 받으므로 오늘 원본·회원 파일이 **누적**으로 계속 채워짐.
  호출은 회당 API별 1~3페이지(하루 API별 ~40건, 한도 1,000). 그다음 `app_api.push_new` 만(아직 안 알린 맞춤 공고 → '새 맞춤 공고 N건',
  기기별 그날 알린 id `data/app_push_new.json`) + 주간 글 `weekly.scheduled()`(2026-12-05 — 월요일 08:00 첫 실행에서 만들어 PC 로그인 때 블로그 자동 임시저장, 저녁 실행도 그대로 부르지만 이미 만든 주면 바로 끝). 메일·낙찰 리포트 보충·결과 요약은 저녁 실행만. 저녁 실행도 푸시는 `push_new`(예전 `push_daily` 는 안 씀).
  로그 automate.log 에 `mode:"hourly"`. 문제(수집 실패·회원 오류·푸시 오류)일 때만 텔레그램, 하루 한 번(`data/hourly_alert.json`).
  겹침 방지 `data/automate.lock`(fcntl): 저녁 실행은 기다리고 매시간 실행은 건너뜀. app_index 사본은 원본 수정 시각+크기로 다시 만듦 사용량은 사용자 `scheduler`,
  결과는 `data/automate.log` 에 JSON 한 줄씩, 마지막 콘솔 출력은 `data/automate.out`. 실패 시 종료코드 1.
  작업 스케줄러 스크립트 원문은 `dev/LOCAL_NOTES.md`
- 로컬: `python dev\bizone_export.py [--folder 경로]` (상태 기록 안 함, 사용량 카운트 안 됨, 실제 API 사용)
- git 제외: 결과 폴더·`members.xlsx`·txt (고객 정보). `bizone/README.txt` 만 커밋
## Bizone 홈페이지 사전 신청 (2026-12-01)
- 홈페이지 `https://wonpick.dscloud.biz/` (NAS `/web/home/index.html` — 2026-12-04부터 wonpick.dscloud.biz 문서 루트가 `web/home`, 그 폴더엔 공개 파일만. 원본 `D:\projects\web\bizone-home`, 정적 nginx라 파이썬 없음)
  의 사전 신청 폼이 **다른 도메인**인 `https://blog.wonpick.dscloud.biz/nara/api/signup` 으로 POST (CORS)
- `api/signup`: 로그인 없이. `SIGNUP_ORIGINS` 출처만(그 외·Origin 없음 403), OPTIONS 프리플라이트 204,
  POST 는 `X-Requested-With: nara` 필수. 사업명·사업자번호(검증번호)·이름·연락처·이메일·포함(필수)·제외·구분(용역/물품/공사 체크박스 여러 개 → "용역, 공사")·`consent: true` 검증,
  숨은 칸 `company_url` 채우면 저장 안 함(봇), IP당 10분 5회(`data/signup_rate.json`)
  → `bizone.add_member()` 가 **`bizone/members.xlsx` 에 한 줄 추가**(입력일자 자동, 사전규격·사용 Y, 회원코드 즉시 발급).
  같은 사업자번호면 그 줄을 고침(입력일자·코드·사용·메모 유지) — 단 사용 중인 회원은 등록 연락처가 같을 때만(다르면 409, 남의 연락처·이메일 바꿔치기 방지). 최대 3,000줄 (**개인정보 — git·웹 공개 금지**)
- members.xlsx 열: 회원코드|입력일자|사업명|사업자번호|이름|연락처|이메일|포함|제외|구분|금액|사전규격|사용|메모
  (예전 '업체명' 제목도 사업명으로 읽음. 쓰기는 `write_members` 가 우리 양식으로 다시 씀)
- members.xlsx 에 **해지여부·해지일자** 열 추가(사용 뒤). 해지여부 Y 면 `_member` 가 active=False → 자동 수집 제외.
  해지한 회원이 같은 사업자번호로 다시 신청하면 재가입(해지여부·해지일자 지움, 사용 Y, 메모에 기록)
  회원 사용 가능 판정은 `bizone.member_block`(해지/사용중지/이용기간 끝) 하나 — 메일 발송·앱 로그인·앱 공고·푸시가 같이 씀. 회원 찾기 `bizone.find_member`, 연락처 규칙 `bizone.valid_phone`
- **해지신청** `api/signup` 과 같은 CORS 규칙의 `api/cancel` {bizno, phone}: 회원목록에 사업자번호+연락처가 함께 맞을 때만
  `bizone/cancels.xlsx`(`CANCEL_COLS`: 접수번호|해지신청일시|회원코드|사업명|사업자번호|이름|연락처|이메일|상태|해지일자|처리자|메모)에
  상태 '대기'로 추가. 불일치 404, 이미 대기·이미 해지면 state 로 알려 줌. 신청과 같은 IP 제한(`rate_ok`)
- **관리자 페이지** `/nara/admin` (`admin.html`, STATIC 아님): 비로그인 → **302 `login?next=admin`** (2026-12-02 텔레그램 버튼에서
- **조회기 → 관리자 페이지로 합침**(2026-12-06 사용자 요청 "하나로 합쳐줘요"): 왼쪽 메뉴 '도구 · 설정' 묶음에
  **API 조회**(`#pApi`, 예전 index.html 의 서비스·오퍼레이션·검색조건·결과표·상세·CSV, localStorage `nara.sel`/`nara.form.*` 그대로) ·
  **자동 수집**(`#pAuto`, 결과 파일 목록 + POST `api/automate` 미리 돌려보기) · **API · 인증키**(`#pKeys`, key-status·key·add·remove·specs?refresh·usage) ·
  **계정**(`#pAccounts`, users·users/add|delete|reset·password). JS 는 admin.html 맨 아래 별도 `<script>` IIFE(접두어 q·a·k·ac, 바깥 `get/post/esc/toast` 사용).
  탭 처리는 `main > section` 중 `"p" + 탭이름(첫 글자 대문자)` 만 보이게(새 탭은 그 이름으로 section id 를 맞추면 됨).
  `/nara/`·`index.html` GET: 관리자 로그인 + `admin_ip_ok` 면 **302 → admin**(로그인 후 기본 이동 './' 도 결국 관리자 페이지), 일반 사용자·허용 IP 밖은 예전 index.html 그대로
- 관리자 화면 틀(2026-12-06 개편): 왼쪽 메뉴(운영·데이터·발송/연결 묶음, `.tab[data-tab]` + `data-desc` → 위 제목 줄 `#pgTitle`·`#pgDesc`), 회원 요약 카드는 회원 관리 안. 좁은 화면(860px 이하)은 메뉴가 위 가로 띠. 새 탭은 `.nav` 에 버튼 + 탭 처리 함수에 section 토글 추가
  열 수 있게 바꿈, 그 전엔 404로 숨김), 일반 사용자·`data/admin_ips.txt`(있을 때만) 밖 → 404, `X-Robots-Tag: noindex`.
  login.html 은 `next=admin` 만 허용(열린 리다이렉트 방지), 열자마자 `api/me` 로 이미 로그인됐으면 이동
  (다른 앱에서 연 첫 이동엔 SameSite=Strict 쿠키가 안 붙기 때문). 조회기 관리자 버튼 **👥 회원 관리**
- **관리자 2단계 로그인**: 관리자 계정 + 텔레그램 연결됨 + 바깥 IP(`is_private` 아님)면 비밀번호 맞힌 뒤 텔레그램으로 6자리 인증번호
  (`data/otp.json` 에 sha256, 5분, 5번 틀리면 폐기, 1회용). 응답 `{otp:true}` → login.html 이 인증번호 칸. 내부망은 비밀번호만
  (텔레그램 장애 때 잠김 방지). 전송 실패 503. 주의: 테스트 IP 203.0.113.x 는 파이썬이 사설로 봄 → 공인 IP(1.2.3.x)로 시험
  API `api/admin/*`(관리자 구역): `GET members`(load_members 로 코드 발급 후 줄 + _error/_active), `POST members/save {code, fields}`
  (code '' = 추가, `check_member` 로 조건 검증), `POST members/delete {code}`, `GET cancels`, `POST cancels/approve|reject {no, memo}`
  — 승인: cancels 상태 승인·해지일자·처리자, members 해당 사업자번호 줄 해지여부 Y·해지일자·사용 N
- `api/automate/file?c=&f=cancels.xlsx` 도 관리자 다운로드 허용 (`bizone.file_path`)
- 예전 `GET api/signups` (members.xlsx 줄) 는 남아 있음

## 낙찰 결과 통계 리포트 (`report.py`, 2026-12-02) — 연간 회원 전용
- members.xlsx **요금제** 열(무료/월간/연간, 이메일 뒤). '연간' + 사용 중 + 조건 오류 없음 → 매달 리포트 대상
- **무료 기간 1개월**(`bizone.FREE_MONTHS`): 요금제가 빈칸·무료이고 입력일자 + 1개월이 지나면 `run()` 이 회원 파일 생성에서 뺌
  (`r["expired"]`, 경고 문구). 입력일자 없으면 계속 발송. 예약 실행(`main`)이 `notify_expired` 로 관리자 텔레그램에 회원당 1번만 알림
  (`data/free_expired.json`). 계속 받게 하려면 요금제를 월간·연간으로 바꾸면 됨(엑셀은 그대로, 다른 열 안 건드림)
- 데이터: 낙찰정보서비스 15129397 `getScsbidListSttus{Servc,Thng,Cnstwk}PPSSrch`, **inqryDiv=2(개찰일시)**, 한 번에 7일까지(31일은 [07] 오류).
  개찰 후 며칠 지나 낙찰 확정되는 건이 있어 **받은 날이 개찰일+14일 이전이면 다시 받음**(SETTLE_DAYS).
  실측 페이지당 ~5초(999건), 용역 하루 ~600건 → 7일 구간 ≈ 5페이지
- 원본: `data/awards/<servc|thng|cnstwk>/YYYYMM.json.gz` = {fetched:{YYYYMMDD: 받은날}, days:{YYYYMMDD:[필요한 칸만]}}, 13개월 보관
- `ensure(kinds, days, today, budget)` 새 구간부터, 페이지 수 한도. 예약 실행 `bizone.main` → `report.daily()`:
  사용 중 회원 구분의 최근 6개월(TREND_MONTHS) 보충(DAILY_BUDGET 100페이지) + 매달 5일(REPORT_DAY) 이후 지난달 연간 회원 리포트
  (그달 데이터가 다 모였거나 15일 지나면). `data/report_state.json` 에 생성한 달 기록 → 같은 달 한 번만. 로그는 automate.log 의 `report`
- 리포트 `bizone/<코드>/reports/YYYYMM_<코드>_report.xlsx` (FILE_RE 와 다른 이름이라 move_old 대상 아님):
  요약(건수·금액·평균/중앙 낙찰률·평균 참가업체·단독응찰·우리 회사 낙찰·데이터 범위) · 낙찰률 분포 · 월별 추이 · 낙찰업체 TOP30 · 수요기관 TOP30 · 낙찰 목록
- 관리자 페이지 탭 **📊 낙찰 리포트**: `GET api/admin/reports`(목록·수집 현황), `POST api/admin/reports/make {code, month}`
  (요금제 상관없이 수동, WEB_BUDGET 5페이지만 보충 ~30초), `GET api/admin/reports/file?c=&f=` (REPORT_RE·코드 일치만)
- uWSGI(root)가 만든 폴더·파일은 `_own()` 으로 데이터/회원 폴더 주인에게 넘김 (예약 실행은 권한 내려 돌므로)
- 회원에게 자동 발송 기능은 없음 — 관리자가 내려받아 전달

## 텔레그램 알림 (`telegram.py`, 2026-12-02) — 관리자 알림 채널
- 신청(새/변경)·해지신청 접수 때 `nara_app.alert()` → `telegram.notify()` (미연결·실패여도 예외 없음, 락 밖에서 호출).
  알림 버튼 링크는 `admin_url()` (`base_url()` 은 *.dscloud.biz 면 항상 https)
- 카카오톡 '나에게 보내기'(kakao.py)를 먼저 만들었으나 사용자가 카카오 디벨로퍼스 설정(KOE205 동의항목)에서 막혀
  텔레그램으로 바꾸고 **카카오는 삭제함**(코드·API·화면·NAS data/kakao.json). 다시 만들 일 있으면 git 이력 `fcb1739` 참고
- 설정: @BotFather `/newbot` → 토큰을 관리자 페이지 **🔔 텔레그램 알림** 탭에 저장(`telegram/token` → getMe 확인, 1회용 코드 발급)
  → `t.me/<봇>?start=<코드>` 로 봇 열고 '시작' → **연결 확인**(`telegram/confirm`: getUpdates 에서 '/start <코드>' 보낸 chat_id 저장, offset 으로 비움)
- `data/telegram.json`(토큰·chat_id, 600). 오류 문구에서 토큰 가림. 버튼(inline_keyboard url)은 https 링크일 때만
- API `api/admin/telegram`(GET), `telegram/token|confirm|test|disconnect` (POST)
- 홈페이지 로컬 미리보기(launch `bizone-home`, 8792)는 로컬 nara 서버(8770)로 보냄 → 둘 다 띄워서 시험.
  로컬 서버(dev/serve.py)는 `NARA_PRESETS=dev/data/bizone` 이라 blog/bizone 의 실제 members.xlsx 를 안 건드림

## 메일 발송 (`mail.py`, 2026-12-02)
- SMTP(smtplib)만. 설정은 관리자 페이지 **✉️ 메일 발송** 탭 → `data/mail.json`(600) {host, port, security ssl|starttls|none, user, password, from_addr, from_name}
- 비밀번호는 `status()`·오류 문구에 안 나감. 저장 때 비밀번호를 비우면 같은 아이디일 때 기존 값 유지
- API `api/admin/mail`(GET), `mail/save`, `mail/test {to}`(비우면 보내는 사람 주소로)
- 용도: 안드로이드 앱 로그인 인증번호 + **매일 회원 메일**(아래). `send(to, subject, text, html=None, attachments=[(이름, 바이트, MIME)])`, 한글 첨부 이름은 RFC 2231

## 매일 회원 메일 (`daily_mail.py`, 2026-12-03)
- `bizone.run()` 이 회원 폴더에 **합친 엑셀** `YYYYMMDD_<코드>_mail.xlsx` 도 만듦 (`write_member_book`, 꾸민 양식 `write_pretty`:
  시트 요약(조건·건수 타일·일치 단어별 건수) · 입찰공고(D-day, 마감 3일 이내 빨강, 공고명=나라장터 링크) · 사전규격(품명=규격서 링크) · 낙찰결과,
  틀 고정·필터·줄무늬·탭 색·가로 인쇄 한 장 너비). 기존 3개 파일은 그대로(관리자용), 지난 날짜 _mail 도 backup 으로
- OOXML 워크시트 요소 순서 주의(hyperlinks 는 pageMargins 앞) — 어기면 엑셀이 못 엶. 2026-12-03 엑셀 COM 으로 열어 PDF 내보내기까지 확인
- 예약 실행 `bizone.main` → `daily_mail.send_daily(res)`: 사용 중(`member_block` 빈 값) + 이메일 있음 + 오늘 맞춤 공고 1건 이상 회원에게
  HTML 본문(건수 타일·마감 빠른 입찰 7건·새 사전규격 5건·이용기간 7일 안 끝나면 연장 안내) + 첨부 `Bizone_맞춤조달정보_YYYYMMDD.xlsx`.
  본문 목록은 `member_items`(data/ 원본 + 회원 조건). 하루 1번(`data/mail_daily.json`), 오류 3번이면 중단 + 텔레그램 알림. 로그 automate.log 의 `mail`
- **스위치 기본 꺼짐**: `data/mail.json` 의 `daily_on`(관리자 탭 '매일 회원 메일 켜기/끄기', `POST api/admin/mail/daily {on}`) 이 true 일 때만 회원에게 발송
- 관리자 **✉️ 메일 발송** 탭 '회원 메일 미리 받기' → `POST api/admin/mail/daily-test {code, to}` (오늘 _mail 파일이 있어야 함, 회원에겐 안 감)

## 홈페이지 '실시간 예시' TOP10 (2026-12-03)
- `GET api/public/top` (로그인 없이, GET 만, `SIGNUP_ORIGINS` 출처에만 CORS 헤더) → `app_api.public_top()`:
  최근 3일(`TOP_DAYS`) 수집분(app_index 사본)에서 마감 안 지난 입찰공고·사전규격을 금액 큰 순 10건
  {kind, cat, title, agency, amount, deadline} — 공개 공고 칸만, 회원 정보 없음. 오류여도 200 + 빈 목록
- 홈페이지 티커가 받아 '금액 TOP 10' + 순위·금액·D-day(3일 이내 빨강). 3건 미만·실패면 예시 문구 유지(예시도 D-day 표시)
- **마감이 30일(`TOP_MAX_LEFT`) 넘게 남은 공고는 뺌**(2026-12-04, 사용자 요청) — 조달청 단가계약 등 마감 2028~2037년·수년치 추정액 공고가 TOP 을 채워 'D-3954' 로 보여 신뢰가 떨어졌음
- 같은 날 **'상시접수' 표시**: 회원에게는 그대로 보내되(그 품목 업체엔 필요) 마감이 90일 넘게 남으면 D-day 대신 '상시접수' —
  `daily_mail.LONG_DAYS`(메일 표·엑셀·텍스트), `weekly._short_dt(s, week)`(그 주 월요일 기준 → '상시접수(~2037.10.01)', 연도 없는 '10/1' 오해 방지),
  앱 `Format.kt LONG_DAYS`(카드·상세). 세 곳 같은 값 유지

## 무료 요금제 제한 (2026-12-03)
- `bizone.plan_limit(m)`: 무료(`is_free`)면 포함 키워드 앞 `FREE_KEYWORDS`(3)개만·사전규격 끔·낙찰(개찰)결과 없음(`results=False`),
  `limited` = {keywords: 빠진 단어, pre: 사전규격 신청했었음}. 유료는 `results=True`. 멱등(이미 적용된 m 은 그대로). **엑셀 원래 조건은 안 바꿈**
- 적용 위치: `run()`(회원 파일·_mail 시트), `daily_mail.send_one`·`member_items`(무료면 본문에 안내 박스),
  `app_api.notices`(개찰결과 빼고 키워드 3개)·`member_info`(`limits {free, keywords, cut, pre, results}`) → 앱 설정·피드 안내
- 홈페이지 신청 폼·FAQ·요금제에도 같은 문구(키워드 3개까지, 사전규격은 월간·연간부터)
- **입력 제한**(2026-12-05, 사용자 요청): `bizone.free_keyword_error(include, plan)` — 무료면 포함 키워드 4개 이상·'*'(전부 받기) 400.
  `api/signup`(새 신청·무료·해지 회원 다시 신청), `app/conditions`(무료 회원) 에서 씀. 유료 회원 재신청은 제한 없음. 관리자 페이지 입력은 제한 안 함.
  홈페이지 폼은 4번째 단어를 치거나 붙여 넣으면 앞의 3개만 남김, 앱 관심 조건 화면은 3개 차면 입력칸 잠금·'모든 공고 받기' 숨김.
  예전에 3개 넘게 저장된 무료 회원은 그대로(plan_limit 이 앞 3개만 적용) — 앱에서 저장하면 나머지가 지워짐

## 이용기간·연장신청 (2026-12-02)
- members.xlsx **이용종료일**(`until`, 요금제 뒤) = 월간·연간의 마지막 이용일. `bizone.stop_date(m)`: 무료 → 입력일자+1개월, 유료 → 이용종료일+1일
  (비어 있으면 None = 계속 발송). `free_expired(m)` 은 이름과 달리 무료·유료 공통 만료 판정 → `run()` 에서 빼고 `notify_expired`(코드|중지일 기준 1회)
- 홈페이지 푸터 **연장신청**(또는 `https://wonpick.dscloud.biz/#renew`, 만료 문자 기본 문구에 링크) → `POST api/renew {bizno, phone, plan 월간|연간}`
  (CORS·rate_ok 는 신청·해지와 같음, 회원 일치 필요, 해지 회원은 400, 같은 회원 대기 건은 요금제만 갱신) → `bizone/renewals.xlsx` 대기 + 텔레그램
- 관리자 **🔄 연장 신청** 탭: `GET api/admin/renewals`(지금 요금제·중지일·승인 시 기간 `_newPeriod`), `renewals/approve|reject {no, memo}`
  승인 = `renew_period`(유료 기간이 남았으면 그 다음 날부터) → members 요금제·이용종료일·**갱신일자**(승인한 날)·사용 Y, renewals 이용기간·처리자·처리일시
- members.xlsx **갱신일자**(`renewed`, 이용종료일 뒤, 2026-12-03) = 마지막 연장 승인일. 입력일자(가입일)는 그대로. 관리자 직접 수정 시 날짜 검증
- 관리자 회원 목록: 요금제 배지(무료 회색·월간 파랑·연간 보라, `_plan`)·가입일·갱신일·이용 마지막 날(`_lastDay`, 무료는 '(체험)'),
  상태 필터 옆 **요금제 필터**(`#planFilter` 전체/무료/월간/연간, 상태 필터와 함께 걸림). 요금제 통계 칸은 사용자 요청으로 넣지 않음
- 결제 연동 없음: 입금 확인은 관리자가 수동. 금액 `bizone.PLAN_PRICE`(월간 9,900 / 연간 99,000), 기간 `PLAN_MONTHS`
- 연간 리포트(`report.annual_members`)도 기간 만료 회원은 뺌

## 신청 요금제 선택 · 입금 안내 (`pay.py`, 2026-12-08) — 결제(PG) 연동 전까지 무통장 입금
- 홈페이지 신청 폼 맨 위 **요금제**(무료·월간·연간, 요금제 표 버튼 `a[data-plan]` 이 미리 고름) → `api/signup` 의 `plan`.
  월간·연간 = 회원은 **무료 체험으로 바로 시작** + `queue_renew` 로 연장 신청 '대기' 자동 등록(이미 유료 회원이면 안 만듦), 포함 키워드 제한 없이 저장(입금 전엔 plan_limit 이 앞 3개만)
- 응답·연장신청 응답 `pay` = `pay.info`: 요금제·입금액(부가세 포함)·기한(신청일+days)·입금자명(사업명)·회원번호·접수번호, 계좌는 `ready` 일 때만
  (계좌 미설정이면 화면은 '담당자가 연락처로 안내'). 홈페이지 완료 화면·연장 완료 화면에 `payBox`(계좌 복사 버튼)
- 계좌 설정: 관리자 '🔄 연장 신청' 탭 아래 **입금 안내 설정** → `data/pay.json` {bank, account, holder, days}. API `GET api/admin/pay`·`POST pay/save`, `GET renewals` 에도 `pay`.
  **계좌는 서버에만** — 홈페이지 코드·공개 저장소에 넣지 말 것. **요금은 부가세 포함**(12-08 사용자 확인, 홈페이지 '(부가세 포함)') — 따로 더하지 않음
- 메일(mail.py 설정돼 있을 때, 실패해도 신청은 그대로, 응답 `mailed`): 신청 확인(`signup_mail`, 무료는 연장 안내·유료는 입금 안내) · 연장신청 입금 안내(`renew_mail`) · 관리자 승인 → 이용 시작(`start_mail`, 승인 응답 `mailed`)
- 테스트 `TestRenew.test_signup_paid_plan_pay_guide`

## 문자 발송 (`sms.py`, 솔라피, 2026-12-02)
- 솔라피 REST `POST https://api.solapi.com/messages/v4/send`, 인증 `HMAC-SHA256 apiKey=, date=, salt=, signature=hex(HMAC(secret, date+salt))`
- 설정은 관리자 페이지 **💬 문자 발송** 탭 → `data/sms.json`(600) {api_key, api_secret, sender, template}. Key·Secret 을 비우고 저장하면 기존 값 유지.
  Secret 은 화면·오류 문구에 안 나감(status 는 Key 도 가림). 발신번호는 솔라피에 사전 등록된 번호여야 함
- 문구 치환 `{사업명} {이름} {중지일} {회원코드}`(중지일 = `bizone.free_until`). 비우면 `sms.DEFAULT_TEMPLATE`
- API `api/admin/sms`(GET), `sms/save`, `sms/test {to}`, `members/sms {codes:[…≤50], text?}` → 회원 '연락처'로 발송,
  보낸 시각은 `data/sms_sent.json`(회원코드→시각) → 회원 목록 `_smsAt` 으로 표시
- 관리자 회원 관리: 상태 **⏸ 무료 만료**(`_expired`/`_freeUntil`), 통계 칸·필터, 필터가 무료 만료일 때 **💬 모두에게 문자**, 회원 창 **💬 문자 보내기**
- 자동 발송은 없음(관리자가 눌러서 보냄). 전환 권유 문자는 광고성일 수 있어 (광고)·수신거부 표기 안내를 화면에 둠

## 수집 원본 영구 보관 + 수집 이력 DB (`history.py`, 2026-12-06) — 사용자 요청 "과거 통계를 보려면 지우면 안 됨"
- 예전: 일 원본(bids·prespec·award) 90일, 낙찰 월 원본 13개월 뒤 **삭제**. 이제 **지우지 않음** —
  일 원본은 최근 `bizone.RAW_PLAIN_DAYS`(90) 개만 .json, 그 전은 `compress_old` 가 `.json.gz` 로 압축(약 1/10). 낙찰 월 원본은 `report.KEEP_MONTHS = 0`(영구)
  일 원본 읽기는 `bizone.read_raw(sub, day)`/`raw_path`(압축본도) — weekly 가 씀. app_api·daily_mail 은 최근 며칠만 읽어 .json 그대로
- `data/history.db`(SQLite): `notice`(kind bid|pre, PK 공고번호·차수 → 같은 공고는 한 줄, 공고일 기준 ym) · `aw`(최종 낙찰, agency 통계) · `files`(원본별 sig) · meta(synced)
  `sync()` = 바뀐 원본 파일만 그 파일 줄을 지우고 다시 넣음(BEGIN IMMEDIATE 안에서 sig 재확인 → 여러 프로세스 안전), **원본이 없어져도 줄은 남음**. src 는 확장자 없는 이름이라 압축돼도 같은 원본
  WAL 안 씀(uWSGI root·예약 실행 데이터 주인이 함께 써서 -wal/-shm 권한 문제) → 기본 저널 + timeout 30
  호출: 매시간·저녁 예약 실행 끝(`history.sync()`/`agency.load()`, automate.log 의 `history`) · 앱·관리자 통계 요청은 `connect(("aw",))`(낙찰 원본 목록 stat 만, 바뀐 게 없으면 DB 안 엶)
- 관리자 🗄 데이터 현황: 카드(입찰공고·사전규격 이력 / 낙찰 이력 / 기관·업체 / 금액), 원본 표(압축 수), **월별 수집 추이**(최근 24개월 `db.trend`), 이력 조회에 **📢 입찰공고·사전규격**(search kind `notice`, 공고명·기관) 추가, 기관·업체 상세는 전체 기간
- 관리자 **수집 정보 조회** 탭(`data-tab="browse"`, 2026-12-06 사용자 요청): `GET api/admin/collected?kind=bid|pre|award&from=&to=&cat=&q=&min=&max=&sort=new|old|amount|deadline&page=`
  (`history.query`, 50건씩, 합계 건수·금액) · `GET api/admin/collected/xlsx?…`(같은 조건 최대 `EXPORT_MAX` 5,000건, `export_sheet` → write_xlsx 임시 파일).
  공고명 = 나라장터 링크(notice.url, https 만), 기관·낙찰업체 누르면 데이터 현황 통계. VERSION 2 에서 notice.url·aw.no 칸 추가 — 예전 DB 는 ALTER 후 files 비워 남은 원본 다시 반영
- 남은 일: 수집 시작(2026-12-01) 전 공고 소급(API별 하루 1,000건 한도 → 며칠에 나눠), NAS 외부 백업(Hyper Backup — 사용자)

## 안드로이드 앱 API (`app_api.py`, 2026-12-02) — 앱 코드는 `D:\projects\bizone-app`
- **발주기관·낙찰업체 통계**(2026-12-06, `agency.py`): `GET app/agency?name=` · `GET app/company?bizno=|name=|mine=1`(mine = 로그인한 회사).
  낙찰 원본 `data/awards/*/YYYYMM.json.gz` → 수집 이력 DB `data/history.db` 의 aw 표(아래 '수집 이력 DB', 예전 `award_stats.db` 통째 재생성은 12-06 폐기 — 운영에 남은 파일은 안 씀). 요청마다 그 기관·업체 줄만 읽어 계산. 앱은 최근 TREND_MONTHS+1 달만(ym 조건), 관리자 `?all=1` 은 전체 기간.
  ※ 처음엔 기관·업체별 집계를 메모리(json.gz)에 들었는데 실측 규모(7만4천 건·기관 9,756·업체 3만2천)로 프로세스당 100MB 넘어서 버림. 예약 실행(bizone.main)이 report.daily 뒤 `agency.load()` 로 미리 만듦.
  기관 응답: scale(월별·구분) · bids(앱 공고 사본 최근 MAX_DAYS 일) · award(낙찰률 평균·중앙·분포, 참가업체, 단독응찰) · winners TOP10(bizno 포함) · recentAwards 5 — 무료는 뒤 셋 빼고 locked.
  업체 응답: scale · award · agencies TOP10 · recentAwards — **월간·연간 전용**(무료는 locked 만). 사업자번호 없으면 이름이 같은 업체 중 낙찰 많은 곳. 최종 낙찰 목록뿐이라 참가 횟수·승률 없음.
  개찰결과 notices 에 `winnerBizno`(app_index 사본 `INDEX_V` 올려 다시 만듦). 연간 리포트 '주요 발주기관' 시트(`agency.report_rows`). 12-06 원본은 용역·물품 2026-06~ (공사 없음)
- **관리자 🗄 데이터 현황 탭**(2026-12-06): `GET api/admin/data`(`agency.data_status` — 원본 폴더별 보관기간·파일 수·날짜 범위·크기·마지막 저장, 통계 DB 줄 수·기관·업체·금액) · `GET api/admin/stats/search?q=&kind=agency|company|title`(`agency.search`, LIKE `ESCAPE '!'`, 30건) · `stats/agency?name=` · `stats/company?bizno=|name=`(요금제 상관없이 전체). 화면은 왼쪽 검색 결과, 오른쪽 기관(보라)/업체(청록) 상세, 서로 오가는 링크. 원본은 파일(보관기간 지나면 자동 삭제), 통계 DB 는 원본에서 다시 만드는 사본
- **공고별 받은 시각 `_got`**(2026-12-04): 매시간 수집이 그날 원본을 통째로 다시 써서 앱 카드 시각이 모두 마지막 수집 시각으로 바뀌던 문제 →
  `_day_index` 가 다시 만들 때 이전 사본의 `_got` 을 이어받고 새 공고만 이번 수집 시각(`_stamp_got`). 이전 사본에 `_got` 이 없으면 게시 시각으로 짐작.
  `push_new` 첫 줄에서 `_day_index(today)` 를 불러 매 수집마다 사본 갱신(FCM 미설정이어도). 항목의 `received` = `_got`

- `/nara/api/app/*`, `_route` 에서 POST CSRF 확인 바로 뒤에 분기(로그인 쿠키 안 씀). 앱은 POST 에 `X-Requested-With: nara` 를 붙임
- 로그인: `POST app/code {bizno, phone}` → members.xlsx 에서 사업자번호+연락처 일치·해지 아님·사용 Y·이메일 있음 확인
  → 6자리 인증번호(sha256, 5분, 5번 틀리면 폐기)를 **등록 이메일로** 발송 → `POST app/verify {bizno, phone, code, device}` → 기기 토큰
  (`Authorization: Bearer`, 서버엔 sha256 만, 회원당 기기 5대 — 넘으면 오래된 것부터 정리). 해지되면 다음 요청에서 토큰 삭제(401)
- 제한: 인증번호 요청 IP당 10분 10회·사업자번호당 1시간 5회, 확인 IP당 10분 20회. 메일 실패 503 + 텔레그램 알림
- `GET app/me`(요금제·`joined`·`lastDay`(이용 마지막 날, `stop_date`-1)·`renewUrl`·조건), `GET app/notices?days=7`(최대 14, 수집일 최신 먼저·그날은 마감순, 회원 조건은 `bizone.match` 그대로 → 엑셀을 고치면 바로 반영.
  2026-12-03 **개찰결과**(`kind:"result"`, id `r:공고번호-차수-분류-재입찰`, data/award 원본, 금액 조건은 낙찰금액, `rate`·`winner`·`bidders`·`opening`)도 그날 공고 뒤에 최근 개찰 먼저 — 요금제 구분 없음, 푸시 건수엔 안 셈),
  이용기간 끝난 회원의 거절 응답(code 403·토큰 401)엔 `renew`(연장신청 주소) → 앱이 '연장신청 하기' 버튼,
  `POST app/fcm {token, enabled}`(푸시용 FCM 토큰 저장 — 발송은 아직 없음), `POST app/logout`
- **관심 조건 바꾸기** `POST app/conditions {include, exclude, kinds[], pre}` (2026-12-04, `update_conditions`): 포함 1개 이상·구분 1개 이상 검증(400),
  사업자번호당 1시간 10회(`COND_RATE`, 400 은 안 셈) → `bizone.add_member` 로 members.xlsx 그 회원 줄의 포함·제외·구분·사전규격만 고침
  → 텔레그램 알림, 응답 `member`(= me 와 같은 모양). 무료 회원도 원래 조건 전체를 저장(제한은 읽을 때 `plan_limit`)
- 데이터: `data/app_codes.json`, `app_devices.json`, `app_rate.json`, `app_index/YYYYMMDD.json`(원본 bids/prespec 에서 필요한 칸만 뽑은 사본, 원본 mtime 바뀌면 다시 만듦)
- **Play 심사용 계정**: `data/app_review.json` {bizno, phone, code} 가 있으면 그 번호는 메일 없이 고정 인증번호로 로그인

## 앱 푸시 (`fcm.py`, 2026-12-02) — FCM HTTP v1
- 관리자 **📱 앱 푸시** 탭에 Firebase **서비스 계정 키**(JSON) 저장 → `data/fcm.json`(600). 개인키는 status·오류에 안 나감
- 액세스 토큰: 서비스 계정 개인키로 JWT **RS256 직접 서명**(PEM PKCS#8/#1 을 DER 파싱, CRT pow, 서명 후 공개키로 자체 검증)
  → token_uri 교환, `data/fcm_token.json` 1시간 캐시. 2026-12-02 서명 결과가 .NET RSA SignData 와 바이트 단위로 같음을 확인
- 발송: `bizone.main`(예약 실행, `--no-state` 아니고 수집 성공 시) → `app_api.push_daily(nara_app)`:
  FCM 토큰 있고 앱에서 알림 켠 기기 + 사용 중 + 무료 기간 안 끝난 회원 → 오늘 수집분(`notices(rec, 1)` 중 받은 날=오늘) 있으면
  "오늘 맞춤 공고 N건 / 첫 공고명 외 N-1건". 같은 날 한 번(`data/app_push.json`), 만료 토큰(404·UNREGISTERED)은 fcm 칸 비움.
  결과는 automate.log 의 `push`. 오류 3번이면 그날 중단
- API `api/admin/fcm`(GET 상태+기기 수), `fcm/save {key}`, `fcm/clear`, `fcm/test {code}`(회원 기기로 시험 푸시)
- 알림 채널 id `notices` (앱과 같게). 테스트는 실행 때 RSA 키를 만들어 씀(저장소에 개인키 없음)
- 테스트 `dev/tests/test_app.py` (메일은 가짜)

## 주간 업종별 공고 글 (`weekly.py`, 2026-12-03) — 홍보용 콘텐츠
- 원본 `data/bids|prespec/YYYYMMDD.json` 만 씀(API 호출 없음). 한 주 = 월~일(입찰공고 공고일시·사전규격 접수일시), 취소공고 빼고 같은 공고는 최신 차수만
- 업종 `weekly.SECTORS`(순서 = 블로그 올릴 순서, 포함/제외 단어 → `bizone.match`): 정보화·SW, 청소·미화, 경비·보안, 시설관리, 교육·연수, 연구·컨설팅, 홍보·디자인·영상, 행사·축제, 설계·감리·측량
- 글 = 제목·소개(주마다 문구 돌림)·금액 TOP10 입찰공고·사전규격 TOP5·공고 많은 기관·업종별 입찰 팁·가입 안내·출처 고지.
  저장 `data/weekly/<월요일>.json`(104주). 다시 만들어도 블로그 게시 표시(`blogPosted`·`blogUrl`) 유지
- 홈페이지 정적 페이지: `weekly.SITE_DIR`(= web/home/weekly, `NARA_SITE` 로 변경 — 테스트·로컬 서버는 임시/dev 폴더) 에 `index.html` + `<주>-<업종>.html`
  (canonical·OG, 홈페이지와 같은 색, 공고명은 나라장터 링크 nofollow). uWSGI(root)가 쓰면 `report._own` 으로 데이터 폴더 주인에게 넘김.
  홈페이지 메뉴·푸터에 `/weekly/` 링크
- 검색엔진(2026-12-04): 페이지마다 og:image(홈페이지 `/og-image.png`)·twitter·아이콘, 글은 NewsArticle·목록은 CollectionPage JSON-LD.
  `write_site` 가 `SITE_DIR/sitemap.xml` 도 씀 → 홈페이지 `/sitemap.xml`(색인)이 `/sitemap-pages.xml`(고정)과 `/weekly/sitemap.xml` 을 가리킴
- 예약 실행(매시간·저녁 모두) `bizone.main` → `weekly.scheduled()`: 지난주 글을 아직 안 만들었으면(`data/weekly_state.json`) 만들고 텔레그램 알림 — 주마다 한 번. 로그 automate.log 의 `weekly`
- 관리자 **📝 주간 글** 탭: `GET api/admin/weekly`(주 목록·`next` 다음에 올릴 글), `GET weekly/post?w=&s=`(블로그용 인라인 스타일 HTML·텍스트),
  `POST weekly/make {week}`, `POST weekly/posted {week, slug, posted, url}`. 본문 복사는 ClipboardItem(text/html) → 네이버 블로그에 표·링크 그대로 붙음
  (네이버 블로그는 글쓰기 API 가 없어 게시는 사람이 함)
- **반자동 게시 도구** `dev/naver_blog/post.ps1` (PC, Playwright CLI `playwright-cli` 세션 `naver` = 로그인 유지 Chrome 프로필, Node 는 `%LOCALAPPDATA%\Programs\node`):
  `post.cmd`(= post.ps1, 실행 정책 Bypass) 한 번에 ① `_drafts.json`(임시저장했지만 발행 기록 안 된 글) 각각을 블로그 RSS
  `https://rss.blog.naver.com/<아이디>.xml` 제목(공백 무시)과 맞춰 발행된 것은 `POST api/blogbot/posted` 로 자동 기록 ② 이번 주 남은 업종을
  `GET api/blogbot/next?skip=주/업종,...`(이미 임시저장한 글 건너뜀, 한 번에 한 주만, 기본 최대 9개) 로 하나씩 받아 새 글쓰기 화면
  (쓰던 화면이면 beforeunload 수락, '작성 중인 글' 팝업 취소)에 제목·본문 ClipboardItem(text/html)·태그·카테고리 채우고 **임시저장**(`save_btn`,
  저장 개수 늘었는지 확인 — 태그도 저장됨) → `_drafts.json` 에 추가. **최종 발행은 사람이** 임시저장 목록·휴대폰 앱에서 하나씩.
  옵션 `-One`(하나만) `-Check`(①만) `-Peek`(목록만) `-Force`(임시저장 목록 비움) `-Category 이름`. 블로그 아이디는 글쓰기 주소에서 읽어 `_blogid.txt` 에 기억.
  (2026-12-03 사용자 요청: 한 업종씩 → 그 주 업종 모두 임시저장으로 바꿈. 예전 `-Done`/`_post.json` 은 없앰 — 남아 있으면 자동으로 `_drafts.json` 으로 옮김)
  토큰: 관리자 '🤖 자동 입력 토큰'(`POST admin/weekly/bot-token`, `data/blogbot.json` 에 sha256 만) → `dev/naver_blog/token.txt`(git 제외).
  `blogbot/*` 는 로그인 쿠키 없이 토큰만, next·posted·week(쇼츠용 한 주 숫자·상위 공고)·notify(PC 자동 실행 결과 → 텔레그램, 600자·1시간 6번, 2026-12-05) 네 가지뿐. 자동 실행 = Windows 작업 스케줄러 "Bizone 블로그 임시저장"(PC 로그인 때) → `dev/naver_blog/auto.ps1`(기록 auto.log). Claude Code 스킬 `naver-blog-post`(사용자 ~/.claude/skills)
  - 주의: PowerShell 에서 `-s=$session` 처럼 `-` 로 시작하는 인자 안 변수는 안 펼쳐짐 → `"-s=$session"` 로 감쌀 것(2026-12-03 실제 발생: 로그인 안 된 새 브라우저가 열림)
  - 네이버 에디터 선택자(2026-12): iframe `#mainFrame`, 제목 `.se-documentTitle .se-text-paragraph`, 본문 `.se-component.se-text .se-text-paragraph`,
    발행 설정 `button[class*=publish_btn]`, 태그 `[class*=layer_publish] input[class*=tag_input]`, 카테고리 `button[class*=selectbox_button]` → `label[class*=radio_label]`,
    최종 발행 `button[class*=confirm_btn]`(누르지 않음). 클래스 뒤 해시는 바뀔 수 있어 `[class*=...]` 로 찾음

## 조달청 밖 API 등록 (2026-12-06)
- 사용자가 data.go.kr 에 활용신청한 다른 기관 API 10개를 운영 API 목록(apis.json)에 등록 — API 조회 탭에서 조회만(자동 수집·회원 알림엔 아직 안 씀):
  LH 입찰공고 15159012 · 사전규격 15159011 · 개찰결과 15159014 · 예정가격 15159015 · 계약현황 15159010(bidNum 필수),
  방위사업청 입찰공고 15158416 · 입찰결과 15158417 · 조달계획 15158418, 창업진흥원 K-Startup 15125364, 중소벤처기업유통원 지원사업 15163956
- 서부발전 입찰공고 15003821 은 data.go.kr 에 Swagger 명세가 없어(예전 방식) 등록 실패 — 붙이려면 명세를 손으로 만들어야 함
- **회원 맞춤 수집에 연결**(`others.py`, 같은 날 사용자 요청): `bizone.run()` 이 나라장터 수집 뒤 `others.collect()` —
  LH 입찰공고(getOpenBidInfo, 공고일 범위)·LH 사전규격(의견마감 오늘~30일, 이미 마감 뺌)·방위사업청 입찰공고(물품·용역 getDmstcCmpetBidPblancList,
  공사 getFcltyCmpetBidPblancList, 공고일 범위)를 **나라장터 칸 이름으로 바꿔** bids·pres 목록에 더함 → 원본·회원 엑셀·매일 메일·앱·푸시·history 가 그대로 씀.
  공고번호 `LH<bidNum>` / `D2B<연도><pblancNo>`, LH 사전규격 번호 `LH<sha1 10자>`(번호 칸이 없어 이름·부서·마감·예산으로), `_출처` LH|방위사업청, 링크 = 기관 첫 화면(ebid.lh.or.kr·d2b.go.kr).
  날짜(일) 단위 조회라 `data/others_seen.json`(id → 처음 본 날, 120일)으로 **처음 본 날의 원본에만** 넣음. 방위사업청 공고 중 g2bPblancNo 가 이번 나라장터 공고번호와 같으면 뺌.
  API 목록(apis)에 있을 때만, 회원이 원하는 구분만 호출(회당 API별 1~2건). 실패는 경고만. 결과 `otherKinds`(automate.log·텔레그램 요약·관리자 미리 돌려보기)
  주간 글(weekly.load_week)은 `_출처` 있는 공고를 뺌(출처 문구가 '조달청 나라장터'). 낙찰(개찰) 결과는 아직 나라장터만
- `core.parse_response` 가 이제 XML 전용 응답(LH·방위사업청, LH 는 EUC-KR → `decode_body`), 목록이 맨 위 `data[]`(창업진흥원, matchCount)·`item[]`(유통원) 인 JSON 도 해석
- **2026-12-07 고침**: ① '처음 본 날' 기록은 **예약 실행만**(`record=scheduled`) — 일요일 관리자 미리 돌려보기가 기록해 월요일 08시 LH·방사청 0건이 됨.
  운영 others_seen.json·안 쓰는 award_stats.db 는 `/bizone-data/backup/deploy-20261207-seenfix/` 로 옮김.
  ② 링크: LH 는 상세 화면 GET `ebid.lh.or.kr/<업무별 DetailListCmd>.dev?bidNum=&bidDegree=<2자리>&cstrtnJobGbCd=10|20|30|40` (`others.lh_url`, 차수 2자리 아니면 안 열림),
  국방전자조달 상세는 POST(발주기관코드·공고구분·공고번호·차수·판단번호/공사번호·요구년도) + **그 사이트 세션**이 있어야 열려(처음 온 사람 500, 다른 사이트에서 대신 못 엶 — 12-07 중계 페이지 시험 후 폐기) → `others.d2b_link`: 업무별 목록에 GET `numb_divs=1&search_numb=<공고번호>&date_divs=0&date_from=&date_to=<공고일>` → **그 공고 한 건만 걸러진 목록**, 제목 누르면 상세. 앱 안내 문구도 search_numb 있으면 그렇게.
  **앱은 상세를 바로**(12-07): 앱 웹뷰는 그 사이트 안 요청이라 목록 GET 후 상세 POST 가 됨 → `others.d2b_query` 가 6칸을 `_d2b`('k=p|e&c=&s=&n=&o=&d=&y=', 물품·용역 = dcsNo·demandYear / 공사 = cntrwkNo·pblancYear)로 보관, 앱 사본 BID_KEYS·`INDEX_V 5`, 앱 공고 API `d2b`. 예전 공고는 빈 값(앱은 걸러진 목록).
  ③ **개찰결과 연동**(`others.collect_awards`, 같은 날 운영 실제 응답으로 규칙 확인 → 낙찰정보 목록에 더함, 나라장터 낙찰정보 API 가 등록돼 있을 때만):
  LH 개찰(15159014 getOpenTenderopenList, openDtmStart/End)은 입찰업체별 줄·투찰금액 오름차순·상태 미심사|낙찰하한율미만|심사제외|예가초과뿐 →
  **'미심사' 중 최저가 = 개찰 1순위(적격심사 전)**, 낙찰업체 칸에 `RANK1` " (개찰 1순위·심사 전)" 붙임(확정 낙찰자 아님, 하루 수천 줄 → 999건씩 여러 페이지).
  방사청 입찰결과(15158417) 목록 bidResult 낙찰|순위확정|유찰 → 낙찰·순위확정만 업체 목록(*MnufList, 물품·용역 dcsNo·demandYear·iemNo·opengDate·orntCode /
  공사 orntCode·cntrwkNo·ntatPlanDate=opengDate) 호출: 비고 bidxNote '낙찰' = 확정 낙찰자, 순위확정은 순위 1 + RANK1. 물품·용역 구분은 이름에 '용역' 있으면 용역.
  others_seen.json 'a:<번호>-<차수>:<1순위|낙찰>' 로 처음 본 날만, 이미 넣은 결과는 업체 목록을 다시 안 부름(한 번에 최대 DAPA_AWARD_MAX 40). 앱 낙찰 링크는 `_출처` 있으면 bidNtceDtlUrl.
  운영 첫 미리 돌려보기(12-07 08:58): LH 개찰결과 5 · 방위사업청 입찰결과 10, 경고 없음
  **호출 줄이기(12-07 저녁)**: 방사청 입찰결과 API 는 하루 한도가 ~100건 — 매시간 오늘 결과의 업체 목록을 다시 불러 127번, 14시부터 한도 초과.
  → `others_dapa_cache.json`(그날 업체 목록으로 만든 결과, 낙찰자 못 찾은 건 null)로 같은 날 다시 안 부름 · 예약 실행은 `DAPA_AWARD_HOURS`(9·12·15·18·20시)만
  (그 밖 시각은 캐시 결과만 오늘 원본에 넣음) · 목록은 오늘·어제 개찰만(`DAPA_AWARD_DAYS`). 미리 돌려보기는 시각 상관없이 부름(캐시는 읽기만)
- **출처·번호·링크 점검 (2026-12-07 오후)**: ① 앱 색인(`app_api.*_KEYS`)에 `_출처`가 빠져 LH·방사청 개찰결과 원문이
  'LH2604263' 같은 엉터리 나라장터 주소로 감 → `_출처`·`_원번호`·(낙찰)`bidNtceDtlUrl` 보관, INDEX_V=3. 출처 있는 건 bid_link 안 씀.
  ② 내부 번호(LH…·D2B…·LH+해시)가 화면·메일·엑셀에 그대로 보임 → `_원번호`(LH 'bidNum-차수2자리', 방사청 'pblancNo-차수') +
  `bizone.notice_no(it)`(수집 항목)·`bizone.shown_no(no)`(기록 DB 문자열 → (번호, 출처)). LH 사전규격은 번호 없음(빈칸).
  ③ 엑셀(BID/PRE/AWARD_COLS)·메일 시트·기록 엑셀에 **출처** 칸, 앱 API 항목에 `source`. ④ "나라장터" 고정 문구 → "원문(나라장터·LH·국방전자조달)".
  ⑤ LH 사전규격 링크 = 사전규격공개 목록 `LH_PRE_LIST` (GET 검색어는 안 먹음). 앱은 출처별 버튼("LH 전자조달에서 원문 보기")·목록 안내 문구.

## 지난 공고 보충 (`bizone.backfill`, 2026-12-07)
- 저녁 예약 실행(main, --no-state 아님)마다 **원본 일 파일이 없는 지난날**을 그제부터 거꾸로 `BACKFILL_DAYS`(4)일씩, `BACKFILL_FROM`(2026-06-01)까지
- 그날 0시~23:59 **전체 구분**(KINDS·PRE_KINDS) 입찰공고·사전규격 → `data/bids|prespec/<day>.json` (meta `backfill` 시각). 이미 있는 날은 절대 안 덮음
- 회원 파일·메일·푸시는 안 만듦 — history.db(통계)가 다음 sync 에서 읽음. 결과는 automate.log 의 `backfill` ({days, left, error})

## 관리자 화면 파일 나눔 (2026-12-07)
- `admin.html`(뼈대) + `admin.css` + `admin.js`(회원 관리 등) + `admin-tools.js`(도구·설정). 순서 그대로 일반 `<script src>` 라 전역 함수 공유는 예전과 같음
- `nara_app.ADMIN_ASSETS` — `/nara/<파일>`·`/nara/admin/<파일>` 모두 **관리자 로그인 + admin_ip_ok** 일 때만 200, 아니면 404. 배포 때 4개 함께 올릴 것

## 방문 통계 · 외부 감시 · PC 백업 (2026-12-08, 전체 검토 후)
- **방문 통계** `visits.py`: 홈페이지(index.html)·주간 글(`weekly._CANON_JS`)이 `GET api/public/hit?p=&r=&u=`(Image 비컨, Referer 가 우리 사이트일 때만 셈, 봇 UA 제외) →
  `data/visits/YYYYMM.json` 날짜별 조회·방문자·들어온 곳(`ref_name`: 네이버·구글…/도메인)·페이지·utm_source. 방문자 = 그날 salt+IP+UA sha256(앞 16자)을 `_seen_<날>.json` 에만, 이틀 뒤 salt·seen 삭제 → **IP 저장 안 함**.
  사건(`event`): 신청(새 접수만, 유료 = signup_paid)·연장·해지 새 접수·성적표 조회는 라우터가 처리 성공 때 셈. 관리자 '📈 방문 통계' 탭(`GET api/admin/visits?days=`)
- **대표 주소 이동**: 홈페이지 3개 파일·주간 글 머리의 스크립트가 http·www.wonpick.kr·옛 wonpick.dscloud.biz → `https://wonpick.kr`(정적 nginx 라 서버 리다이렉트 대신, 로컬 미리보기는 그대로)
- `/nara/`·`index.html`: 로그인 안 한 방문자 → 302 `HOME_URL`(옛 조회기 화면 숨김). 로그인 화면 제목 '원픽 관리자'(noindex)
- **외부 감시** `.github/workflows/uptime.yml`(저장소 루트): GitHub Actions 15분마다 홈페이지('원픽' 글자)·`nara/healthz`(ok·writable) 확인, 실패 시 1분 뒤 재확인 → 작업 실패 = GitHub 가 메일
- **PC 백업** `dev/nas-backup.ps1`: 배포 계정으로 `/bizone-data/nara`·`/bizone-data/bizone` 폴더를 File Station Download(폴더 → zip) → `D:\wonpick-backup\YYYYMMDD-*.zip`(14일, 기록 backup.log),
  실패 시 텔레그램(blogbot/notify). 작업 스케줄러 '원픽 NAS 백업' 매일 21:30(놓치면 PC 켤 때). 12-08 첫 실행 약 205MB. NAS 안 Hyper Backup(클라우드)은 아직 없음
- `nas-deploy.ps1 -Blog index.html` = `/web/blog/...`(blog 루트 파일). 같은 이름 파일(index.html 등)을 -Site 와 한 번에 올리면 백업 단계가 실패하니 따로

## 알려진 사항 / 개선 후보
- `nara_app.py` 의 `NARA_DATA` 환경변수 지원은 로컬 개발용으로 추가됨(2026-11-30). NAS 동작은 동일
- `index.html` 연결 실패 메시지에 PC판 문구("server.py가 실행 중인지") 남아 있음
- `users[*].ver` 필드는 쓰이지 않음 (세션 끊기는 `bump_ver` 가 세션 삭제로 처리)
- git 원격 백업 없음 (PC 디스크에만 있음)

## 쇼츠 영상 — 업종별 주간 브리핑 (`dev/shorts`, 2026-12-05, PC 전용 · NAS 에 안 올림)
- `make.ps1` → 운영 `GET api/blogbot/week[?week=]`(토큰 = dev/naver_blog/token.txt, `weekly.bot_week`: 업종별 counts·상위 공고 5·사전규격 3·기관, 주소·공고번호 없음)
  → 업종마다 `render.js`(playwright-cli 에 딸린 playwright-core + PC Chrome 헤드리스, 1080×1920 30fps) → ffmpeg(`%LOCALAPPDATA%\Programs\ffmpeg`, gyan.dev essentials)
  → `out/<주>/NN-업종.mp4`(약 28초) + 같은 이름 `.txt`(제목·설명·해시태그). 이미 있으면 건너뜀(`-Force` 다시, `-Only slug`, `-Notify` 텔레그램)
- 화면 **`template-news.html`(뉴스형 "조달 위클리", 기본 — 2026-12-05 사용자 선택)**: 위 방송 바(NEWS·조달 위클리·방송일=다음 월요일)·아래 "조달 속보" 자막 띠, 장면 = 오프닝 → 헤드라인(숫자판 + "N건 쏟아졌다… 최대 X억") → 주요 공고 ①②③(기사 표) → 가장 활발한 발주처 → 클로징. 실제 방송사 이름·로고 흉내 금지. 카드형 `template.html`(-Template)도 남김, 샘플 `samples/`(git 제외).
  카드형 장면 = 훅(이번 주 N건 카운트업·총액) → 한눈에(입찰·사전규격·최대 금액) → 금액 TOP 3·2·1 카드 → 기관 TOP 3(‘각 수요기관’ 제외) → 앱 소개·민간 서비스 고지.
  애니메이션은 전부 `__setTime(초)` 계산(CSS 애니메이션 없음 → 프레임 정확). 쇼츠 안전 영역(위 ~200·아래 ~380·오른쪽 ~150px) 피함. 조달청·나라장터 로고 쓰지 않음
- 장면 확인: `node render.js --data out/<주>/_week.json --slug it --still 2,6,10 --out _preview`
- 음악: `bgm.mp3` 두면 깔림(저작권 무료만, git 제외). 없으면 무음 → 앱에서 올릴 때 사운드 선택 권장. 올리기는 사람이(YouTube·TikTok API 는 심사 전 비공개 제한)
- **변형(2026-12-05 "매주 같은 영상은 이상해")**: make.ps1 이 주마다 뉴스형·카드형 번갈아(2024-01-01부터 센 주 번호 짝수 = 뉴스형), 제목 문구 4가지 돌림. 템플릿은 주+업종 해시 `V`·`pick(arr,k)` 로 색 테마 4·오프닝/훅 3·헤드라인 4·보조 문구 3 고름(같은 주·업종은 늘 같은 결과)
- 자동: `dev/naver_blog/auto.ps1`(PC 로그인 때) 끝에 `make.ps1 -Notify` — 그 주 영상이 없을 때만 만듦(9개 약 10분)

## 카드뉴스 '조달 위클리' (`dev/cardnews`, 2026-12-07, PC 전용) — 인스타그램 8장
- 사용자가 `D:\projects\조달위클리` 에 시험으로 만든 신문형 카드(1080×1350)를 그대로 옮긴 것. `make.ps1` → `blogbot/week` → `cards.js`(Chrome 헤드리스, template.html 의 `__page(n)`)
  → `D:\projects\원픽홍보\03_이미지\카드뉴스\<주>\card-01~08.png` + `글.txt`(올릴 글·해시태그). 원픽홍보 아래라 매일 21시 NAS 백업에 같이 올라감. `-Force` 다시, `-Notify` 텔레그램
- 장: 표지 · 숫자 · 업종 순위 · 최대 입찰 TOP5 · 발행 주(월~금) 마감 · 사전규격 TOP5 · 공고 많은 업종 3개의 팁(weekly.SECTORS tip 을 cards.js 가 읽음) · 원픽 안내. 제N호 = 2026-11-30 주가 제1호
- 숫자는 서버 `weekly.week_summary`(주간 파일 `summary`, blogbot/week 응답에 포함, 예전 주는 원본에서 계산): 업종 구분 없는 전체 건수·TOP·마감·사전규격.
  TOP 에서 빼는 것: 단가계약(계약방법·제목), 마감이 LONG_DAYS 넘게 먼 공고, 1조 이상(`SUMMARY_MAX_AMOUNT`, 12-07 실제 간병 용역 1조 7,800억 입력 오류). summary 없으면 템플릿이 업종 합계로 대신함
- 템플릿 `group()`: 같은 기관 + 괄호 안·구역 번호만 다른 공고명은 한 줄 + '외 N건'
- 자동: `auto.ps1` 에서 쇼츠 다음에 `cardnews\make.ps1 -Notify` (그 주 card-08.png 없을 때만, 약 20초)

## 홍보 현황 (`promo.py`, 2026-12-07) — PC 자동 실행을 서버에서 확인·다시 시킴
- PC `dev/naver_blog/auto.ps1 -Steps blog,shorts,cards,upload [-Force]`: 단계마다 `api/blogbot/status` 보고(drafts·login·made). 로그인 풀리면(2) 네이버 창을 앞으로. 뮤텍스로 두 번 동시 실행 안 함(종료 4)
- `upload.ps1`: 최근 주 쇼츠 mp4·txt, 카드 png·글.txt → `blogbot/upload`(날 바이트 90만씩, `?w=&f=&off=&total=`) → `data/promo/<주>/`(6주 보관). **글.txt 는 디스크에 caption.txt** (NAS 파이썬 파일 이름 ASCII)
- `remote.ps1`(+`remote.vbs` 창 없이): 작업 스케줄러 '원픽 홍보 원격 실행' 30분마다 `blogbot/command` 물어봄(= PC 마지막 연락) → 명령 있으면 auto.ps1 실행 → 끝 보고. 등록 `-Install`
- 관리자 '📣 홍보 현황'(`api/admin/promo`, `promo/run|cancel|mark`, `admin/promo/file` Range): 문제 목록+다시 실행 버튼, 영상·카드 미리보기, 유튜브·인스타 올림 체크
- 매시간 실행(bizone hourly) `promo.watchdog()`: 월요일 12시 이후 주마다 한 번 지난주 점검표 텔레그램(`promo_alert.json`)
- `weekly.finished()`: 진행 중인 주는 `bot_next`(PC 임시저장)·`bot_week` 기본값에서 뺌. 관리자 화면 next 는 그대로

## 홍보용 데이터 (`showcase.py`·`partners.py`, 2026-12-07)
- **낙찰 성적표** `GET api/public/company?q=회사명|사업자번호` (로그인 없이, SIGNUP_ORIGINS CORS, IP당 10분 20회 `score_rate.json`) → `showcase.scorecard`:
  최근 12개월 낙찰 건수·금액·순위(상위 %)·업종·낙찰률·주요 기관 5·같은 기관 경쟁 업체 5·최근 낙찰·그 기관들의 지금 열린 공고. 이름이 여럿이면 `choices`.
  홈페이지 `#score` 구역('낙찰 성적표' 메뉴), 공유 링크 `?score=…#score`
- **소개 파트너**: 관리자 '파트너 소개' 탭(`api/admin/partners`, `partners/add|off`) → 6자 코드·링크 `wonpick.dscloud.biz/?ref=코드`.
  홈페이지가 `?ref=` 를 localStorage `wp_ref`(30일)에 두고 신청·연장 POST 에 `ref` → `partners.record`(사업자번호당 첫 소개만, `data/partners.json`), 텔레그램 알림에 '소개:'
- **낙찰 축하 카드·월간 동향**(PC `dev/showcase/make.ps1 -Kind congrats|monthly`, 토큰 = naver_blog/token.txt): `blogbot/congrats?week=` · `blogbot/monthly?ym=`
  → `D:\projects\원픽홍보\03_이미지\낙찰축하\<주>\card-NN.png+글.txt` · `04_보도자료\월간동향\<YYYYMM>\report.png+보도자료.txt`. '각 수요기관'은 기관 순위·증가 기관에서 뺌.
  자동: auto.ps1 의 `showcase` 단계(기본 단계, 카드뉴스 다음) — 축하 카드는 그 주 것이 없을 때, 월간은 매달 5일부터 지난달 것이 없을 때만 만들고 텔레그램(-Notify). 관리자 홍보 현황에서 '낙찰 축하·월간 동향' 다시 실행 가능

## 서비스 공지 · 원문 사이트 자동 점검 (`notice.py`, 2026-12-07) — 국방전자조달 장애 때 사용자 요청
- 관리자 **📢 공지 · 사이트 상태** 탭('발송 · 연결'): 공지 = `data/notices.json` {level down|maint|info, site all|g2b|d2b|lh, title, body, start, end(비면 무기한), by}.
  API `GET api/admin/notices`(공지 + 사이트 상태), POST `notices/save {id?…}`·`notices/end {id}`(지금 내리기)·`notices/delete {id}`·`sites/check`(지금 점검). 끝난 지 90일 지난 공지는 저장 때 정리
- 자동 점검: 나라장터·국방전자조달·LH 첫 화면 GET(6초, 실패면 바로 한 번 더). 연결 끊김·시간 초과·빈 응답·5xx = 실패, 인증서 오류·4xx 는 살아 있음.
  **연속 2번(FAIL_N) 실패 → 응답 없음** → 앱 자동 안내 + 텔레그램, 다시 응답하면 자동 해제 + 텔레그램. 상태 `data/site_status.json`(`_busy` 로 동시 점검 막음)
  점검 시점: 앱 `GET app/status` 때 10분(CHECK_EVERY) 지났으면 + 매시간 수집 끝(`bizone.py --hourly`) + 관리자 '지금 점검'. 따로 예약 작업 없음(밤·주말엔 앱 요청 있을 때만)
- 앱 `GET app/status` → {notices: 지금 보이는 공지(장애→점검→안내), down: 응답 없는 사이트}. 앱(`StatusRepository`)은 피드가 보일 때 1분 간격으로 받아
  피드 맨 위 띠·상세 '원문 보기' 위(그 사이트만)·원문 화면 오류 안내·설정 '공지사항'. 같은 사이트에 장애·점검 공지가 있으면 자동 안내는 숨김
- 테스트 `dev/tests/test_app.py` TestNoticeStatus (probe 를 가짜로)

## 앱 즐겨찾기 알림 (`favorites.py`, 2026-12-09)
- 앱에서 ☆ → '🔔 알림 받기 / 저장만'(다음부터 묻지 않기 가능) → 알림 받는 즐겨찾기만 `POST app/favorites {items:[{id,title,deadline,amount}]}`(전체 교체, 최대 200) · `GET app/favorites`.
  사람(사업자번호+그 사람 연락처)마다 따로 `data/app_favorites.json` {items, moved(예전 id→새 id), notices(새 공고 앱 모양)}. 사람 빼거나 기기 정리 때 `drop_devices` 가 같이 지움
- `app_api.push_new` 첫머리(매시간·저녁) `favorites.check()`: 오늘·어제 원본에서 ① 같은 공고번호 더 큰 차수 = 정정/취소(마감·금액 전→후) ② 입찰공고 `bfSpecRgstNo` = 사전규격 → 본공고 ③ 낙찰정보 = 개찰결과
  → 소식 `data/app_fav_events.json`(같은 소식 한 번, 14일) + 그 사람 기기로 바로 푸시(data type=fav, notice_id, 새 공고면 notice JSON). ①② 는 즐겨찾기를 새 공고로 옮김(moved) → 앱이 다음 동기화에서 바꿈
- 마감 D-1 알림은 앱(DeadlineReminders, 알림 켠 즐겨찾기만). 매일 메일 '★ 내 즐겨찾기 소식'(`favorites.mail_news`: 아직 메일로 안 알린 소식 + 마감·의견마감 3일 이내, 받는 주소 = 그 사람 이메일),
  **맞춤 공고 0건이어도 소식이 있으면 엑셀 없이 보냄**(그 사람에게만), 보낸 소식은 mailed. 관리자 📱 앱 푸시 탭 '즐겨찾기 알림 현황'(`api/admin/fcm` 의 `fav`)
- **입찰 준비 자료**(12-09, `favorites.brief`·`briefs`, 메일 `daily_mail._brief_html`): 원래 나가는 매일 메일에만 붙음(메일 수 안 늘림). 알림 받는 즐겨찾기 중 마감 전 것을 마감 빠른 순 3건(`BRIEF_MAX`) 자세히 + 나머지 한 줄.
  원본(history.db notice 의 day → read_raw, 없으면 최근 14일)에서 ① 일정 ② 조건·담당자·첨부, history aw 로 ③ 기관 낙찰 경향(12개월, 같은 구분) ④ 비슷한 지난 사업(공고명 글자쌍 50%) ⑤ 적격심사면 (추정가격+부가세)×낙찰률 25~75% 범위. 무료는 ③~⑤ 잠금. 사용자가 나중에 더 고치기로 함
- **개찰결과 즐겨찾기 = 비슷한 공고 알림**(12-09): 앱이 agency·demand 도 보냄 → `check()` 가 오늘·어제 새 입찰공고(취소 제외)·사전규격 중 기관 이름이 겹치고 공고명 글자쌍 50%(`SIMILAR_MIN`) 이상, 찜한 공고 자신은 빼고, 찜한 날부터 `SIMILAR_DAYS`(365)
  → 소식 type `similar`(키 `sim:<찜 id>:<새 id>`), 푸시 data event=similar + notice JSON(기록 파일엔 안 남김), 즐겨찾기는 옮기지 않음. 메일 태그 '비슷한 공고'. 사전규격 앱 모양은 `app_api.pre_item`
- 테스트 `TestFavorites`

## 경쟁사 낙찰 알림 (`rivals.py`, 2026-12-10) — 월간 5곳·연간 20곳, 무료는 잠금
- 회사 단위 목록(함께 쓰는 사람과 같이 씀) `data/app_rivals.json` {bizno: {items: {key: {name, added, by}}}}. key = 사업자번호 숫자 10자리(없으면 '~'+이름). 우리 회사·한도 넘음은 400, 무료 403. 회원 삭제 때 `drop_company`
- 앱 API: `GET app/rivals`(max·locked·items[최근 12개월 n·amount·last·agencies]·wins = 최근 30일 낙찰 앱 개찰결과 모양) · `GET rivals/search?q=` · `GET rivals/suggest`(관심 키워드 공고 낙찰 많은 회사 TOP5, `hits`) · `POST rivals/add {key,name}` · `rivals/remove {key}`. 검색·추천은 회원당 1시간 60회(`RIVAL_RATE`)
- 알림: `app_api.push_new` 에서 즐겨찾기 다음 `rivals.check()` — 오늘·어제 app_index 낙찰 중 등록한 경쟁사 → 소식 `data/app_rival_events.json`(같은 낙찰 한 번, 30일) + 회사 모든 활성 기기 푸시
  data {type:rival, notice_id, notice(앱 모양 JSON)}, 제목 "🏆 경쟁사 낙찰 · 회사", 본문 "공고명 — 금액 · 낙찰률 · N개사 참가 · 처음 낙찰한 기관"(그 기관 낙찰이 history.db 에 처음일 때). LH 는 RANK1 표시 그대로
- 매일 메일 '🏆 경쟁사 낙찰'(최근 3일 안 보낸 것, 맞춤 공고 0건이어도 보냄, 보낸 건 mailed) · 엑셀 '경쟁사 낙찰' 시트(최근 7일, `sheet_items`). 관리자 통계 `rivals.stats`(아직 화면 없음)
- 테스트 `TestRivals`

## 고객센터 1:1 문의 · FAQ (`support.py`, 2026-12-10)
- **문의는 본인 것만**(사업자번호 + 그 사람 연락처, 함께 쓰는 사람끼리도 서로 못 봄). `data/support_qna.json` {id, bizno, phone, code, company, name, plan, cat, status wait|answered|closed, created, updated, unread, msgs[{who user|admin, text, at, by}]}
- 앱 API: `GET app/support`({cats, maxText, faq(공개만), qna, unread}) · `POST support/ask {cat, text}`(5~1,000자, 분류 없으면 '기타', 사람당 하루 10건 429, 응답 `asked`) · `support/reply {id, text}`(남의 것 404, 다시 대기) · `support/read {id}` · `support/close {id}`. 새 문의·이어 묻기는 텔레그램(관리자 `#support` 링크)
- 관리자 '💬 문의 · FAQ' 탭(`data-tab="support"`, 배지 = 답변 기다림 수): `GET api/admin/support`(기다림 오래된 것 먼저, 연락처 가림) · `support/answer {id, text}` → 그 사람 기기에만 푸시(data type=support, qna_id, 응답 `pushed`) · `support/close|delete {id}` · `faq/save {id?, cat, q, a, order, on}` · `faq/delete {id}`. 'FAQ로 옮기기' = 화면에서 질문·마지막 답변을 FAQ 칸에 채움(회사·이름 안 옮김)
- FAQ `data/support_faq.json`: 분류 순서(`CATS`) → order → id. 홈페이지 FAQ 는 SEO 때문에 정적 그대로(따로 관리)
- 보관: 끝난(대기 아닌) 문의는 마지막 글 뒤 365일 지나면 저장 때 정리, 회원 삭제·함께 쓰는 사람 빼기(`drop_devices`) 때 삭제. 개인정보처리방침에 같은 내용. 사진 첨부 없음
- 테스트 `TestSupport`
