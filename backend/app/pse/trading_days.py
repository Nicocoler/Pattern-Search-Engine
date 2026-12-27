"""交易所开市日独立于个股行情，避免整日缺数被当成休市。"""
import json
import os
from bisect import bisect_left, bisect_right
from datetime import date, timedelta
from functools import lru_cache

from exchange_calendars.exchange_calendar_xshg import XSHGExchangeCalendar

from backend.app.pse.common import InvalidInputError


@lru_cache(maxsize=1)
def _calendar() -> tuple[tuple[date, ...], date]:
    """可用已核实的整年休市表扩展依赖未覆盖的年份，不能覆盖库内日历。"""
    cls = XSHGExchangeCalendar
    end = cls.bound_max().date()
    days = list(cls(start=cls.bound_min(), end=cls.bound_max()).sessions.date)
    extra = json.loads(os.getenv("PSE_XSHG_HOLIDAYS") or "{}")
    if not isinstance(extra, dict):
        raise ValueError("PSE_XSHG_HOLIDAYS 须为按年份分组的完整休市日表")
    for key, dates in sorted(extra.items()):
        year = int(key)
        if year <= end.year:
            continue
        if year != end.year + 1 or not isinstance(dates, list) or not dates:
            raise ValueError("扩展休市日表必须连续且每年非空")
        closed = {date.fromisoformat(value) for value in dates}
        if any(day.year != year for day in closed):
            raise ValueError("休市日期与年度不符")
        end = date(year, 12, 31)
        start = date(year, 1, 1)
        for i in range((end - start).days + 1):
            day = start + timedelta(days=i)
            if day.weekday() < 5 and day not in closed:
                days.append(day)
    return tuple(days), end


def known_day(day: date) -> bool:
    return XSHGExchangeCalendar.bound_min().date() <= day <= _calendar()[1]


def sessions_between(start: date, end: date) -> list[date]:
    days, _ = _calendar()
    return list(days[bisect_left(days, start):bisect_right(days, end)])


def sessions_through(day: date, limit: int) -> list[date]:
    days, _ = _calendar()
    end = bisect_right(days, day)
    return list(days[max(0, end - limit):end])


def expected_latest(day: date) -> date:
    """同步与状态展示使用同一行情水位。超出已知日历时仅作周末回退。"""
    if known_day(day):
        previous = sessions_through(day, 1)
        if previous:
            return previous[-1]
    return day - timedelta(days=max(day.weekday() - 4, 0))


def next_session(day: date, count: int) -> date:
    days, _ = _calendar()
    index = bisect_right(days, day) + count - 1
    if known_day(day) and index < len(days):
        return days[index]
    # 只在实际有行情的正式发布日派发，+1 用最早可派发日即可，不阻塞自动评价。
    if count == 1:
        return day + timedelta(days=1)
    raise InvalidInputError("交易日历未覆盖复看日期，请更新 exchange-calendars、补充年度休市表或指定复看日期")
