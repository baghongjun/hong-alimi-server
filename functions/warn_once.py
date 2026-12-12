"""특보 알림만 빠르게: 특보 현황을 한 번만 조회해 새 특보가 생긴 양식장에 푸시를 보낸다.

전체 수집(collect_once.py)은 10분마다 돌고 한 번에 몇 분 걸린다. 이 작업은 API 한 번만 불러서
2~5분마다 돌려도 가볍다. 스냅샷은 warnings·alert_state 만 고치고 나머지는 건드리지 않는다.
중복 방지는 collector/notify.py 의 alert_state 를 전체 수집과 같이 쓴다.
"""
import sys

from firebase_admin import messaging

from collect_once import init_db, load_jobs
from collector import notify, warn_map
from collector.config import get_key
from collector.fetchers import WARNING_AREA_KEYWORDS, kma_warning_status


def main() -> int:
    db = init_db()
    if db is None:
        return 1
    key = get_key()
    if not key:
        print("DATA_GO_KR_KEY 가 없어요.", file=sys.stderr)
        return 1
    sent_total = 0
    try:                                # 기상청 특보 발효현황 지도 (앱 안내사항에 보여 준다)
        wmap = warn_map.fetch()
    except Exception as e:
        print(f"특보 지도 못 받음: {e}")
        wmap = None
    for site_id, site in load_jobs(db):
        ref = db.collection("snapshots").document(site_id)
        prev = ref.get().to_dict()
        if not prev:                    # 아직 한 번도 수집 안 된 양식장은 전체 수집이 먼저
            continue
        if wmap and prev.get("warning_map") != wmap:
            ref.update({"warning_map": wmap})
        kw = tuple((site or {}).get("warning_keywords") or WARNING_AREA_KEYWORDS)
        try:
            warnings = kma_warning_status(key, kw)
        except Exception as e:          # 조회 실패면 아무것도 바꾸지 않는다
            print(f"[{site_id}] 특보 조회 실패: {e}")
            continue
        snap = dict(prev)
        snap["warnings"] = warnings
        events = notify.current_events(snap)
        state, new_keys = notify.next_state(snap, prev, events)
        # 쓰기는 특보가 바뀌었거나 새 알림이 있을 때만 (Firestore 무료 쓰기 한도를 아끼려고)
        if new_keys or warnings != prev.get("warnings"):
            ref.update({"warnings": warnings, "alert_state": state})
        if new_keys:
            try:
                n = notify.send_all(db, messaging, site_id, events, new_keys)
                sent_total += n
                print(f"[{site_id}] 새 알림 {len(new_keys)}건 → {n}대 발송")
            except Exception as e:
                print(f"[{site_id}] 알림 발송 오류: {e}")
    print(f"특보 확인 완료 · 발송 {sent_total}대")
    return 0


if __name__ == "__main__":
    sys.exit(main())
