"""국립해양조사원 조류예보(시계열): 양식장에서 가장 가까운 예보지점의 오늘 시간별 유향·유속.

지점 목록과 좌표는 current_stations.json (functions/build_current_stations.py 로 만든다).
"""
import json
from pathlib import Path

from . import fetchers
from .stations import distance_km

URL = "https://apis.data.go.kr/1192136/crntFcstTime/GetCrntFcstTimeApiService"
_FILE = Path(__file__).with_name("current_stations.json")
MAX_KM = 40          # 이보다 먼 지점은 쓰지 않는다 (조류는 물길마다 달라서 멀면 맞지 않는다)

_DIRS16 = ["북", "북북동", "북동", "동북동", "동", "동남동", "남동", "남남동",
           "남", "남남서", "남서", "서남서", "서", "서북서", "북서", "북북서"]


def _stations():
    try:
        return json.loads(_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def nearest(lat, lon):
    """(지점, 거리 km) 가장 가까운 지점. 40km 안에 없으면 None."""
    best = None
    for s in _stations():
        d = distance_km(lat, lon, s["lat"], s["lon"])
        if best is None or d < best[1]:
            best = (s, d)
    if best and best[1] <= MAX_KM:
        return best
    return None


def _dir_name(v):
    """숫자(도)면 16방위 이름으로, 이미 글자면 그대로."""
    try:
        return _DIRS16[int(((float(v) % 360) + 11.25) / 22.5) % 16]
    except (TypeError, ValueError):
        return str(v) if v else None


def fetch_today(service_key, code, date_yyyymmdd):
    """그날 1시간 간격 [{time: 'YYYY-MM-DD HH:MM', dir: '북동', speed: 18.3(cm/s)}]."""
    r = fetchers._session.get(URL, params={"serviceKey": service_key, "obsCode": code,
                                           "reqDate": date_yyyymmdd, "min": 60,
                                           "numOfRows": 100, "pageNo": 1, "type": "json"},
                              timeout=fetchers.TIMEOUT)
    r.raise_for_status()
    j = r.json()
    if "OpenAPI_ServiceResponse" in j:
        h = j["OpenAPI_ServiceResponse"].get("cmmMsgHeader") or {}
        raise RuntimeError(f"조류예보 오류: {h.get('returnReasonCode')} {h.get('returnAuthMsg')}")
    resp = j.get("response") or j
    code_ = str((resp.get("header") or {}).get("resultCode", ""))
    if code_ not in ("0", "00"):
        raise RuntimeError(f"조류예보 오류: {resp.get('header')}")
    items = ((resp.get("body") or {}).get("items") or {})
    items = items.get("item", items) if isinstance(items, dict) else items
    if isinstance(items, dict):
        items = [items]
    out = []
    for it in items or []:
        t = it.get("predcDt") or it.get("obsrvnDt")
        try:
            sp = float(it["crsp"])
        except (KeyError, TypeError, ValueError):
            continue
        out.append({"time": str(t)[:16], "dir": _dir_name(it.get("crdir")), "speed": round(sp, 1)})
    return out
