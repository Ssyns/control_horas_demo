"""Sincronización de marcaciones desde Gmail (solo lectura).

Consulta únicamente los correos del remitente de GeoVictoria con asunto
"Notificación por Marca". La primera vez abre el navegador para que el
usuario autorice el acceso; el token queda en su PC (token.json).
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .db import Database
from .models import ParsedMark
from .parser import parse_gmail_message

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
REMITENTE = "no-reply@geovictoria.com"
ASUNTO = "Notificación por Marca"


@dataclass
class SyncResult:
    """Resultado de una sincronización con Gmail."""

    escaneados: int = 0
    insertados: int = 0
    omitidos: int = 0
    errores: list[str] = field(default_factory=list)


def subtract_months(day: date, months: int) -> date:
    """Resta meses a una fecha ajustando el día al último válido del mes."""
    total = (day.year * 12 + (day.month - 1)) - months
    anio, mes = divmod(total, 12)
    ultimo_dia = calendar.monthrange(anio, mes + 1)[1]
    return date(anio, mes + 1, min(day.day, ultimo_dia))


def resolve_import_start(
    today: date,
    last_sync: datetime | None,
    import_start: date | None = None,
    meses_historial: int = 2,
) -> date:
    """Fecha desde la que se buscan correos en esta sincronización.

    Precedencia: mes elegido explícitamente por el usuario > ventana de
    solapamiento tras la última sincronización > últimos N meses (primera vez).
    """
    if import_start is not None:
        return import_start
    if last_sync is None:
        return subtract_months(today, meses_historial)
    return (last_sync - timedelta(days=2)).date()


def build_query(after: date) -> str:
    """Consulta de Gmail acotada al remitente y asunto de GeoVictoria."""
    return (
        f'from:({REMITENTE}) subject:("{ASUNTO}") after:{after.isoformat()}'
    )


def _autenticar(credentials_path: Path, token_path: Path) -> Any:
    """Obtiene credenciales OAuth válidas, autorizando en el navegador si hace falta."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    credenciales = None
    if token_path.exists():
        credenciales = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if credenciales is None or not credenciales.valid:
        if credenciales is not None and credenciales.expired and credenciales.refresh_token:
            credenciales.refresh(Request())
        else:
            if not credentials_path.exists():
                raise FileNotFoundError(
                    "Falta credentials.json en la carpeta del proyecto. "
                    "Descárgalo desde Google Cloud (cliente OAuth de escritorio) "
                    "y déjalo junto a app.py."
                )
            flujo = InstalledAppFlow.from_client_secrets_file(
                str(credentials_path), SCOPES
            )
            credenciales = flujo.run_local_server(port=0)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(credenciales.to_json(), encoding="utf-8")
    return credenciales


def _listar_ids(servicio: Any, after: date) -> list[str]:
    ids: list[str] = []
    token_pagina: str | None = None
    while True:
        respuesta = (
            servicio.users()
            .messages()
            .list(
                userId="me",
                q=build_query(after),
                maxResults=500,
                pageToken=token_pagina,
            )
            .execute()
        )
        ids.extend(m["id"] for m in respuesta.get("messages", []))
        token_pagina = respuesta.get("nextPageToken")
        if not token_pagina:
            return ids


def sync_gmail(
    db: Database,
    credentials_path: Path,
    token_path: Path,
    today: date | None = None,
    meses_historial: int = 2,
    import_start: date | None = None,
) -> SyncResult:
    """Sincroniza marcaciones nuevas (o el historial inicial de 2 meses).

    `import_start` permite partir desde un mes elegido por el usuario:
    se re-escanean los correos desde esa fecha y la deduplicación evita
    duplicados si ya existían.
    """
    from googleapiclient.discovery import build

    credenciales = _autenticar(credentials_path, token_path)
    servicio = build("gmail", "v1", credentials=credenciales, cache_discovery=False)

    hoy = today or date.today()
    ultima = db.obtener_ultima_sincronizacion()
    inicio = resolve_import_start(hoy, ultima, import_start, meses_historial)
    # Gmail interpreta after: como "después de las 00:00 de ese día"; se resta
    # un día para no perder las marcaciones del día exacto de inicio.
    after = inicio - timedelta(days=1)

    resultado = SyncResult()
    marcas: list[ParsedMark] = []
    for gmail_id in _listar_ids(servicio, after):
        resultado.escaneados += 1
        try:
            mensaje = (
                servicio.users()
                .messages()
                .get(userId="me", id=gmail_id, format="full")
                .execute()
            )
            marcas.append(parse_gmail_message(mensaje))
        except Exception as error:  # no se detiene la sincronización por un correo
            resultado.errores.append(f"correo {gmail_id}: {error}")
    resultado.insertados, resultado.omitidos = db.insertar_marcas(marcas)
    db.guardar_sincronizacion(datetime.now())
    return resultado
