"""GitHub Actions(또는 내 PC)에서 한 번 실행해 Firestore에 스냅샷을 저장한다.

Blaze 요금제 없이 쓰는 방법: Cloud Functions 대신 GitHub Actions가 1시간마다 이 파일을 실행한다.

필요한 환경 변수
  DATA_GO_KR_KEY          공공데이터포털 일반 인증키(Decoding)
  FIREBASE_SERVICE_ACCOUNT  Firebase 서비스 계정 키 JSON 파일의 '내용 전체'
"""
import json
import os
import sys

import firebase_admin
from firebase_admin import credentials, firestore, messaging

from datetime import datetime

from collector import aws
from collector.config import SITE_OVERRIDES, SITES
from collector.fetchers import KST, _session
from collector import notify
from collector.sea_zones import apply_zone
from collector.snapshot import build_snapshot
from collector.stations import county_name, site_from_location


def init_db():
    raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
    if not raw:
        print("FIREBASE_SERVICE_ACCOUNT 환경 변수가 비어 있어요.", file=sys.stderr)
        return None
    firebase_admin.initialize_app(credentials.Certificate(json.loads(raw)))
    return firestore.client()


def load_jobs(db):
    """수집할 양식장 목록: [(id, site 설정 또는 None)]. 전체 수집과 특보 알림이 같이 쓴다."""
    jobs = [(site_id, None) for site_id in SITES]

    # 앱에서 추가한 양식장 (Firestore 'sites' 컬렉션)
    for doc in db.collection("sites").stream():
        d = doc.to_dict() or {}
        try:
            lat, lon = float(d["lat"]), float(d["lon"])
        except (KeyError, TypeError, ValueError):
            print(f"[{doc.id}] 위치 정보가 없어 건너뜀")
            continue
        county = d.get("county")
        if county is None:                      # 처음 한 번만 시·군 이름을 찾아 저장
            county = county_name(lat, lon, _session)
            doc.reference.update({"county": county})
        site = site_from_location(str(d.get("name") or "내 양식장")[:30], lat, lon, county)
        apply_zone(site, d.get("warning_zone"), county)   # 사용자가 확인한 구역
        site.update(SITE_OVERRIDES.get(doc.id, {}))
        jobs.append((doc.id, site))
    return jobs


MAX_RUN_S = 600          # 이 시간이 지나면 새 양식장 수집을 시작하지 않는다


def main() -> int:
    db = init_db()
    if db is None:
        return 1
    import time
    started = time.time()
    jobs = load_jobs(db)

    # 아직 한 번도 수집 안 된 새 양식장을 맨 앞에, 그다음 가장 오래 갱신 안 된 곳부터.
    # 이번 실행이 시간 한도를 넘기면 남은 곳은 다음 실행(10분 뒤)이 이어서 한다.
    prevs = {sid: db.collection("snapshots").document(sid).get().to_dict() for sid, _ in jobs}
    jobs.sort(key=lambda j: str((prevs[j[0]] or {}).get("updated_at") or ""))

    for n, (site_id, site) in enumerate(jobs):
        if n and time.time() - started > MAX_RUN_S:
            print(f"시간 한도({MAX_RUN_S}초)를 넘겨 남은 {len(jobs) - n}곳은 다음 실행에서 수집해요.")
            break
        ref = db.collection("snapshots").document(site_id)
        prev = prevs.get(site_id)               # 어제 받아 둔 물때 등을 다시 받지 않으려고
        snap = build_snapshot(site_id, site, prev)
        events = notify.current_events(snap)
        # 수집하는 동안 특보 알림 작업(warn_once)이 먼저 보냈을 수 있으니, 알림 상태는 지금 다시 읽는다
        latest = ref.get().to_dict() or prev
        snap["alert_state"], new_keys = notify.next_state(snap, latest, events)
        if (latest or {}).get("warning_map"):  # 특보 지도는 warn_once 가 넣는다: 덮어쓸 때 지우지 않게
            snap["warning_map"] = latest["warning_map"]
        ref.set(snap)
        try:
            n = notify.send_all(db, messaging, site_id, events, new_keys)
            if new_keys:
                print(f"   알림 {len(new_keys)}건 → {n}대 발송")
        except Exception as e:                  # 알림이 실패해도 수집은 계속한다
            print(f"   - 알림 발송 오류: {e}")
        ref.collection("history").document(snap["updated_at"]).set(snap)
        print(f"[{site_id}] {snap['name']} 저장 완료 {snap['updated_at']} · 오류 {len(snap.get('errors', []))}건")
        for e in snap.get("errors", []):
            print("   -", e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
