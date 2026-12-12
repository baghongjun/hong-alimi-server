"""공식 수질측정소 17곳 자리를 '바다 지점'으로 sites 컬렉션에 한꺼번에 등록한다.

한 번 실행하면 되고, 여러 번 실행해도 같은 문서를 덮어쓸 뿐이라 중복되지 않는다.

    python seed_sites.py 서비스계정.json

서비스계정.json 은 Firebase 콘솔에서 받은 비밀 키 파일 경로다. 이 파일은 공유하지 않는다.
"""
import sys

import firebase_admin
from firebase_admin import credentials, firestore

from collector.stations import WQ_STATIONS

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("사용법: python seed_sites.py 서비스계정.json")
    firebase_admin.initialize_app(credentials.Certificate(sys.argv[1]))
    db = firestore.client()
    for code, name, lat, lon in WQ_STATIONS:
        db.collection("sites").document(code).set({
            "name": f"{name} 앞바다",
            "lat": lat,
            "lon": lon,
            "created_at": firestore.SERVER_TIMESTAMP,
        })
        print(f"등록: {code} {name} 앞바다 ({lat}, {lon})")
    print(f"완료: {len(WQ_STATIONS)}곳")
