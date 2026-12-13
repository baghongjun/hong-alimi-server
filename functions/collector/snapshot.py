"""여러 API 결과를 모아 앱 화면에 바로 쓸 '스냅샷' 하나로 만든다.

API 하나가 실패해도 나머지는 계속 채우고, 실패한 항목은 errors에 남긴다.
"""
import re
from collections import defaultdict
from datetime import datetime, timedelta

from . import aws, badatime, current, fetchers, mulddae, sea_obs, sea_table
from .config import RULES, SITES, get_key
from .fetchers import KST
from .stations import TIDE_STATIONS, WQ_STATIONS, distance_km

DIRS = ["북", "북동", "동", "남동", "남", "남서", "서", "북서"]


def wind_dir_name(deg):
    return DIRS[int((deg % 360) / 45 + 0.5) % 8] + "풍"


def _daily_mean(times, values):
    g = defaultdict(list)
    for t, v in zip(times, values):
        if v is not None:
            g[t[:10]].append(v)
    return {d: round(sum(v) / len(v), 1) for d, v in sorted(g.items())}


def _station(site, code_key, table, fallback_name):
    """이 양식장이 쓰는 관측소의 이름과 양식장까지의 거리(km). 앱은 이걸 그대로 보여 준다."""
    code = site.get(code_key)
    for c, name, la, lo in table:
        if c == code:
            return {"name": name, "distance_km": round(distance_km(site["lat"], site["lon"], la, lo), 1)}
    # 이름만 아는 경우 ("목포 (12.3km)" 같은 글자)
    return {"name": fallback_name or "", "distance_km": None}


def _warning_zone(site):
    """특보 구역 이름. 지점 설정에 구역을 직접 적어 두었으면 exact=True,
    위치로 짐작한 구역이면 exact=False (앱이 '구역 확인 필요'를 띄운다)."""
    if site.get("warning_zone_name"):
        return {"name": site["warning_zone_name"], "exact": True}
    kws = site.get("warning_keywords") or fetchers.WARNING_AREA_KEYWORDS
    return {"name": "·".join(kws), "exact": False}


def _forecast_daily(wind_h, wave_h, start, days=10):
    """날짜별 최대 파고·최대 바람과 풍랑 예상. 기준은 기상청 풍랑특보 기준을 따른 참고용(공식 특보 아님).
    풍랑주의보급: 풍속 14m/s 이상 3시간 이상 또는 파고 3m 이상 / 경보급: 21m/s 3시간 이상 또는 5m 이상."""
    def by_day(h):
        g = defaultdict(list)
        for t, v in zip(h["time"], h[h["_key"]]):
            if v is not None:
                g[t[:10]].append(v)
        return g
    winds = by_day(wind_h) if wind_h else {}
    waves = by_day(wave_h) if wave_h else {}
    out = {}
    for i in range(days):
        d = (start + timedelta(days=i)).strftime("%Y-%m-%d")
        ws, wv = winds.get(d, []), waves.get(d, [])
        if not ws and not wv:
            continue
        wind_max = round(max(ws), 1) if ws else None
        wind_min = round(min(ws), 1) if ws else None
        wave_max = round(max(wv), 1) if wv else None
        storm = ""
        if (wave_max is not None and wave_max >= RULES["storm_warning_wave"]) or \
                sum(1 for x in ws if x >= RULES["storm_warning_wind"]) >= 3:
            storm = "경보"
        elif (wave_max is not None and wave_max >= RULES["storm_watch_wave"]) or \
                sum(1 for x in ws if x >= RULES["storm_watch_wind"]) >= 3:
            storm = "주의보"
        out[d] = {"wave_max": wave_max, "wind_max": wind_max, "wind_min": wind_min, "storm": storm}
    return out


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _storm_level(wave_max, winds):
    """파고·바람 값으로 풍랑 예상 단계 (기준은 config.RULES, 공식 특보 아님)"""
    if (wave_max is not None and wave_max >= RULES["storm_warning_wave"]) or \
            sum(1 for x in winds if x >= RULES["storm_warning_wind"]) >= 2:
        return "경보"
    if (wave_max is not None and wave_max >= RULES["storm_watch_wave"]) or \
            sum(1 for x in winds if x >= RULES["storm_watch_wind"]) >= 2:
        return "주의보"
    return ""


def _apply_kma(snap, kma, now, skip_temp=False):
    """기상청 단기예보 값으로 기온·바람·파고를 덮어쓴다 (Open-Meteo는 기상청 값이 없는 부분만 채운다).
    skip_temp: 지금 기온을 1시간 예보로 채우지 않는다 (실측 AWS가 있는 곳에서)."""
    rows = kma.get("by_time") or {}
    if not rows:
        return
    keys = sorted(rows)
    cur_key = now.strftime("%Y%m%d%H00")
    # 지금 시각 이전의 가장 가까운 예보 시각 (없으면 첫 시각)
    past = [k for k in keys if k <= cur_key]
    cur = rows[past[-1] if past else keys[0]]
    w = snap.setdefault("weather", {})
    if _f(cur.get("TMP")) is not None and not skip_temp:
        w["temp"] = _f(cur["TMP"])
    if _f(cur.get("WSD")) is not None:
        w["wind_speed"] = _f(cur["WSD"])
    if _f(cur.get("VEC")) is not None:
        w["wind_dir"] = wind_dir_name(_f(cur["VEC"]))
    if _f(cur.get("SKY")) is not None:
        w["sky"] = int(_f(cur["SKY"]))                   # 하늘상태: 1 맑음, 3 구름많음, 4 흐림
    today = now.strftime("%Y%m%d")
    hourly = [{"time": f"{k[8:10]}:00", "wind_speed": _f(rows[k].get("WSD"))}
              for k in keys if k.startswith(today) and k[8:10] in ("06", "09", "12", "15", "18")
              and _f(rows[k].get("WSD")) is not None]
    if hourly:
        w["hourly_today"] = hourly
    w["source"] = "" if skip_temp else "기상청 단기예보"   # skip이면 기온 출처는 AWS 값이 들어올 때만 적는다
    if skip_temp:
        w["temp"] = None                                # Open-Meteo 기온도 쓰지 않는다
    w["rain_source"] = "Open-Meteo (지난 3일 비)"
    sea = snap.setdefault("sea", {})
    waves = {f"{k[8:10]}:00": _f(rows[k].get("WAV")) for k in keys if k.startswith(today)
             and k[8:10] in ("06", "09", "12", "15", "18") and _f(rows[k].get("WAV")) is not None}
    if waves:
        sea["wave_today"] = {h: waves.get(h) for h in ("06:00", "09:00", "12:00", "15:00", "18:00")}
        sea["wave_source"] = "기상청 단기예보"
    # 날짜별 최대값: 기상청이 주는 날(보통 오늘~3일 뒤)은 기상청 값, 나머지는 기존(Open-Meteo) 값
    daily = sea.setdefault("forecast_daily", {})
    by_day = {}
    for k in keys:
        by_day.setdefault(f"{k[:4]}-{k[4:6]}-{k[6:8]}", []).append(rows[k])
    for d, items in by_day.items():
        ws = [x for x in (_f(i.get("WSD")) for i in items) if x is not None]
        wv = [x for x in (_f(i.get("WAV")) for i in items) if x is not None]
        if d not in daily or (not ws and not wv):
            continue
        e = daily[d]
        if ws:
            e["wind_max"] = round(max(ws), 1)
            e["wind_min"] = round(min(ws), 1)
        if wv:
            e["wave_max"] = round(max(wv), 1)
            e["wave_min"] = round(min(wv), 1)
        e["storm"] = _storm_level(e.get("wave_max"), ws or [])
        e["source"] = "기상청"


def _apply_precip(snap, obs):
    """지금 내리는 비/눈: 강수형태 PTY(0 없음, 1 비, 2 비/눈, 3 눈, 5 빗방울, 6 빗방울눈날림, 7 눈날림), 1시간 강수량 RN1"""
    v = obs.get("values") or {}
    w = snap.setdefault("weather", {})
    pty = _f(v.get("PTY"))
    if pty is not None:
        w["precip_type"] = int(pty)
        w["precip_at"] = obs.get("time")
        rn = _f(v.get("RN1"))
        if rn is not None and rn >= 0:
            w["precip_1h"] = rn


def _apply_obs(snap, obs):
    """초단기실황(관측)이 있으면 지금 기온·바람은 관측값으로 덮는다. 값이 이상하면(-50 이하 등) 쓰지 않는다."""
    v = obs.get("values") or {}
    w = snap.setdefault("weather", {})
    _apply_precip(snap, obs)
    t = _f(v.get("T1H"))
    if t is None or t <= -50 or t >= 60:
        return
    w["temp"] = t
    if (ws := _f(v.get("WSD"))) is not None and ws >= 0:
        w["wind_speed"] = ws
    if (vec := _f(v.get("VEC"))) is not None and vec >= 0:
        w["wind_dir"] = wind_dir_name(vec)
    w["source"] = f"기상청 실황 {obs['time']}"


def aws_precip(obs, prev_type=None):
    """AWS 1분 관측으로 지금 비·눈이 오는지 → 강수형태(0 없음, 1 비, 2 비/눈, 3 눈) 또는 모르면 None.
    강수감지기(RE)가 있으면 그것으로, 없으면 15분 강수량으로 판단한다.
    비/눈 구분: 초단기실황이 눈·진눈깨비라고 했으면 그대로, 아니면 기온으로 (1℃ 이하 눈, 2.5℃ 이하 비/눈)."""
    re_, rn = obs.get("re"), obs.get("rn15")
    if re_ is not None and re_ >= 0:
        wet = re_ >= 1
    elif rn is not None and rn >= 0:
        wet = rn > 0
    else:
        return None
    if not wet:
        return 0
    if prev_type in (2, 3, 6, 7):
        return {6: 2, 7: 3}.get(prev_type, prev_type)
    ta = obs.get("temp")
    if ta is not None and ta <= 1.0:
        return 3
    if ta is not None and ta <= 2.5:
        return 2
    return 1


def _apply_aws(snap, st, km, obs):
    """AWS 10분 관측으로 지금 기온·풍속·풍향을 덮는다. 값이 없는 항목은 그대로 둔다."""
    if not obs:
        return
    w = snap.setdefault("weather", {})
    changed = False
    if obs.get("temp") is not None and -50 < obs["temp"] < 60:
        w["temp"] = obs["temp"]
        changed = True
    if obs.get("wind10") is not None and obs["wind10"] >= 0:
        w["wind_speed"] = obs["wind10"]
        changed = True
        if obs.get("wd10") is not None:
            w["wind_dir"] = wind_dir_name(obs["wd10"])
    if changed:
        # '실황'이 들어가야 앱이 "… 기준"으로 보여준다
        w["source"] = f"기상청 실황(AWS {st['name']} {obs['time']}, {km:.0f}km)"
        w["aws"] = {"id": st["id"], "name": st["name"], "km": round(km, 1), "time": obs["time"]}
    pt = aws_precip(obs, w.get("precip_type"))
    if pt is not None:
        w["precip_type"] = pt
        w["precip_at"] = obs["time"]
        w["precip_src"] = f"AWS {st['name']}"


_SEA_OBS_TYPE = {"B": "해양기상부이", "C": "파고부이", "L": "등표", "F": "연안방재", "N": "조위관측소", "J": "기상1호"}


def _fresh_obs(o):
    """전국 자료가 한 단계 옛 시각일 수 있어, 고른 부이만 최신으로 다시 받아 본다 (값이 있는 것만 바꾼다)."""
    key = sea_obs.get_key()
    if not key or not o.get("id"):
        return o
    new = sea_obs.fetch_one(key, o["id"], datetime.now(KST))
    if new and new["tm"] > o["tm"]:
        merged = dict(o)
        for k in ("time", "tm", "wh", "wd", "ws", "gust"):
            merged[k] = new[k]
        return merged
    return o


def _sea_near(obs, site, field, types):
    """가장 가까운 부이의 최신 관측. 부이를 따로 받는 방법을 먼저 쓰고, 안 되면 전국 자료(obs)에서 고른다."""
    key = sea_obs.get_key()
    if key:
        try:
            got = sea_obs.nearest_fresh(key, datetime.now(KST), site["lat"], site["lon"], field, sea_obs.WAVE_MAX_KM, types)
            if got:
                return got
        except Exception:
            pass
    near = sea_obs.nearest(obs or {}, site["lat"], site["lon"], field, sea_obs.WAVE_MAX_KM, types=types, strict=True)
    return (_fresh_obs(near[0]), near[1]) if near else None


def _apply_sea_obs(snap, obs, site):
    """바다 위 실측(부이·등표)으로 바람을, 수질측정소 수온이 없으면 수온을 채운다."""
    w = snap.setdefault("weather", {})
    stamp = datetime.now(KST).isoformat(timespec="minutes")
    # 해상 바람: 가까운 해양기상부이·등표 실측을 따로 담는다 (조위관측소는 항구라 제외).
    # 육상 바람(wind_speed 등)은 AWS·초단기실황 그대로 두고, 앱이 둘을 나란히 보여 준다.
    near = _sea_near(obs, site, "ws", ("B", "L", "C"))
    if near:
        o, km = near
        w["sea_wind_speed"] = o["ws"]
        if o.get("wd") is not None and o["ws"] > 0:
            w["sea_wind_dir"] = wind_dir_name(o["wd"])
        else:
            w.pop("sea_wind_dir", None)
        if o.get("gust") is not None:
            w["sea_wind_gust"] = o["gust"]
        w["sea_wind_src"] = f"{_SEA_OBS_TYPE.get(o['tp'], '해양관측')} {o['name']} {o['time']}, {km:.0f}km"
        w["sea_wind_at"] = stamp
    # 파고 실측: 가장 가까운 부이·등표의 값 (홈 파고 칸에 쓴다)
    wave = _sea_near(obs, site, "wh", ("B", "C", "L", "F", "J"))
    if wave:
        o, km = wave
        sea = snap.setdefault("sea", {})
        sea["wave_obs"] = o["wh"]
        sea["wave_obs_src"] = f"{_SEA_OBS_TYPE.get(o['tp'], '해양관측')} {o['name']} {o['time']}, {km:.0f}km"
        sea["wave_obs_at"] = stamp


def _keep_prev_sea_obs(snap, prev, now, hours=6):
    """이번에 해양 관측을 못 받았으면 직전 스냅샷의 부이 바람·파고를 그대로 둔다 (6시간 안).
    출처 글자에 측정 시각이 들어 있어 오래된 값인지 알 수 있다."""
    def fresh(at):
        try:
            return (now - datetime.fromisoformat(at)).total_seconds() <= hours * 3600
        except (TypeError, ValueError):
            return False
    pw, w = (prev or {}).get("weather") or {}, snap.setdefault("weather", {})
    if w.get("sea_wind_speed") is None and pw.get("sea_wind_speed") is not None and fresh(pw.get("sea_wind_at")):
        for k in ("sea_wind_speed", "sea_wind_dir", "sea_wind_gust", "sea_wind_src", "sea_wind_at"):
            if pw.get(k) is not None:
                w[k] = pw[k]
    ps, sea = (prev or {}).get("sea") or {}, snap.setdefault("sea", {})
    if sea.get("wave_obs") is None and ps.get("wave_obs") is not None and fresh(ps.get("wave_obs_at")):
        for k in ("wave_obs", "wave_obs_src", "wave_obs_at"):
            if ps.get(k) is not None:
                sea[k] = ps[k]


def _apply_sea_sst(snap, obs, site):
    """수질측정소 수온이 없을 때만 부이·조위관측소 실측 수온으로 채운다 (수질 값을 읽은 뒤에 불러야 한다)."""
    q = snap.setdefault("water", {})
    wt = q.get("water_temp")
    stale = wt is None or not (-2 <= wt <= 35)      # 앱도 이 범위 밖의 값은 쓰지 않는다
    if not stale and q.get("time"):                  # 앱은 6시간 넘은 값도 실측으로 안 친다
        try:
            t = datetime.strptime(str(q["time"])[:16], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
            stale = abs((datetime.now(KST) - t).total_seconds()) > 6 * 3600
        except ValueError:
            pass
    if stale:
        near = sea_obs.nearest(obs, site["lat"], site["lon"], "tw", sea_obs.SST_MAX_KM)
        if near:
            o, km = near
            q["water_temp"] = o["tw"]
            q["time"] = f"{o['tm'][:4]}-{o['tm'][4:6]}-{o['tm'][6:8]} {o['time']}"
            q["water_temp_src"] = f"{_SEA_OBS_TYPE.get(o['tp'], '해양관측')} {o['name']} {km:.0f}km"


def _sst_age_h(q, now):
    """수질 블록의 수온 측정 시각이 몇 시간 전인지. 값이나 시각이 이상하면 None."""
    wt = q.get("water_temp")
    if wt is None or not (-2 <= wt <= 35):
        return None
    try:
        t = datetime.strptime(str(q.get("time"))[:16], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
    except ValueError:
        return None
    return abs((now - t).total_seconds()) / 3600


def _keep_prev_sst(snap, prev, now):
    """이번 수집에서 실측 수온이 없거나 더 오래됐으면, 직전 스냅샷의 실측 수온(24시간 안)을 그대로 쓴다."""
    q = snap.setdefault("water", {})
    pq = (prev or {}).get("water") or {}
    cur, old = _sst_age_h(q, now), _sst_age_h(pq, now)
    if old is None or old > 24:
        return
    if cur is None or (cur > 6 and old < cur):
        for k in ("water_temp", "time", "water_temp_src"):
            if pq.get(k) is not None:
                q[k] = pq[k]
            else:
                q.pop(k, None)


def _calibrate_sst(snap, now):
    """오늘 실측 수온과 모델 수온의 차이를 모델 2주 전체에 더해 맞춘다 (미래 실측은 없으니 차이만큼 보정).
    실측이 없거나 6시간 넘었거나 차이가 6°를 넘으면(모델이 크게 다름) 보정하지 않는다."""
    sea = snap.get("sea") or {}
    daily = sea.get("sst_daily") or {}
    q = snap.get("water") or {}
    wt, tm = q.get("water_temp"), q.get("time")
    today = now.strftime("%Y-%m-%d")
    if wt is None or not (-2 <= wt <= 35) or today not in daily:
        return
    try:
        t = datetime.strptime(str(tm)[:16], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
        if abs((now - t).total_seconds()) > 24 * 3600:
            return
    except ValueError:
        return
    off = round(wt - daily[today], 1)
    if abs(off) > 6:
        return
    sea["sst_daily"] = {d: round(v + off, 1) for d, v in daily.items()}
    sea["sst_offset"] = off


def _apply_mid(snap, mid):
    """기상청 단기예보가 닿지 않는 날은 중기해상예보 파고로 덮는다. 풍속은 없으므로 비운다."""
    daily = snap.setdefault("sea", {}).setdefault("forecast_daily", {})
    for d, e in daily.items():
        m = mid.get(d)
        if not m or e.get("source") == "기상청":
            continue
        e["wave_min"], e["wave_max"] = m["wave_min"], m["wave_max"]
        e["wind_max"] = None
        e["wind_min"] = None
        e["storm"] = _storm_level(m["wave_max"], [])
        e["source"] = "기상청 중기"


def _apply_sea_table(snap, table):
    """기상청 해상 단기예보(구역별 표)가 있는 날은 풍속·파고를 그 범위로 덮는다. 사용자가 확인한 구역일 때만 쓴다."""
    daily = snap.setdefault("sea", {}).setdefault("forecast_daily", {})
    for d, e in daily.items():
        t = table.get(d)
        if not t or (t.get("wave_max") is None and t.get("wind_max") is None):
            continue
        for k in ("wind_min", "wind_max", "wave_min", "wave_max"):
            if t.get(k) is not None:
                e[k] = t[k]
        wm = t.get("wind_max")
        if t.get("mid"):   # 중기는 풍속이 없다 → 다른 출처의 풍속을 남겨 두지 않고 비운다
            e["wind_min"] = e["wind_max"] = None
        e["storm"] = _storm_level(e.get("wave_max"), [wm, wm] if wm is not None else [])
        e["source"] = "기상청 중기" if t.get("mid") else "기상청 해상예보"
        # 오전·오후로 나뉜 날만 따로 담는다. 안 나뉜 날은 앱이 '종일'로 보여 준다.
        for part in ("am", "pm"):
            p = t.get(part)
            if p:
                (wl, wh), (vl, vh) = (p.get("wind") or (None, None)), (p.get("wave") or (None, None))
                e[part] = {"wave_min": vl, "wave_max": vh, "wind_min": wl, "wind_max": wh}
            else:
                e.pop(part, None)
    _apply_sea_table_today(snap, table)


def _apply_sea_table_today(snap, table):
    """'오늘 바람·파고' 칸(06~18시)도 구역별 해상예보로 맞춘다: 06·09·12시는 오전, 15·18시는 오후 값(범위의 큰 쪽).
    오전·오후 중 하나만 있으면 그 값을 쓴다. 표에 오늘이 없으면 기존 값(격자 예보)을 그대로 둔다."""
    today = snap["updated_at"][:10]
    t = table.get(today) or {}
    am, pm = t.get("am"), t.get("pm")
    if not (am or pm):
        return
    w = snap.setdefault("weather", {})
    hourly = w.get("hourly_today") or []
    for h in hourly:
        part = (am if h["time"][:2] in ("06", "09", "12") else pm) or am or pm
        if part.get("wind"):
            h["wind_speed"] = part["wind"][1]
    sea = snap.setdefault("sea", {})
    wave = sea.get("wave_today") or {}
    for k in list(wave):
        part = (am if k[:2] in ("06", "09", "12") else pm) or am or pm
        if part.get("wave"):
            wave[k] = part["wave"][1]
    # 홈 '파고'는 지금 시간대(낮 12시 전이면 오전, 이후는 오후) 해상예보 값의 큰 쪽
    cur = (am if int(snap["updated_at"][11:13]) < 12 else pm) or am or pm
    if cur.get("wave"):
        sea["wave_now"] = cur["wave"][1]
        sea["wave_now_min"] = cur["wave"][0]
    if hourly or wave:
        w["hourly_source"] = sea["wave_source"] = "기상청 해상예보"


def _drop_open_meteo(snap):
    """화면에 보이는 값에서 Open-Meteo를 뺀다. 기상청(관측·예보)이 안 준 칸은 비워 둔다.
    병 위험 계산에 쓰는 수온 예측(sst_daily)과 지난 3일 비(rain_3d)는 그대로 둔다."""
    w = snap.get("weather") or {}
    if str(w.get("source") or "") == "Open-Meteo":
        for k in ("temp", "wind_speed", "wind_dir"):
            w[k] = None
        w["hourly_today"] = []
        w["source"] = ""
    sea = snap.get("sea") or {}
    if not str(sea.get("wave_source") or "").startswith("기상청"):
        sea["wave_today"] = {}
    sea.pop("source", None)
    daily = sea.get("forecast_daily") or {}
    sea["forecast_daily"] = {d: e for d, e in daily.items() if str((e or {}).get("source") or "").startswith("기상청")}


def build_snapshot(site_id, site=None, prev=None):
    """site를 주면 그 정보로(앱에서 추가한 양식장), 없으면 config.SITES에서 찾는다."""
    site = site or SITES[site_id]
    now = datetime.now(KST)
    snap = {"site": site_id, "name": site["name"],
            "stations": {"tide": _station(site, "tide_station", TIDE_STATIONS, site.get("tide_station_name", "")),
                         "water": _station(site, "wq_sensor_station", WQ_STATIONS, site.get("wq_station_name", ""))},
            "warning_zone": _warning_zone(site),
            "season": {"gim": now.month >= 10 or now.month <= 4},   # 김 양식철 (10~4월)
            "updated_at": now.isoformat(timespec="minutes"),
            "weather": {}, "sea": {}, "warnings": None, "water": {}, "risks": [], "errors": []}

    wind_h = wave_h = None
    # 1) 날씨 (Open-Meteo, 키 없음)
    try:
        w = fetchers.open_meteo_weather(site["lat"], site["lon"])
        h = w["hourly"]
        wind_h = {"time": h["time"], "ws": h["wind_speed_10m"], "_key": "ws"}
        idx = max(i for i, t in enumerate(h["time"]) if t <= now.strftime("%Y-%m-%dT%H:00"))
        today = now.strftime("%Y-%m-%d")
        daily = dict(zip(w["daily"]["time"], w["daily"]["precipitation_sum"]))
        past3 = [d for d in sorted(daily) if d <= today][-3:]
        snap["weather"] = {
            "temp": h["temperature_2m"][idx],
            "wind_speed": h["wind_speed_10m"][idx],
            "wind_dir": wind_dir_name(h["wind_direction_10m"][idx]),
            "rain_3d": round(sum(daily[d] or 0 for d in past3), 1),
            "hourly_today": [
                {"time": t[11:16], "wind_speed": ws}
                for t, ws in zip(h["time"], h["wind_speed_10m"])
                if t.startswith(today) and t[11:13] in ("06", "09", "12", "15", "18")
            ],
            "source": "Open-Meteo",
        }
    except Exception as e:
        snap["errors"].append(f"날씨: {e}")

    # 2) 바다 (Open-Meteo marine, 키 없음): 파고 + 수온 예측
    try:
        m = fetchers.open_meteo_marine(site["lat"], site["lon"])
        h = m["hourly"]
        sst = _daily_mean(h["time"], h["sea_surface_temperature"])
        wave_h = {"time": h["time"], "wv": h["wave_height"], "_key": "wv"}
        wave = {t[11:16]: v for t, v in zip(h["time"], h["wave_height"]) if t.startswith(now.strftime("%Y-%m-%d"))}
        snap["sea"] = {
            "sst_daily": sst,                         # 날짜 → 일평균 수온 (모델)
            "wave_today": {k: wave.get(k) for k in ("06:00", "09:00", "12:00", "15:00", "18:00")},
            "source": "Open-Meteo marine (모델 예측)",
        }
    except Exception as e:
        snap["errors"].append(f"바다: {e}")
    try:
        snap.setdefault("sea", {})["forecast_daily"] = _forecast_daily(wind_h, wave_h, now.date())
    except Exception as e:
        snap["errors"].append(f"5일 풍랑 예상: {e}")

    # 3) 기상청 (키가 있을 때만)
    DATA_GO_KR_KEY = get_key()
    if DATA_GO_KR_KEY:
        try:
            pk = ((prev or {}).get("weather") or {}).get("kma") or {}
            kma = fetchers.kma_short_forecast(DATA_GO_KR_KEY, site["lat"], site["lon"], pk.get("grid"))
            _apply_kma(snap, kma, now, skip_temp=bool(aws.get_key()))   # 바람·파고는 기상청, 기온은 AWS 실측(없으면 Open-Meteo)
            snap["weather"]["kma"] = {"grid": kma.get("grid"), "base_grid": kma.get("base_grid"), "base": kma.get("base")}  # 원본은 크기 때문에 저장 안 함
        except Exception as e:
            snap["errors"].append(f"기상청 단기예보: {e}")
        # 10분 단위 AWS 관측(API허브): 있으면 기온·풍속을 이 값으로 쓴다. 1시간 단위 초단기실황은
        # AWS 키가 없을 때만 쓴다 (AWS가 잠깐 안 될 때도 1시간 값으로 되돌아가지 않는다).
        if aws.get_key():
            # 가장 가까운 AWS 한 곳만 쓴다. 값이 안 오면 다른 곳이나 Open-Meteo로 바꾸지 않고
            # 그 지점의 직전 값을 그대로 둔다 (시각은 옛 시각 그대로 보인다).
            # AWS는 여기서 받지 않는다: 따로 도는 aws_once.py(2~3분마다)가 받아서 weather 에 덮어쓴다.
            # 전체 수집은 AWS를 기다리지 않고, 직전 AWS 값(같은 지점)을 그대로 이어 받는다.
            near_aws = aws.nearest(site["lat"], site["lon"])
            pw = (prev or {}).get("weather") or {}
            at = pw.get("aws") or {}
            w = snap.setdefault("weather", {})
            if at.get("id") and pw.get("temp") is not None:
                # 직전 AWS 값은 항상 그대로 둔다 (기온이 "-"로 비지 않게). 가장 가까운 지점의 새 값은
                # aws_once.py가 오는 대로 덮어쓴다.
                for k in ("temp", "wind_speed", "wind_dir", "source", "aws"):
                    if pw.get(k) is not None:
                        w[k] = pw[k]
            else:                                    # 받아 둔 AWS 값이 한 번도 없으면 예보로 채우지 않고 비워 둔다
                w["temp"] = None
                w["source"] = ""
            # 비·눈 여부는 AWS 값에 없어 초단기실황(1시간 단위)에서 받는다
            try:
                _apply_precip(snap, fetchers.kma_ultra_now(DATA_GO_KR_KEY, site["lat"], site["lon"], now))
            except Exception as e:
                snap["errors"].append(f"기상청 초단기실황(강수): {e}")
            # AWS(2분마다)가 판단한 비·눈 여부가 있으면 그것이 더 최신이라 그대로 둔다.
            # 초단기실황은 비·눈 종류를 정할 때만 참고한다(눈·진눈깨비면 AWS 쪽 종류를 바꾼다).
            if str(pw.get("precip_src", "")).startswith("AWS") and pw.get("precip_type") is not None:
                kma_t = w.get("precip_type")
                pt = pw["precip_type"]
                if pt and kma_t in (2, 3, 6, 7):
                    pt = {6: 2, 7: 3}.get(kma_t, kma_t)
                w["precip_type"] = pt
                w["precip_at"] = pw.get("precip_at")
                w["precip_src"] = pw["precip_src"]
        else:
            try:
                _apply_obs(snap, fetchers.kma_ultra_now(DATA_GO_KR_KEY, site["lat"], site["lon"], now))
            except Exception as e:
                snap["errors"].append(f"기상청 초단기실황: {e}")
        # 바다 위 실측(해양기상부이·등표·조위관측소): 바다 바람과 수온
        if sea_obs.get_key():
            try:
                try:
                    all_obs = sea_obs.fetch_all(sea_obs.get_key(), now)
                except Exception:
                    all_obs = {}        # 전국 요청이 안 돼도 가까운 부이는 따로 받는다
                _apply_sea_obs(snap, all_obs, site)
            except Exception as e:
                snap["errors"].append(f"기상청 해양 관측: {e}")
        _keep_prev_sea_obs(snap, prev, now)
        if site.get("mid_sea_reg"):
            try:
                _apply_mid(snap, fetchers.kma_mid_sea(DATA_GO_KR_KEY, site["mid_sea_reg"], now))
            except Exception as e:
                snap["errors"].append(f"기상청 중기해상예보: {e}")
        if site.get("warning_zone_name"):
            try:
                tbl = sea_table.fetch_zone(site["warning_zone_name"], now.date())
                if tbl:
                    _apply_sea_table(snap, tbl)
            except Exception as e:
                snap["errors"].append(f"기상청 해상예보: {e}")
        # 시간대별 바람(앱에서 안 쓰는 칸)은 해상예보로 맞추지 못했으면 육지 격자 값을 남기지 않는다.
        # 오늘 파고(wave_today)는 홈 파고에 쓰이므로 지우지 않는다.
        if snap.get("weather", {}).get("hourly_source") != "기상청 해상예보":
            snap.get("weather", {}).pop("hourly_today", None)
        try:
            snap["warnings"] = fetchers.kma_warning_status(
                DATA_GO_KR_KEY, fetchers.site_warning_keywords(site))
        except Exception as e:
            snap["errors"].append(f"기상특보: {e}")
        # 물때는 하루치 예보라, 오늘 이미 받아 둔 값이 있으면 다시 요청하지 않는다
        prev_tide = ((prev or {}).get("sea") or {}).get("tide_today") or []
        today = now.strftime("%Y-%m-%d")
        same_day = prev_tide and all(str(t.get("time", "")).startswith(today) for t in prev_tide) \
            and (prev or {}).get("tide_station") == site.get("tide_station")
        try:
            if same_day:
                snap["sea"]["tide_today"] = prev_tide
            elif site.get("tide_station"):
                snap["sea"]["tide_today"] = fetchers.tide_forecast(DATA_GO_KR_KEY, site["tide_station"])
        except Exception as e:
            snap["errors"].append(f"조석예보: {e}")
        snap["tide_station"] = site.get("tide_station", "")
        # 7일 물때: 이미 받아 둔 날은 다시 받지 않고, 비어 있는 날만 채운다 (보통 하루 1번 호출)
        if site.get("tide_station"):
            old = (((prev or {}).get("sea") or {}).get("tide_week") or {}) \
                if (prev or {}).get("tide_station") == site.get("tide_station") else {}
            week = {d: rows for d, rows in old.items() if d >= today and rows}
            if snap["sea"].get("tide_today"):
                week[today] = snap["sea"]["tide_today"]
            for i in range(7):
                d = (now.date() + timedelta(days=i)).strftime("%Y-%m-%d")
                if d in week:
                    continue
                try:
                    week[d] = fetchers.tide_forecast(DATA_GO_KR_KEY, site["tide_station"], d.replace("-", ""))
                except Exception as e:
                    snap["errors"].append(f"7일 물때({d}): {e}")
                    break
            snap.setdefault("sea", {})["tide_week"] = dict(sorted(week.items()))
        try:
            if site.get("wq_sensor_station"):
                rows = fetchers.water_quality_sensor(DATA_GO_KR_KEY, site["wq_sensor_station"])
                if rows:
                    snap["water"] = rows[-1]          # 가장 최근 측정값
                    # 측정 못 한 항목은 -99 같은 값으로 오므로 비운다 (앱에 -99로 보이지 않게)
                    snap["water"] = {k: (None if isinstance(v, (int, float)) and v <= -90 else v)
                                     for k, v in snap["water"].items()}
            else:
                snap["water"] = {"note": "연결된 수질자동측정소가 없어요"}
        except Exception as e:
            snap["errors"].append(f"수질 센서자료: {e}")
        # 가까운 연안 관측 수온(지점이 정해진 양식장만): 있으면 가장 먼저 쓴다
        code, km = site.get("sst_badatime"), None
        if not code:
            nb = badatime.nearest(site["lat"], site["lon"])
            if nb:
                code, km = nb[0]["code"], nb[1]
        if code:
            try:
                b = badatime.fetch(code)
                q = snap.setdefault("water", {})
                q["water_temp"], q["time"] = b["temp"], b["time"]
                q["water_temp_src"] = f"{b['org']} {b['name']}".strip() + (f" {km:.0f}km" if km else "")
            except Exception as e:
                snap["errors"].append(f"연안 수온: {e}")
        # 수질측정소 수온이 비었으면 바다 실측(부이·조위관측소) 수온으로 채운다
        if sea_obs.get_key():
            try:
                _apply_sea_sst(snap, sea_obs.fetch_all(sea_obs.get_key(), now), site)
            except Exception as e:
                snap["errors"].append(f"해양 수온: {e}")
        _keep_prev_sst(snap, prev, now)  # 이번에 못 받았으면 직전 실측을 그대로 둔다 (예측값으로 되돌리지 않는다)
        _calibrate_sst(snap, now)       # 실측과 모델의 차이만큼 2주 수온을 맞춘다 (붉은갯병 판단도 이 값)
        # 조류(유향·유속): 가장 가까운 예보지점. 하루치라 오늘 받아 둔 값이 있으면 다시 받지 않는다
        try:
            near = current.nearest(site["lat"], site["lon"])
            if near:
                st, km = near
                info = {"code": st["code"], "name": st["name"], "km": round(km, 1)}
                today_s = now.strftime("%Y-%m-%d")
                old = ((prev or {}).get("sea") or {}).get("current_today") or []
                old_st = ((prev or {}).get("sea") or {}).get("current_station") or {}
                if old and old_st.get("code") == st["code"] and all(str(r.get("time", "")).startswith(today_s) for r in old):
                    rows = old
                else:
                    rows = current.fetch_today(DATA_GO_KR_KEY, st["code"], now.strftime("%Y%m%d"))
                if rows:
                    snap.setdefault("sea", {})["current_today"] = rows
                    snap["sea"]["current_station"] = info
        except Exception as e:
            snap["errors"].append(f"조류예보: {e}")
    else:
        snap["errors"].append("공공데이터포털 키 없음: 기상청·조석·수질은 건너뜀")

    # 물때 이름(9물·조금): 음력 날짜로 계산하므로 API 키가 없어도 채운다
    try:
        snap.setdefault("sea", {})["mulddae_week"] = mulddae.mulddae_week(now.date())
    except Exception as e:
        snap["errors"].append(f"물때 이름: {e}")

    # 오류 글에 요청 주소가 들어 있으면 인증키가 섞이므로 가린다 (스냅샷은 누구나 읽을 수 있다)
    snap["errors"] = [re.sub(r"(?i)(servicekey|authkey|apikey)=[^&\s\"']+", r"\1=***", str(e)) for e in snap["errors"]]

    _drop_open_meteo(snap)
    snap["risks"] = judge_risks(snap)
    return snap


def judge_risks(snap):
    """앱의 '주의할 점'에 쓸 위험 판단. 기준은 config.RULES."""
    risks = []
    sst = snap.get("sea", {}).get("sst_daily", {})
    today = snap["updated_at"][:10]
    past = [v for d, v in sorted(sst.items()) if d <= today]
    streak = 0
    for v in reversed(past):
        if v >= RULES["red_rot_temp"]:
            streak += 1
        else:
            break
    rain = snap.get("weather", {}).get("rain_3d", 0) or 0
    reasons = []
    if streak >= RULES["red_rot_temp_days"]:
        reasons.append(f"수온 {RULES['red_rot_temp']:g}° 이상 {streak}일째")
    if rain >= RULES["red_rot_rain_3d"]:
        reasons.append(f"최근 3일 비 {rain:g}mm")
    sal = snap.get("water", {}).get("salinity")
    if sal is not None and sal < RULES["red_rot_salinity"]:
        reasons.append(f"염분 {sal:g}")
    if reasons:
        level = "높음" if len(reasons) >= 2 else "주의"
        risks.append({"type": "붉은갯병", "level": level, "reasons": reasons,
                      "action": "활성처리제로 처리하기"})

    no3 = snap.get("water", {}).get("no3_n")
    if no3 is not None and no3 < RULES["yellowing_no3"]:
        risks.append({"type": "황백화", "level": "주의", "reasons": [f"질산질소 {no3:g}mg/L"],
                      "action": "수산기술센터 상담"})

    ws = snap.get("weather", {}).get("wind_speed")
    if ws is not None and ws >= RULES["wind_caution"]:
        risks.append({"type": "출항", "level": "주의", "reasons": [f"풍속 {ws:g}m/s"], "action": "출항 자제"})
    return risks
