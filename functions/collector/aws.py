"""기상청 API허브 AWS 매분자료: 가까운 방재기상관측(AWS) 지점의 10분 평균 풍속·기온.

지점 목록(좌표 포함)은 aws_stations.json (API허브 지점정보 inf=AWS 에서 한 번 받아 둔 것).
키는 환경변수 KMA_APIHUB_KEY (GitHub Secret). 없으면 아무것도 하지 않는다.
"""
import json
import os
import time
from datetime import timedelta
from pathlib import Path

import requests
from .stations import distance_km

URL = "https://apihub.kma.go.kr/api/typ01/cgi-bin/url/nph-aws2_min"
_FILE = Path(__file__).with_name("aws_stations.json")
MAX_KM = 200         # 사실상 제한 없음: 가장 가까운 지점을 쓰고, 거리는 앱에 같이 보여준다


def get_key():
    return os.environ.get("KMA_APIHUB_KEY", "").strip()


def _stations():
    try:
        return json.loads(_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def nearest(lat, lon):
    """(지점, 거리 km). 가장 가까운 지점 (200km 넘게 멀면 None)."""
    best = None
    for s in _stations():
        d = distance_km(lat, lon, s["lat"], s["lon"])
        if best is None or d < best[1]:
            best = (s, d)
    return best if best and best[1] <= MAX_KM else None


def nearest_n(lat, lon, n=2, backup_km=25):
    """가까운 순서로 [(지점, 거리 km)] 최대 n개. 첫 번째는 nearest와 같고, 나머지는 backup_km 안에서만."""
    ds = sorted(((distance_km(lat, lon, s["lat"], s["lon"]), s) for s in _stations()), key=lambda x: x[0])
    out = []
    for i, (d, st) in enumerate(ds[:n]):
        if (i == 0 and d <= MAX_KM) or (i > 0 and d <= backup_km):
            out.append((st, d))
    return out


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if x <= -50 else x      # -50 이하는 관측 없음·오류 표시


def parse_latest(text):
    """응답 글에서 가장 최근 한 줄을 읽는다. → {time:'HH:MM', temp, wind10, wd10} 또는 None.
    칸 순서: YYMMDDHHMI STN WD1 WS1 WDS WSS WD10 WS10 TA RE …"""
    rows = [l.split() for l in text.splitlines() if l.strip() and not l.startswith("#")]
    rows = [r for r in rows if len(r) >= 9 and r[0].isdigit() and len(r[0]) == 12]
    for r in sorted(rows, key=lambda r: r[0], reverse=True):
        ws10, ta = _num(r[7]), _num(r[8])
        if ws10 is None and ta is None:
            continue
        return {"time": f"{r[0][8:10]}:{r[0][10:12]}", "temp": ta, "wind10": ws10,
                "wd10": _num(r[6]) if ws10 is not None and ws10 > 0 else None}
    return None


_cache = {}   # (지점, 분) → 결과 또는 오류: 같은 지점을 여러 양식장이 쓰면 한 번만 부른다


READ_S = 180             # API허브는 가끔 아주 느리다(60초 넘게): 가장 가까운 지점 값을 받을 때까지 오래 기다린다


def _get(params):
    r = requests.get(URL, params=params, timeout=(5, READ_S))
    r.raise_for_status()
    return r


def prefetch(key, stations, now):
    """필요한 지점을 한꺼번에(동시에) 미리 받아 둔다. 느린 지점이 있어도 다른 양식장을 막지 않는다.
    결과·오류는 fetch_latest 캐시에 들어가서, 나중에 양식장별로 부를 때 바로 쓴다."""
    from concurrent.futures import ThreadPoolExecutor

    def one(stn):
        try:
            fetch_latest(key, stn, now)
        except Exception:
            pass
    ids = sorted(set(stations))
    if ids:
        with ThreadPoolExecutor(max_workers=min(8, len(ids))) as ex:
            list(ex.map(one, ids))


def fetch_latest(key, stn, now):
    """now(KST) 직전 몇 분 안의 가장 최근 관측. 자료가 늦게 올라오는 걸 감안해 몇 번 앞 시각을 시도한다."""
    ck = (stn, now.strftime("%Y%m%d%H%M")[:11])
    if ck in _cache:
        if isinstance(_cache[ck], Exception):
            raise _cache[ck]
        return _cache[ck]
    try:
        got = None
        for back in (2, 8):
            tm2 = (now - timedelta(minutes=back)).strftime("%Y%m%d%H%M")
            r = _get({"tm2": tm2, "stn": stn, "disp": 0, "help": 2, "authKey": key})
            got = parse_latest(r.text)
            if got:
                break
    except Exception as e:
        _cache[ck] = e
        raise
    _cache[ck] = got
    return got
