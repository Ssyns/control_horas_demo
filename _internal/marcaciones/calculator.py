"""Cálculo de horas a partir de las marcaciones.

Regla del día: 4 marcaciones — Ingreso, Salida (colación), Ingreso, Salida.
Las horas trabajadas son la suma de los tramos ingreso→salida; la colación
se descuenta por su duración real (tiempo entre la 1ª salida y el 2º ingreso).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta

from .models import (
    CalendarOverride,
    DaySummary,
    MonthTotal,
    ParsedMark,
    PeriodTotals,
    ScheduleSettings,
    Segment,
    WeekSchedule,
    WeekSummary,
)
from .schedule import resolve_expected


def _minutos(desde: datetime, hasta: datetime) -> int:
    return int((hasta - desde).total_seconds() // 60)


def summarize_day(
    fecha: date,
    marks: list[ParsedMark],
    expected_minutes: int,
    expected_entry: time | None = None,
    tolerance_minutes: int = 0,
    fuente_asignacion: str = "horario_semanal",
    es_excepcion: bool = False,
) -> DaySummary:
    """Resume las marcaciones de un día en tramos trabajados y anomalías."""
    ordenadas = sorted(
        (m for m in marks if m.fecha == fecha), key=lambda m: m.fecha_hora
    )
    segmentos: list[Segment] = []
    anomalias: list[str] = []
    pendiente: ParsedMark | None = None
    for marca in ordenadas:
        if marca.tipo == "Ingreso":
            if pendiente is not None:
                anomalias.append("Ingreso sin salida previa")
            pendiente = marca
        else:  # Salida
            if pendiente is None:
                anomalias.append("Salida sin ingreso previo")
            else:
                segmentos.append(
                    Segment(inicio=pendiente.fecha_hora, fin=marca.fecha_hora)
                )
                pendiente = None
    if pendiente is not None:
        anomalias.append("Sin salida registrada")

    minutos_trabajados = sum(s.minutos for s in segmentos)
    minutos_colacion: int | None = None
    if len(segmentos) >= 2:
        minutos_colacion = max(0, _minutos(segmentos[0].fin, segmentos[1].inicio))

    minutos_tardanza = 0
    if expected_entry is not None and ordenadas and ordenadas[0].tipo == "Ingreso":
        esperado_dt = datetime.combine(fecha, expected_entry) + timedelta(
            minutes=tolerance_minutes
        )
        if ordenadas[0].fecha_hora > esperado_dt:
            minutos_tardanza = _minutos(esperado_dt, ordenadas[0].fecha_hora)

    if not ordenadas:
        estado = "sin_marcas"
    elif len(ordenadas) == 4 and len(segmentos) == 2 and not anomalias:
        estado = "completo"
    elif segmentos:
        estado = "incompleto"
    else:
        estado = "sin_tramos"

    es_programado = expected_minutes > 0
    return DaySummary(
        fecha=fecha,
        marcas=tuple(ordenadas),
        segmentos=tuple(segmentos),
        minutos_trabajados=minutos_trabajados,
        minutos_colacion=minutos_colacion,
        minutos_esperados=expected_minutes,
        minutos_tardanza=minutos_tardanza,
        anomalias=tuple(anomalias),
        estado=estado,
        minutos_normales=min(minutos_trabajados, expected_minutes),
        minutos_extra=max(0, minutos_trabajados - expected_minutes),
        es_dia_programado=es_programado,
        es_turno_extra=not es_programado and minutos_trabajados > 0,
        es_excepcion=es_excepcion,
        fuente_asignacion=fuente_asignacion,
    )


def monday_of(day: date) -> date:
    """Lunes de la semana ISO que contiene a la fecha indicada."""
    return day - timedelta(days=day.weekday())


def summarize_week(
    marks: list[ParsedMark],
    week_start: date,
    schedule: ScheduleSettings,
    overrides: dict[date, CalendarOverride] | None = None,
    week_schedules: dict[date, WeekSchedule] | None = None,
) -> WeekSummary:
    """Resume una semana lunes-domingo contra el horario esperado.

    El horario efectivo de cada fecha puede venir de una excepción del
    calendario (turno puntual o día sin turno), del horario propio de esa
    semana, o de la plantilla semanal por día de semana (en ese orden).
    """
    if week_start.weekday() != 0:
        raise ValueError("La semana debe comenzar un lunes.")
    excepciones = overrides or {}
    horarios_semana = week_schedules or {}
    por_dia: dict[date, list[ParsedMark]] = defaultdict(list)
    fin = week_start + timedelta(days=6)
    for marca in marks:
        if week_start <= marca.fecha <= fin:
            por_dia[marca.fecha].append(marca)

    dias_list: list[DaySummary] = []
    for offset in range(7):
        fecha = week_start + timedelta(days=offset)
        esperado, fuente, es_excepcion = resolve_expected(
            fecha,
            schedule,
            excepciones.get(fecha),
            horarios_semana.get(week_start),
        )
        # La hora de entrada configurada solo aplica al horario base:
        # un turno puntual del calendario puede partir a otra hora.
        entrada = (
            None
            if es_excepcion
            else schedule.entrada_esperada(fecha)
        )
        dias_list.append(
            summarize_day(
                fecha=fecha,
                marks=por_dia.get(fecha, []),
                expected_minutes=esperado,
                expected_entry=entrada,
                tolerance_minutes=schedule.tolerancia_minutos,
                fuente_asignacion=fuente,
                es_excepcion=es_excepcion,
            )
        )
    dias = tuple(dias_list)
    return WeekSummary(
        inicio=week_start,
        dias=dias,
        minutos_trabajados=sum(d.minutos_trabajados for d in dias),
        minutos_esperados=sum(d.minutos_esperados for d in dias),
        minutos_extra_diario=sum(d.minutos_extra for d in dias),
        minutos_deficit_diario=sum(
            max(0, -d.diferencia_minutos) for d in dias
        ),
        dias_completos=sum(1 for d in dias if d.estado == "completo"),
        dias_incompletos=sum(
            1 for d in dias if d.estado in {"incompleto", "sin_tramos"}
        ),
        minutos_normales=sum(d.minutos_normales for d in dias),
    )


def totalizar_marcas(
    marks: list[ParsedMark],
    schedule: ScheduleSettings,
    overrides: dict[date, CalendarOverride] | None = None,
    week_schedules: dict[date, WeekSchedule] | None = None,
) -> PeriodTotals:
    """Totales entre la primera y la última marcación (esperado efectivo).

    Las horas extra históricas usan la misma clasificación que la semana:
    excedente sobre lo esperado en días de horario, y todo lo trabajado en
    días sin turno (incluidas las excepciones del calendario).
    """
    if not marks:
        return PeriodTotals()
    excepciones = overrides or {}
    horarios_semana = week_schedules or {}
    por_dia: dict[date, list[ParsedMark]] = defaultdict(list)
    for marca in marks:
        por_dia[marca.fecha].append(marca)
    inicio = min(por_dia)
    fin = max(por_dia)
    totales = PeriodTotals()
    for offset in range((fin - inicio).days + 1):
        fecha = inicio + timedelta(days=offset)
        esperado, _fuente, _excepcion = resolve_expected(
            fecha,
            schedule,
            excepciones.get(fecha),
            horarios_semana.get(monday_of(fecha)),
        )
        dia = summarize_day(
            fecha=fecha,
            marks=por_dia.get(fecha, []),
            expected_minutes=esperado,
        )
        totales = PeriodTotals(
            minutos_trabajados=totales.minutos_trabajados + dia.minutos_trabajados,
            minutos_esperados=totales.minutos_esperados + dia.minutos_esperados,
            minutos_normales=totales.minutos_normales + dia.minutos_normales,
            minutos_extra=totales.minutos_extra + dia.minutos_extra,
        )
    return totales


def monthly_total_for_month(
    marks: list[ParsedMark],
    schedule: ScheduleSettings,
    anio: int,
    mes: int,
    overrides: dict[date, CalendarOverride] | None = None,
    week_schedules: dict[date, WeekSchedule] | None = None,
) -> MonthTotal:
    """Totales de un mes concreto, aunque no tenga marcaciones en el rango.

    Las horas esperadas son las del horario efectivo de todos los días del
    mes; trabajadas/normales/extras salen solo de las marcaciones de ese mes.
    """
    import calendar as calendario_modulo

    excepciones = overrides or {}
    horarios_semana = week_schedules or {}
    ultimo_dia = calendario_modulo.monthrange(anio, mes)[1]
    por_dia: dict[date, list[ParsedMark]] = defaultdict(list)
    for marca in marks:
        if marca.fecha.year == anio and marca.fecha.month == mes:
            por_dia[marca.fecha].append(marca)
    total = MonthTotal(anio=anio, mes=mes)
    for numero in range(1, ultimo_dia + 1):
        fecha = date(anio, mes, numero)
        esperado, _fuente, _excepcion = resolve_expected(
            fecha,
            schedule,
            excepciones.get(fecha),
            horarios_semana.get(monday_of(fecha)),
        )
        dia = summarize_day(
            fecha=fecha,
            marks=por_dia.get(fecha, []),
            expected_minutes=esperado,
        )
        total = MonthTotal(
            anio=anio,
            mes=mes,
            minutos_trabajados=total.minutos_trabajados + dia.minutos_trabajados,
            minutos_esperados=total.minutos_esperados + dia.minutos_esperados,
            minutos_normales=total.minutos_normales + dia.minutos_normales,
            minutos_extra=total.minutos_extra + dia.minutos_extra,
        )
    return total


def monthly_totals(
    marks: list[ParsedMark],
    schedule: ScheduleSettings,
    overrides: dict[date, CalendarOverride] | None = None,
    week_schedules: dict[date, WeekSchedule] | None = None,
) -> tuple[MonthTotal, ...]:
    """Totales por mes calendario dentro del rango primera→última marcación.

    La suma de todos los meses coincide con `totalizar_marcas`: los meses
    extremos van recortados a la primera/última fecha con marcaciones y los
    meses intermedios sin marcas aparecen con horas trabajadas en cero.
    """
    if not marks:
        return ()
    excepciones = overrides or {}
    horarios_semana = week_schedules or {}
    por_dia: dict[date, list[ParsedMark]] = defaultdict(list)
    for marca in marks:
        por_dia[marca.fecha].append(marca)
    inicio = min(por_dia)
    fin = max(por_dia)

    acumulados: dict[tuple[int, int], MonthTotal] = {}
    for offset in range((fin - inicio).days + 1):
        fecha = inicio + timedelta(days=offset)
        clave = (fecha.year, fecha.month)
        base = acumulados.get(clave, MonthTotal(anio=fecha.year, mes=fecha.month))
        esperado, _fuente, _excepcion = resolve_expected(
            fecha,
            schedule,
            excepciones.get(fecha),
            horarios_semana.get(monday_of(fecha)),
        )
        dia = summarize_day(
            fecha=fecha,
            marks=por_dia.get(fecha, []),
            expected_minutes=esperado,
        )
        acumulados[clave] = MonthTotal(
            anio=base.anio,
            mes=base.mes,
            minutos_trabajados=base.minutos_trabajados + dia.minutos_trabajados,
            minutos_esperados=base.minutos_esperados + dia.minutos_esperados,
            minutos_normales=base.minutos_normales + dia.minutos_normales,
            minutos_extra=base.minutos_extra + dia.minutos_extra,
        )
    return tuple(acumulados[clave] for clave in sorted(acumulados))
