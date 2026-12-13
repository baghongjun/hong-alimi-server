"""기상청 날씨누리 '해상 단기예보' 구역별 표(풍속·파고 범위)를 읽는다.

공식 오픈API가 아니라 날씨누리 화면이 쓰는 주소(weather.go.kr/w/wnuri-sfct/today/short-term.do)다.
주소·표 모양이 바뀌면 읽기에 실패하므로, 실패해도 앱이 멈추지 않게 호출하는 쪽에서 예외를 잡아
기존 값(단기예보·Open-Meteo)을 그대로 쓴다.
"""
import re
from datetime import timedelta

from .fetchers import TIMEOUT, _session

URL = "https://www.weather.go.kr/w/wnuri-sfct/today/short-term.do"

# 구역 이름 → (topArea, midArea, btmArea). 날씨누리의 구역 목록(rest/zone/sea.do)과 같은 코드.
ZONE_CODES = {
    # 서해
    "인천·경기북부앞바다": ("12A20000", "12A20100", "12A20101"),
    "인천·경기남부앞바다": ("12A20000", "12A20100", "12A20102"),
    "충남북부앞바다": ("12A20000", "12A20100", "12A20103"),
    "충남남부앞바다": ("12A20000", "12A20100", "12A20104"),
    "전북북부앞바다": ("12A30000", "12A30100", "22A30101"),
    "전북남부앞바다": ("12A30000", "12A30100", "22A30102"),
    "전남북부서해앞바다": ("12A30000", "12A30100", "22A30103"),
    "전남중부서해앞바다": ("12A30000", "12A30100", "22A30104"),
    "전남남부서해앞바다": ("12A30000", "12A30100", "22A30105"),
    # 남해
    "전남서부남해앞바다": ("12B10000", "12B10100", "12B10101"),
    "전남동부남해앞바다": ("12B10000", "12B10100", "12B10102"),
    "경남서부남해앞바다": ("12B20000", "12B20100", "12B20101"),
    "경남중부남해앞바다": ("12B20000", "12B20100", "12B20102"),
    "부산앞바다": ("12B20000", "12B20100", "12B20103"),
    "거제시동부앞바다": ("12B20000", "12B20100", "12B20104"),
    # 동해
    "울산앞바다": ("12C10000", "12C10100", "12C10101"),
    "경북남부앞바다": ("12C10000", "12C10100", "12C10102"),
    "경북북부앞바다": ("12C10000", "12C10100", "12C10103"),
    "강원남부앞바다": ("12C20000", "12C20100", "12C20101"),
    "강원중부앞바다": ("12C20000", "12C20100", "12C20102"),
    "강원북부앞바다": ("12C20000", "12C20100", "12C20103"),
    # 제주
    "제주도북부앞바다": ("12B30000", "12B10300", "12B10302"),
    "제주도동부앞바다": ("12B30000", "12B10300", "12B10301"),
    "제주도남부앞바다": ("12B30000", "12B10300", "12B10303"),
    "제주도서부앞바다": ("12B30000", "12B10300", "12B10304"),
    # 먼바다 (날씨누리 구역 이름과 같은 것만)
    "서해남부북쪽안쪽먼바다": ("12A30000", "12A30200", "12A30211"),
    "서해남부북쪽바깥먼바다": ("12A30000", "12A30200", "12A30221"),
    "서해남부남쪽안쪽먼바다": ("12A30000", "12A30200", "12A30212"),
    "서해남부남쪽바깥먼바다": ("12A30000", "12A30200", "12A30222"),
    "남해서부서쪽먼바다": ("12B10000", "12B10200", "12B10201"),
    "남해서부동쪽먼바다": ("12B10000", "12B10200", "12B10202"),
    "남해동부안쪽먼바다": ("12B20000", "12B20200", "12B20230"),
    "남해동부바깥먼바다": ("12B20000", "12B20200", "12B20220"),
    "제주도남서쪽안쪽먼바다": ("12B30000", "12B10400", "12B10411"),
    "제주도남동쪽안쪽먼바다": ("12B30000", "12B10400", "12B10412"),
    "동해남부남쪽안쪽먼바다": ("12C10000", "12C10200", "12C10211"),
    "동해남부남쪽바깥먼바다": ("12C10000", "12C10200", "12C10221"),
    "동해남부북쪽안쪽먼바다": ("12C10000", "12C10200", "12C10212"),
    "동해남부북쪽바깥먼바다": ("12C10000", "12C10200", "12C10222"),
    "동해중부안쪽먼바다": ("12C20000", "12C20200", "12C20210"),
    "동해중부바깥먼바다": ("12C20000", "12C20200", "12C20220"),
}

_cache = {}   # 같은 실행 안에서 같은 구역을 여러 번 받지 않는다


def zone_code(name):
    return ZONE_CODES.get((name or "").replace("ㆍ", "·"))


def _num(text):
    """'4~8' → (4.0, 8.0), '5' → (5.0, 5.0), 읽을 수 없으면 None."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:~\s*(\d+(?:\.\d+)?))?", text or "")
    if not m:
        return None
    lo = float(m.group(1))
    return lo, float(m.group(2)) if m.group(2) else lo


def parse_table(html, today):
    """표 HTML → {"YYYY-MM-DD": {wind_min, wind_max, wave_min, wave_max}} (오전·오후는 하루 범위로 합친다)."""
    out = {}
    cur = None
    for row in re.findall(r"<tr>(.*?)</tr>", html, re.S):
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if not cells:
            continue
        m = re.match(r"(\d{1,2})일\(", cells[0])
        if m:
            day = int(m.group(1))
            cur = next((today + timedelta(days=i) for i in range(0, 8) if (today + timedelta(days=i)).day == day), None)
            cells = cells[1:]
        if cur is None or len(cells) < 4:
            continue
        wind, wave = _num(cells[2]), _num(cells[3])
        e = out.setdefault(cur.strftime("%Y-%m-%d"),
                           {"wind_min": None, "wind_max": None, "wave_min": None, "wave_max": None})
        part = "am" if "오전" in cells[0] else "pm" if "오후" in cells[0] else None
        if part and (wind or wave):      # 오전·오후 따로도 보관 (오늘 시간대별 칸에 쓴다)
            e[part] = {"wind": wind, "wave": wave}
        if wind:
            e["wind_min"] = wind[0] if e["wind_min"] is None else min(e["wind_min"], wind[0])
            e["wind_max"] = wind[1] if e["wind_max"] is None else max(e["wind_max"], wind[1])
        if wave:
            e["wave_min"] = wave[0] if e["wave_min"] is None else min(e["wave_min"], wave[0])
            e["wave_max"] = wave[1] if e["wave_max"] is None else max(e["wave_max"], wave[1])
    return out


MID_URL = "https://www.weather.go.kr/w/wnuri-sfct/today/mid-term.do"


def parse_mid(html, today):
    """중기(4~10일 뒤) 표 → {"YYYY-MM-DD": {wave_min, wave_max, wind_min: None, wind_max: None, "mid": True}}.
    중기 해상예보는 파고만 있고 풍속은 없다. 오전·오후가 있으면 하루 범위로 합친다."""
    text = re.sub(r"<[^>]+>", "|", html)
    text = re.sub(r"\s+", " ", text)
    out = {}
    for mo, day, part, lo, hi in re.findall(
            r"(\d{1,2})\. (\d{1,2})\([^)]*\)\s*(오전|오후)?[^|]*\|\s*날씨:[^|]*?최저파고:\s*([\d.]+)m,\s*최고파고:\s*([\d.]+)m", text):
        year = today.year + (1 if int(mo) < today.month - 6 else 0)
        d = f"{year}-{int(mo):02d}-{int(day):02d}"
        e = out.setdefault(d, {"wave_min": float(lo), "wave_max": float(hi),
                               "wind_min": None, "wind_max": None, "mid": True})
        e["wave_min"] = min(e["wave_min"], float(lo))
        e["wave_max"] = max(e["wave_max"], float(hi))
        if part:                      # 오전·오후로 나뉜 날은 따로도 보관 (풍속은 중기에 없다)
            e["am" if part == "오전" else "pm"] = {"wind": None, "wave": (float(lo), float(hi))}
    return out


def _get(url, codes):
    r = _session.get(url, params={"topArea": codes[0], "midArea": codes[1], "btmArea": codes[2],
                                  "unit": "m/s"},
                     headers={"User-Agent": "Mozilla/5.0 (compatible; fisher-alimi)"}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.text


def fetch_zone(zone, today):
    """구역 이름으로 5일치 풍속·파고 범위(단기) + 그 뒤 파고(중기)를 받는다. 모르는 구역이면 None."""
    codes = zone_code(zone)
    if not codes:
        return None
    key = (codes, today)
    if key not in _cache:
        table = parse_table(_get(URL, codes), today)
        if not table:
            raise ValueError("해상 단기예보 표에서 날짜를 못 찾았어요 (페이지 모양이 바뀌었을 수 있어요)")
        try:   # 중기는 없어도 단기 값은 그대로 쓴다
            for d, v in parse_mid(_get(MID_URL, codes), today).items():
                table.setdefault(d, v)
        except Exception:
            pass
        _cache[key] = table
    return _cache[key]
