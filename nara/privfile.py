# -*- coding: utf-8 -*-
"""
비밀 설정 파일(mail·fcm·telegram·sms .json) 읽기·쓰기 도우미 — 표준 라이브러리만

문제: 관리자 페이지(웹서비스 계정)가 저장한 비밀 설정 파일은 600(주인만 읽기)이다.
      예약 실행(bizone.py main)은 root 로 시작해 data 폴더 주인 계정으로 권한을 내리는데,
      두 계정이 다르면 그 파일을 못 읽어 '메일 발송 미설정'·'앱 푸시 미설정'으로 조용히 건너뛰었다.
해결: - preload(): 권한을 내리기 전(root)에 비밀 파일을 메모리에 읽어 둔다.
      - read_json(): 권한 때문에 못 읽으면 미리 읽어 둔 내용을 쓴다. 그것도 없으면 사유를 error()로 남기고 {}.
      - writable(): 다른 계정 소유 파일이면 False. 덮어쓰면 주인이 바뀌어 웹서비스가 못 읽게 되므로
        예약 실행에서는 상태 기록(last_sent 등)을 건너뛴다.
웹서비스는 preload 를 부르지 않고 자기 파일만 읽으므로 동작이 이전과 같다.
"""
import json
import os

NAMES = ("mail.json", "fcm.json", "fcm_token.json", "telegram.json", "sms.json")
_CACHE = {}
_ERRORS = {}


def _key(path):
    return os.path.realpath(path)


def preload(data_dir):
    """root 일 때(권한 내리기 전) 비밀 설정 파일을 메모리에 읽어 둠"""
    for name in NAMES:
        p = os.path.join(data_dir, name)
        try:
            with open(p, encoding="utf-8") as f:
                _CACHE[_key(p)] = f.read()
        except OSError:
            pass


def read_json(path):
    """dict. 없으면 {}. 권한 문제로 못 읽으면 preload 내용, 그것도 없으면 {} + error(path)"""
    key = _key(path)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        _ERRORS.pop(key, None)
        return {}
    except OSError as e:
        text = _CACHE.get(key)
        if text is None:
            _ERRORS[key] = "%s 파일을 읽을 수 없음(%s) — 예약 작업 계정과 파일 주인이 다른지 확인" % (
                os.path.basename(path), type(e).__name__)
            return {}
    try:
        d = json.loads(text)
    except ValueError:
        _ERRORS[key] = "%s 파일 내용이 올바른 JSON 이 아님" % os.path.basename(path)
        return {}
    _ERRORS.pop(key, None)
    return d if isinstance(d, dict) else {}


def error(path):
    """마지막 read_json 이 실패한 사유 ('' = 문제 없음)"""
    return _ERRORS.get(_key(path), "")


def writable(path):
    """덮어써도 되는지 — 없는 파일이거나, 내 소유거나, root 이면 True"""
    if not hasattr(os, "geteuid"):
        return True
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return os.geteuid() in (0, st.st_uid)
