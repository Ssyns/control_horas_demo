"""Persistencia local en SQLite de las marcaciones."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from .models import CalendarOverride, ParsedMark, ScheduleSettings, WeekSchedule
from .schedule import default_settings

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS marcas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gmail_id TEXT UNIQUE,
    message_id TEXT UNIQUE,
    fecha TEXT NOT NULL,
    hora TEXT NOT NULL,
    fecha_hora TEXT NOT NULL,
    tipo TEXT NOT NULL CHECK (tipo IN ('Ingreso', 'Salida')),
    ubicacion TEXT,
    sincronizado_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_marcas_fecha ON marcas(fecha);
CREATE TABLE IF NOT EXISTS ajustes (
    clave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS calendario_turnos (
    fecha TEXT PRIMARY KEY,
    tipo TEXT NOT NULL CHECK (tipo IN ('normal', 'sin_turno')),
    horas_esperadas REAL NOT NULL DEFAULT 0,
    nota TEXT,
    actualizado_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS horarios_semana (
    semana TEXT PRIMARY KEY,
    horas_por_dia TEXT NOT NULL,
    nota TEXT,
    actualizado_at TEXT NOT NULL
);
"""


class Database:
    """Base de datos local de marcaciones."""

    def __init__(self, ruta: Path) -> None:
        self.ruta = ruta

    @contextmanager
    def _conexion(self) -> Iterator[sqlite3.Connection]:
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        conexion = sqlite3.connect(self.ruta)
        conexion.row_factory = sqlite3.Row
        try:
            yield conexion
            conexion.commit()
        finally:
            conexion.close()

    def inicializar(self) -> None:
        """Crea las tablas si no existen."""
        with self._conexion() as conexion:
            conexion.executescript(_ESQUEMA)

    def insertar_marcas(self, marcas: list[ParsedMark]) -> tuple[int, int]:
        """Inserta marcaciones nuevas ignorando duplicados.

        Devuelve (insertadas, omitidas). La deduplicación usa el id de
        Gmail y el Message-ID del correo.
        """
        insertadas = 0
        ahora = datetime.now().isoformat(timespec="seconds")
        with self._conexion() as conexion:
            for marca in marcas:
                cursor = conexion.execute(
                    """
                    INSERT OR IGNORE INTO marcas
                        (gmail_id, message_id, fecha, hora, fecha_hora, tipo,
                         ubicacion, sincronizado_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        marca.gmail_id,
                        marca.message_id,
                        marca.fecha.isoformat(),
                        marca.hora.isoformat(),
                        marca.fecha_hora.isoformat(),
                        marca.tipo,
                        marca.ubicacion,
                        ahora,
                    ),
                )
                if cursor.rowcount > 0:
                    insertadas += 1
        return insertadas, len(marcas) - insertadas

    def marcas_entre(self, inicio: date, fin: date) -> list[ParsedMark]:
        """Marcaciones entre dos fechas (inclusive), ordenadas."""
        with self._conexion() as conexion:
            filas = conexion.execute(
                """
                SELECT gmail_id, message_id, fecha, hora, fecha_hora, tipo, ubicacion
                FROM marcas WHERE fecha BETWEEN ? AND ?
                ORDER BY fecha_hora, id
                """,
                (inicio.isoformat(), fin.isoformat()),
            ).fetchall()
        resultado: list[ParsedMark] = []
        for fila in filas:
            fecha_hora = datetime.fromisoformat(fila["fecha_hora"])
            resultado.append(
                ParsedMark(
                    tipo=fila["tipo"],
                    fecha=fecha_hora.date(),
                    hora=fecha_hora.time(),
                    ubicacion=fila["ubicacion"],
                    gmail_id=fila["gmail_id"],
                    message_id=fila["message_id"],
                )
            )
        return resultado

    def guardar_excepcion(self, excepcion: CalendarOverride) -> None:
        """Marca un turno puntual o un día sin turno para una fecha."""
        if excepcion.tipo not in {"normal", "sin_turno"}:
            raise ValueError("Tipo de excepción no válido.")
        if excepcion.tipo == "normal" and excepcion.horas_esperadas <= 0:
            raise ValueError("Un turno normal debe tener horas esperadas mayores a 0.")
        self.inicializar()
        with self._conexion() as conexion:
            conexion.execute(
                """
                INSERT OR REPLACE INTO calendario_turnos
                    (fecha, tipo, horas_esperadas, nota, actualizado_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    excepcion.fecha.isoformat(),
                    excepcion.tipo,
                    0.0 if excepcion.tipo == "sin_turno" else excepcion.horas_esperadas,
                    excepcion.nota or None,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )

    def borrar_excepcion(self, fecha: date) -> None:
        """Elimina la excepción de una fecha (vuelve al horario semanal)."""
        self.inicializar()
        with self._conexion() as conexion:
            conexion.execute(
                "DELETE FROM calendario_turnos WHERE fecha = ?",
                (fecha.isoformat(),),
            )

    def obtener_excepcion(self, fecha: date) -> CalendarOverride | None:
        """Excepción de calendario de una fecha, si existe."""
        return self.excepciones_entre(fecha, fecha).get(fecha)

    def excepciones_entre(
        self, inicio: date, fin: date
    ) -> dict[date, CalendarOverride]:
        """Excepciones de calendario entre dos fechas (inclusive)."""
        self.inicializar()
        with self._conexion() as conexion:
            filas = conexion.execute(
                """
                SELECT fecha, tipo, horas_esperadas, nota FROM calendario_turnos
                WHERE fecha BETWEEN ? AND ? ORDER BY fecha
                """,
                (inicio.isoformat(), fin.isoformat()),
            ).fetchall()
        return {
            date.fromisoformat(fila["fecha"]): CalendarOverride(
                fecha=date.fromisoformat(fila["fecha"]),
                tipo=fila["tipo"],
                horas_esperadas=float(fila["horas_esperadas"]),
                nota=fila["nota"],
            )
            for fila in filas
        }

    def todas_las_marcas(self) -> list[ParsedMark]:
        """Todas las marcaciones guardadas, ordenadas por fecha/hora."""
        with self._conexion() as conexion:
            filas = conexion.execute(
                """
                SELECT gmail_id, message_id, fecha, hora, fecha_hora, tipo, ubicacion
                FROM marcas ORDER BY fecha_hora, id
                """
            ).fetchall()
        resultado: list[ParsedMark] = []
        for fila in filas:
            fecha_hora = datetime.fromisoformat(fila["fecha_hora"])
            resultado.append(
                ParsedMark(
                    tipo=fila["tipo"],
                    fecha=fecha_hora.date(),
                    hora=fecha_hora.time(),
                    ubicacion=fila["ubicacion"],
                    gmail_id=fila["gmail_id"],
                    message_id=fila["message_id"],
                )
            )
        return resultado

    def todas_excepciones(self) -> dict[date, CalendarOverride]:
        """Todas las excepciones de calendario guardadas."""
        return self.excepciones_entre(date.min, date.max)

    def guardar_horario_semana(self, semana: WeekSchedule) -> None:
        """Guarda el horario propio de una semana (reemplaza el anterior)."""
        if semana.inicio.weekday() != 0:
            raise ValueError("La semana debe comenzar un lunes.")
        for dia, horas in semana.horas_por_dia.items():
            if dia not in range(7):
                raise ValueError("Día de la semana no válido.")
            if horas < 0 or horas > 24:
                raise ValueError("Las horas por día deben estar entre 0 y 24.")
        self.inicializar()
        with self._conexion() as conexion:
            conexion.execute(
                """
                INSERT OR REPLACE INTO horarios_semana
                    (semana, horas_por_dia, nota, actualizado_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    semana.inicio.isoformat(),
                    json.dumps({str(k): v for k, v in semana.horas_por_dia.items()}),
                    semana.nota or None,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )

    def borrar_horario_semana(self, inicio: date) -> None:
        """Elimina el horario propio de una semana (vuelve al horario base)."""
        self.inicializar()
        with self._conexion() as conexion:
            conexion.execute(
                "DELETE FROM horarios_semana WHERE semana = ?",
                (inicio.isoformat(),),
            )

    def obtener_horario_semana(self, inicio: date) -> WeekSchedule | None:
        """Horario propio de la semana que empieza en `inicio` (lunes), si existe."""
        return self.horarios_semana_entre(inicio, inicio + timedelta(days=6)).get(inicio)

    def horarios_semana_entre(
        self, inicio: date, fin: date
    ) -> dict[date, WeekSchedule]:
        """Horarios propios de las semanas que empiezan entre dos fechas.

        La clave del diccionario es el lunes de cada semana.
        """
        self.inicializar()
        with self._conexion() as conexion:
            filas = conexion.execute(
                """
                SELECT semana, horas_por_dia, nota FROM horarios_semana
                WHERE semana BETWEEN ? AND ? ORDER BY semana
                """,
                (inicio.isoformat(), fin.isoformat()),
            ).fetchall()
        resultado: dict[date, WeekSchedule] = {}
        for fila in filas:
            semana = date.fromisoformat(fila["semana"])
            resultado[semana] = WeekSchedule.from_dict(
                semana,
                {"horas_por_dia": json.loads(fila["horas_por_dia"]), "nota": fila["nota"]},
            )
        return resultado

    def todos_los_horarios_semana(self) -> dict[date, WeekSchedule]:
        """Todos los horarios de semana guardados, con el lunes como clave."""
        return self.horarios_semana_entre(date.min, date.max)

    def contar_marcas(self) -> int:
        """Cantidad total de marcaciones guardadas."""
        with self._conexion() as conexion:
            fila = conexion.execute("SELECT COUNT(*) AS total FROM marcas").fetchone()
        return int(fila["total"])

    def _obtener_ajuste(self, clave: str) -> str | None:
        self.inicializar()
        with self._conexion() as conexion:
            fila = conexion.execute(
                "SELECT valor FROM ajustes WHERE clave = ?", (clave,)
            ).fetchone()
        return fila["valor"] if fila else None

    def _guardar_ajuste(self, clave: str, valor: str) -> None:
        self.inicializar()
        with self._conexion() as conexion:
            conexion.execute(
                "INSERT OR REPLACE INTO ajustes (clave, valor) VALUES (?, ?)",
                (clave, valor),
            )

    def guardar_horario(self, horario: ScheduleSettings) -> None:
        """Persiste la configuración de horario."""
        self._guardar_ajuste("horario", json.dumps(horario.to_dict()))

    def cargar_horario(self) -> ScheduleSettings:
        """Carga la configuración de horario guardada o la de por defecto."""
        crudo = self._obtener_ajuste("horario")
        if not crudo:
            return default_settings()
        return ScheduleSettings.from_dict(json.loads(crudo))

    def obtener_ultima_sincronizacion(self) -> datetime | None:
        """Fecha/hora de la última sincronización exitosa, si existe."""
        crudo = self._obtener_ajuste("ultima_sincronizacion")
        return datetime.fromisoformat(crudo) if crudo else None

    def guardar_sincronizacion(self, momento: datetime) -> None:
        """Registra la fecha/hora de una sincronización exitosa."""
        self._guardar_ajuste("ultima_sincronizacion", momento.isoformat(timespec="seconds"))
