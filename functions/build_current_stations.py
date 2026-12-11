"""조류예보 지점의 좌표를 받아 collector/current_stations.json 으로 저장한다 (한 번만 돌리면 된다).

활용가이드에는 지점 코드·이름만 있고 좌표가 없어서, 지점마다 API를 한 번씩 불러 lot/lat을 받는다.
키는 환경변수 DATA_GO_KR_KEY 에서 읽고, 화면에는 출력하지 않는다.

    $env:DATA_GO_KR_KEY = Read-Host "key"      # 같은 창에서
    py functions/build_current_stations.py
"""
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

URL = "https://apis.data.go.kr/1192136/crntFcstTime/GetCrntFcstTimeApiService"
HERE = Path(__file__).parent
CODES = json.loads((HERE / "collector" / "current_station_codes.json").read_text(encoding="utf-8"))
OUT = HERE / "collector" / "current_stations.json"


def main():
    key = os.environ.get("DATA_GO_KR_KEY", "").strip()
    if not key:
        sys.exit("DATA_GO_KR_KEY 환경변수가 비어 있어요.")
    today = datetime.now().strftime("%Y%m%d")
    # 이미 받은 지점은 건너뛰고 빠진 곳만 다시 받는다 (여러 번 돌려도 된다)
    out = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else []
    have = {s["code"] for s in out}
    todo = [s for s in CODES if s["code"] not in have]
    print(f"이미 {len(have)}곳, 받을 곳 {len(todo)}곳")
    bad = []
    for i, s in enumerate(todo, 1):
        try:
            r = None
            for attempt in range(3):   # 시간 초과·잠깐 끊김은 3번까지 다시 시도
                try:
                    r = requests.get(URL, params={"serviceKey": key, "obsCode": s["code"], "reqDate": today,
                                                  "min": 60, "numOfRows": 1, "type": "json"}, timeout=40)
                    break
                except requests.RequestException:
                    time.sleep(2 * (attempt + 1))
            if r is None:
                bad.append((s["code"], "연결 실패"))
                continue
            try:
                j = r.json()
            except ValueError:
                bad.append((s["code"], f"JSON 아님 HTTP {r.status_code}: {r.text[:80]!r}"))
                continue
            if "OpenAPI_ServiceResponse" in j:   # 게이트웨이 오류 응답: 사유를 그대로 남긴다
                h = (j["OpenAPI_ServiceResponse"] or {}).get("cmmMsgHeader") or {}
                bad.append((s["code"], f"{h.get('returnReasonCode')} {h.get('returnAuthMsg') or h.get('errMsg')}"))
                continue
            head = (j.get("response") or {}).get("header") or j.get("header") or {}
            code = str(head.get("resultCode", ""))
            if code not in ("0", "00"):
                bad.append((s["code"], head.get("resultMsg", r.text[:60])))
                if code in ("30", "31", "32", "33", "20", "22"):
                    sys.exit(f"인증/한도 오류로 멈춰요: {head.get('resultMsg')}")
                continue
            items = ((j.get("response") or {}).get("body") or j.get("body") or {}).get("items") or {}
            item = items.get("item", items) if isinstance(items, dict) else items
            item = item[0] if isinstance(item, list) and item else item
            lat, lon = float(item["lat"]), float(item["lot"])
            out.append({"code": s["code"], "name": s["name"], "lat": lat, "lon": lon})
        except Exception as e:  # 한 지점이 실패해도 나머지는 계속
            bad.append((s["code"], str(e)[:60]))
        if i % 25 == 0:
            print(f"{i}/{len(todo)}")
        time.sleep(0.4)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"저장: {len(out)}곳 → {OUT}")
    if bad:
        print(f"실패 {len(bad)}곳 (사유 종류):", sorted({b[1] for b in bad})[:6])
        print("예:", bad[:3])


if __name__ == "__main__":
    main()
