"""기상청 API허브 해양 종합 관측(sea_obs): 해양기상부이·파고부이·등표 등 바다 위 실측 (30분 단위).

한 번 부르면 전국 지점이 한꺼번에 오므로, 실행 한 번에 한 번만 받아 모든 양식장이 같이 쓴다.
키는 환경변수 KMA_APIHUB_KEY.
"""
import os
import time
from datetime import timedelta
from math import isfinite

import requests

from .stations import distance_km

URL = "https://apihub.kma.go.kr/api/typ01/url/sea_obs.php"
SST_MAX_KM = 80      # 수온은 천천히 변하지만 바다마다 달라서 너무 먼 부이 값은 쓰지 않는다
WAVE_MAX_KM = 120    # 파고 실측: 가장 가까운 부이를 쓴다 (너무 멀면 쓰지 않는다)
WIND_MAX_KM = 10     # 바다 바람 실측: 이 안에 부이·등표가 있으면 육지 AWS 대신 쓴다 (멀면 각 지역 AWS 바람)

_cache = {}


def get_key():
    return os.environ.get("KMA_APIHUB_KEY", "").strip()


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if isfinite(x) and x > -50 else None   # -99 등은 관측 없음


def parse(text):
    """응답 → 지점별 가장 최근 관측 {id: {tp,name,lat,lon,time,wh,wd,ws,gust,tw,ta}}"""
    out = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        p = [x.strip() for x in line.split(",")]
        if len(p) < 12 or not p[1].isdigit():
            continue
        lon, lat = _num(p[4]), _num(p[5])
        if lon is None or lat is None:
            continue
        row = {"tp": p[0], "id": p[2], "name": p[3], "lat": lat, "lon": lon, "tm": p[1],
               "time": f"{p[1][8:10]}:{p[1][10:12]}", "wh": _num(p[6]), "wd": _num(p[7]),
               "ws": _num(p[8]), "gust": _num(p[9]), "tw": _num(p[10]), "ta": _num(p[11])}
        if p[2] not in out or row["tm"] > out[p[2]]["tm"]:
            out[p[2]] = row
    return out


def fetch_all(key, now):
    """지금 시각 직전 한 시간 안의 전국 해양 관측 (실행당 한 번)."""
    # 관측은 :00·:30에 만들어지고, 막 만들어지는 중에 부르면 504가 난다 → 10분 전 기준 30분 단위로,
    # 안 되면 그 30분 전 자료를 시도한다.
    base = now - timedelta(minutes=10)
    base = base.replace(minute=0 if base.minute < 30 else 30, second=0, microsecond=0)
    tms = [base.strftime("%Y%m%d%H%M"), (base - timedelta(minutes=30)).strftime("%Y%m%d%H%M")]
    ck = tms[0]                     # 같은 실행 안에서는 같은 요청 (실패도 기억해서 양식장마다 다시 기다리지 않는다)
    if ck not in _cache:
        last = None
        for tm in tms:
            for _ in range(1):      # 전체 지점이라 느리고 504가 잦다 (수집 전체가 10분을 넘지 않게 한 번만)
                try:
                    r = requests.get(URL, params={"tm": tm, "stn": 0, "help": 0, "authKey": key},
                                     timeout=(5, 25))
                    r.raise_for_status()
                    parsed = parse(r.text)
                    if parsed:
                        _cache[ck] = parsed
                        break
                    last = ValueError("해양 관측 자료가 비어 있어요")
                except requests.RequestException as e:
                    last = e
                    time.sleep(2)
            if ck in _cache:
                break
        if ck not in _cache:
            _cache[ck] = last or ValueError("해양 관측을 받지 못했어요")
    if isinstance(_cache[ck], Exception):
        raise _cache[ck]
    return _cache[ck]


def nearest(obs, lat, lon, field, max_km, types=None, strict=False):
    """field 값이 있는 가장 가까운 지점 → (관측, 거리 km) 또는 None.
    strict: 값이 없어도 가장 가까운 지점만 본다 (그 지점에 값이 없으면 None, 더 먼 지점으로 대신하지 않는다)."""
    best = None
    for o in obs.values():
        if (not strict and o.get(field) is None) or (types and o["tp"] not in types):
            continue
        d = distance_km(lat, lon, o["lat"], o["lon"])
        if d <= max_km and (best is None or d < best[1]):
            best = (o, d)
    if strict and best and best[0].get(field) is None:
        return None
    return best


_one_cache = {}
_spent = 0.0          # 이번 실행에서 부이를 따로 받느라 쓴 시간(초)
BUDGET_S = 60         # 이 시간을 넘기면 남은 부이는 받지 않고 직전 값을 쓴다 (수집 전체가 길어지지 않게)


def fetch_one(key, stn, now):
    """부이 한 곳만 최신 관측을 다시 받는다. 전국 요청은 최신 시각에서 자주 504가 나지만
    한 곳만 요청하면 대개 바로 온다(가끔 실패해서 몇 번 다시 시도). 가장 최근 관측 행(없으면 None).
    같은 실행 안에서는 부이마다 한 번만 받는다."""
    base = now.replace(minute=0 if now.minute < 30 else 30, second=0, microsecond=0)
    ck = (str(stn), base)
    global _spent
    if ck in _one_cache:
        return _one_cache[ck]
    if _spent >= BUDGET_S:
        return None
    t0 = time.time()
    found = None
    for tm in (base, base - timedelta(minutes=30)):
        for _ in range(2):
            try:
                r = requests.get(URL, params={"tm": tm.strftime("%Y%m%d%H%M"), "stn": stn, "help": 0, "authKey": key},
                                 timeout=(4, 8))
                r.raise_for_status()
                found = parse(r.text).get(str(stn))
                break               # 응답이 왔으면(자료가 비어 있어도) 이 시각은 끝
            except requests.RequestException:
                time.sleep(1)
        if found:
            break
    _spent += time.time() - t0
    if found:                       # 실패(None)는 저장하지 않아 다시 시도할 수 있게 한다
        _one_cache[ck] = found
    return found


_BUOYS = None


def _buoys():
    """부이·등표 위치 목록(sea_buoys.json). 전국 요청이 실패해도 가까운 부이를 고를 수 있게 미리 적어 둔 것."""
    global _BUOYS
    if _BUOYS is None:
        import json
        with open(os.path.join(os.path.dirname(__file__), "sea_buoys.json"), encoding="utf-8") as f:
            _BUOYS = json.load(f)
    return _BUOYS


def nearest_fresh(key, now, lat, lon, field, max_km, types, tries=1):
    """가장 가까운 부이만 최신 관측으로 받아, field 값이 있으면 돌려준다 (없으면 더 먼 부이로 대신하지 않는다) → (관측, 거리 km) 또는 None.
    전국 요청(fetch_all)이 실패해도 동작하고, 어느 지역 양식장이든 자기 부이를 따로 받는다."""
    cands = sorted(
        ((distance_km(lat, lon, b["lat"], b["lon"]), b) for b in _buoys() if b["tp"] in types),
        key=lambda x: x[0])
    for km, b in cands[:tries]:
        if km > max_km:
            break
        row = fetch_one(key, b["id"], now)
        if row is None:             # 받기 실패 → 더 먼 부이로 넘어가기 전에 가장 가까운 곳을 한 번 더
            row = fetch_one(key, b["id"], now)
        if row and row.get(field) is not None:
            return row, km
    return None
