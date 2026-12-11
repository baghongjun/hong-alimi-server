"""물때 이름(9물·조금 등): 음력 날짜로 정한다. 서해안은 7물때식.

음력 1일=7물, 2일=8물 … 7일=13물, 8일=조금, 9일=무시, 10일=1물 … 15일=6물.
16일부터는 같은 순서를 한 번 더 (16일=7물 … 23일=조금, 24일=무시, 25일=1물 … 30일=6물).
29일까지 있는 달은 30일이 없으니 그냥 건너뛴다.
동해·남해는 8물때식이라 이름이 하루쯤 다르다.
"""
from datetime import date, datetime, timedelta

from korean_lunar_calendar import KoreanLunarCalendar

from .fetchers import KST


def lunar_day(d):
    """양력 날짜 → 음력 일(1~30)"""
    cal = KoreanLunarCalendar()
    cal.setSolarDate(d.year, d.month, d.day)
    return cal.lunarDay


def mulddae_name(lday):
    """음력 일 → '7물' ~ '13물' / '조금' / '무시' / '1물' ~ '6물' (7물때식)"""
    d = (lday - 1) % 15 + 1          # 1~15 (16일부터는 처음으로 돌아간다)
    if d <= 7:
        return f"{d + 6}물"
    if d == 8:
        return "조금"
    if d == 9:
        return "무시"
    return f"{d - 9}물"


def mulddae_week(start=None, days=7):
    """오늘부터 days일: {"2026-12-10": {"lunar_day": 1, "mulddae": "9물"}, ...}"""
    start = start or datetime.now(KST).date()
    out = {}
    for i in range(days):
        d = start + timedelta(days=i)
        ld = lunar_day(d)
        out[d.isoformat()] = {"lunar_day": ld, "mulddae": mulddae_name(ld)}
    return out
