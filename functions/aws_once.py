"""AWS 기온·바람만 따로 받아서 각 양식장 스냅샷에 덮어쓴다 (전체 수집과 별개로 2~3분마다).

- 양식장마다 가장 가까운 AWS 한 곳만 쓴다. 안 오면 그 지점의 직전 값을 그대로 둔다.
- API허브가 느려도 오래 기다린다(여러 지점은 동시에). 전체 수집은 이 작업을 기다리지 않는다.
- 육상 바람은 AWS 값으로 갱신한다. (해상 바람은 부이 실측으로 따로 들어간다)
- 값이 새로 왔을 때만 저장한다 (Firestore 쓰기 절약).
"""
import sys
from datetime import datetime

from collect_once import init_db, load_jobs
from collector import aws
from collector.config import SITES
from collector.fetchers import KST


DEADLINE_S = 100          # 이 시간이 지나도 안 오는 지점은 기다리지 않는다 (다음 실행에서 다시 시도)


def _save(db, site_id, st, km, obs) -> int:
    """새 값일 때만 그 양식장의 기온·육상 바람을 저장한다. 저장했으면 1."""
    ref = db.collection("snapshots").document(site_id)
    prev = ref.get().to_dict()
    if not prev:
        return 0
    pw = prev.get("weather") or {}
    if (pw.get("aws") or {}).get("id") == st["id"] and (pw.get("aws") or {}).get("time") == obs["time"]:
        return 0                                  # 이미 반영된 값
    from collector.snapshot import _apply_aws
    # 비/눈 종류 판단에 초단기실황(기상청)이 정한 직전 종류를 참고한다 (AWS가 정한 값은 참고하지 않음)
    kma_t = None if str(pw.get("precip_src", "")).startswith("AWS") else pw.get("precip_type")
    tmp = {"weather": {"precip_type": kma_t}}
    _apply_aws(tmp, st, km, obs)
    w = tmp["weather"]
    if not w:
        return 0
    upd = {f"weather.{k}": w[k] for k in ("temp", "source", "aws", "wind_speed", "wind_dir",
                                          "precip_type", "precip_at", "precip_src") if k in w}
    ref.update(upd)
    print(f"[{site_id}] AWS {st['name']} {obs['time']} 기온 {obs.get('temp')} 풍속 {obs.get('wind10')} 반영")
    return 1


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
    # 지점마다 동시에 받아서, 오는 대로 바로 저장한다. 느린 지점(504가 잦은 곳)이 있어도
    # 다른 양식장 갱신을 기다리게 하지 않고, 정해진 시간(DEADLINE_S)이 지나면 그 지점은 직전 값을 둔 채 끝낸다.
    import queue
    import threading
    import time

    results = queue.Queue()

    def work(stn):
        try:
            results.put((stn, aws.fetch_latest(key, stn, now), None))
        except Exception as e:
            results.put((stn, None, e))

    stations = sorted({st["id"] for _, st, _ in todo})
    for stn in stations:
        threading.Thread(target=work, args=(stn,), daemon=True).start()

    updated, got, t0 = 0, 0, time.time()
    while got < len(stations) and time.time() - t0 < DEADLINE_S:
        try:
            stn, obs, err = results.get(timeout=2)
        except queue.Empty:
            continue
        got += 1
        for site_id, st, km in [t for t in todo if t[1]["id"] == stn]:
            if err is not None:
                print(f"[{site_id}] AWS {st['name']} 못 받음: {err} (직전 값 유지)")
                continue
            if not obs:
                print(f"[{site_id}] AWS {st['name']} 최근 값 없음 (직전 값 유지)")
                continue
            updated += _save(db, site_id, st, km, obs)
    late = len(stations) - got
    if late:
        print(f"{late}곳은 {DEADLINE_S}초 안에 못 받아 직전 값을 유지했어요")
    print(f"AWS 확인 완료 · {updated}곳 갱신")
    return 0


if __name__ == "__main__":
    sys.exit(main())
