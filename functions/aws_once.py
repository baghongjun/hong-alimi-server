"""AWS 기온·바람만 따로 받아서 각 양식장 스냅샷에 덮어쓴다 (전체 수집과 별개로 2~3분마다).

- 양식장마다 가장 가까운 AWS 한 곳만 쓴다. 안 오면 그 지점의 직전 값을 그대로 둔다.
- API허브가 느려도 오래 기다린다(여러 지점은 동시에). 전체 수집은 이 작업을 기다리지 않는다.
- 바다 부이·등표 바람(wind_source)이 이미 들어 있으면 바람은 건드리지 않고 기온만 바꾼다.
- 값이 새로 왔을 때만 저장한다 (Firestore 쓰기 절약).
"""
import sys
from datetime import datetime

from collect_once import init_db, load_jobs
from collector import aws
from collector.config import SITES
from collector.fetchers import KST


def main() -> int:
    db = init_db()
    if db is None:
        return 1
    key = aws.get_key()
    if not key:
        print("KMA_APIHUB_KEY 가 없어요.", file=sys.stderr)
        return 1
    now = datetime.now(KST)

    todo = []                                     # (site_id, 지점, 거리)
    for site_id, site in load_jobs(db):
        s = site or SITES.get(site_id) or {}
        if "lat" not in s or "lon" not in s:
            continue
        n = aws.nearest(s["lat"], s["lon"])
        if n:
            todo.append((site_id, n[0], n[1]))
    aws.prefetch(key, [st["id"] for _, st, _ in todo], now)

    updated = 0
    for site_id, st, km in todo:
        try:
            obs = aws.fetch_latest(key, st["id"], now)
        except Exception as e:
            print(f"[{site_id}] AWS {st['name']} 못 받음: {e} (직전 값 유지)")
            continue
        if not obs:
            print(f"[{site_id}] AWS {st['name']} 최근 값 없음 (직전 값 유지)")
            continue
        ref = db.collection("snapshots").document(site_id)
        prev = ref.get().to_dict()
        if not prev:
            continue
        pw = prev.get("weather") or {}
        if (pw.get("aws") or {}).get("id") == st["id"] and (pw.get("aws") or {}).get("time") == obs["time"]:
            continue                              # 이미 반영된 값
        from collector.snapshot import _apply_aws
        tmp = {"weather": {}}
        _apply_aws(tmp, st, km, obs)
        w = tmp["weather"]
        if not w:
            continue
        upd = {}
        for k in ("temp", "source", "aws"):
            if k in w:
                upd[f"weather.{k}"] = w[k]
        if not pw.get("wind_source"):             # 부이·등표 바람이 없을 때만 AWS 바람을 쓴다
            for k in ("wind_speed", "wind_dir"):
                if k in w:
                    upd[f"weather.{k}"] = w[k]
        ref.update(upd)
        updated += 1
        print(f"[{site_id}] AWS {st['name']} {obs['time']} 기온 {obs.get('temp')} 풍속 {obs.get('wind10')} 반영")
    print(f"AWS 확인 완료 · {updated}곳 갱신")
    return 0


if __name__ == "__main__":
    sys.exit(main())
