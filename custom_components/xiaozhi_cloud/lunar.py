"""Vietnamese lunar calendar conversion (UTC+7).

Based on the astronomical algorithm by Hồ Ngọc Đức for the Vietnamese
lunar calendar (meridian 105°E, UTC+7). Handles the 1800-2199 range used
by the original algorithm, including leap months.

The Vietnamese calendar can differ from the Chinese calendar near New
Moon boundaries because it uses Hanoi time (UTC+7), which is why this
module does not use a generic Chinese lunar library.
"""

from __future__ import annotations

import math
from datetime import date

CAN = ["Giáp", "Ất", "Bính", "Đinh", "Mậu", "Kỷ", "Canh", "Tân", "Nhâm", "Quý"]
CHI = [
    "Tý",
    "Sửu",
    "Dần",
    "Mão",
    "Thìn",
    "Tỵ",
    "Ngọ",
    "Mùi",
    "Thân",
    "Dậu",
    "Tuất",
    "Hợi",
]
CHI_MONTH = [
    "",
    "Dần",
    "Mão",
    "Thìn",
    "Tỵ",
    "Ngọ",
    "Mùi",
    "Thân",
    "Dậu",
    "Tuất",
    "Hợi",
    "Tý",
    "Sửu",
]
WEEKDAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]

TIME_ZONE = 7.0
MIN_YEAR = 1800
MAX_YEAR = 2199


def julian_day_from_date(day: int, month: int, year: int) -> int:
    """Return the Julian day number for a Gregorian date."""
    a = int((14 - month) / 12)
    y = year + 4800 - a
    m = month + 12 * a - 3
    jd = (
        day
        + int((153 * m + 2) / 5)
        + 365 * y
        + int(y / 4)
        - int(y / 100)
        + int(y / 400)
        - 32045
    )
    if jd < 2299161:
        jd = day + int((153 * m + 2) / 5) + 365 * y + int(y / 4) - 32083
    return jd


def julian_day_to_date(jd: int) -> tuple[int, int, int]:
    """Convert a Julian day number to a Gregorian day/month/year."""
    if jd > 2299160:
        a = jd + 32044
        b = int((4 * a + 3) / 146097)
        c = a - int((b * 146097) / 4)
    else:
        b = 0
        c = jd + 32082
    d = int((4 * c + 3) / 1461)
    e = c - int((1461 * d) / 4)
    m = int((5 * e + 2) / 153)
    day = e - int((153 * m + 2) / 5) + 1
    month = m + 3 - 12 * int(m / 10)
    year = b * 100 + d - 4800 + int(m / 10)
    return day, month, year


def new_moon(k: int) -> float:
    """Return the Julian day of the k-th new moon after 1900-01-01."""
    t = k / 1236.85
    t2 = t * t
    t3 = t2 * t
    dr = math.pi / 180
    jd1 = (
        2415020.75933
        + 29.53058868 * k
        + 0.0001178 * t2
        - 0.000000155 * t3
        + 0.00033 * math.sin((166.56 + 132.87 * t - 0.009173 * t2) * dr)
    )
    m = 359.2242 + 29.10535608 * k - 0.0000333 * t2 - 0.00000347 * t3
    m_pr = 306.0253 + 385.81691806 * k + 0.0107306 * t2 + 0.00001236 * t3
    f = 21.2964 + 390.67050646 * k - 0.0016528 * t2 - 0.00000239 * t3
    c1 = (
        (0.1734 - 0.000393 * t) * math.sin(m * dr)
        + 0.0021 * math.sin(2 * dr * m)
        - 0.4068 * math.sin(m_pr * dr)
        + 0.0161 * math.sin(dr * 2 * m_pr)
        - 0.0004 * math.sin(dr * 3 * m_pr)
        + 0.0104 * math.sin(dr * 2 * f)
        - 0.0051 * math.sin(dr * (m + m_pr))
        - 0.0074 * math.sin(dr * (m - m_pr))
        + 0.0004 * math.sin(dr * (2 * f + m))
        - 0.0004 * math.sin(dr * (2 * f - m))
        - 0.0006 * math.sin(dr * (2 * f + m_pr))
        + 0.0010 * math.sin(dr * (2 * f - m_pr))
        + 0.0005 * math.sin(dr * (m + 2 * m_pr))
    )
    if t < -11:
        delta_t = (
            0.001
            + 0.000839 * t
            + 0.0002261 * t2
            - 0.00000845 * t3
            - 0.000000081 * t * t3
        )
    else:
        delta_t = -0.000278 + 0.000265 * t + 0.000262 * t2
    return jd1 + c1 - delta_t


def sun_longitude(jd: float) -> float:
    """Return the Sun's longitude at a Julian day, in radians."""
    t = (jd - 2451545.0) / 36525
    t2 = t * t
    dr = math.pi / 180
    m = 357.52910 + 35999.05030 * t - 0.0001559 * t2 - 0.00000048 * t * t2
    l0 = 280.46645 + 36000.76983 * t + 0.0003032 * t2
    dl = (
        (1.914600 - 0.004817 * t - 0.000014 * t2) * math.sin(dr * m)
        + (0.019993 - 0.000101 * t) * math.sin(dr * 2 * m)
        + 0.000290 * math.sin(dr * 3 * m)
    )
    longitude = (l0 + dl) * dr
    return longitude - math.pi * 2 * math.floor(longitude / (math.pi * 2))


def get_sun_longitude(day_number: int, time_zone: float = TIME_ZONE) -> int:
    """Return the solar-term index (0-11) at local midnight."""
    return int(sun_longitude(day_number - 0.5 - time_zone / 24) / math.pi * 6)


def get_new_moon_day(k: int, time_zone: float = TIME_ZONE) -> int:
    """Return the local day containing the k-th new moon."""
    return int(new_moon(k) + 0.5 + time_zone / 24)


def get_lunar_month_11(year: int, time_zone: float = TIME_ZONE) -> int:
    """Return the Julian day starting lunar month 11 of a year."""
    off = julian_day_from_date(31, 12, year) - 2415021.0
    k = math.floor(off / 29.530588853)
    month_start = get_new_moon_day(k, time_zone)
    if get_sun_longitude(month_start, time_zone) >= 9:
        month_start = get_new_moon_day(k - 1, time_zone)
    return month_start


def get_leap_month_offset(a11: int, time_zone: float = TIME_ZONE) -> int:
    """Return the index of the leap month following the month at a11."""
    k = math.floor((a11 - 2415021.076998695) / 29.530588853 + 0.5)
    last = 0
    index = 1
    arc = get_sun_longitude(get_new_moon_day(k + index, time_zone), time_zone)
    while True:
        last = arc
        index += 1
        arc = get_sun_longitude(get_new_moon_day(k + index, time_zone), time_zone)
        if not (arc != last and index < 14):
            break
    return index - 1


def solar_to_lunar(
    day: int,
    month: int,
    year: int,
    time_zone: float = TIME_ZONE,
) -> tuple[int, int, int, bool]:
    """Convert a Gregorian date to (lunar day, month, year, leap)."""
    day_number = julian_day_from_date(day, month, year)
    k = math.floor((day_number - 2415021.076998695) / 29.530588853)
    month_start = get_new_moon_day(k + 1, time_zone)
    if month_start > day_number:
        month_start = get_new_moon_day(k, time_zone)
    if month_start > day_number:
        # New moon rounding can land one day after the date near month
        # boundaries; fall back to the previous lunation to keep day >= 1.
        month_start = get_new_moon_day(k - 1, time_zone)

    a11 = get_lunar_month_11(year, time_zone)
    b11 = a11
    if a11 >= month_start:
        lunar_year = year
        a11 = get_lunar_month_11(year - 1, time_zone)
    else:
        lunar_year = year + 1
        b11 = get_lunar_month_11(year + 1, time_zone)

    lunar_day = day_number - month_start + 1
    diff = int((month_start - a11) / 29)
    leap = False
    lunar_month = diff + 11
    if b11 - a11 > 365:
        leap_month_diff = get_leap_month_offset(a11, time_zone)
        if diff >= leap_month_diff:
            lunar_month = diff + 10
            leap = diff == leap_month_diff

    if lunar_month > 12:
        lunar_month -= 12
    if lunar_month >= 11 and diff < 4:
        lunar_year -= 1
    return lunar_day, lunar_month, lunar_year, leap


def lunar_to_solar(
    day: int,
    month: int,
    year: int,
    leap: bool = False,
    time_zone: float = TIME_ZONE,
) -> tuple[int, int, int] | None:
    """Convert a lunar date to a Gregorian date, or None if invalid."""
    if month < 11:
        a11 = get_lunar_month_11(year - 1, time_zone)
        b11 = get_lunar_month_11(year, time_zone)
    else:
        a11 = get_lunar_month_11(year, time_zone)
        b11 = get_lunar_month_11(year + 1, time_zone)

    k = math.floor(0.5 + (a11 - 2415021.076998695) / 29.530588853)
    off = month - 11
    if off < 0:
        off += 12
    if b11 - a11 > 365:
        leap_off = get_leap_month_offset(a11, time_zone)
        leap_month = leap_off - 2
        if leap_month < 0:
            leap_month += 12
        if leap and month != leap_month:
            return None
        if leap or off >= leap_off:
            off += 1
    elif leap:
        return None

    month_start = get_new_moon_day(k + off, time_zone)
    next_month_start = get_new_moon_day(k + off + 1, time_zone)
    if day < 1 or day > next_month_start - month_start:
        return None
    solar = julian_day_to_date(month_start + day - 1)
    if not (MIN_YEAR <= solar[2] <= MAX_YEAR):
        return None
    return solar


def can_chi_year(lunar_year: int) -> str:
    """Return the Can-Chi name of a lunar year."""
    return f"{CAN[(lunar_year + 6) % 10]} {CHI[(lunar_year + 8) % 12]}"


def can_chi_month(lunar_month: int, lunar_year: int) -> str:
    """Return the Can-Chi name of a lunar month."""
    can_index = (lunar_year * 12 + lunar_month + 3) % 10
    return f"{CAN[can_index]} {CHI_MONTH[lunar_month]}"


def can_chi_day(solar_day: int, solar_month: int, solar_year: int) -> str:
    """Return the Can-Chi name of a solar day."""
    jd = julian_day_from_date(solar_day, solar_month, solar_year)
    return f"{CAN[(jd + 9) % 10]} {CHI[(jd + 1) % 12]}"


def solar_info(day: int, month: int, year: int) -> dict:
    """Return a complete solar-to-lunar info dictionary."""
    solar_date = date(year, month, day)
    lunar_day, lunar_month, lunar_year, leap = solar_to_lunar(day, month, year)
    lunar_label = f"{lunar_day:02d}/{lunar_month:02d}/{lunar_year}"
    if leap:
        lunar_label += " (nhuận)"
    return {
        "solar_date": solar_date.isoformat(),
        "weekday": WEEKDAYS[solar_date.weekday()],
        "lunar": {
            "day": lunar_day,
            "month": lunar_month,
            "year": lunar_year,
            "leap": leap,
            "label": lunar_label,
        },
        "can_chi": {
            "year": can_chi_year(lunar_year),
            "month": can_chi_month(lunar_month, lunar_year),
            "day": can_chi_day(day, month, year),
        },
        "formatted": (
            f"{WEEKDAYS[solar_date.weekday()]}, {day:02d}/{month:02d}/{year} "
            f"dương lịch · {lunar_day:02d}/{lunar_month:02d}/{lunar_year} "
            f"âm lịch" + (" (nhuận)" if leap else "")
        ),
    }


def lunar_info(day: int, month: int, year: int, leap: bool = False) -> dict | None:
    """Return a complete lunar-to-solar info dictionary."""
    solar = lunar_to_solar(day, month, year, leap)
    if solar is None:
        return None
    info = solar_info(*solar)
    info["requested_lunar"] = {
        "day": day,
        "month": month,
        "year": year,
        "leap": leap,
    }
    return info
