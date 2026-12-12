"""Modelos de datos del control de marcaciones."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta


@dataclass(frozen=True, slots=True)
class ParsedMark:
    """Una marcación extraída de un correo de GeoVictoria."""

    tipo: str  # "Ingreso" o "Salida"
    fecha: date
    hora: time
    ubicacion: str | None = None
    gmail_id: str | None = None
    message_id: str | None = None

    @property
    def fecha_hora(self) -> datetime:
        """Fecha y hora locales de la marcación."""
        return datetime.combine(self.fecha, self.hora)


@dataclass(frozen=True, slots=True)
class CalendarOverride:
    """Excepción de horario para una fecha concreta del calendario.

    tipo: "normal" (turno programado ese día, con sus horas esperadas) o
    "sin_turno" (día libre puntual, aunque el horario base lo programe).
    """

    fecha: date
    tipo: str
    horas_esperadas: float = 0.0
    nota: str | None = None


@dataclass(frozen=True, slots=True)
class Segment:
    """Tramo trabajado entre un ingreso y su salida siguiente."""

    inicio: datetime
    fin: datetime

    @property
    def minutos(self) -> int:
        """Duración del tramo en minutos."""
        return int((self.fin - self.inicio).total_seconds() // 60)


@dataclass(frozen=True, slots=True)
class DaySummary:
    """Resumen de marcaciones de un día."""

    fecha: date
    marcas: tuple[ParsedMark, ...]
    segmentos: tuple[Segment, ...]
    minutos_trabajados: int
    minutos_colacion: int | None
    minutos_esperados: int
    minutos_tardanza: int
    anomalias: tuple[str, ...]
    estado: str
    minutos_normales: int = 0
    minutos_extra: int = 0
    es_dia_programado: bool = False
    es_turno_extra: bool = False
    es_excepcion: bool = False
    fuente_asignacion: str = "horario_semanal"

    @property
    def diferencia_minutos(self) -> int:
        """Minutos trabajados menos minutos esperados."""
        return self.minutos_trabajados - self.minutos_esperados

    def marca_en_posicion(self, indice: int) -> ParsedMark | None:
        """Marcación según el orden del día (0=entrada, 1=salida colación...)."""
        if 0 <= indice < len(self.marcas):
            return self.marcas[indice]
        return None


@dataclass(frozen=True, slots=True)
class MonthTotal:
    """Totales de un mes calendario dentro del rango con marcaciones."""

    anio: int
    mes: int
    minutos_trabajados: int = 0
    minutos_esperados: int = 0
    minutos_normales: int = 0
    minutos_extra: int = 0


@dataclass(frozen=True, slots=True)
class PeriodTotals:
    """Totales acumulados de un rango de fechas con marcaciones."""

    minutos_trabajados: int = 0
    minutos_esperados: int = 0
    minutos_normales: int = 0
    minutos_extra: int = 0


@dataclass(frozen=True, slots=True)
class WeekSummary:
    """Resumen de una semana lunes-domingo."""

    inicio: date
    dias: tuple[DaySummary, ...]
    minutos_trabajados: int
    minutos_esperados: int
    minutos_extra_diario: int
    minutos_deficit_diario: int
    dias_completos: int
    dias_incompletos: int
    minutos_normales: int = 0

    @property
    def minutos_extra_clasificados(self) -> int:
        """Horas extras según la clasificación normal/extra de cada día."""
        return self.minutos_extra_diario

    @property
    def fin(self) -> date:
        """Domingo de la semana."""
        return self.inicio + timedelta(days=6)

    @property
    def diferencia_minutos(self) -> int:
        """Minutos trabajados menos minutos esperados en la semana."""
        return self.minutos_trabajados - self.minutos_esperados


def _parse_hora(texto: str) -> time:
    partes = texto.split(":")
    if len(partes) == 2:
        return time(int(partes[0]), int(partes[1]))
    return time(int(partes[0]), int(partes[1]), int(partes[2]))


@dataclass
class ScheduleSettings:
    """Horario semanal esperado: horas por día de semana (0=lunes ... 6=domingo)."""

    contrato_horas: int
    horas_por_dia: dict[int, float]
    entrada_esperada_por_dia: dict[int, str | None]
    tolerancia_minutos: int = 0

    @property
    def minutos_esperados_semanales(self) -> int:
        """Total de minutos esperados en la semana."""
        return int(round(sum(self.horas_por_dia.values()) * 60))

    def minutos_esperados(self, dia: date) -> int:
        """Minutos esperados para una fecha concreta."""
        return int(round(self.horas_por_dia.get(dia.weekday(), 0.0) * 60))

    def entrada_esperada(self, dia: date) -> time | None:
        """Hora de entrada esperada para una fecha, si está configurada."""
        texto = self.entrada_esperada_por_dia.get(dia.weekday())
        if not texto:
            return None
        return _parse_hora(texto)

    def to_dict(self) -> dict[str, object]:
        """Serializa la configuración para persistirla."""
        return {
            "contrato_horas": self.contrato_horas,
            "horas_por_dia": {str(k): v for k, v in self.horas_por_dia.items()},
            "entrada_esperada_por_dia": {
                str(k): v for k, v in self.entrada_esperada_por_dia.items()
            },
            "tolerancia_minutos": self.tolerancia_minutos,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> ScheduleSettings:
        """Reconstruye la configuración desde el formato persistido."""
        horas = {
            int(k): float(v) for k, v in dict(data.get("horas_por_dia", {})).items()  # type: ignore[arg-type]
        }
        entradas = {
            int(k): (str(v) if v else None)
            for k, v in dict(data.get("entrada_esperada_por_dia", {})).items()  # type: ignore[arg-type]
        }
        for dia in range(7):
            horas.setdefault(dia, 0.0)
            entradas.setdefault(dia, None)
        return cls(
            contrato_horas=int(data.get("contrato_horas", 20)),  # type: ignore[arg-type]
            horas_por_dia=horas,
            entrada_esperada_por_dia=entradas,
            tolerancia_minutos=int(data.get("tolerancia_minutos", 0)),  # type: ignore[arg-type]
        )
