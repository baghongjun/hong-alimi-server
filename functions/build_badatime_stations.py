"""바다타임 수온 지점(전남해양수산과학원 등)의 이름을 브이월드 주소 검색으로 대략 좌표로 바꿔
collector/badatime_stations.json 을 만든다. (리 단위 중심점이라 몇 km 틀릴 수 있다 → 가까운 곳 고르는 용도)
실행: VWORLD_KEY 환경변수가 있는 PowerShell 에서  py functions/build_badatime_stations.py
"""
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

HDRS = {"User-Agent": "Mozilla/5.0 (compatible; fisher-alimi)"}
OUT = Path(__file__).parent / "collector" / "badatime_stations.json"
KEY = os.environ.get("VWORLD_KEY", "").strip()
if not KEY:
    sys.exit("VWORLD_KEY 환경변수가 없어요")

PROV = {"C57": "전라남도", "C58": "전라남도", "C59": "전라남도"}  # 코드 앞 3자리 → 도 (확인된 전남 지점만)


def stations():
    html = requests.get("https://www.badatime.com/332/sea-temp/C588012", headers=HDRS, timeout=30).text
    seen = {}
    for code, name in re.findall(r'href="/332/sea-temp/([A-Za-z0-9]+)"[^>]*>\s*([^<]{1,40}?)\s*<', html):
        if name == "그래프" or not re.match(r"C5[789]\d{4}$", code):
            continue
        seen.setdefault(code, name)
    return seen


def geocode(addr):
    for typ in ("PARCEL", "ROAD"):
        try:
            r = requests.get("https://api.vworld.kr/req/address",
                             params={"service": "address", "request": "getcoord", "version": "2.0",
                                     "crs": "epsg:4326", "type": typ, "address": addr,
                                     "format": "json", "key": KEY}, timeout=15)
            j = r.json().get("response", {})
            if j.get("status") == "OK":
                p = j["result"]["point"]
                return float(p["y"]), float(p["x"])
        except Exception:
            pass
        time.sleep(0.15)
    return None


def locate(name):
    parts = name.split()
    if len(parts) < 2:
        return None
    sgg = parts[0]
    rest = parts[1:]
    tries = []
    for sg in (sgg + "군", sgg + "시"):
        if len(rest) >= 2:
            for emd in (rest[0] + "읍", rest[0] + "면", rest[0] + "동"):
                tries.append(f"전라남도 {sg} {emd} {rest[1]}리")
                tries.append(f"전라남도 {sg} {emd} {rest[1]}")
        else:
            for emd in (rest[0] + "읍", rest[0] + "면"):
                tries.append(f"전라남도 {sg} {emd}")
    for a in tries:
        p = geocode(a)
        if p:
            return p
    return None


def main():
    st = stations()
    print(len(st), "개 지점")
    out, miss = [], []
    for code, name in sorted(st.items()):
        p = locate(name)
        if p:
            out.append({"code": code, "name": name, "lat": round(p[0], 4), "lon": round(p[1], 4)})
        else:
            miss.append(name)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"좌표 {len(out)}개 저장, 못 찾음 {len(miss)}개:", miss[:30])


if __name__ == "__main__":
    main()
