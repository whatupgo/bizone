# -*- coding: utf-8 -*-
"""
나라장터 OpenAPI 조회 핵심 로직 (웹서비스 app.py가 가져다 씀)
원래 단독 실행 프로그램(server.py)과 같은 코드

- 신청한 API의 오퍼레이션·검색조건을 data.go.kr 상세 페이지의 Swagger 명세에서 자동으로 읽어
  검색 화면을 만들고, 인증키로 호출한 결과를 표로 보여준다.
- 인증키: 환경변수 DATA_GO_KR_KEY (일반 인증키 Decoding) → 없으면 같은 폴더의 key.txt
- 실행: python server.py  →  http://127.0.0.1:8765
- 표준 라이브러리만 사용 (설치할 것 없음)
"""
import json
import os
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("NARA_DATA") or os.path.join(HERE, "data")  # 계정·키·명세 저장 위치 (Docker 볼륨)
SPEC_DIR = os.path.join(DATA_DIR, "specs")
APIS_FILE = os.path.join(DATA_DIR, "apis.json")
KEY_FILE = os.path.join(DATA_DIR, "key.txt")
PORT = int(os.environ.get("NARA_PORT", "8765"))
UA = {"User-Agent": "Mozilla/5.0 (nara-api-viewer)"}
COMMON_PARAMS = {"servicekey", "type", "pageno", "numofrows"}  # 소문자로 비교
MAX_PAGES = 20  # '전체 페이지' 조회 시 최대 페이지 수 (일일 트래픽 1,000건 보호)

# 입찰공고, 사전규격, 발주계획, 낙찰, 계약, 사용자정보, 공공조달통계
DEFAULT_APIS = ["15129394", "15129437", "15129462", "15129397", "15129427", "15129466", "15129412"]


# ---------------------------------------------------------------- 설정·키
def load_apis():
    if os.path.exists(APIS_FILE):
        with open(APIS_FILE, encoding="utf-8") as f:
            return json.load(f)
    save_apis(DEFAULT_APIS)
    return list(DEFAULT_APIS)


def save_apis(lst):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(APIS_FILE, "w", encoding="utf-8") as f:
        json.dump(lst, f, ensure_ascii=False, indent=2)


def get_key():
    k = os.environ.get("DATA_GO_KR_KEY", "").strip()
    if k:
        return k, "환경변수 DATA_GO_KR_KEY"
    if False and sys.platform == "win32":  # 앱을 다시 켜지 않아도 새로 등록한 사용자 환경변수를 읽는다
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as h:
                k = str(winreg.QueryValueEx(h, "DATA_GO_KR_KEY")[0]).strip()
                if k:
                    return k, "사용자 환경변수 DATA_GO_KR_KEY"
        except OSError:
            pass
    if os.path.exists(KEY_FILE):
        with open(KEY_FILE, encoding="utf-8") as f:
            k = f.read().strip()
        if k:
            return k, "data/key.txt"
    return "", ""


def mask(text, key):
    if key and text:
        text = text.replace(key, "****")
        text = text.replace(urllib.parse.quote(key, safe=""), "****")
    return text


# ---------------------------------------------------------------- 명세(Swagger)
def fetch_spec(pk, refresh=False):
    os.makedirs(SPEC_DIR, exist_ok=True)
    path = os.path.join(SPEC_DIR, f"{pk}.json")
    if not refresh and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    url = f"https://www.data.go.kr/data/{pk}/openapi.do"
    html = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read().decode("utf-8", "replace")
    m = re.search(r"const swaggerJson = `([\s\S]*?)`;", html)
    if not m:
        raise RuntimeError(f"{pk}: 페이지에서 OpenAPI 명세를 찾지 못했습니다 (OpenAPI가 아닌 데이터일 수 있음)")
    sw = json.loads(m.group(1))
    spec = simplify(pk, sw)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=1)
    return spec


def simplify(pk, sw):
    ops = []
    for p, v in sw.get("paths", {}).items():
        g = v.get("get", {})
        params = []
        for x in v.get("parameters", []) + g.get("parameters", []):
            if x["name"].lower() in COMMON_PARAMS:
                continue
            params.append({"name": x["name"], "desc": x.get("description", ""), "required": bool(x.get("required"))})
        try:
            item = g["responses"]["200"]["schema"]["properties"]["body"]["properties"]["items"]["properties"]["item"]["properties"]
        except KeyError:
            item = {}
        cols = [[k, (d.get("description") or k)] for k, d in item.items()]
        ops.append({
            "id": p.lstrip("/"),
            "summary": g.get("summary", p),
            "description": (g.get("description") or "").strip(),
            "params": params,
            "cols": cols,
        })
    # 나라장터 검색조건(PPSSrch) 오퍼레이션을 먼저
    ops.sort(key=lambda o: (0 if "PPSSrch" in o["id"] else 1, o["summary"]))
    return {
        "pk": pk,
        "title": sw.get("info", {}).get("title", pk),
        "base": "https://" + sw.get("host", "apis.data.go.kr") + sw.get("basePath", ""),
        "info": (sw.get("info", {}).get("description") or "").strip(),
        "ops": ops,
    }


# ---------------------------------------------------------------- API 호출
def call_api(base, op, params, key, page, rows):
    q = [("pageNo", str(page)), ("numOfRows", str(rows)), ("type", "json")]
    q += [(k, v) for k, v in params.items() if v != ""]
    sk = key if "%" in key else urllib.parse.quote(key, safe="")  # 인코딩 키/디코딩 키 모두 허용
    url = f"{base}/{op}?serviceKey={sk}&" + urllib.parse.urlencode(q)
    shown = f"{base}/{op}?serviceKey=****&" + urllib.parse.urlencode(q)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
            status, raw = r.status, decode_body(r.read())
    except urllib.error.HTTPError as e:
        status, raw = e.code, decode_body(e.read())
    except Exception as e:  # 네트워크 오류
        return {"ok": False, "url": shown, "error": f"연결 실패: {e}"}
    raw = mask(raw, key)
    return parse_response(status, raw, shown)


def decode_body(b):
    """응답 바이트 → 문자열. LH 처럼 XML 선언이 EUC-KR 이면 cp949 로 읽는다"""
    head = b[:200].decode("ascii", "replace").lower()
    m = re.search(r"encoding=[\"']([\w-]+)", head)
    enc = (m.group(1) if m and head.lstrip().startswith("<?xml") else "utf-8").lower()
    if enc in ("euc-kr", "euckr", "ks_c_5601-1987", "cp949", "ms949"):
        enc = "cp949"
    try:
        return b.decode(enc, "replace")
    except LookupError:
        return b.decode("utf-8", "replace")


def _xml_items(raw):
    """data.go.kr 표준 XML(response/header/body/items/item) → (header, body, items). 아니면 None"""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", raw.strip()))
    except ET.ParseError:
        return None
    if root.find("body") is None:
        return None
    txt = lambda e: "".join(e.itertext()).strip() if e is not None else ""
    header = {c.tag: txt(c) for c in (root.find("header") if root.find("header") is not None else [])}
    body = root.find("body")
    meta = {c.tag: txt(c) for c in body if c.tag != "items"}
    items = []
    box = body.find("items")
    for it in (box.findall("item") if box is not None else body.findall("item")):
        items.append({c.tag: txt(c) for c in it})
    return header, meta, items


def _pick_items(j):
    """나라장터와 다른 JSON 모양(목록이 data·item·items 에 바로 있는 경우)에서 목록 찾기"""
    for k in ("items", "item", "data", "list"):
        v = j.get(k)
        if isinstance(v, dict):
            v = v.get("item", [v])
            v = [v] if isinstance(v, dict) else v
        if isinstance(v, list):
            return v
    return None


def parse_response(status, raw, shown):
    try:
        j = json.loads(raw)
    except ValueError:
        x = _xml_items(raw) if "<body" in raw else None
        if x:                       # JSON 을 안 주고 XML 로만 답하는 API (LH·방위사업청 등)
            header, body, items = x
            return _result(status, shown, raw, header, body, items)
        # data.go.kr 게이트웨이 오류는 XML/텍스트로 온다
        msg = " / ".join(
            t for t in re.findall(r"<(?:errMsg|returnAuthMsg|returnReasonCode|resultMsg|resultCode)>([^<]*)<", raw)
        ) or raw.strip()[:500]
        hint = explain(raw)
        return {"ok": False, "url": shown, "status": status, "error": msg, "hint": hint, "raw": raw[:3000]}
    gw = j.get("OpenAPI_ServiceResponse") if isinstance(j, dict) else None
    if gw:  # 게이트웨이 오류(인증키·트래픽 등)가 JSON으로 온 경우
        h = gw.get("cmmMsgHeader", {}) or {}
        msg = " / ".join(str(h[k]) for k in ("errMsg", "returnAuthMsg", "returnReasonCode") if h.get(k))
        return {"ok": False, "url": shown, "status": status, "error": msg or "서비스 오류", "hint": explain(raw), "raw": raw[:3000]}
    resp = j.get("response") if isinstance(j, dict) else None
    if not isinstance(resp, dict) and isinstance(j, dict) and "header" not in j and _pick_items(j) is not None             and not any(isinstance(v, dict) and "header" in v for v in j.values()):
        # 목록이 맨 위에 바로 있는 JSON (창업진흥원 data[], 중소벤처유통원 item[] 등)
        return _result(status, shown, raw, j, j, _pick_items(j))
    if not isinstance(resp, dict):
        # 'nkoneps.com.response.ResponseError' 처럼 다른 이름으로 감싼 응답(대개 오류)
        resp = next((v for v in j.values() if isinstance(v, dict) and "header" in v), j) if isinstance(j, dict) else {}
        if "body" not in resp:
            h = resp.get("header", {}) or {}
            return {"ok": False, "url": shown, "status": status,
                    "error": f"[{h.get('resultCode', '?')}] {h.get('resultMsg', '알 수 없는 응답')}",
                    "hint": explain(raw), "raw": raw[:3000]}
    header = resp.get("header", {}) or {}
    body = resp.get("body", {}) or {}
    items = body.get("items", [])
    if isinstance(items, dict):
        items = items.get("item", [])
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        items = []
    return _result(status, shown, raw, header, body, items)


def _num(v):
    try:
        return int(float(str(v).replace(",", "")))
    except (TypeError, ValueError):
        return 0


def _result(status, shown, raw, header, body, items):
    code = str(header.get("resultCode", "") or "")
    items = [it if isinstance(it, dict) else {"value": it} for it in items]
    ok = code in ("00", "0", "000", "", "03", "INFO-000") and status == 200  # 03 = 데이터 없음
    total = _num(body.get("matchCount") or body.get("totalCount") or body.get("totalCnt")) or len(items)  # matchCount = 조건에 맞는 수(창업진흥원)
    out = {
        "ok": ok,
        "url": shown,
        "status": status,
        "resultCode": code,
        "resultMsg": header.get("resultMsg", ""),
        "totalCount": total,
        "pageNo": _num(body.get("pageNo") or body.get("page")),
        "numOfRows": _num(body.get("numOfRows") or body.get("perPage")),
        "items": items,
    }
    if not ok:
        out["error"] = f"[{code}] {header.get('resultMsg', '')}"
        out["hint"] = explain(raw)
        out["raw"] = raw[:3000]
    return out


def explain(raw):
    r = raw.upper()
    if "SERVICE_KEY_IS_NOT_REGISTERED" in r or "UNAUTHORIZED" in r or "<RETURNREASONCODE>30" in r or '"RETURNREASONCODE": "30"' in r:
        return "인증키가 아직 활성화되지 않았거나(승인 후 1~2시간 소요) 이 API에 활용신청이 안 된 상태입니다. 일반 인증키(Decoding)를 쓰세요."
    if "LIMITED_NUMBER_OF_SERVICE_REQUESTS" in r or "<RETURNREASONCODE>22" in r or '"RETURNREASONCODE": "22"' in r:
        return "오늘 호출 한도(개발계정 1,000건)를 넘었습니다. 내일 다시 시도하세요."
    if "API NOT FOUND" in r or "<RETURNREASONCODE>12" in r:
        return "오퍼레이션 주소가 바뀌었을 수 있습니다. 화면의 '명세 새로고침'을 눌러 보세요."
    if "07" in r and "입력범위" in raw:
        return "조회 범위가 너무 넓습니다. 기간(일시·연월)을 줄여 보세요. 입찰공고는 최대 7일, 발주계획은 연월·일시 범위를 짧게 잡아야 합니다."
    return ""


def call_all(spec_pk, op, params, page, rows, all_pages, kw_param, keywords):
    key, _ = get_key()
    if not key:
        return {"ok": False, "error": "인증키가 없습니다. 화면 위쪽 '인증키 설정'에서 등록하세요."}
    spec = fetch_spec(spec_pk)
    base = spec["base"]
    runs = [None]
    if kw_param and keywords:
        runs = keywords
    merged, seen, logs, total, last = [], set(), [], 0, None
    calls = 0
    for kw in runs:
        p = dict(params)
        if kw is not None:
            p[kw_param] = kw
        pg = page
        while True:
            res = call_api(base, op, p, key, pg, rows)
            calls += 1
            last = res
            if not res.get("ok"):
                res["calls"] = calls
                if kw is not None:
                    res["error"] = f"키워드 '{kw}': " + res.get("error", "")
                return res
            logs.append({"keyword": kw, "page": pg, "count": len(res["items"]), "total": res["totalCount"], "url": res["url"]})
            total += res["totalCount"] if pg == page else 0
            for it in res["items"]:
                sig = json.dumps(it, sort_keys=True, ensure_ascii=False)
                if sig in seen:
                    continue
                seen.add(sig)
                if kw is not None:
                    it = dict(it, _검색키워드=kw)
                merged.append(it)
            fetched = pg * rows
            if not all_pages or fetched >= res["totalCount"] or not res["items"] or pg - page + 1 >= MAX_PAGES:
                break
            pg += 1
    return {
        "ok": True,
        "items": merged,
        "totalCount": total,
        "pageNo": page,
        "numOfRows": rows,
        "calls": calls,
        "logs": logs,
        "url": last["url"] if last else "",
        "multi": len(runs) > 1 or all_pages,
    }


# ---------------------------------------------------------------- HTTP 서버
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        key, _ = get_key()
        sys.stderr.write(mask("[%s] %s\n" % (self.log_date_time_string(), fmt % args), key))

    def send_json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = dict(urllib.parse.parse_qsl(u.query))
        try:
            if u.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    b = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            elif u.path == "/api/specs":
                refresh = qs.get("refresh") == "1"
                out, errs = [], []
                for pk in load_apis():
                    try:
                        out.append(fetch_spec(pk, refresh))
                    except Exception as e:
                        errs.append(f"{pk}: {e}")
                self.send_json({"apis": out, "errors": errs})
            elif u.path == "/api/key-status":
                k, src = get_key()
                self.send_json({"hasKey": bool(k), "source": src, "length": len(k)})
            else:
                self.send_json({"error": "not found"}, 404)
        except Exception as e:
            self.send_json({"ok": False, "error": str(e)}, 500)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        try:
            body = self.read_body()
            if u.path == "/api/call":
                kws = [k.strip() for k in re.split(r"[,\n]", body.get("keywords", "")) if k.strip()]
                res = call_all(
                    body["pk"], body["op"], body.get("params", {}),
                    max(1, int(body.get("pageNo") or 1)), max(1, min(999, int(body.get("numOfRows") or 100))),
                    bool(body.get("allPages")), body.get("kwParam") or "", kws,
                )
                self.send_json(res)
            elif u.path == "/api/key":
                k = (body.get("key") or "").strip()
                if not k:
                    if os.path.exists(KEY_FILE):
                        os.remove(KEY_FILE)
                    self.send_json({"ok": True, "cleared": True})
                    return
                with open(KEY_FILE, "w", encoding="utf-8") as f:
                    f.write(k)
                self.send_json({"ok": True})
            elif u.path == "/api/add":
                pk = re.sub(r"\D", "", str(body.get("pk", "")))
                if not pk:
                    self.send_json({"ok": False, "error": "publicDataPk(숫자)를 입력하세요."})
                    return
                spec = fetch_spec(pk, refresh=True)
                lst = load_apis()
                if pk not in lst:
                    lst.append(pk)
                    save_apis(lst)
                self.send_json({"ok": True, "title": spec["title"]})
            elif u.path == "/api/remove":
                lst = [x for x in load_apis() if x != str(body.get("pk"))]
                save_apis(lst)
                self.send_json({"ok": True})
            else:
                self.send_json({"error": "not found"}, 404)
        except Exception as e:
            k, _ = get_key()
            self.send_json({"ok": False, "error": mask(str(e), k)}, 500)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}"
    print(f"[core 단독 실행] 나라장터 OpenAPI 조회기: {url}  (종료: Ctrl+C)")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
