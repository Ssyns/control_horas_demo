"""Generación del reporte semanal (Excel) de horas trabajadas."""

from __future__ import annotations

from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .models import (
    CalendarOverride,
    DaySummary,
    MonthTotal,
    ParsedMark,
    WeekSummary,
)
from .schedule import DIAS_SEMANA, MESES_ES

_ENCABEZADO_FILL = PatternFill("solid", fgColor="1F4E79")
_ENCABEZADO_FONT = Font(bold=True, color="FFFFFF")
_EXTRA_FILL = PatternFill("solid", fgColor="FFD60A")


def _horas(minutos: int) -> float:
    return round(minutos / 60, 2)


def formatear_horas(minutos: int) -> str:
    """Horas compactas: máx. 2 decimales sin ceros de relleno (1,5 h · 8 h · 0 h)."""
    signo = "-" if minutos < 0 else ""
    texto = f"{round(abs(minutos) / 60, 2):.2f}".rstrip("0").rstrip(".")
    return f"{signo}{texto.replace('.', ',')} h"


def formatear_faltan_sobran(minutos: int) -> str:
    """Diferencia vs horario en lenguaje simple, sin signos negativos.

    'Faltan 25 h', 'Sobran 8 h' o 'Exacto'.
    """
    if minutos < 0:
        return f"Faltan {formatear_horas(abs(minutos))}"
    if minutos > 0:
        return f"Sobran {formatear_horas(minutos)}"
    return "Exacto"


def formatear_numero_horas(valor: object) -> str:
    """Como formatear_horas, pero sin la unidad y para celdas numéricas."""
    if valor is None:
        return ""
    try:
        numero = float(valor)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return str(valor)
    texto = f"{numero:.2f}".rstrip("0").rstrip(".")
    return texto.replace(".", ",")


def _fmt_hora(marca: ParsedMark | None) -> str:
    return marca.hora.strftime("%H:%M:%S") if marca else ""


def weekly_rows(summary: WeekSummary) -> list[dict[str, object]]:
    """Filas del resumen diario de la semana, listas para tabla o Excel."""
    filas: list[dict[str, object]] = []
    for dia in summary.dias:
        filas.append(
            {
                "Fecha": dia.fecha.isoformat(),
                "Día": DIAS_SEMANA[dia.fecha.weekday()],
                "Entrada": _fmt_hora(dia.marca_en_posicion(0)),
                "Salida colación": _fmt_hora(dia.marca_en_posicion(1)),
                "Entrada colación": _fmt_hora(dia.marca_en_posicion(2)),
                "Salida": _fmt_hora(dia.marca_en_posicion(3)),
                "Colación (min)": dia.minutos_colacion,
                "Día programado": "Sí" if dia.es_dia_programado else "No",
                "Horas trabajadas": _horas(dia.minutos_trabajados),
                "Horas en turnos programados": _horas(dia.minutos_normales),
                "Horas extras": _horas(dia.minutos_extra),
                "Faltan / Sobran": formatear_faltan_sobran(dia.diferencia_minutos),
                "Tardanza (min)": dia.minutos_tardanza,
                "Estado": dia.estado,
                "Excepción calendario": "Sí" if dia.es_excepcion else "No",
                "Observaciones": "; ".join(dia.anomalias),
            }
        )
    return filas


def chart_rows(summary: WeekSummary) -> list[dict[str, object]]:
    """Filas del gráfico en orden fijo lunes→domingo (luego el gráfico las pinta).

    Cada día aporta dos series (Trabajadas y Esperadas) con su índice de
    orden para que nunca se reordenen alfabéticamente.
    """
    filas: list[dict[str, object]] = []
    for indice, dia in enumerate(summary.dias):
        for serie, minutos in (("Trabajadas", dia.minutos_trabajados),):
            filas.append(
                {
                    "orden": indice,
                    "Día": DIAS_SEMANA[dia.fecha.weekday()],
                    "Serie": serie,
                    "Horas (h)": _horas(minutos),
                }
            )
    return filas


def build_excel(
    summary: WeekSummary,
    marks: list[ParsedMark],
    overrides: dict[date, CalendarOverride] | None = None,
    total_historico_extra_minutos: int | None = None,
    totales_mensuales: list[MonthTotal] | tuple[MonthTotal, ...] | None = None,
) -> bytes:
    """Construye el libro Excel del resumen semanal y de las marcaciones."""
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Resumen semanal"
    hoja["A1"] = (
        f"Control de horas — Semana del {summary.inicio.isoformat()} "
        f"al {summary.fin.isoformat()}"
    )
    hoja["A1"].font = Font(bold=True, size=13)
    hoja["A2"] = (
        f"Horas trabajadas: {formatear_horas(summary.minutos_trabajados)} | "
        f"Horas en turnos programados: {formatear_horas(summary.minutos_normales)} | "
        f"Horas extras: {formatear_horas(summary.minutos_extra_clasificados)} | "
        f"Faltan / Sobran: {formatear_faltan_sobran(summary.diferencia_minutos)} | "
        f"Días completos: {summary.dias_completos} | "
        f"Días incompletos: {summary.dias_incompletos}"
    )
    if total_historico_extra_minutos is not None:
        hoja["A3"] = (
            "Total histórico de horas extras realizadas "
            f"(todas las marcaciones guardadas): {formatear_horas(total_historico_extra_minutos)}"
        )
        hoja["A3"].font = Font(bold=True)

    filas = weekly_rows(summary)
    encabezados = list(filas[0].keys())
    fila_encabezado = 4
    for columna, titulo in enumerate(encabezados, start=1):
        celda = hoja.cell(row=fila_encabezado, column=columna, value=titulo)
        celda.fill = _ENCABEZADO_FILL
        celda.font = _ENCABEZADO_FONT
    for indice, fila in enumerate(filas, start=fila_encabezado + 1):
        for columna, titulo in enumerate(encabezados, start=1):
            celda = hoja.cell(row=indice, column=columna, value=fila[titulo])
            if titulo == "Horas extras" and float(fila[titulo]) > 0:  # type: ignore[arg-type]
                celda.fill = _EXTRA_FILL
                celda.font = Font(bold=True)
    total_fila = fila_encabezado + len(filas) + 1
    hoja.cell(row=total_fila, column=1, value="TOTAL").font = Font(bold=True)
    hoja.cell(
        row=total_fila,
        column=encabezados.index("Horas trabajadas") + 1,
        value=_horas(summary.minutos_trabajados),
    ).font = Font(bold=True)
    hoja.cell(
        row=total_fila,
        column=encabezados.index("Faltan / Sobran") + 1,
        value=formatear_faltan_sobran(summary.diferencia_minutos),
    ).font = Font(bold=True)
    hoja.cell(
        row=total_fila,
        column=encabezados.index("Horas en turnos programados") + 1,
        value=_horas(summary.minutos_normales),
    ).font = Font(bold=True)
    hoja.cell(
        row=total_fila,
        column=encabezados.index("Horas extras") + 1,
        value=_horas(summary.minutos_extra_clasificados),
    ).font = Font(bold=True)
    for titulo in (
        "Horas trabajadas",
        "Horas en turnos programados",
        "Horas extras",
    ):
        columna_horas = encabezados.index(titulo) + 1
        for fila_numero in range(fila_encabezado + 1, total_fila + 1):
            hoja.cell(row=fila_numero, column=columna_horas).number_format = "0.##"
    for columna in range(1, len(encabezados) + 1):
        hoja.column_dimensions[get_column_letter(columna)].width = 16
    for titulo in ("Horas en turnos programados",):
        hoja.column_dimensions[
            get_column_letter(encabezados.index(titulo) + 1)
        ].width = 26
    hoja.column_dimensions[
        get_column_letter(encabezados.index("Faltan / Sobran") + 1)
    ].width = 22
    hoja.freeze_panes = "A5"

    detalle = libro.create_sheet("Marcaciones")
    detalle.append(["Fecha", "Hora", "Tipo", "Ubicación"])
    for celda in detalle[1]:
        celda.fill = _ENCABEZADO_FILL
        celda.font = _ENCABEZADO_FONT
    for marca in sorted(marks, key=lambda m: m.fecha_hora):
        detalle.append(
            [
                marca.fecha.isoformat(),
                marca.hora.strftime("%H:%M:%S"),
                marca.tipo,
                marca.ubicacion or "",
            ]
        )
    for columna in range(1, 5):
        detalle.column_dimensions[get_column_letter(columna)].width = 18
    detalle.freeze_panes = "A2"

    if overrides:
        calendario = libro.create_sheet("Calendario")
        calendario.append(
            ["Fecha", "Tipo", "Horas esperadas según horario", "Nota"]
        )
        for celda in calendario[1]:
            celda.fill = _ENCABEZADO_FILL
            celda.font = _ENCABEZADO_FONT
        for fecha in sorted(overrides):
            excepcion = overrides[fecha]
            calendario.append(
                [
                    fecha.isoformat(),
                    "Turno normal" if excepcion.tipo == "normal" else "Sin turno",
                    excepcion.horas_esperadas,
                    excepcion.nota or "",
                ]
            )
        for columna in range(1, 5):
            calendario.column_dimensions[get_column_letter(columna)].width = 18
        calendario.freeze_panes = "A2"

    if totales_mensuales:
        mensual = libro.create_sheet("Extras por mes")
        encabezados_mes = [
            "Mes",
            "Horas trabajadas",
            "Horas en turnos programados",
            "Horas extras",
            "Faltan / Sobran",
        ]
        mensual.append(encabezados_mes)
        for celda in mensual[1]:
            celda.fill = _ENCABEZADO_FILL
            celda.font = _ENCABEZADO_FONT
        for total in totales_mensuales:
            mensual.append(
                [
                    etiqueta_mes(total),
                    _horas(total.minutos_trabajados),
                    _horas(total.minutos_normales),
                    _horas(total.minutos_extra),
                    formatear_faltan_sobran(
                        total.minutos_trabajados - total.minutos_esperados
                    ),
                ]
            )
            if total.minutos_extra > 0:
                celda_extra = mensual.cell(
                    row=mensual.max_row,
                    column=encabezados_mes.index("Horas extras") + 1,
                )
                celda_extra.fill = _EXTRA_FILL
                celda_extra.font = Font(bold=True)
        for fila_numero in range(2, mensual.max_row + 1):
            for columna_horas in range(2, len(encabezados_mes) + 1):
                mensual.cell(row=fila_numero, column=columna_horas).number_format = "0.##"
        for columna in range(1, len(encabezados_mes) + 1):
            mensual.column_dimensions[get_column_letter(columna)].width = 18
        mensual.freeze_panes = "A2"

    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()


def etiqueta_mes(total: MonthTotal) -> str:
    """Etiqueta legible de un mes, ej.: 'Diciembre 2026'."""
    return f"{MESES_ES[total.mes - 1]} {total.anio}"


def monthly_rows(totales: list[MonthTotal] | tuple[MonthTotal, ...]) -> list[dict[str, object]]:
    """Filas mensuales para tabla y Excel."""
    return [
        {
            "Mes": etiqueta_mes(total),
            "Horas trabajadas": _horas(total.minutos_trabajados),
            "Horas en turnos programados": _horas(total.minutos_normales),
            "Horas extras": _horas(total.minutos_extra),
            "Faltan / Sobran": formatear_faltan_sobran(
                total.minutos_trabajados - total.minutos_esperados
            ),
        }
        for total in totales
    ]


def monthly_chart_rows(
    totales: list[MonthTotal] | tuple[MonthTotal, ...],
) -> list[dict[str, object]]:
    """Filas del gráfico mensual apilado (Normales + Extras) en orden cronológico."""
    filas: list[dict[str, object]] = []
    for indice, total in enumerate(totales):
        for serie, minutos in (
            ("En turnos programados", total.minutos_normales),
            ("Extras", total.minutos_extra),
        ):
            filas.append(
                {
                    "orden": indice,
                    "Mes": etiqueta_mes(total),
                    "Serie": serie,
                    "Horas (h)": _horas(minutos),
                }
            )
    return filas


def nombre_archivo_excel(summary: WeekSummary) -> str:
    """Nombre sugerido para el archivo Excel de la semana."""
    return f"horas_semana_{summary.inicio.isoformat()}_a_{summary.fin.isoformat()}.xlsx"
