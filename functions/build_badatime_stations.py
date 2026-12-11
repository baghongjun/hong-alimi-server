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
    for code, name in re.findall(r'href="/332/sea-temp/([A-Za-z0-9_]+)"[^>]*>\s*([^<]{1,40}?)\s*<', html):
        if name == "그래프" or code.startswith(("IE_", "KG_")):   # 먼바다 부이는 양식장 수온으로 안 쓴다
            continue
        seen.setdefault(code, name)
    return seen


def nifs_coords(csv_path):
    """국립수산과학원 실시간수온 관측소정보 CSV(공공데이터포털) → {이름(공백 제거): [(lat, lon), ...]}"""
    import csv
    import io
    txt = Path(csv_path).read_bytes().decode("cp949")
    out = {}
    for r in list(csv.reader(io.StringIO(txt)))[1:]:
        try:
            lat, lon = float(r[-2]), float(r[-3])
        except ValueError:
            continue
        if 32 < lat < 39 and 124 < lon < 132:
            out.setdefault(r[2].replace(" ", ""), []).append((lat, lon, r[2].strip()))
    return out


def _km(a, b, c, e):
    from math import asin, cos, radians, sin, sqrt
    x = sin(radians(c - a) / 2) ** 2 + cos(radians(a)) * cos(radians(c)) * sin(radians(e - b) / 2) ** 2
    return 2 * 6371 * asin(sqrt(x))


def pair_nifs(name, est, table):
    """바다타임 지점 → (좌표, 방식, 짝지은 CSV 이름).
    1) 이름이 같은 CSV 지점 중 추정 위치에서 15km 안인 가장 가까운 것 (추정 위치가 없으면 후보가 하나일 때만)
    2) 이름이 안 맞아도 추정 위치에서 8km 안에 CSV 지점이 있으면 가장 가까운 것
    3) 둘 다 없으면 추정 위치(주소 검색) 그대로."""
    cands = table.get(name.replace(" ", ""))
    if not cands:
        t = name.split()
        if len(t) >= 3:
            cands = table.get(t[0] + t[-1])
    if cands:
        if est:   # 이름이 같은 후보가 여럿이면 추정 위치에서 가장 가까운 것. 멀어도 버리지 않는다
            c = min(cands, key=lambda x: _km(est[0], est[1], x[0], x[1]))
            return (c[0], c[1]), "이름+거리", c[2]
        if len(cands) == 1:
            return (cands[0][0], cands[0][1]), "이름", cands[0][2]
    if est:
        allc = [x for v in table.values() for x in v]
        c = min(allc, key=lambda x: _km(est[0], est[1], x[0], x[1]))
        if _km(est[0], est[1], c[0], c[1]) <= 8:
            return (c[0], c[1]), "가까운 곳", c[2]
        return est, "주소검색", ""
    return None, "", ""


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
    table = nifs_coords(sys.argv[1]) if len(sys.argv) > 1 else {}
    print(len(st), "개 지점, 관측소정보 CSV", "사용" if table else "없음")
    out, miss, how = [], [], {}
    for code, name in sorted(st.items()):
        est = locate(name) if re.match(r"C5[789]\d{4}$", code) else None   # 전남 지점은 이름으로 대략 위치를 찾는다
        p, kind, pair = pair_nifs(name, est, table) if table else (est, "주소검색", "")
        if p:
            how[kind] = how.get(kind, 0) + 1
            out.append({"code": code, "name": name, "lat": round(p[0], 4), "lon": round(p[1], 4),
                        "pair": pair, "how": kind})
        else:
            miss.append(name)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"좌표 {len(out)}개 저장 {how}, 못 찾음 {len(miss)}개:", miss[:30])


if __name__ == "__main__":
    main()
