"""Firebase Cloud Functions 진입점.

한 시간마다 각 양식장의 스냅샷을 만들어 Firestore 'snapshots/{지점}' 문서에 저장한다.
앱(Flutter)은 이 문서 하나만 읽으면 홈·주의·바다 화면을 그릴 수 있다.
"""
from firebase_admin import firestore, initialize_app
from firebase_functions import scheduler_fn

from collector.config import SITES
from collector.snapshot import build_snapshot

initialize_app()


@scheduler_fn.on_schedule(
    schedule="every 60 minutes",
    timezone=scheduler_fn.Timezone("Asia/Seoul"),
    region="asia-northeast3",          # 서울 리전
    secrets=["DATA_GO_KR_KEY"],        # firebase functions:secrets:set DATA_GO_KR_KEY 로 등록
)
def collect(event: scheduler_fn.ScheduledEvent) -> None:
    db = firestore.client()
    for site_id in SITES:
        snap = build_snapshot(site_id)
        db.collection("snapshots").document(site_id).set(snap)
        # 기록용: 시간별 스냅샷도 쌓아 두면 '작년 이맘때 비교'에 쓸 수 있다
        db.collection("snapshots").document(site_id).collection("history").document(
            snap["updated_at"]).set(snap)
