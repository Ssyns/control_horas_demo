"""Vista mensual de turnos: horario esperado efectivo y horas reales."""

from __future__ import annotations

import calendar as calendario_modulo
from dataclasses import dataclass
from datetime import date

from .calculator import summarize_day
from .models import CalendarOverride, DaySummary, ParsedMark, ScheduleSettings
from .schedule import MESES_ES, resolve_expected

__all__ = ["MESES_ES", "MonthCell", "build_month", "cell_for_date"]


@dataclass(frozen=True, slots=True)
class MonthCell:
    """Un día del calendario mensual con su turno efectivo y su resumen."""

    fecha: date
    resumen: DaySummary
    nota: str | None = None

    @property
    def estado(self) -> str:
        """normal | extra | incompleto | programado_sin_registro | libre"""
        resumen = self.resumen
        if resumen.anomalias or resumen.estado == "sin_tramos":
            return "incompleto"
        if resumen.es_turno_extra:
            return "extra"
        if resumen.es_dia_programado and not resumen.marcas:
            return "programado_sin_registro"
        if resumen.marcas:
            return "normal"
        return "libre"


def build_month(
    anio: int,
    mes: int,
    marks: list[ParsedMark],
    schedule: ScheduleSettings,
    overrides: dict[date, CalendarOverride] | None = None,
) -> tuple[MonthCell, ...]:
    """Celdas del mes en orden cronológico, con horario efectivo por fecha."""
    excepciones = overrides or {}
    ultimo_dia = calendario_modulo.monthrange(anio, mes)[1]
    por_dia: dict[date, list[ParsedMark]] = {}
    for marca in marks:
        por_dia.setdefault(marca.fecha, []).append(marca)

    celdas: list[MonthCell] = []
    for numero in range(1, ultimo_dia + 1):
        fecha = date(anio, mes, numero)
        excepcion = excepciones.get(fecha)
        esperado, fuente, es_excepcion = resolve_expected(fecha, schedule, excepcion)
        entrada = None if es_excepcion else schedule.entrada_esperada(fecha)
        resumen = summarize_day(
            fecha=fecha,
            marks=por_dia.get(fecha, []),
            expected_minutes=esperado,
            expected_entry=entrada,
            tolerance_minutes=schedule.tolerancia_minutos,
            fuente_asignacion=fuente,
            es_excepcion=es_excepcion,
        )
        celdas.append(
            MonthCell(
                fecha=fecha,
                resumen=resumen,
                nota=excepcion.nota if excepcion else None,
            )
        )
    return tuple(celdas)


def cell_for_date(
    fecha: date,
    marks: list[ParsedMark],
    schedule: ScheduleSettings,
    overrides: dict[date, CalendarOverride] | None = None,
) -> MonthCell:
    """Celda de una fecha concreta fuera del mes visible."""
    mes = build_month(fecha.year, fecha.month, marks, schedule, overrides)
    for celda in mes:
        if celda.fecha == fecha:
            return celda
    raise AssertionError("La fecha pedida no está en su propio mes")  # pragma: no cover
