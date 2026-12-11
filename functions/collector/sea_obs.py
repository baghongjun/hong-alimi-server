"""기상청 API허브 해양 종합 관측(sea_obs): 해양기상부이·파고부이·등표 등 바다 위 실측 (30분 단위).

한 번 부르면 전국 지점이 한꺼번에 오므로, 실행 한 번에 한 번만 받아 모든 양식장이 같이 쓴다.
키는 환경변수 KMA_APIHUB_KEY.
"""
import os
from math import isfinite

from . import fetchers
from .stations import distance_km

URL = "https://apihub.kma.go.kr/api/typ01/url/sea_obs.php"
SST_MAX_KM = 80      # 수온은 천천히 변하지만 바다마다 달라서 너무 먼 부이 값은 쓰지 않는다
WIND_MAX_KM = 40     # 바다 바람 실측: 이 안에 부이·등표가 있으면 육지 AWS 대신 쓴다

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
    tm = now.strftime("%Y%m%d%H%M")
    if tm[:11] not in _cache:       # 10분 안에서는 같은 요청
        r = fetchers._session.get(URL, params={"tm": tm, "stn": 0, "help": 0, "authKey": key},
                                  timeout=60)
        r.raise_for_status()
        _cache[tm[:11]] = parse(r.text)
    return _cache[tm[:11]]


def nearest(obs, lat, lon, field, max_km, types=None):
    """field 값이 있는 가장 가까운 지점 → (관측, 거리 km) 또는 None."""
    best = None
    for o in obs.values():
        if o.get(field) is None or (types and o["tp"] not in types):
            continue
        d = distance_km(lat, lon, o["lat"], o["lon"])
        if d <= max_km and (best is None or d < best[1]):
            best = (o, d)
    return best
