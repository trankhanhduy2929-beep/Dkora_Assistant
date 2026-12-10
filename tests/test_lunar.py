"""Tests for the Vietnamese lunar calendar conversion."""

from __future__ import annotations

import pytest

from custom_components.xiaozhi_cloud.lunar import lunar_info, solar_info


@pytest.mark.parametrize(
    ("solar", "lunar"),
    [
        ((10, 2, 2024), (1, 1, 2024, False)),
        ((29, 1, 2025), (1, 1, 2025, False)),
        ((22, 1, 2023), (1, 1, 2023, False)),
        ((25, 1, 2020), (1, 1, 2020, False)),
        ((12, 2, 2021), (1, 1, 2021, False)),
        ((1, 2, 2022), (1, 1, 2022, False)),
        ((17, 9, 2024), (15, 8, 2024, False)),
    ],
)
def test_known_vietnamese_dates(solar, lunar) -> None:
    """Known Tết and Trung Thu dates convert correctly."""
    day, month, year = solar
    info = solar_info(day, month, year)
    assert (
        info["lunar"]["day"],
        info["lunar"]["month"],
        info["lunar"]["year"],
        info["lunar"]["leap"],
    ) == lunar


def test_can_chi_for_tet_2024() -> None:
    """2024 is Giáp Thìn and its first month is Bính Dần."""
    info = solar_info(10, 2, 2024)
    assert info["can_chi"]["year"] == "Giáp Thìn"
    assert info["can_chi"]["month"] == "Bính Dần"
    assert info["weekday"] == "Thứ Bảy"


def test_lunar_to_solar_roundtrip() -> None:
    """Lunar 15/8/2024 maps to 2024-09-17."""
    info = lunar_info(15, 8, 2024)
    assert info is not None
    assert info["solar_date"] == "2024-09-17"
    assert info["lunar"]["day"] == 15


def test_leap_month_roundtrip() -> None:
    """Leap months convert both ways and are marked as leap."""
    info = lunar_info(1, 2, 2023, leap=True)
    assert info is not None
    assert info["solar_date"] == "2023-03-22"
    back = solar_info(22, 3, 2023)
    assert back["lunar"]["leap"] is True
    assert back["lunar"]["month"] == 2


def test_invalid_lunar_date() -> None:
    """A non-existent leap month or day is rejected."""
    assert lunar_info(1, 1, 2024, leap=True) is None
    assert lunar_info(31, 1, 2024) is None


def test_pre_1900_dates_are_normalized() -> None:
    """Solar longitude and lunation indices stay correct before 1900."""
    info = solar_info(1, 1, 1804)
    assert (info["lunar"]["day"], info["lunar"]["month"], info["lunar"]["year"]) == (
        19,
        11,
        1803,
    )
    assert info["can_chi"]["year"] == "Quý Hợi"


@pytest.mark.parametrize(
    "solar",
    [
        (13, 4, 1877),
        (16, 3, 1885),
        (7, 5, 2054),
        (9, 4, 2062),
    ],
)
def test_month_boundary_never_returns_day_zero(solar) -> None:
    """New-moon rounding at month boundaries keeps a valid lunar day."""
    info = solar_info(*solar)
    assert 1 <= info["lunar"]["day"] <= 30
    back = lunar_info(
        info["lunar"]["day"],
        info["lunar"]["month"],
        info["lunar"]["year"],
        info["lunar"]["leap"],
    )
    assert back is not None
    assert back["solar_date"] == info["solar_date"]
