"""Control semanal de horas desde las marcaciones de GeoVictoria (Gmail)."""

from .calculator import (
    monday_of,
    monthly_total_for_month,
    monthly_totals,
    summarize_day,
    summarize_week,
    totalizar_marcas,
)
from .models import (
    CalendarOverride,
    MonthTotal,
    ParsedMark,
    PeriodTotals,
    ScheduleSettings,
    WeekSchedule,
)

__all__ = [
    "CalendarOverride",
    "MonthTotal",
    "ParsedMark",
    "PeriodTotals",
    "ScheduleSettings",
    "WeekSchedule",
    "monday_of",
    "monthly_total_for_month",
    "monthly_totals",
    "summarize_day",
    "summarize_week",
    "totalizar_marcas",
]
