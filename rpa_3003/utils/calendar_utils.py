"""Datas, horários, dias úteis e feriados brasileiros (RF-039, P-18).

O fuso padrão é o de `get_settings().timezone` (`America/Sao_Paulo`, via `zoneinfo` + `tzdata`).
Dia útil é de segunda a sexta, excluindo **só** os feriados passados explicitamente;
`brazil_holidays()` fornece os feriados nacionais e estaduais pela biblioteca `holidays`.
"""

from __future__ import annotations

import calendar
import math
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from holidays.countries.brazil import Brazil

from rpa_3003.core.config import get_settings
from rpa_3003.core.exceptions import ConfigError, DateParseError

__all__ = [
    "DEFAULT_DATETIME_FORMATS",
    "DEFAULT_DATE_FORMATS",
    "MONTH_NAMES_PT",
    "WEEKDAY_NAMES_PT",
    "add_business_days",
    "add_months",
    "brazil_holidays",
    "business_days_between",
    "elapsed_seconds",
    "first_day_of_month",
    "format_date",
    "format_duration",
    "is_business_day",
    "is_weekend",
    "last_day_of_month",
    "month_name_pt",
    "next_business_day",
    "now",
    "parse_date",
    "parse_datetime",
    "previous_business_day",
    "today",
    "weekday_name_pt",
]

DEFAULT_DATE_FORMATS: Final[tuple[str, ...]] = (
    "%d/%m/%Y",
    "%Y-%m-%d",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%Y%m%d",
)
DEFAULT_DATETIME_FORMATS: Final[tuple[str, ...]] = (
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)
MONTH_NAMES_PT: Final[tuple[str, ...]] = (
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)
WEEKDAY_NAMES_PT: Final[tuple[str, ...]] = (
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
)

_SATURDAY: Final[int] = 5
_ONE_DAY: Final[timedelta] = timedelta(days=1)


def _zone(tz: str | None) -> ZoneInfo:
    """Fuso `tz` ou o padrão do framework; nome inválido → ConfigError."""
    name = tz or get_settings().timezone
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConfigError(f"Fuso horário inválido: '{name}'") from exc


def _as_date(value: date) -> date:
    """Só a data: `datetime` é subclasse de `date`, mas nunca é igual a uma `date`."""
    return value.date() if isinstance(value, datetime) else value


def _holiday_set(holidays: Iterable[date] | None) -> frozenset[date]:
    """Conjunto imutável dos feriados informados."""
    return frozenset(_as_date(holiday) for holiday in holidays or ())


def now(tz: str | None = None) -> datetime:
    """Data e hora atuais, com fuso (*aware*).

    Args:
        tz: nome IANA do fuso (padrão: `get_settings().timezone`).

    Returns:
        `datetime` *aware* no fuso pedido.

    Raises:
        ConfigError: fuso inválido.
    """
    return datetime.now(_zone(tz))


def today(tz: str | None = None) -> date:
    """Data atual no fuso pedido (padrão: `get_settings().timezone`).

    Args:
        tz: nome IANA do fuso.

    Returns:
        Data de hoje nesse fuso.

    Raises:
        ConfigError: fuso inválido.
    """
    return now(tz).date()


def format_date(value: date | datetime, fmt: str = "%d/%m/%Y") -> str:
    """Formata uma data com `strftime` (padrão brasileiro `dd/mm/aaaa`).

    Args:
        value: data ou data e hora.
        fmt: formato do `strftime`.

    Returns:
        Texto formatado.
    """
    return value.strftime(fmt)


def parse_date(text: str, formats: Sequence[str] = DEFAULT_DATE_FORMATS) -> date:
    """Interpreta uma data, tentando cada formato em ordem (após `strip`).

    Args:
        text: data em texto (ex.: `"24/11/2026"` ou `"2026-11-24"`).
        formats: formatos do `strptime` tentados.

    Returns:
        Data interpretada.

    Raises:
        DateParseError: nenhum formato aceitou o texto (inclusive datas inexistentes, como
            `31/02/2026`); o contexto traz os formatos tentados.
    """
    cleaned = text.strip()
    for fmt in formats:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    raise DateParseError(f"Data inválida: '{text}'", context={"formatos": list(formats)})


def parse_datetime(
    text: str, formats: Sequence[str] = DEFAULT_DATETIME_FORMATS, tz: str | None = None
) -> datetime:
    """Interpreta data e hora, tentando cada formato em ordem (após `strip`).

    Valores sem fuso recebem o fuso `tz`; valores com fuso (`%z`) são convertidos para ele.

    Args:
        text: data e hora em texto.
        formats: formatos do `strptime` tentados.
        tz: nome IANA do fuso (padrão: `get_settings().timezone`).

    Returns:
        `datetime` *aware* no fuso pedido.

    Raises:
        DateParseError: nenhum formato aceitou o texto.
        ConfigError: fuso inválido.
    """
    zone = _zone(tz)
    cleaned = text.strip()
    for fmt in formats:
        try:
            parsed = datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=zone)
        return parsed.astimezone(zone)
    raise DateParseError(f"Data e hora inválidas: '{text}'", context={"formatos": list(formats)})


def is_weekend(value: date) -> bool:
    """Indica se a data cai no sábado ou no domingo.

    Args:
        value: data.

    Returns:
        True para sábado e domingo.
    """
    return value.weekday() >= _SATURDAY


def is_business_day(value: date, holidays: Iterable[date] | None = None) -> bool:
    """Indica se a data é dia útil (segunda a sexta, fora de `holidays`).

    Args:
        value: data.
        holidays: feriados a excluir (ex.: `brazil_holidays(2026)`).

    Returns:
        True se for dia útil.
    """
    return not is_weekend(value) and _as_date(value) not in _holiday_set(holidays)


def _step_business_days(value: date, days: int, holidays: frozenset[date]) -> date:
    """Anda `days` dias úteis (para trás se negativo) a partir de `value`."""
    step = _ONE_DAY if days > 0 else -_ONE_DAY
    current = value
    remaining = abs(days)
    while remaining:
        current += step
        if not is_weekend(current) and _as_date(current) not in holidays:
            remaining -= 1
    return current


def add_business_days(value: date, days: int, holidays: Iterable[date] | None = None) -> date:
    """Soma (ou subtrai, se negativo) dias úteis a uma data.

    Com `days == 0`, devolve `value` se for dia útil; senão, o próximo dia útil. Um `datetime`
    mantém o horário e o fuso.

    Args:
        value: data de partida.
        days: quantidade de dias úteis.
        holidays: feriados a excluir.

    Returns:
        Data resultante.
    """
    holiday_set = _holiday_set(holidays)
    if days == 0:
        if is_business_day(value, holiday_set):
            return value
        return _step_business_days(value, 1, holiday_set)
    return _step_business_days(value, days, holiday_set)


def next_business_day(value: date, holidays: Iterable[date] | None = None) -> date:
    """Primeiro dia útil estritamente posterior a `value`.

    Args:
        value: data de partida.
        holidays: feriados a excluir.

    Returns:
        Próximo dia útil.
    """
    return _step_business_days(value, 1, _holiday_set(holidays))


def previous_business_day(value: date, holidays: Iterable[date] | None = None) -> date:
    """Último dia útil estritamente anterior a `value`.

    Args:
        value: data de partida.
        holidays: feriados a excluir.

    Returns:
        Dia útil anterior.
    """
    return _step_business_days(value, -1, _holiday_set(holidays))


def business_days_between(start: date, end: date, holidays: Iterable[date] | None = None) -> int:
    """Conta os dias úteis no intervalo `(start, end]` (o horário de um `datetime` é ignorado).

    Args:
        start: início (exclusivo).
        end: fim (inclusivo).
        holidays: feriados a excluir.

    Returns:
        Quantidade de dias úteis; negativa quando `start > end` (intervalo `(end, start]`).
    """
    start, end = _as_date(start), _as_date(end)
    if start > end:
        return -business_days_between(end, start, holidays)
    holiday_set = _holiday_set(holidays)
    count = 0
    current = start
    while current < end:
        current += _ONE_DAY
        if not is_weekend(current) and current not in holiday_set:
            count += 1
    return count


def brazil_holidays(year: int | Iterable[int], state: str | None = None) -> set[date]:
    """Feriados nacionais (e estaduais, com `state`) do Brasil (`holidays.Brazil`).

    A classe é importada de `holidays.countries.brazil`, o mesmo `holidays.Brazil` sem o
    carregamento preguiçoso do pacote (que o mypy não enxerga).

    Args:
        year: ano ou anos.
        state: sigla da UF (ex.: `"SP"`), para incluir os feriados estaduais.

    Returns:
        Datas dos feriados.

    Raises:
        ConfigError: UF inválida.
    """
    years = [year] if isinstance(year, int) else list(year)
    subdiv = state.strip().upper() if state else None
    try:
        calendar_br = Brazil(years=years, subdiv=subdiv)
    except NotImplementedError as exc:
        raise ConfigError(f"UF inválida para feriados estaduais: '{state}'") from exc
    return set(calendar_br.keys())


def first_day_of_month(value: date) -> date:
    """Primeiro dia do mês de `value`.

    Args:
        value: data de referência.

    Returns:
        Data com dia 1.
    """
    return value.replace(day=1)


def last_day_of_month(value: date) -> date:
    """Último dia do mês de `value` (considera anos bissextos).

    Args:
        value: data de referência.

    Returns:
        Data com o último dia do mês.
    """
    return value.replace(day=calendar.monthrange(value.year, value.month)[1])


def add_months(value: date, months: int) -> date:
    """Soma (ou subtrai) meses, ajustando o dia ao último dia do mês destino quando preciso.

    Args:
        value: data de partida.
        months: quantidade de meses (negativa para voltar).

    Returns:
        Data resultante (ex.: 31/01 + 1 mês → 28/02 ou 29/02).
    """
    year, month_index = divmod(value.year * 12 + value.month - 1 + months, 12)
    month = month_index + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def month_name_pt(month: int) -> str:
    """Nome do mês em português, em minúsculas.

    Args:
        month: número do mês (1 a 12).

    Returns:
        Nome do mês (ex.: `"março"`).

    Raises:
        ValueError: mês fora de 1 a 12.
    """
    if not 1 <= month <= len(MONTH_NAMES_PT):
        raise ValueError(f"Mês inválido: {month} (esperado de 1 a 12)")
    return MONTH_NAMES_PT[month - 1]


def weekday_name_pt(value: date) -> str:
    """Nome do dia da semana em português, em minúsculas.

    Args:
        value: data.

    Returns:
        Nome do dia (ex.: `"sexta-feira"`).
    """
    return WEEKDAY_NAMES_PT[value.weekday()]


def format_duration(seconds: float) -> str:
    """Formata uma duração como `'HH:MM:SS'` (arredonda para baixo; horas podem passar de 99).

    Args:
        seconds: duração em segundos (negativa recebe o prefixo `-`).

    Returns:
        Duração formatada (ex.: `3725.4` → `"01:02:05"`).
    """
    sign = "-" if seconds < 0 else ""
    total = math.floor(abs(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{sign}{hours:02d}:{minutes:02d}:{secs:02d}"


def elapsed_seconds(start: datetime) -> float:
    """Segundos decorridos desde `start` (`datetime.now(start.tzinfo) - start`).

    Args:
        start: instante inicial (*aware* ou *naive*).

    Returns:
        Segundos decorridos.
    """
    return (datetime.now(start.tzinfo) - start).total_seconds()
