"""여러 API 결과를 모아 앱 화면에 바로 쓸 '스냅샷' 하나로 만든다.

API 하나가 실패해도 나머지는 계속 채우고, 실패한 항목은 errors에 남긴다.
"""
from collections import defaultdict
from datetime import datetime

from . import fetchers
from .config import RULES, SITES, get_key
from .fetchers import KST

DIRS = ["북", "북동", "동", "남동", "남", "남서", "서", "북서"]


def wind_dir_name(deg):
    return DIRS[int((deg % 360) / 45 + 0.5) % 8] + "풍"


def _daily_mean(times, values):
    g = defaultdict(list)
    for t, v in zip(times, values):
        if v is not None:
            g[t[:10]].append(v)
    return {d: round(sum(v) / len(v), 1) for d, v in sorted(g.items())}


def build_snapshot(site_id, site=None, prev=None):
    """site를 주면 그 정보로(앱에서 추가한 양식장), 없으면 config.SITES에서 찾는다."""
    site = site or SITES[site_id]
    now = datetime.now(KST)
    snap = {"site": site_id, "name": site["name"],
            "stations": {"tide": site.get("tide_station_name", ""), "water": site.get("wq_station_name", "")}, "updated_at": now.isoformat(timespec="minutes"),
            "weather": {}, "sea": {}, "warnings": None, "water": {}, "risks": [], "errors": []}

    # 1) 날씨 (Open-Meteo, 키 없음)
    try:
        w = fetchers.open_meteo_weather(site["lat"], site["lon"])
        h = w["hourly"]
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
        wave = {t[11:16]: v for t, v in zip(h["time"], h["wave_height"]) if t.startswith(now.strftime("%Y-%m-%d"))}
        snap["sea"] = {
            "sst_daily": sst,                         # 날짜 → 일평균 수온 (모델)
            "wave_today": {k: wave.get(k) for k in ("06:00", "09:00", "12:00", "15:00", "18:00")},
            "source": "Open-Meteo marine (모델 예측)",
        }
    except Exception as e:
        snap["errors"].append(f"바다: {e}")

    # 3) 기상청 (키가 있을 때만)
    DATA_GO_KR_KEY = get_key()
    if DATA_GO_KR_KEY:
        try:
            kma = fetchers.kma_short_forecast(DATA_GO_KR_KEY, site["lat"], site["lon"])
            snap["weather"]["kma"] = kma          # 기상청 값이 있으면 앱은 이걸 우선 사용
        except Exception as e:
            snap["errors"].append(f"기상청 단기예보: {e}")
        try:
            kw = site.get("warning_keywords") or fetchers.WARNING_AREA_KEYWORDS
            snap["warnings"] = fetchers.kma_warning_status(DATA_GO_KR_KEY, tuple(kw))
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
        try:
            if site.get("wq_sensor_station"):
                rows = fetchers.water_quality_sensor(DATA_GO_KR_KEY, site["wq_sensor_station"])
                if rows:
                    snap["water"] = rows[-1]          # 가장 최근 측정값
            else:
                snap["water"] = {"note": "연결된 수질자동측정소가 없어요"}
        except Exception as e:
            snap["errors"].append(f"수질 센서자료: {e}")
    else:
        snap["errors"].append("공공데이터포털 키 없음: 기상청·조석·수질은 건너뜀")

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
