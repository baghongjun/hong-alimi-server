"""바다타임(badatime.com) 지점 수온 페이지에서 가까운 연안 관측 수온을 읽는다.

공식 API가 없는 지점(예: 전라남도해양수산과학원 '신안 압해 송공')에만 쓰는 보조 수단이다.
- 사이트 robots.txt는 이 경로를 막지 않는다. 한 실행에 한 지점당 한 번만 부르고, 실패하면 다른 출처로 넘어간다.
- 화면이 바뀌면 읽지 못할 수 있다 (이때는 오류만 남기고 기존 값을 쓴다).
수온은 1시간 단위로 갱신된다.
"""
import json
import re
from pathlib import Path

import requests

from .stations import distance_km

MAX_KM = 100  # 멀어도 가장 가까운 지점을 쓴다 (화면에 거리가 같이 나온다). 지점이 전남뿐이라 너무 먼 곳은 제외
_STATIONS = json.loads((Path(__file__).parent / "badatime_stations.json").read_text(encoding="utf-8")) \
    if (Path(__file__).parent / "badatime_stations.json").exists() else []


def nearest(lat, lon):
    """양식장에서 MAX_KM 안의 가장 가까운 수온 지점 → (지점, 거리 km) 또는 None."""
    best = None
    for s in _STATIONS:
        d = distance_km(lat, lon, s["lat"], s["lon"])
        if d <= MAX_KM and (best is None or d < best[1]):
            best = (s, d)
    return best


URL ="https://www.badatime.com/332/sea-temp/{code}"
_UA = "Mozilla/5.0 (compatible; fisher-alimi)"
_cache = {}


def fetch(code):
    """→ {"temp": 12.2, "time": "2026-12-12 02:00", "org": "전라남도해양수산과학원", "name": "신안 압해 송공"}"""
    if code in _cache:
        if isinstance(_cache[code], Exception):
            raise _cache[code]
        return _cache[code]
    try:
        r = requests.get(URL.format(code=code), headers={"User-Agent": _UA}, timeout=(5, 20))
        r.raise_for_status()
        html = r.text
        t = re.search(r"font-size:36px[^>]*>\s*(-?\d+(?:\.\d+)?)\s*℃", html)
        d = re.search(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일\s*(\d{1,2}):(\d{2})", html)
        if not t or not d:
            raise ValueError("바다타임 수온 페이지 모양이 바뀌었을 수 있어요")
        org = re.search(r"\(([^)<]*해양[^)<]*)\)", html)
        name = re.search(r"관측지역\s*:\s*([^<\n]+)", html)
        res = {"temp": float(t.group(1)),
               "time": f"{int(d.group(1)):04d}-{int(d.group(2)):02d}-{int(d.group(3)):02d} "
                       f"{int(d.group(4)):02d}:{d.group(5)}",
               "org": org.group(1).strip() if org else "",
               "name": name.group(1).strip() if name else ""}
    except Exception as e:
        _cache[code] = e
        raise
    _cache[code] = res
    return res
