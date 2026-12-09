"""수질자동측정망 정점 목록: 정점마다 가장 최근 원본 항목을 전부 출력 (정점명·좌표 확인용).

    python find_station.py
"""
from collector.config import get_key
from collector.fetchers import _wq_page

ROWS = 1000

if __name__ == "__main__":
    key = get_key()
    if not key:
        raise SystemExit("DATA_GO_KR_KEY 환경변수에 공공데이터포털 키를 먼저 넣어 주세요")
    _, total = _wq_page(key, 1, 1, "")
    last = max(1, -(-total // ROWS))
    latest, fields = {}, set()
    for page in range(max(1, last - 2), last + 1):
        root, _ = _wq_page(key, page, ROWS, "")
        for it in root.iter("item"):
            d = {c.tag: (c.text or "").strip() for c in it}
            fields.update(d)
            latest[d.get("ocWqSnsrStaCd", "?")] = d
    print(f"전체 {total}건, 최근 {ROWS * 3}건 안의 정점 {len(latest)}곳")
    print("항목:", ", ".join(sorted(fields)))
    for st, d in sorted(latest.items()):
        print("@@", st, " | ".join(f"{k}={v}" for k, v in sorted(d.items()) if v and v not in ("-99", "-99.0")))
