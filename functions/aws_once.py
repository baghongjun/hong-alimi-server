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
    tmp = {"weather": {}}
    _apply_aws(tmp, st, km, obs)
    w = tmp["weather"]
    if not w:
        return 0
    upd = {f"weather.{k}": w[k] for k in ("temp", "source", "aws", "wind_speed", "wind_dir") if k in w}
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

    todo = []                                     # (site_id, [(지점, 거리)...]) 가까운 순서, 뒤는 예비
    for site_id, site in load_jobs(db):
        s = site or SITES.get(site_id) or {}
        if "lat" not in s or "lon" not in s:
            continue
        cands = aws.nearest_n(s["lat"], s["lon"])
        if cands:
            todo.append((site_id, cands))
    # 지점마다 동시에 받아서, 오는 대로 바로 저장한다. 느린 지점(504가 잦은 곳)이 있어도
    # 다른 양식장 갱신을 기다리게 하지 않고, 정해진 시간(DEADLINE_S)이 지나면 그 지점은 직전 값을 둔 채 끝낸다.
    # 가장 가까운 지점이 안 오면 가까운 다른 지점(25km 안)의 값으로 대신한다.
    import queue
    import threading
    import time

    results = queue.Queue()

    def work(stn):
        try:
            results.put((stn, aws.fetch_latest(key, stn, now), None))
        except Exception as e:
            results.put((stn, None, e))

    stations = sorted({st["id"] for _, cands in todo for st, _ in cands})
    for stn in stations:
        threading.Thread(target=work, args=(stn,), daemon=True).start()

    done = {}                                     # 지점 → ("ok", obs) / ("none", None) / ("err", 오류)
    saved = set()                                 # 이미 저장한 양식장
    updated, got, t0 = 0, 0, time.time()

    def settle():
        """아직 저장 안 한 양식장마다, 가까운 지점부터 값이 온 첫 번째를 쓴다. 앞 지점이 아직 오는 중이면 기다린다."""
        nonlocal updated
        for site_id, cands in todo:
            if site_id in saved:
                continue
            for st, km in cands:
                r = done.get(st["id"])
                if r is None:
                    break                         # 이 지점이 아직 안 왔다 → 뒤 지점으로 넘어가지 않고 기다린다
                if r[0] == "ok":
                    saved.add(site_id)
                    updated += _save(db, site_id, st, km, r[1])
                    break
                print(f"[{site_id}] AWS {st['name']} " + ("최근 값 없음" if r[0] == "none" else f"못 받음: {r[1]}"))

    while got < len(stations) and time.time() - t0 < DEADLINE_S:
        try:
            stn, obs, err = results.get(timeout=2)
        except queue.Empty:
            continue
        got += 1
        done[stn] = ("err", err) if err is not None else (("ok", obs) if obs else ("none", None))
        settle()
    # 시간이 다 됐다: 안 온 지점은 실패로 보고, 예비 지점이 있으면 그 값으로 마무리
    for stn in stations:
        done.setdefault(stn, ("err", "시간 초과"))
    settle()
    late = len(stations) - got
    if late:
        print(f"{late}곳은 {DEADLINE_S}초 안에 못 받아 직전 값을 유지했어요")
    print(f"AWS 확인 완료 · {updated}곳 갱신")
    return 0


if __name__ == "__main__":
    sys.exit(main())
