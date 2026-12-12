"""Testes de `utils/calendar_utils.py` (RF-039), com datas congeladas por `freezegun`."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from freezegun import freeze_time

from rpa_3003.core.exceptions import ConfigError, DateParseError
from rpa_3003.utils import calendar_utils as cal

SAO_PAULO = ZoneInfo("America/Sao_Paulo")


# --- Critérios de aceitação de RF-039 -----------------------------------------------------


def test_add_business_days_skips_weekend() -> None:
    assert cal.add_business_days(date(2026, 11, 20), 1) == date(2026, 11, 23)  # sexta → segunda


def test_add_business_days_skips_christmas_with_brazil_holidays() -> None:
    feriados = cal.brazil_holidays(2026)
    assert cal.add_business_days(date(2026, 12, 24), 1, holidays=feriados) == date(2026, 12, 28)


def test_add_months_adjusts_to_last_day() -> None:
    assert cal.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)


def test_parse_date_formats_and_invalid_date() -> None:
    assert cal.parse_date("24/11/2026") == date(2026, 11, 24)
    assert cal.parse_date("2026-11-24") == date(2026, 11, 24)
    with pytest.raises(DateParseError, match="Data inválida: '31/02/2026'") as info:
        cal.parse_date("31/02/2026")
    assert info.value.context == {"formatos": list(cal.DEFAULT_DATE_FORMATS)}


def test_format_duration() -> None:
    assert cal.format_duration(3725.4) == "01:02:05"


# --- now / today / parse_datetime ---------------------------------------------------------


@freeze_time("2026-11-24 02:30:00")  # UTC
def test_now_and_today_use_default_timezone() -> None:
    current = cal.now()
    assert current.tzinfo == SAO_PAULO
    assert current == datetime(2026, 11, 23, 23, 30, tzinfo=SAO_PAULO)
    assert cal.today() == date(2026, 11, 23)  # ainda dia 23 em São Paulo
    assert cal.today("UTC") == date(2026, 11, 24)
    assert cal.now("UTC") == datetime(2026, 11, 24, 2, 30, tzinfo=ZoneInfo("UTC"))


@freeze_time("2026-11-24 12:00:00")
def test_now_uses_timezone_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RPA3003_TIMEZONE", "Europe/Lisbon")
    assert cal.now().utcoffset() == timedelta(0)


def test_invalid_timezone_raises_config_error() -> None:
    with pytest.raises(ConfigError, match="Fuso horário inválido: 'Marte/Base'"):
        cal.now("Marte/Base")
    with pytest.raises(ConfigError, match="Fuso horário inválido"):
        cal.parse_datetime("24/11/2026 10:00", tz="../etc")


def test_format_date() -> None:
    assert cal.format_date(date(2026, 3, 5)) == "05/03/2026"
    assert cal.format_date(datetime(2026, 3, 5, 9, 7), "%Y-%m-%d %H:%M") == "2026-03-05 09:07"


@pytest.mark.parametrize(
    "text", [" 24/11/2026 ", "2026-11-24", "24-11-2026", "24.11.2026", "20261124"]
)
def test_parse_date_default_formats(text: str) -> None:
    assert cal.parse_date(text) == date(2026, 11, 24)


def test_parse_date_custom_formats() -> None:
    assert cal.parse_date("11/24/2026", formats=["%m/%d/%Y"]) == date(2026, 11, 24)
    with pytest.raises(DateParseError) as info:
        cal.parse_date("24/11/2026", formats=["%m/%d/%Y"])
    assert info.value.context == {"formatos": ["%m/%d/%Y"]}


def test_parse_datetime() -> None:
    assert cal.parse_datetime("24/11/2026 10:15") == datetime(
        2026, 11, 24, 10, 15, tzinfo=SAO_PAULO
    )
    assert cal.parse_datetime("2026-11-24T10:15:30", tz="UTC") == datetime(
        2026, 11, 24, 10, 15, 30, tzinfo=ZoneInfo("UTC")
    )
    converted = cal.parse_datetime("2026-11-24 13:00:00+0000", formats=["%Y-%m-%d %H:%M:%S%z"])
    assert converted == datetime(2026, 11, 24, 10, 0, tzinfo=SAO_PAULO)
    assert converted.tzinfo == SAO_PAULO
    with pytest.raises(DateParseError, match="Data e hora inválidas"):
        cal.parse_datetime("24/11/2026")


# --- Dias úteis ----------------------------------------------------------------------------


def test_is_weekend_and_business_day() -> None:
    assert cal.is_weekend(date(2026, 11, 21)) and cal.is_weekend(date(2026, 11, 22))
    assert not cal.is_weekend(date(2026, 11, 20))
    assert cal.is_business_day(date(2026, 11, 20))
    assert not cal.is_business_day(date(2026, 11, 21))
    assert not cal.is_business_day(date(2026, 11, 20), holidays=[date(2026, 11, 20)])


def test_without_holidays_only_weekends_are_skipped() -> None:
    assert cal.is_business_day(date(2026, 12, 25))  # Natal só conta se informado (P-18)


def test_add_business_days_negative_and_zero() -> None:
    assert cal.add_business_days(date(2026, 11, 23), -1) == date(2026, 11, 20)
    assert cal.add_business_days(date(2026, 11, 23), -6) == date(2026, 11, 13)
    assert cal.add_business_days(date(2026, 11, 20), 0) == date(2026, 11, 20)
    assert cal.add_business_days(date(2026, 11, 21), 0) == date(2026, 11, 23)
    assert cal.add_business_days(date(2026, 11, 20), 5) == date(2026, 11, 27)


def test_add_business_days_accepts_generator_of_holidays() -> None:
    holidays = (d for d in [date(2026, 11, 23)])
    assert cal.add_business_days(date(2026, 11, 20), 1, holidays=holidays) == date(2026, 11, 24)


def test_datetime_respects_holidays() -> None:
    """`datetime` é subclasse de `date`, mas nunca é igual a um: o feriado não pode ser ignorado."""
    feriados = cal.brazil_holidays(2026)
    vespera = datetime(2026, 12, 24, 9, 30, tzinfo=SAO_PAULO)
    assert not cal.is_business_day(vespera + timedelta(days=1), feriados)
    assert cal.add_business_days(vespera, 1, feriados) == datetime(
        2026, 12, 28, 9, 30, tzinfo=SAO_PAULO
    )
    assert cal.add_business_days(vespera + timedelta(days=1), 0, feriados) == datetime(
        2026, 12, 28, 9, 30, tzinfo=SAO_PAULO
    )
    assert cal.next_business_day(vespera, feriados).day == 28
    assert cal.previous_business_day(datetime(2026, 12, 28, 9), feriados).day == 24


def test_holidays_informed_as_datetime() -> None:
    natal = [datetime(2026, 12, 25)]
    assert not cal.is_business_day(date(2026, 12, 25), natal)
    assert cal.add_business_days(date(2026, 12, 24), 1, natal) == date(2026, 12, 28)


def test_business_days_between_ignores_the_time_of_day() -> None:
    feriados = cal.brazil_holidays(2026)
    manha, tarde = datetime(2026, 12, 23, 9), datetime(2026, 12, 28, 17)
    assert cal.business_days_between(manha, tarde, feriados) == 2  # dias 24 e 28
    assert cal.business_days_between(date(2026, 12, 23), tarde, feriados) == 2
    assert cal.business_days_between(tarde, date(2026, 12, 23), feriados) == -2


def test_next_and_previous_business_day() -> None:
    assert cal.next_business_day(date(2026, 11, 20)) == date(2026, 11, 23)
    assert cal.next_business_day(date(2026, 11, 23)) == date(2026, 11, 24)  # estritamente depois
    assert cal.previous_business_day(date(2026, 11, 23)) == date(2026, 11, 20)
    feriados = cal.brazil_holidays(2026)
    assert cal.previous_business_day(date(2026, 1, 2), feriados) == date(2025, 12, 31)


def test_business_days_between() -> None:
    assert cal.business_days_between(date(2026, 11, 20), date(2026, 11, 27)) == 5
    assert cal.business_days_between(date(2026, 11, 27), date(2026, 11, 20)) == -5
    assert cal.business_days_between(date(2026, 11, 20), date(2026, 11, 20)) == 0
    assert cal.business_days_between(date(2026, 11, 20), date(2026, 11, 22)) == 0
    assert (
        cal.business_days_between(
            date(2026, 12, 24), date(2026, 12, 31), holidays=[date(2026, 12, 25)]
        )
        == 4
    )


def test_brazil_holidays() -> None:
    national = cal.brazil_holidays(2026)
    assert {date(2026, 1, 1), date(2026, 4, 21), date(2026, 9, 7), date(2026, 12, 25)} <= national
    assert date(2026, 7, 9) not in national
    sao_paulo = cal.brazil_holidays(2026, state=" sp ")
    assert date(2026, 7, 9) in sao_paulo  # Revolução Constitucionalista (SP)
    two_years = cal.brazil_holidays([2026, 2027])
    assert date(2027, 1, 1) in two_years and date(2026, 1, 1) in two_years


def test_brazil_holidays_invalid_state() -> None:
    with pytest.raises(ConfigError, match="UF inválida para feriados estaduais: 'XX'"):
        cal.brazil_holidays(2026, state="XX")


# --- Meses e nomes ------------------------------------------------------------------------


def test_first_and_last_day_of_month() -> None:
    assert cal.first_day_of_month(date(2026, 11, 24)) == date(2026, 11, 1)
    assert cal.last_day_of_month(date(2026, 11, 24)) == date(2026, 11, 30)
    assert cal.last_day_of_month(date(2028, 2, 10)) == date(2028, 2, 29)


@pytest.mark.parametrize(
    ("value", "months", "expected"),
    [
        (date(2028, 1, 31), 1, date(2028, 2, 29)),
        (date(2026, 11, 30), 3, date(2027, 2, 28)),
        (date(2026, 3, 31), -1, date(2026, 2, 28)),
        (date(2026, 1, 15), -13, date(2024, 12, 15)),
        (date(2026, 5, 10), 0, date(2026, 5, 10)),
        (date(2026, 12, 31), 12, date(2027, 12, 31)),
    ],
)
def test_add_months(value: date, months: int, expected: date) -> None:
    assert cal.add_months(value, months) == expected


def test_month_and_weekday_names() -> None:
    assert cal.month_name_pt(1) == "janeiro"
    assert cal.month_name_pt(3) == "março"
    assert cal.month_name_pt(12) == "dezembro"
    for invalid in (0, 13):
        with pytest.raises(ValueError, match="Mês inválido"):
            cal.month_name_pt(invalid)
    assert cal.weekday_name_pt(date(2026, 11, 20)) == "sexta-feira"
    assert cal.weekday_name_pt(date(2026, 11, 21)) == "sábado"
    assert cal.weekday_name_pt(date(2026, 11, 23)) == "segunda-feira"


# --- Durações ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "00:00:00"),
        (59.999, "00:00:59"),
        (360_000, "100:00:00"),
        (-61.5, "-00:01:01"),
    ],
)
def test_format_duration_edges(seconds: float, expected: str) -> None:
    assert cal.format_duration(seconds) == expected


def test_elapsed_seconds() -> None:
    with freeze_time("2026-11-24 12:00:00") as frozen:
        aware_start = cal.now()
        naive_start = datetime.now()  # caso naive também é suportado
        frozen.tick(90.5)
        assert cal.elapsed_seconds(aware_start) == pytest.approx(90.5)
        assert cal.elapsed_seconds(naive_start) == pytest.approx(90.5)
        assert cal.elapsed_seconds(datetime(2026, 11, 24, 11, 0, tzinfo=UTC)) == pytest.approx(
            3690.5
        )
