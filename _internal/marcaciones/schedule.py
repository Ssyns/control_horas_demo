"""Plantillas de horario semanal (20, 30 y 40 horas)."""

from __future__ import annotations

from datetime import date

from .models import CalendarOverride, ScheduleSettings, WeekSchedule

MESES_ES: tuple[str, ...] = (
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
)

DIAS_SEMANA: tuple[str, ...] = (
    "Lunes",
    "Martes",
    "Miércoles",
    "Jueves",
    "Viernes",
    "Sábado",
    "Domingo",
)

# Plantillas editables: son solo un punto de partida, el usuario puede
# ajustar las horas de cada día en la pantalla de configuración.
PRESETS: dict[int, dict[int, float]] = {
    # Tu horario actual: Miércoles 5 h, Jueves 5 h, Domingo 10 h.
    20: {0: 0.0, 1: 0.0, 2: 5.0, 3: 5.0, 4: 0.0, 5: 0.0, 6: 10.0},
    # Plantilla genérica de referencia (lunes a viernes).
    30: {0: 6.0, 1: 6.0, 2: 6.0, 3: 6.0, 4: 6.0, 5: 0.0, 6: 0.0},
    40: {0: 8.0, 1: 8.0, 2: 8.0, 3: 8.0, 4: 8.0, 5: 0.0, 6: 0.0},
}


def preset(contrato_horas: int) -> ScheduleSettings:
    """Configuración inicial para un tipo de contrato (20, 30 o 40 h)."""
    horas = dict(PRESETS.get(contrato_horas, PRESETS[20]))
    return ScheduleSettings(
        contrato_horas=contrato_horas,
        horas_por_dia=horas,
        entrada_esperada_por_dia={dia: None for dia in range(7)},
        tolerancia_minutos=0,
    )


def default_settings() -> ScheduleSettings:
    """Configuración por defecto: contrato de 20 h semanales."""
    return preset(20)


def resolve_expected(
    dia: date,
    schedule: ScheduleSettings,
    override: CalendarOverride | None,
    week_schedule: WeekSchedule | None = None,
) -> tuple[int, str, bool]:
    """Minutos esperados de una fecha.

    Prioridad: excepción de calendario > horario propio de la semana >
    horario semanal base.

    Devuelve (minutos_esperados, fuente, es_excepcion).
    """
    if override is not None:
        if override.tipo == "sin_turno":
            return 0, "calendario_sin_turno", True
        return int(round(override.horas_esperadas * 60)), "calendario_normal", True
    if week_schedule is not None:
        return week_schedule.minutos_esperados(dia), "horario_semana", False
    return schedule.minutos_esperados(dia), "horario_semanal", False
