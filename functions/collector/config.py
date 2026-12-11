"""양식장(지점)과 연결된 측정소 설정.

지점을 추가할 때는 SITES에 한 줄 더 넣으면 된다.
좌표는 대략값이므로 실제 양식장 위치로 바꿔 쓴다.
"""
import os

def get_key():
    """공공데이터포털 인증키(Decoding 키). 코드에 직접 쓰지 말고 환경변수·Firebase 비밀값으로 넣는다."""
    return os.environ.get("DATA_GO_KR_KEY", "")

SITES = {
    "songgong": {
        "name": "신안 압해 송공",
        "lat": 34.85,   # 대략값: 실제 양식장 좌표로 교체
        "lon": 126.33,
        # 기상청 특보 발표관서 (광주지방기상청)
        "kma_warning_stn": "156",
        "mid_sea_reg": "12A30000",   # 중기해상예보 구역: 서해남부 (가이드 코드표 기준)
        "warning_zone_name": "전남중부서해앞바다",   # 이 양식장이 속한 특보 구역 (확인된 값이라 exact)
        # 아래 코드는 각 API 명세의 정점 목록에서 찾아 채운다.
        "tide_station": "DT_0007",   # 국립해양조사원 목포 조위관측소
        "wq_sensor_station": "NEP2002",     # 수질자동측정망 영산목포 정점코드: find_station.py 로 찾아서 넣기
        "sst_badatime": "C588012",          # 압해송공항 수온(전라남도해양수산과학원, 932m): 가장 먼저 쓴다
    },
}

# 위험 판단 기준 (앱의 '알림 기준'과 같은 값). 전문가 의견에 맞춰 여기만 고치면 된다.
RULES = {
    "red_rot_temp": 13.0,        # 붉은갯병: 수온 이 값 이상이
    "red_rot_temp_days": 3,      #   이 일수 이상 이어지면
    "red_rot_rain_3d": 30.0,     # 붉은갯병: 최근 3일 비(mm) 이 값 이상
    "red_rot_salinity": 28.0,    # 붉은갯병: 염분 이 값 미만
    "yellowing_no3": 0.1,        # 황백화: 질산질소(mg/L) 이 값 미만
    "storm_watch_wave": 3.0,     # 풍랑 예상(주의보급): 파고(m) 이 값 이상, 또는
    "storm_watch_wind": 14.0,    #   풍속(m/s) 이 값 이상이 3시간 이상
    "storm_warning_wave": 5.0,   # 풍랑 예상(경보급): 파고(m) 이 값 이상, 또는
    "storm_warning_wind": 21.0,  #   풍속(m/s) 이 값 이상이 3시간 이상
    "wind_caution": 10.0,        # 출항 주의: 풍속(m/s) 이 값 이상 (임시값, 어민 의견으로 조정)
}

# 앱에서 지도로 추가한 양식장(문서 id)에 사람이 확인한 값을 덧씌운다.
# 앱은 이름·좌표만 서버로 보내므로, 구역 이름은 여기서만 확정할 수 있다.
SITE_OVERRIDES = {
    "drqqDqW0Ak5FDhpZajia": {          # 고이도 (신안 압해읍, 송공과 같은 구역으로 확인)
        "warning_zone_name": "전남중부서해앞바다",
        "mid_sea_reg": "12A30000",     # 중기해상예보: 서해남부
    },
}
