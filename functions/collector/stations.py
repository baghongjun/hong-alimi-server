"""위치(위도·경도)만 주면 가장 가까운 관측소와 특보 구역을 골라 주는 곳.

조위관측소 좌표: 국립해양조사원 관측소 메타정보(DT 코드·WGS84 좌표)에서 확인한 10곳.
더 넣고 싶으면 (코드, 이름, 위도, 경도)를 TIDE_STATIONS에 추가하면 된다.
"""
import math


def _dms(d, m, s):
    return d + m / 60 + s / 3600


TIDE_STATIONS = [
    ("DT_0007", "목포", _dms(34, 46, 47), _dms(126, 22, 32)),
    ("DT_0028", "진도", _dms(34, 22, 40), _dms(126, 18, 31)),
    ("DT_0026", "고흥", _dms(34, 28, 52), _dms(127, 20, 34)),
    ("DT_0035", "대흑산도", _dms(34, 41, 2), _dms(125, 26, 11)),
    ("DT_0021", "추자도", _dms(33, 57, 43), _dms(126, 18, 1)),
    ("DT_0002", "평택", _dms(36, 58, 1), _dms(126, 49, 22)),
    ("DT_0017", "대산", _dms(37, 0, 28), _dms(126, 21, 10)),
    ("DT_0009", "포항", _dms(36, 2, 50), _dms(129, 23, 2)),
    ("DT_0006", "묵호", _dms(37, 33, 1), _dms(129, 6, 59)),
    ("DT_0012", "속초", _dms(38, 12, 26), _dms(128, 35, 39)),
]

# 수질자동측정망: 좌표를 확인한 정점만 (영산목포 = 목포해양대학교 부근)
WQ_STATIONS = [
    # 해양수질자동측정망 (해양환경공단). 좌표: 공공데이터포털 '해양수질 측정망 정점 공간정보'
    # 코드↔이름: 해양환경정보포털 측정값과 API 값을 대조해 확인 (2026-12-10)
    ("NEP1001", "낙동을숙", 35.1051, 128.9491),
    ("NEP1002", "낙동명지", 35.1065, 128.9320),
    ("NEP2001", "영산영암", 34.7810, 126.4494),
    ("NEP2002", "영산목포", 34.7917, 126.3650),
    ("NEP3001", "금강하구", 35.9786, 126.6264),
    ("SEA1002", "시화조력", 37.3135, 126.6125),
    ("SEA1005", "시화반월", 37.3145, 126.6150),
    ("SEA1006", "인천송도", 37.3606, 126.6279),
    ("SEA1301", "천수만", 36.6003, 126.4446),
    ("SEA2005", "마산봉암", 35.2119, 128.6085),
    ("SEA2006", "마산양덕", 35.2121, 128.5896),
    ("SEA2007", "마산월영", 35.19, 128.57),     # 2026년 신설, 주소 기준 대략 좌표
    ("SEA5001", "광양망덕", 34.9674, 127.7591),
    ("SEA5002", "광양초남", 34.9237, 127.6068),
    ("SEA5003", "광양적량", 34.8632, 127.6915),
    ("SEA6001", "새만금", 35.8013, 126.4382),
    ("SEA7002", "울산매암", 35.50, 129.38),     # 주소 기준 대략 좌표
]
# 수질 측정소는 거리와 상관없이 가장 가까운 곳을 쓴다 (화면에 거리를 함께 보여 줌)


def distance_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearest(stations, lat, lon):
    best = min(stations, key=lambda s: distance_km(lat, lon, s[2], s[3]))
    return best, round(distance_km(lat, lon, best[2], best[3]), 1)


def sea_zone_keywords(lat, lon):
    """기상청 해상특보 구역 이름에 들어가는 글자 (대략적인 구분)."""
    if lat < 33.8:
        return ("제주",)
    if lon >= 128.8 and lat >= 35.4:
        return ("동해",)
    if lon >= 128.0:
        return ("남해동부", "경남", "부산")
    if lon >= 126.6 and lat < 35.0:
        return ("남해서부", "전남동부남해", "전남중부남해")
    if lat >= 35.9:
        return ("서해중부", "충남", "인천", "경기")
    if lat >= 35.4:
        return ("서해남부", "전북")
    if lat >= 35.0:
        return ("전남북부서해", "서해남부")
    if lat >= 34.5:
        return ("전남중부서해", "서해남부")
    return ("전남남부서해", "서해남부")


def site_from_location(name, lat, lon, county=""):
    """앱에서 찍은 위치로 수집용 지점 정보를 만든다."""
    tide, tide_km = nearest(TIDE_STATIONS, lat, lon)
    wq, wq_km = nearest(WQ_STATIONS, lat, lon)
    keywords = tuple(k for k in (county,) if k) + sea_zone_keywords(lat, lon)
    return {
        "name": name,
        "lat": lat,
        "lon": lon,
        "tide_station": tide[0],
        "tide_station_name": f"{tide[1]} ({tide_km}km)",
        "wq_sensor_station": wq[0],
        "wq_station_name": f"{wq[1]} ({wq_km}km)",
        "warning_keywords": keywords,
    }


def county_name(lat, lon, session):
    """좌표 → 시·군 이름(예: '신안'). OpenStreetMap Nominatim 사용, 실패하면 ''."""
    try:
        r = session.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={"lat": lat, "lon": lon, "format": "json", "accept-language": "ko", "zoom": 10},
            headers={"User-Agent": "hong-alimi/1.0 (portfolio app)"},
            timeout=15,
        )
        addr = r.json().get("address", {})
        for k in ("county", "city", "town", "municipality"):
            v = addr.get(k, "")
            if v:
                for suf in ("군", "시", "구"):
                    if v.endswith(suf) and len(v) > 2:
                        return v[: -len(suf)]
                return v
    except Exception:
        pass
    return ""
