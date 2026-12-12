"""Lectura de correos de asistencia de GeoVictoria.

Solo se extraen los datos necesarios para el control de horas:
tipo de registro, fecha, hora y ubicación. No se guardan nombre,
identificador ni código hash del trabajador.
"""

from __future__ import annotations

import base64
import re
import unicodedata
from datetime import date, time
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser

from .models import ParsedMark

REMITENTE_ESPERADO = "geovictoria.com"
ASUNTO_ESPERADO = "Notificación por Marca"


class _TextoHTML(HTMLParser):
    """Convierte el HTML del correo a texto con saltos entre filas."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._partes: list[str] = []

    def handle_starttag(self, tag: str, attrs: object) -> None:
        if tag in {"br", "tr"}:
            self._partes.append("\n")
        elif tag in {"td", "th"}:
            self._partes.append(" | ")

    def handle_data(self, data: str) -> None:
        self._partes.append(data)

    def texto(self) -> str:
        crudo = "".join(self._partes).replace("\xa0", " ")
        lineas = [" ".join(linea.split()) for linea in crudo.splitlines()]
        return "\n".join(linea for linea in lineas if linea)


def _normalizar(texto: str) -> str:
    """Quita acentos para comparar asunto/etiquetas sin depender de ellos."""
    return "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    ).lower()


def html_a_texto(html: str) -> str:
    """Extrae el texto visible del cuerpo HTML del correo."""
    parser = _TextoHTML()
    parser.feed(html)
    return parser.texto()


def es_notificacion_de_marca(asunto: str) -> bool:
    """True si el asunto corresponde a una notificación por marca de GeoVictoria."""
    return _normalizar(ASUNTO_ESPERADO) in _normalizar(asunto)


def _buscar(patron: str, texto: str) -> str | None:
    coincidencia = re.search(patron, texto, flags=re.IGNORECASE)
    if coincidencia is None:
        return None
    valor = coincidencia.group(1).strip().strip("|").strip()
    return valor or None


def parse_mark_desde_texto(texto: str) -> tuple[str, date, time, str | None]:
    """Extrae (tipo, fecha, hora, ubicación) desde el texto del comprobante."""
    tipo_crudo = _buscar(r"Tipo de Registro\s*:\s*(?:\|\s*)?(Ingreso|Salida)", texto)
    fecha_cruda = _buscar(r"Fecha\s*:\s*(?:\|\s*)?(\d{1,2}/\d{1,2}/\d{4})", texto)
    hora_cruda = _buscar(r"Hora\s*:\s*(?:\|\s*)?(\d{1,2}:\d{2}(?::\d{2})?)", texto)
    faltantes = [
        nombre
        for nombre, valor in [
            ("Tipo de Registro", tipo_crudo),
            ("Fecha", fecha_cruda),
            ("Hora", hora_cruda),
        ]
        if not valor
    ]
    if faltantes:
        raise ValueError(f"Correo sin campos obligatorios: {', '.join(faltantes)}")
    assert tipo_crudo and fecha_cruda and hora_cruda  # para el chequeo de tipos
    tipo = "Ingreso" if tipo_crudo.lower().startswith("ing") else "Salida"
    dia, mes, anio = (int(p) for p in fecha_cruda.split("/"))
    partes = [int(p) for p in hora_cruda.split(":")]
    hora = time(partes[0], partes[1], partes[2] if len(partes) > 2 else 0)
    ubicacion = _buscar(r"Ubicación\s*:\s*(?:\|\s*)?(.+)", texto)
    return tipo, date(anio, mes, dia), hora, ubicacion


def parse_mark_desde_html(html: str) -> tuple[str, date, time, str | None]:
    """Extrae los datos de la marcación desde el HTML del correo."""
    return parse_mark_desde_texto(html_a_texto(html))


def _decodificar_base64url(datos: str) -> bytes:
    relleno = "=" * (-len(datos) % 4)
    return base64.urlsafe_b64decode((datos + relleno).encode("ascii"))


def _buscar_parte_html(payload: dict[str, object]) -> str:
    """Localiza el cuerpo HTML (o texto plano) en el payload de Gmail."""
    mime = str(payload.get("mimeType", ""))
    datos = payload.get("body", {}).get("data") if isinstance(payload.get("body"), dict) else None  # type: ignore[attr-defined]
    if mime in {"text/html", "text/plain"} and datos:
        return _decodificar_base64url(str(datos)).decode("utf-8", errors="replace")
    for parte in payload.get("parts", []) or []:
        if isinstance(parte, dict):
            try:
                return _buscar_parte_html(parte)  # type: ignore[arg-type]
            except ValueError:
                continue
    raise ValueError("El correo no tiene cuerpo HTML ni texto plano.")


def parse_gmail_message(mensaje: dict[str, object]) -> ParsedMark:
    """Parsea un mensaje de la Gmail API (formato completo) a una marcación."""
    encabezados = {
        str(h.get("name", "")).lower(): str(h.get("value", ""))
        for h in mensaje.get("payload", {}).get("headers", [])  # type: ignore[attr-defined]
        if isinstance(h, dict)
    }
    remitente = encabezados.get("from", "")
    asunto = encabezados.get("subject", "")
    if remitente and REMITENTE_ESPERADO not in remitente.lower():
        raise ValueError("El remitente no corresponde a GeoVictoria.")
    if asunto and not es_notificacion_de_marca(asunto):
        raise ValueError("El asunto no corresponde a una notificación por marca.")
    cuerpo = _buscar_parte_html(mensaje.get("payload", {}))  # type: ignore[arg-type]
    tipo, fecha, hora, ubicacion = parse_mark_desde_html(cuerpo)
    return ParsedMark(
        tipo=tipo,
        fecha=fecha,
        hora=hora,
        ubicacion=ubicacion,
        gmail_id=str(mensaje.get("id")) if mensaje.get("id") else None,
        message_id=(encabezados.get("message-id") or None),
    )


def parse_email_bytes(datos: bytes, gmail_id: str | None = None) -> ParsedMark:
    """Parsea un correo crudo (.eml o IMAP) a una marcación.

    `gmail_id` permite guardar el identificador del correo en el buzón de
    origen (por ejemplo el UID de IMAP) para deduplicar sincronizaciones.
    """
    mensaje = BytesParser(policy=policy.default).parsebytes(datos)
    remitente = str(mensaje.get("From", ""))
    asunto = str(mensaje.get("Subject", ""))
    if remitente and REMITENTE_ESPERADO not in remitente.lower():
        raise ValueError("El remitente no corresponde a GeoVictoria.")
    if asunto and not es_notificacion_de_marca(asunto):
        raise ValueError("El asunto no corresponde a una notificación por marca.")
    cuerpo: str | None = None
    if mensaje.is_multipart():
        for parte in mensaje.walk():
            if parte.get_content_type() == "text/html":
                cuerpo = parte.get_content()
                break
    elif mensaje.get_content_type() == "text/html":
        cuerpo = mensaje.get_content()
    if cuerpo:
        tipo, fecha, hora, ubicacion = parse_mark_desde_html(cuerpo)
    else:
        tipo, fecha, hora, ubicacion = parse_mark_desde_texto(mensaje.get_content())
    message_id = str(mensaje.get("Message-ID")) if mensaje.get("Message-ID") else None
    return ParsedMark(
        tipo=tipo,
        fecha=fecha,
        hora=hora,
        ubicacion=ubicacion,
        gmail_id=gmail_id,
        message_id=message_id,
    )
