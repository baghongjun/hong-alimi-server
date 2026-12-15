"""외부 API에서 데이터를 받아오는 함수들.

- Open-Meteo: 키 없이 바로 동작 (날씨, 바다 예측)
- 기상청 단기예보·기상특보: 공공데이터포털 키 필요
- 조석예보·수질자동측정망: 키 필요 + 활용신청 후 명세서에서 주소·항목 이름 확인 필요
"""
import math
from datetime import datetime, timedelta, timezone

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# 순간적인 연결 끊김에 대비해 3번까지 다시 시도
_session = requests.Session()
_session.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=1,
                                                       status_forcelist=[500, 502, 503, 504])))

KST = timezone(timedelta(hours=9))
TIMEOUT = 20


# ---------------------------------------------------------------- Open-Meteo (키 없음)

def open_meteo_weather(lat, lon, past_days=3, forecast_days=10):
    """시간별 기온·풍속(m/s)·풍향·강수, 일별 강수 합계."""
    r = _session.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": lat, "longitude": lon,
            "hourly": "temperature_2m,wind_speed_10m,wind_direction_10m,precipitation",
            "daily": "precipitation_sum,temperature_2m_min,temperature_2m_max",
            "wind_speed_unit": "ms",
            "past_days": past_days, "forecast_days": forecast_days,
            "timezone": "Asia/Seoul",
        },
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    return r.json()


def open_meteo_marine(lat, lon, past_days=7, forecast_days=10):
    """시간별 파고(m)·바다 표층 수온(모델 예측)."""
    r = _session.get(
        "https://marine-api.open-meteo.com/v1/marine",
        params={
            "latitude": lat, "longitude": lon,
            "hourly": "wave_height,sea_surface_temperature",
            "past_days": past_days, "forecast_days": forecast_days,
            "timezone": "Asia/Seoul",
        },
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------------- 기상청 (키 필요)

def latlon_to_kma_grid(lat, lon):
    """위경도 → 기상청 동네예보 격자(nx, ny). 기상청 공식 변환식."""
    RE, GRID, SLAT1, SLAT2, OLON, OLAT, XO, YO = 6371.00877, 5.0, 30.0, 60.0, 126.0, 38.0, 43, 136
    DEGRAD = math.pi / 180.0
    re = RE / GRID
    slat1, slat2, olon, olat = SLAT1 * DEGRAD, SLAT2 * DEGRAD, OLON * DEGRAD, OLAT * DEGRAD
    sn = math.log(math.cos(slat1) / math.cos(slat2)) / math.log(
        math.tan(math.pi * 0.25 + slat2 * 0.5) / math.tan(math.pi * 0.25 + slat1 * 0.5))
    sf = math.pow(math.tan(math.pi * 0.25 + slat1 * 0.5), sn) * math.cos(slat1) / sn
    ro = re * sf / math.pow(math.tan(math.pi * 0.25 + olat * 0.5), sn)
    ra = re * sf / math.pow(math.tan(math.pi * 0.25 + lat * DEGRAD * 0.5), sn)
    theta = lon * DEGRAD - olon
    theta = (theta + math.pi) % (2 * math.pi) - math.pi
    theta *= sn
    nx = int(math.floor(ra * math.sin(theta) + XO + 0.5))
    ny = int(math.floor(ro - ra * math.cos(theta) + YO + 0.5))
    return nx, ny


def _kma_base_time(now=None):
    """단기예보 발표시각(02,05,08,11,14,17,20,23시) 중 가장 최근 것. 발표 후 약 10분 뒤 제공."""
    now = (now or datetime.now(KST)) - timedelta(minutes=15)
    hours = [2, 5, 8, 11, 14, 17, 20, 23]
    cand = [h for h in hours if h <= now.hour]
    if not cand:
        now -= timedelta(days=1)
        h = 23
    else:
        h = cand[-1]
    return now.strftime("%Y%m%d"), f"{h:02d}00"


def _kma_short_rows(service_key, nx, ny):
    base_date, base_time = _kma_base_time()
    r = _session.get(
        "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst",
        params={
            "serviceKey": service_key, "pageNo": 1, "numOfRows": 1000, "dataType": "JSON",
            "base_date": base_date, "base_time": base_time, "nx": nx, "ny": ny,
        },
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    body = r.json()["response"]
    if body["header"]["resultCode"] != "00":
        raise RuntimeError(f"기상청 단기예보 오류: {body['header']}")
    rows = {}
    for it in body["body"]["items"]["item"]:
        key = it["fcstDate"] + it["fcstTime"]
        rows.setdefault(key, {})[it["category"]] = it["fcstValue"]
    return rows, base_date + base_time


def _has_wave(rows):
    return any(v.get("WAV") not in (None, "") for v in rows.values())


# 좌표 격자에서 가까운 순서로 둘러볼 칸 (한 칸 ≈ 5km, 최대 6칸 ≈ 30km)
_NEAR_CELLS = sorted(((dx, dy) for dx in range(-6, 7) for dy in range(-6, 7)
                      if (dx, dy) != (0, 0) and dx * dx + dy * dy <= 36),
                     key=lambda t: (t[0] ** 2 + t[1] ** 2, t))


def kma_short_forecast(service_key, lat, lon, sea_hint=None, max_tries=8):
    """기상청 단기예보: TMP(기온), WSD(풍속), VEC(풍향), PCP(강수), WAV(파고, 바다 격자만).
    좌표의 격자에 파고가 없으면(육지 쪽 격자) 가장 가까운 파고 있는 격자를 찾아 그 격자의 바람·파고를 쓴다.
    sea_hint: 지난번에 찾은 격자 [nx, ny] (있으면 그곳부터 본다)."""
    nx, ny = latlon_to_kma_grid(lat, lon)
    rows, base = _kma_short_rows(service_key, nx, ny)
    used = [nx, ny]
    if not _has_wave(rows):
        cands = []
        if sea_hint and list(sea_hint) != [nx, ny]:
            cands.append(tuple(sea_hint))
        cands += [(nx + dx, ny + dy) for dx, dy in _NEAR_CELLS if (nx + dx, ny + dy) != tuple(sea_hint or ())]
        for cx, cy in cands[:max_tries]:
            try:
                r2, _ = _kma_short_rows(service_key, cx, cy)
            except Exception:
                continue
            if _has_wave(r2):
                rows, used = r2, [cx, cy]
                break
    return {"grid": used, "base_grid": [nx, ny], "base": base, "by_time": rows}


def kma_ultra_now(service_key, lat, lon, now):
    """기상청 초단기실황: 관측 기온(T1H, 소수점 1자리)·풍속(WSD)·풍향(VEC). 매시 정각 기준이고 40분쯤 지나야 나온다."""
    nx, ny = latlon_to_kma_grid(lat, lon)
    base = now.replace(minute=0, second=0, microsecond=0)
    if now.minute < 45:
        base -= timedelta(hours=1)
    r = _session.get(
        "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst",
        params={
            "serviceKey": service_key, "pageNo": 1, "numOfRows": 20, "dataType": "JSON",
            "base_date": base.strftime("%Y%m%d"), "base_time": base.strftime("%H00"), "nx": nx, "ny": ny,
        },
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    body = r.json()["response"]
    if body["header"]["resultCode"] != "00":
        raise RuntimeError(f"기상청 초단기실황 오류: {body['header']}")
    vals = {it["category"]: it["obsrValue"] for it in body["body"]["items"]["item"]}
    return {"time": base.strftime("%H:00"), "values": vals}


def kma_warnings(service_key, stn_id):
    """기상청 기상특보 목록. 응답 항목 이름은 활용신청 후 명세서로 한 번 확인할 것."""
    today = datetime.now(KST)
    r = _session.get(
        "https://apis.data.go.kr/1360000/WthrWrnInfoService/getWthrWrnList",
        params={
            "serviceKey": service_key, "pageNo": 1, "numOfRows": 50, "dataType": "JSON",
            "stnId": stn_id,
            "fromTmFc": (today - timedelta(days=2)).strftime("%Y%m%d"),
            "toTmFc": today.strftime("%Y%m%d"),
        },
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    body = r.json()["response"]
    code = body["header"]["resultCode"]
    if code == "03":   # 데이터 없음 = 특보 없음
        return []
    if code != "00":
        raise RuntimeError(f"기상특보 오류: {body['header']}")
    return body["body"]["items"]["item"]


def kma_mid_sea(service_key, reg_id, now):
    """기상청 중기해상예보: 4~10일 뒤 파고 범위(m). 풍속은 제공되지 않는다.
    2026-11-26 이후 하루 1회(18시) 발표이고 최근 24시간 자료만 준다 → 가장 최근 18시 발표를 쓴다.
    반환: {"YYYY-MM-DD": {"wave_min": x, "wave_max": y}} (오전·오후가 있으면 하루 범위로 합친다)"""
    base = now.replace(hour=18, minute=0, second=0, microsecond=0)
    if now < base:
        base -= timedelta(days=1)
    r = _session.get(
        "https://apis.data.go.kr/1360000/MidFcstInfoService/getMidSeaFcst",
        params={"serviceKey": service_key, "pageNo": 1, "numOfRows": 10, "dataType": "JSON",
                "regId": reg_id, "tmFc": base.strftime("%Y%m%d1800")},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    body = r.json()["response"]
    if body["header"]["resultCode"] != "00":
        raise RuntimeError(f"중기해상예보 오류: {body['header']}")
    items = body["body"]["items"]["item"]
    it = items[0] if isinstance(items, list) else items

    def num(k):
        try:
            return float(it[k])
        except (KeyError, TypeError, ValueError):
            return None

    out = {}
    for n in range(4, 11):
        lows = [num(f"wh{n}A{s}") for s in ("Am", "Pm")] if n <= 7 else [num(f"wh{n}A")]
        highs = [num(f"wh{n}B{s}") for s in ("Am", "Pm")] if n <= 7 else [num(f"wh{n}B")]
        lows = [x for x in lows if x is not None]
        highs = [x for x in highs if x is not None]
        if not highs:
            continue
        day = (base + timedelta(days=n)).strftime("%Y-%m-%d")
        out[day] = {"wave_min": min(lows) if lows else None, "wave_max": max(highs)}
    return out


# 신안 양식장에 해당하는 특보 구역 이름 (육상: 신안 / 바다: 전남중부서해앞바다·서해남부)
WARNING_AREA_KEYWORDS = ("신안", "전남중부서해앞바다", "서해남부")


def site_warning_keywords(site):
    """이 양식장에 걸리는 특보를 고를 때 쓸 구역 글자.
    구역이 확정돼 있으면 그 구역 이름만 쓴다. ('서해남부'처럼 넓은 글자를 같이 쓰면
    서해남부북쪽바깥먼바다 같은 먼바다 특보까지 잘못 걸린다.)"""
    site = site or {}
    if site.get("warning_zone_name"):
        return (site["warning_zone_name"],)
    return tuple(site.get("warning_keywords") or WARNING_AREA_KEYWORDS)


_PWN_CACHE = {}


_PWN_PAGE = "https://www.weather.go.kr/weather/special/special_day_05.jsp"


def _pwn_page_text(raw):
    """날씨누리 '기상특보 현황' 글 → 특보 현황 항목 [{"t6": 발효, "t7": 예비, "tmFc": 발표시각}], 읽을 수 없으면 None."""
    import re, html as _h
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", raw, flags=re.S)
    t = _h.unescape(re.sub(r"<[^>]+>", "\n", t))
    t = re.sub(r"[ \t]+", " ", t)
    a = t.find("기상특보 현황 :")
    b = t.find("예비 기상특보 현황")
    if a < 0 or b < 0 or b < a:
        return None
    head, prelim = t[a:b], t[b:]

    def lines(block):
        end = block.find("<참고사항>")
        block = block[:end] if end >= 0 else block
        return "\n".join(ln.strip() for ln in block.splitlines() if re.match(r"\s*o\s", ln) and ":" in ln)

    m = re.search(r"(\d{4})년 (\d+)월 (\d+)일 (\d+)시 (\d+)분 발표", head)
    tm = f"{int(m[1]):04d}{int(m[2]):02d}{int(m[3]):02d}{int(m[4]):02d}{int(m[5]):02d}" if m else ""
    return [{"t6": lines(head), "t7": lines(prelim), "tmFc": tm}]


def _pwn_from_page():
    r = _session.get(_PWN_PAGE, headers={"User-Agent": "Mozilla/5.0"}, timeout=TIMEOUT)
    r.raise_for_status()
    return _pwn_page_text(r.content.decode("euc-kr", errors="ignore"))


def _pwn_items(service_key):
    """특보 현황 원문(발효 t6, 예비 t7, 발표시각 tmFc). 한 번 실행에 한 번만 부른다.
    기상청 날씨누리 '기상특보 현황' 화면을 먼저 보고, 읽지 못하면 공공데이터포털 API를 쓴다."""
    if service_key in _PWN_CACHE:
        return _PWN_CACHE[service_key]
    try:
        items = _pwn_from_page()
        if items is not None:
            _PWN_CACHE[service_key] = items
            return items
    except Exception:
        pass
    r = _session.get(
        "https://apis.data.go.kr/1360000/WthrWrnInfoService/getPwnStatus",
        params={"serviceKey": service_key, "pageNo": 1, "numOfRows": 10, "dataType": "JSON"},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    body = r.json()["response"]
    code = body["header"]["resultCode"]
    if code == "03":
        items = []
    elif code != "00":
        raise RuntimeError(f"특보현황 오류: {body['header']}")
    else:
        items = body["body"]["items"]["item"]
        if isinstance(items, dict):
            items = [items]
    _PWN_CACHE[service_key] = items
    return items


def _issued(tm):
    t = str(tm or "")
    return f"{t[4:6]}월 {t[6:8]}일 {t[8:10]}:{t[10:12]}" if len(t) >= 12 else ""


def _split_warnings(text):
    """'o 풍랑주의보 : 전남중부서해앞바다, ...' → [(이름, 구역글)]"""
    import re
    out = []
    for chunk in re.split(r"(?:^|\n|\r)\s*o\s+", text or ""):
        chunk = chunk.strip()
        if ":" not in chunk:
            continue
        name, areas = chunk.split(":", 1)
        name = name.strip()
        if "주의보" in name or "경보" in name:
            out.append((name, " ".join(areas.split())))
    return out


def _priority(w):
    # 예비특보는 뒤로, 그 안에서 풍랑 먼저, 경보가 주의보보다 먼저
    return (w["preliminary"], 0 if w["kind"] == "풍랑" else 1, 0 if w["level"] == "경보" else 1, w["name"])


_WIDE = {"12A20000": "서해중부전해상", "12A30000": "서해남부전해상", "12B10000": "남해서부전해상",
         "12B20000": "남해동부전해상", "12C10000": "동해남부전해상", "12C20000": "동해중부전해상",
         "12C30000": "동해북부전해상"}


# 기상청은 한 바다에 특보가 모두 걸리면 '동해남부전해상·동해중부전해상·동해북부전해상' 대신 '동해전해상'처럼 합쳐 적는다.
_WIDE_MERGED = {"서해중부전해상": "서해전해상", "서해남부전해상": "서해전해상",
                "남해서부전해상": "남해전해상", "남해동부전해상": "남해전해상",
                "동해남부전해상": "동해전해상", "동해중부전해상": "동해전해상", "동해북부전해상": "동해전해상"}


def _with_wide(keywords):
    """특보 글에는 구역이 '동해중부전해상'(그 바다 전체)처럼 적히기도 한다. 이 양식장 구역이 속한 바다의 '전해상'도 같이 본다."""
    from .sea_zones import SEA_ZONES
    out = list(keywords)
    for k in keywords:
        wide = _WIDE.get(SEA_ZONES.get(k))
        for w in (wide, _WIDE_MERGED.get(wide)):
            if w and w not in out:
                out.append(w)
    return out


def kma_warning_status(service_key, keywords=WARNING_AREA_KEYWORDS):
    """기상청 '특보 현황'(getPwnStatus) 중 양식장 구역에 걸린 것만, 풍랑을 맨 앞으로.

    반환: [{"name": "풍랑주의보", "kind": "풍랑", "level": "주의보", "preliminary": False,
            "areas": "전남중부서해앞바다", "all_areas": "...", "issued": "12월 10일 01:00"}, ...]
    """
    keywords = _with_wide(keywords)
    out, seen = [], set()
    for it in _pwn_items(service_key):
        texts = [(it.get("t6"), False), (it.get("t7"), True)]
        if not it.get("t6") and not it.get("t7"):
            joined = " ".join(str(v) for v in it.values() if isinstance(v, str) and ("주의보" in v or "경보" in v))
            texts = [(joined, False)]
        for text, prelim in texts:
            for name, areas in _split_warnings(text):
                hit = [k for k in keywords if k in areas]
                if not hit:
                    continue
                key = (name, prelim)
                if key in seen:
                    continue
                seen.add(key)
                level = "경보" if name.endswith("경보") else "주의보"
                out.append({
                    "name": ("예비 " if prelim else "") + name,
                    "kind": name.replace("경보", "").replace("주의보", "").strip(),
                    "level": level,
                    "preliminary": prelim,
                    "areas": "·".join(hit),
                    "all_areas": areas[:300],
                    "issued": _issued(it.get("tmFc")),
                })
    out.sort(key=_priority)
    return out

# ---------------------------------------------------------------- 국립해양조사원 조석예보 (키 필요)

def tide_forecast(service_key, obs_code, date=None):
    """조석예보(고·저조): 하루치 만조·간조 시각과 조위(cm).

    명세: apis.data.go.kr/1192136/tideFcstHghLw/GetTideFcstHghLwApiService
    obsCode 예: 목포 DT_0007
    """
    date = date or datetime.now(KST).strftime("%Y%m%d")
    r = _session.get(
        "https://apis.data.go.kr/1192136/tideFcstHghLw/GetTideFcstHghLwApiService",
        params={"serviceKey": service_key, "pageNo": 1, "numOfRows": 20, "type": "json",
                "obsCode": obs_code, "reqDate": date},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    body = r.json()
    if "response" in body:                      # 응답이 response로 한 번 더 감싸져 오는 경우
        body = body["response"]
    items = (body.get("body") or {}).get("items") or {}
    items = items.get("item", []) if isinstance(items, dict) else items
    if isinstance(items, dict):
        items = [items]
    if not items:
        head = body.get("header", {})
        raise RuntimeError(f"{date} 물때 자료 없음 ({head.get('resultCode', '?')} {head.get('resultMsg', '')})")
    rows = sorted(({"time": it["predcDt"], "level": float(it["predcTdlvVl"]), "extr": it.get("extrSe")}
                   for it in items), key=lambda x: x["time"])
    # 극치구분 코드 뜻이 명세에 없어서, 앞뒤 값과 비교해 만조/간조를 정한다
    for i, row in enumerate(rows):
        nb = [rows[j]["level"] for j in (i - 1, i + 1) if 0 <= j < len(rows)]
        row["kind"] = "만조" if nb and row["level"] > max(nb) else "간조"
    return rows


# ---------------------------------------------------------------- 해수부 해양수질자동측정망 센서자료 (키 필요)

SENSOR_FIELDS = {
    "ocWqSnsrStaCd": "station", "rtmOcWtchDtlDt": "time",
    "ocWqSnsrWtem": "water_temp", "ocWqSnsrSlnty": "salinity",
    "rtmOcTnQy": "total_n", "rtmOcTpQy": "total_p", "ocWqSnsrNo3nQy": "no3_n",
    "rtmOcCmclCoxdQy": "cod", "ocWqSnsrDoxn": "do", "ph": "ph",
}


def _wq_page(service_key, page, rows, station_code):
    import xml.etree.ElementTree as ET
    params = {"serviceKey": service_key, "pageNo": page, "numOfRows": rows, "_type": "xml"}
    if station_code:
        params["oc_wq_snsr_sta_cd"] = station_code
    r = _session.get(
        "https://apis.data.go.kr/1192000/OceanWemoSnsrRtmInfoService/OceanWemoSeaWaterRtmSnsrInfo",
        params=params, timeout=TIMEOUT,
    )
    r.raise_for_status()
    root = ET.fromstring(r.content)
    code = root.findtext(".//resultCode")
    if code not in (None, "00", "0"):
        raise RuntimeError(f"수질 센서자료 오류: {code} {root.findtext('.//resultMsg')}")
    total = int(root.findtext(".//totalCount") or 0)
    return root, total


def water_quality_sensor(service_key, station_code="", rows=100):
    """실시간 해양수질자동측정망 센서자료: 수온·염분·총질소·총인·질산질소·COD·DO·pH.

    명세: apis.data.go.kr/1192000/OceanWemoSnsrRtmInfoService/OceanWemoSeaWaterRtmSnsrInfo
    이 API는 오래된 자료부터 보내므로, 전체 건수를 확인한 뒤 '마지막 페이지'(최신 자료)를 받는다.
    """
    root, total = _wq_page(service_key, 1, 1, station_code)
    last = max(1, -(-total // rows))
    root, _ = _wq_page(service_key, last, rows, station_code)
    if last > 1 and total % rows and total % rows < rows // 2:
        # 마지막 페이지가 너무 짧으면 바로 앞 페이지도 받아 최신 자료를 넉넉히 확보
        prev, _ = _wq_page(service_key, last - 1, rows, station_code)
        items = list(prev.iter("item")) + list(root.iter("item"))
    else:
        items = list(root.iter("item"))
    out = []
    for it in items:
        row = {}
        for src, dst in SENSOR_FIELDS.items():
            v = it.findtext(src)
            if v not in (None, "", "-99", "-99.0"):
                try:
                    row[dst] = float(v) if dst not in ("station", "time") else v
                except ValueError:
                    row[dst] = v
        out.append(row)
    water_quality_sensor.total = total
    out.sort(key=lambda x: x.get("time", ""))
    return out
