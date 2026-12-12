"""푸시 알림: 새로 생긴 특보·풍랑 예상·병 위험·출항 주의를 앱 기기(Firestore devices)에 보낸다.

중복 방지: 스냅샷에 alert_state({알림키: 마지막으로 본 시각})를 같이 저장한다.
 - 이전 스냅샷에 없던 키만 '새 알림'으로 보낸다.
 - 사라진 키도 12시간은 기억해서, 값이 잠깐 끊겼다 돌아와도 같은 알림을 또 보내지 않는다.
 - 특보 조회가 실패한 회차(warnings=None)는 이전 특보 키를 그대로 이어 받는다.
 - 이전 스냅샷에 alert_state가 없으면(첫 실행·새 양식장) 상태만 저장하고 보내지 않는다.
"""
from datetime import datetime, timedelta
import time

KEEP_SECONDS = 12 * 3600
PREFIX_PREF = {"warning": "warning", "storm": "storm", "disease": "disease", "wind": "wind"}


def _md(date_str):
    try:
        return f"{int(date_str[5:7])}월 {int(date_str[8:10])}일"
    except (ValueError, TypeError):
        return date_str


def current_events(snap):
    """지금 스냅샷에서 알릴 만한 일들: {키: {"kind","title","body"}}"""
    site = snap.get("name") or "양식장"
    ev = {}
    for w in snap.get("warnings") or []:
        name = w.get("name") or "기상특보"
        parts = [a for a in (w.get("areas") or "").split("·") if a]
        sea = [a for a in parts if a.endswith(("앞바다", "먼바다"))]
        where = "·".join(sea or parts)               # 예: 전남중부서해앞바다
        title = f"{where} {name}" if where else name
        body = " · ".join(x for x in (site, f"{w['issued']} 발표" if w.get("issued") else "") if x)
        ev[f"warning:{name}"] = {"kind": "warning", "title": title, "body": body or "기상청 발표"}
    fd = ((snap.get("sea") or {}).get("forecast_daily")) or {}
    base = (snap.get("updated_at") or "")[:10]
    try:
        limit = (datetime.strptime(base, "%Y-%m-%d") + timedelta(days=4)).strftime("%Y-%m-%d")
    except ValueError:
        limit = "9999-12-31"
    for d in sorted(fd):
        if d > limit:            # 5일 뒤부터는 예보가 자주 바뀌어서 알림은 보내지 않는다 (화면에서만 보여줌)
            continue
        e = fd[d] or {}
        lv = e.get("storm")
        if not lv:
            continue
        wave = e.get("wave_max")
        body = f"파고 최대 {wave:g}m 예상 · 참고용이며 기상청 공식 특보가 아니에요" if wave is not None \
            else "참고용이며 기상청 공식 특보가 아니에요"
        ev[f"storm:{d}:{lv}"] = {"kind": "storm", "title": f"{site} {_md(d)} 풍랑 {lv}급 예상", "body": body}
    gim = ((snap.get("season") or {}).get("gim"))
    today = (snap.get("updated_at") or "")[:10]
    for r in snap.get("risks") or []:
        t, lv = r.get("type"), r.get("level")
        if t in ("붉은갯병", "황백화"):
            if gim is False:
                continue
            ev[f"disease:{t}:{lv}"] = {"kind": "disease", "title": f"{site} {t} {lv}",
                                       "body": " · ".join(r.get("reasons") or []) + (f" → {r['action']}" if r.get("action") else "")}
        elif t == "출항":
            ev[f"wind:{today}"] = {"kind": "wind", "title": f"{site} 출항 주의",
                                   "body": " · ".join(r.get("reasons") or []) or "바람이 강해요"}
    return ev


def next_state(snap, prev, events, now=None):
    """저장할 alert_state. 새 알림 키 목록도 같이 돌려준다."""
    now = now or time.time()
    prev_state = (prev or {}).get("alert_state")
    state = {}
    for k, t in (prev_state or {}).items():
        if now - t < KEEP_SECONDS:
            state[k] = t
    if snap.get("warnings") is None:           # 특보 조회 실패 → 이전 특보 키 유지
        for k, t in (prev_state or {}).items():
            if k.startswith("warning:"):
                state[k] = now
    new = [k for k in events if prev_state is not None and k not in (prev_state or {})]
    for k in events:
        state[k] = now
    return state, new


def messages_for(tokens_prefs, events, new_keys, site_id):
    """[(token, 제목, 본문, kind)] 기기별 알림 설정에 맞는 것만."""
    out = []
    for token, prefs in tokens_prefs:
        for k in new_keys:
            e = events[k]
            if (prefs or {}).get(PREFIX_PREF[e["kind"]], e["kind"] != "wind"):
                out.append((token, e["title"], e["body"], e["kind"]))
    return out


def send_all(db, messaging, site_id, events, new_keys):
    """devices 중 이 양식장을 보는 기기에 보낸다. 보낸 개수를 돌려준다."""
    if not new_keys:
        return 0
    docs = list(db.collection("devices").where("sites", "array_contains", site_id).stream())
    tp = [(d.id, (d.to_dict() or {}).get("prefs")) for d in docs]
    items = messages_for(tp, events, new_keys, site_id)
    sent = 0
    for i in range(0, len(items), 400):
        chunk = items[i:i + 400]
        msgs = [messaging.Message(
            token=tok, notification=messaging.Notification(title=title, body=body),
            data={"site": site_id, "kind": kind},
            android=messaging.AndroidConfig(priority="high"),
        ) for tok, title, body, kind in chunk]
        res = messaging.send_each(msgs)
        for (tok, *_), r in zip(chunk, res.responses):
            if r.success:
                sent += 1
            elif isinstance(r.exception, (messaging.UnregisteredError, messaging.SenderIdMismatchError)):
                db.collection("devices").document(tok).delete()   # 앱을 지운 기기
            else:
                print(f"   - 알림 실패({tok[:8]}…): {r.exception}")
    return sent
