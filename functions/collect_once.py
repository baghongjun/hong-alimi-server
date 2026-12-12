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


def main() -> int:
    db = init_db()
    if db is None:
        return 1
    jobs = load_jobs(db)

    # 가장 가까운 AWS 지점들을 동시에 미리 받는다 (오래 걸려도 서로 기다리지 않게)
    if aws.get_key():
        from collector.config import SITES as _S
        stns = []
        for sid, st in jobs:
            s = st or _S.get(sid) or {}
            if "lat" in s and "lon" in s:
                n = aws.nearest(s["lat"], s["lon"])
                if n:
                    stns.append(n[0]["id"])
        aws.prefetch(aws.get_key(), stns, datetime.now(KST))

    for site_id, site in jobs:
        ref = db.collection("snapshots").document(site_id)
        prev = ref.get().to_dict()              # 어제 받아 둔 물때 등을 다시 받지 않으려고
        snap = build_snapshot(site_id, site, prev)
        events = notify.current_events(snap)
        # 수집하는 동안 특보 알림 작업(warn_once)이 먼저 보냈을 수 있으니, 알림 상태는 지금 다시 읽는다
        latest = ref.get().to_dict() or prev
        snap["alert_state"], new_keys = notify.next_state(snap, latest, events)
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
