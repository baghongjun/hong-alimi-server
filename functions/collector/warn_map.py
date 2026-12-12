"""기상청 날씨누리 '특보 발효현황 지도' 이미지 주소.

지도 파일 이름에 발표 시각이 들어가서(KTKO50_YYYYMMDDHHMM_108_n.png) 바뀔 때마다 주소가 달라진다.
날씨누리 특보(종합) 화면이 부르는 조각 페이지에서 지금 주소와 설명(alt)을 읽는다. (robots.txt 허용)
"""
import re

import requests

PAGE = "https://www.weather.go.kr/w/wnuri-fct2021/weather/warning.do"
BASE = "https://www.weather.go.kr"
_RE = re.compile(r'src="(/w/repositary/image/wrn/img/(KTKO5\d)_\d{12}_108_\d+\.png)[^"]*"\s*alt="([^"]*)"')


def fetch():
    """{"url": 현재 특보 지도, "alt": "… 이후 특보 발효현황 지도", "pre_url": 예비특보 지도 또는 None}"""
    r = requests.get(PAGE, headers={"User-Agent": "Mozilla/5.0"}, timeout=(5, 20))
    r.raise_for_status()
    out = {}
    for m in _RE.finditer(r.text):
        path, kind, alt = m.groups()
        if kind == "KTKO50" and "url" not in out:
            out["url"], out["alt"] = BASE + path, alt
        elif kind == "KTKO52" and "pre_url" not in out:
            out["pre_url"], out["pre_alt"] = BASE + path, alt
    if "url" not in out:
        raise RuntimeError("특보 지도 주소를 못 찾음")
    return out
