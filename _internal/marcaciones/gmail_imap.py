"""Conexión a Gmail por IMAP con una contraseña de aplicación.

Es la vía simple para conectar la cuenta: la persona activa la verificación
en 2 pasos, genera una contraseña de aplicación de 16 caracteres en su cuenta
de Google y la pega en la app. No hace falta crear un proyecto en Google
Cloud ni descargar credenciales OAuth.

Solo se leen correos: la conexión se abre en modo lectura.
"""

from __future__ import annotations

import imaplib
import json
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Iterator

from .db import Database
from .gmail_sync import SyncResult, resolve_import_start
from .models import ParsedMark
from .parser import es_notificacion_de_marca, parse_email_bytes

SERVIDOR = "imap.gmail.com"
PUERTO = 993
TIEMPO_ESPERA = 30
REMITENTE = "no-reply@geovictoria.com"

# imaplib exige los meses en inglés; strftime("%b") depende del idioma del PC.
_MESES_IMAP = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)

_PATRON_CARPETA = re.compile(
    rb'\((?P<banderas>[^)]*)\)\s+"(?P<separador>[^"]*)"\s+(?P<nombre>.+)$'
)


class ErrorConexionGmail(Exception):
    """Error de conexión con Gmail con un mensaje pensado para la persona."""


@dataclass(frozen=True)
class CuentaGmail:
    """Correo y contraseña de aplicación guardados en el equipo."""

    correo: str
    clave: str


def normalizar_correo(correo: str) -> str:
    """Deja el correo sin espacios y en minúsculas."""
    return correo.strip().lower()


def normalizar_clave(clave: str) -> str:
    """Quita los espacios de la contraseña de aplicación.

    Google la muestra como «abcd efgh ijkl mnop»; los espacios son solo
    para que sea más fácil de leer.
    """
    return "".join(clave.split())


def fecha_imap(dia: date) -> str:
    """Fecha en el formato que entiende IMAP (05-Dec-2025), sin depender del idioma."""
    return f"{dia.day:02d}-{_MESES_IMAP[dia.month - 1]}-{dia.year}"


def cargar_cuenta(ruta: Path) -> CuentaGmail | None:
    """Lee la cuenta guardada, o None si todavía no hay ninguna."""
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    correo = str(datos.get("correo") or "").strip()
    clave = str(datos.get("clave") or "").strip()
    if not correo or not clave:
        return None
    return CuentaGmail(correo=correo, clave=clave)


def guardar_cuenta(ruta: Path, correo: str, clave: str) -> None:
    """Guarda la cuenta en el equipo para no pedirla en cada sincronización."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(
        json.dumps(
            {
                "correo": normalizar_correo(correo),
                "clave": normalizar_clave(clave),
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def borrar_cuenta(ruta: Path) -> None:
    """Olvida la cuenta guardada en este equipo."""
    ruta.unlink(missing_ok=True)


def _validar_datos(correo: str, clave: str) -> None:
    if "@" not in correo or "." not in correo.split("@")[-1]:
        raise ErrorConexionGmail(
            "Escribe tu correo completo, por ejemplo nombre@gmail.com."
        )
    if not clave:
        raise ErrorConexionGmail(
            "Falta la contraseña de aplicación: son los 16 caracteres que "
            "genera Google (no tu contraseña normal de Gmail)."
        )


@contextmanager
def _conectar(
    correo: str,
    clave: str,
    servidor: str = SERVIDOR,
    puerto: int = PUERTO,
) -> Iterator[imaplib.IMAP4_SSL]:
    """Abre una sesión IMAP autenticada y la cierra al terminar."""
    correo = normalizar_correo(correo)
    clave = normalizar_clave(clave)
    _validar_datos(correo, clave)
    try:
        conexion = imaplib.IMAP4_SSL(servidor, puerto, timeout=TIEMPO_ESPERA)
    except (OSError, imaplib.IMAP4.error) as error:
        raise ErrorConexionGmail(
            "No se pudo conectar con Gmail. Revisa tu conexión a internet e "
            "inténtalo de nuevo."
        ) from error
    try:
        try:
            conexion.login(correo, clave)
        except imaplib.IMAP4.error as error:
            raise ErrorConexionGmail(
                "Gmail rechazó el inicio de sesión. Revisa que el correo esté "
                "bien escrito y que uses la contraseña de aplicación de 16 "
                "caracteres (no tu contraseña normal de Gmail)."
            ) from error
        yield conexion
    finally:
        try:
            conexion.logout()
        except Exception:  # la sesión puede estar ya cerrada por un error
            pass


def probar_conexion(
    correo: str,
    clave: str,
    servidor: str = SERVIDOR,
    puerto: int = PUERTO,
) -> None:
    """Comprueba que el correo y la contraseña de aplicación funcionan."""
    with _conectar(correo, clave, servidor, puerto):
        pass


def _carpeta_a_leer(conexion: imaplib.IMAP4_SSL) -> str:
    """Carpeta donde buscar correos: «Todos» si existe (incluye archivados), si no INBOX."""
    try:
        tipo, lineas = conexion.list()
    except imaplib.IMAP4.error:
        return "INBOX"
    if tipo == "OK":
        for linea in lineas or []:
            if not isinstance(linea, bytes):
                continue
            coincidencia = _PATRON_CARPETA.match(linea.strip())
            if coincidencia and b"\\All" in coincidencia.group("banderas"):
                nombre = coincidencia.group("nombre").strip()
                if nombre.startswith(b'"') and nombre.endswith(b'"'):
                    nombre = nombre[1:-1]
                return nombre.decode("utf-8", errors="replace")
    return "INBOX"


def _seleccionar(conexion: imaplib.IMAP4_SSL, carpeta: str) -> None:
    """Selecciona la carpeta en modo solo lectura."""
    nombre = f'"{carpeta}"' if any(c in carpeta for c in "[]/ ") else carpeta
    tipo, _ = conexion.select(nombre, readonly=True)
    if tipo != "OK":
        raise ErrorConexionGmail(
            "No se pudo abrir el buzón de Gmail. Inténtalo de nuevo."
        )


def _buscar_uids(
    conexion: imaplib.IMAP4_SSL, carpeta: str, desde: date
) -> list[str]:
    """UIDs de los correos de GeoVictoria desde una fecha (el asunto se filtra después)."""
    _seleccionar(conexion, carpeta)
    criterio = f'(FROM "{REMITENTE}" SINCE {fecha_imap(desde)})'
    tipo, datos = conexion.uid("SEARCH", None, criterio)
    if tipo != "OK":
        raise ErrorConexionGmail("Gmail no pudo buscar los correos. Inténtalo de nuevo.")
    crudos = datos[0] if datos and isinstance(datos[0], bytes) else b""
    return [uid.decode("ascii", errors="ignore") for uid in crudos.split()]


def _descargar(conexion: imaplib.IMAP4_SSL, uid: str, seccion: str) -> bytes:
    """Descarga una sección de un correo (cabeceras o mensaje completo)."""
    tipo, datos = conexion.uid("FETCH", uid, f"({seccion})")
    if tipo != "OK":
        raise ValueError("Gmail no devolvió el correo.")
    for parte in datos or []:
        if isinstance(parte, tuple) and len(parte) >= 2 and isinstance(parte[1], bytes):
            return parte[1]
    raise ValueError("El correo llegó vacío.")


def _asunto_de(cabeceras: bytes) -> str:
    """Asunto del correo, decodificado aunque venga codificado (=?UTF-8?...?=)."""
    mensaje = BytesParser(policy=policy.default).parsebytes(cabeceras)
    return str(mensaje.get("Subject", ""))


def sync_gmail_imap(
    db: Database,
    correo: str,
    clave: str,
    today: date | None = None,
    meses_historial: int = 2,
    import_start: date | None = None,
    servidor: str = SERVIDOR,
    puerto: int = PUERTO,
) -> SyncResult:
    """Sincroniza marcaciones nuevas (o el historial inicial de 2 meses).

    `import_start` permite partir desde un mes elegido por el usuario: se
    re-escanean los correos desde esa fecha y la deduplicación evita
    duplicados si ya existían.
    """
    hoy = today or date.today()
    ultima = db.obtener_ultima_sincronizacion()
    inicio = resolve_import_start(hoy, ultima, import_start, meses_historial)

    resultado = SyncResult()
    marcas: list[ParsedMark] = []
    with _conectar(correo, clave, servidor, puerto) as conexion:
        carpeta = _carpeta_a_leer(conexion)
        for uid in _buscar_uids(conexion, carpeta, inicio):
            try:
                cabeceras = _descargar(
                    conexion, uid, "BODY.PEEK[HEADER.FIELDS (SUBJECT)]"
                )
                if not es_notificacion_de_marca(_asunto_de(cabeceras)):
                    continue
                resultado.escaneados += 1
                crudo = _descargar(conexion, uid, "BODY.PEEK[]")
                marcas.append(
                    parse_email_bytes(crudo, gmail_id=f"imap:{carpeta}:{uid}")
                )
            except Exception as error:  # no se detiene la sincronización por un correo
                resultado.errores.append(f"correo {uid}: {error}")

    resultado.insertados, resultado.omitidos = db.insertar_marcas(marcas)
    db.guardar_sincronizacion(datetime.now())
    return resultado
