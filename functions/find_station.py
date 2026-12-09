"""수질자동측정망 정점코드 찾기.

키를 환경변수에 넣고 실행하면 모든 정점의 최근 값이 나온다.
해양환경정보포털(meis.go.kr) '수질자동측정망'에서 영산목포의 수온·질산질소 값과
같은 줄을 찾으면 그 줄의 station이 영산목포 정점코드다.

    python find_station.py
"""
from collector.config import get_key
from collector.fetchers import water_quality_sensor

if __name__ == "__main__":
    key = get_key()
    if not key:
        raise SystemExit("DATA_GO_KR_KEY 환경변수에 공공데이터포털 키를 먼저 넣어 주세요")
    latest = {}
    rows = water_quality_sensor(key, rows=500)
    print(f"전체 자료 {getattr(water_quality_sensor, 'total', '?')}건 중 최신 {len(rows)}건에서 정점별 마지막 값")
    for row in rows:
        latest[row.get("station")] = row
    for st, row in sorted(latest.items()):
        print(f"{st:10} {row.get('time','')}  수온 {row.get('water_temp','-')}  염분 {row.get('salinity','-')}  "
              f"질산질소 {row.get('no3_n','-')}  총질소 {row.get('total_n','-')}")
