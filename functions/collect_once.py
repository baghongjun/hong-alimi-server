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
from firebase_admin import credentials, firestore

from collector.config import SITES
from collector.snapshot import build_snapshot


def main() -> int:
    raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
    if not raw:
        print("FIREBASE_SERVICE_ACCOUNT 환경 변수가 비어 있어요.", file=sys.stderr)
        return 1
    firebase_admin.initialize_app(credentials.Certificate(json.loads(raw)))
    db = firestore.client()

    for site_id in SITES:
        snap = build_snapshot(site_id)
        ref = db.collection("snapshots").document(site_id)
        ref.set(snap)
        ref.collection("history").document(snap["updated_at"]).set(snap)
        print(f"[{site_id}] 저장 완료 {snap['updated_at']} · 오류 {len(snap.get('errors', []))}건")
        for e in snap.get("errors", []):
            print("   -", e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
