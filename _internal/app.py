"""Interfaz local del control semanal de horas (Streamlit)."""

from __future__ import annotations

import calendar as calendario_modulo
import os
import signal
import sys
import threading
from datetime import date, time, timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from marcaciones.calculator import (
    monday_of,
    monthly_total_for_month,
    monthly_totals,
    summarize_week,
    totalizar_marcas,
)
from marcaciones.calendar import MESES_ES, build_month, cell_for_date
from marcaciones.db import Database
from marcaciones.gmail_imap import (
    ErrorConexionGmail,
    borrar_cuenta,
    cargar_cuenta,
    guardar_cuenta,
    probar_conexion,
    sync_gmail_imap,
)
from marcaciones.gmail_sync import subtract_months, sync_gmail
from marcaciones.models import CalendarOverride, ScheduleSettings, WeekSchedule
from marcaciones.reports import (
    build_excel,
    chart_rows,
    etiqueta_mes,
    formatear_horas,
    formatear_numero_horas,
    formatear_faltan_sobran,
    monthly_chart_rows,
    monthly_rows,
    nombre_archivo_excel,
    weekly_rows,
)
from marcaciones.schedule import DIAS_SEMANA, PRESETS, preset

# En el ejecutable (PyInstaller), la carpeta de la app es la que contiene al
# .exe: ahí van credentials.json y data/ (no el interior temporal _internal).
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(
    os.environ.get("CONTROL_HORAS_DB") or (BASE_DIR / "data" / "marcas.db")
)
CREDENTIALS_PATH = BASE_DIR / "credentials.json"
TOKEN_PATH = BASE_DIR / "data" / "token.json"
GMAIL_CONFIG_PATH = BASE_DIR / "data" / "gmail.json"

# Modo demostración: sin conexión a Gmail y con autoborrado.
# Se activa con CONTROL_HORAS_MODO=demo o con un archivo demo.json junto al
# ejecutable. La app instalada normal no tiene ninguno de los dos, así que su
# comportamiento no cambia.
MODO_DEMO = (
    os.environ.get("CONTROL_HORAS_MODO") == "demo"
    or (BASE_DIR / "demo.json").exists()
)

st.set_page_config(page_title="Control de marcaciones", page_icon="🕒", layout="wide")

FUENTES_LABEL = {
    "horario_semanal": "Horario semanal base",
    "horario_semana": "Horario propio de esta semana",
    "calendario_normal": "Turno normal marcado en calendario",
    "calendario_sin_turno": "Día sin turno (calendario)",
}


def fmt_minutos(minutos: int) -> str:
    """Horas compactas: '1,5 h', '8 h', '0 h' (máx. 2 decimales, sin ceros)."""
    return formatear_horas(minutos)


def _tabla_legible(filas: list[dict[str, object]], columnas_horas: list[str]) -> pd.DataFrame:
    """Tabla con las columnas de horas en formato compacto (sin '0,00')."""
    tabla = pd.DataFrame(filas)
    for columna in columnas_horas:
        if columna in tabla.columns:
            tabla[columna] = tabla[columna].map(formatear_numero_horas)
    return tabla


def _es_extra_positivo(valor: object) -> bool:
    try:
        return float(str(valor).replace(",", ".")) > 0
    except (TypeError, ValueError):
        return False


COLOR_EXTRAS = "#FFD60A"
COLOR_EXTRAS_TEXTO = "#111827"


def tarjeta_horas_extras(etiqueta: str, minutos: int) -> None:
    """Tarjeta amarilla bien visible para las horas extras."""
    st.markdown(
        f"""
        <div style="background-color:{COLOR_EXTRAS};color:{COLOR_EXTRAS_TEXTO};
                    border:2px solid #B45309;border-radius:0.6rem;
                    padding:0.7rem 1rem;margin-bottom:0.6rem;">
          <div style="font-size:0.85rem;font-weight:700;">{etiqueta}</div>
          <div style="font-size:1.45rem;font-weight:800;line-height:1.2;">
            {fmt_minutos(minutos)}
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _etiqueta_mes(anio: int, mes: int) -> str:
    return f"{MESES_ES[mes - 1]} {anio}"


def _anio_mes_de_etiqueta(etiqueta: str) -> tuple[int, int]:
    nombre, anio = etiqueta.rsplit(" ", 1)
    return int(anio), MESES_ES.index(nombre) + 1


def _color_faltan_sobran(valor: object) -> str:
    """Color suave para la columna Faltan/Sobran según el texto."""
    texto = str(valor)
    if texto.startswith("Faltan"):
        return "background-color:#FEE2E2;color:#991B1B"
    if texto.startswith("Sobran"):
        return f"background-color:{COLOR_EXTRAS};color:{COLOR_EXTRAS_TEXTO};font-weight:700"
    if texto == "Exacto":
        return "background-color:#DCFCE7;color:#166534;font-weight:700"
    return ""


def _terminar_proceso() -> None:
    """Termina el proceso del servidor local (la página se desconectará)."""
    try:
        os.kill(os.getpid(), signal.SIGTERM)
    except Exception:
        os._exit(0)


@st.dialog("Cerrar la aplicación")
def _confirmar_salida_dialog() -> None:
    """Ventana modal de confirmación para salir (fondo difuminado vía CSS)."""
    st.write(
        "Se detendrá el servidor local y la página se cerrará en 3 segundos. "
        "Tus datos quedan guardados."
    )
    col_si, col_no = st.columns(2)
    if col_si.button(
        "Sí, cerrar todo", width="stretch", type="primary", key="salir_confirmar_top"
    ):
        st.session_state.saliendo = True
        temporizador = threading.Timer(3.0, _terminar_proceso)
        temporizador.daemon = True
        temporizador.start()
        st.rerun()
    if col_no.button("Cancelar", width="stretch", key="salir_cancelar_top"):
        st.session_state.confirmar_salida = False
        st.rerun()


def _hora_defecto(texto: str | None) -> time:
    if not texto:
        return time(9, 0)
    partes = [int(p) for p in texto.split(":")]
    return time(partes[0], partes[1])


db = Database(DB_PATH)
db.inicializar()
horario_guardado = db.cargar_horario()
marcas_guardadas = db.todas_las_marcas()
excepciones_guardadas = db.todas_excepciones()
horarios_semana_guardados = db.todos_los_horarios_semana()
totales_historicos = totalizar_marcas(
    marcas_guardadas,
    horario_guardado,
    excepciones_guardadas,
    horarios_semana_guardados,
)
totales_por_mes = monthly_totals(
    marcas_guardadas,
    horario_guardado,
    excepciones_guardadas,
    horarios_semana_guardados,
)

if "semana" not in st.session_state:
    st.session_state.semana = monday_of(date.today())
if "calendario_mes" not in st.session_state:
    st.session_state.calendario_mes = date.today().replace(day=1)
if "fecha_calendario" not in st.session_state:
    st.session_state.fecha_calendario = date.today()

if st.session_state.get("saliendo"):
    st.title("Cerrando la aplicación…")
    st.warning(
        "La página se cerrará en 3 segundos y el servidor local se detendrá. "
        "Tus datos quedan guardados."
    )
    st.components.v1.html(
        """
        <script>
        setTimeout(() => {
          try { window.open('', '_self'); window.close(); } catch (e) {}
          try {
            if (window.parent && window.parent !== window) {
              window.parent.location.href = 'about:blank';
            }
          } catch (e) {}
          try { window.location.replace('about:blank'); } catch (e) {}
        }, 2800);
        </script>
        """,
        height=0,
    )
    st.stop()

# ---------------------------------------------------------------- sidebar ---
st.sidebar.title("🕒 Control de marcaciones")

cuenta_gmail = None if MODO_DEMO else cargar_cuenta(GMAIL_CONFIG_PATH)

if MODO_DEMO:
    st.sidebar.info(
        "🧪 **Modo demostración**: sin conexión a Gmail ni contraseñas. "
        "Esta copia se elimina automáticamente 2 minutos después de abrirse."
    )
elif cuenta_gmail is not None:
    st.sidebar.success(f"Gmail conectado: {cuenta_gmail.correo}")
    with st.sidebar.expander("Cambiar cuenta de Gmail"):
        if st.button("Desconectar esta cuenta", width="stretch", key="desconectar_gmail"):
            borrar_cuenta(GMAIL_CONFIG_PATH)
            st.rerun()
elif CREDENTIALS_PATH.exists():
    st.sidebar.success("Credencial de Gmail encontrada.")
    if TOKEN_PATH.exists():
        st.sidebar.caption("Sesión de Gmail ya autorizada en este equipo.")
    else:
        st.sidebar.caption("La primera sincronización te pedirá autorizar en el navegador.")
else:
    with st.sidebar.expander("🔑 Conectar tu Gmail", expanded=True):
        st.markdown(
            "Solo necesitas tu correo y una **contraseña de aplicación** de "
            "Google (16 caracteres). Sigue estos pasos:"
        )
        st.markdown(
            "1. Activa la **verificación en 2 pasos** en "
            "[tu cuenta de Google](https://myaccount.google.com/security).\n"
            "2. Entra a [contraseñas de aplicación]"
            "(https://myaccount.google.com/apppasswords), ponle un nombre "
            "como «Control de Horas» y cópiala."
        )
        correo_nuevo = st.text_input("Tu correo de Gmail", key="correo_gmail")
        clave_nueva = st.text_input(
            "Contraseña de aplicación (16 caracteres)",
            type="password",
            key="clave_gmail",
        )
        if st.button("Probar y guardar", width="stretch", key="conectar_gmail"):
            try:
                probar_conexion(correo_nuevo, clave_nueva)
            except ErrorConexionGmail as error:
                st.error(str(error))
            else:
                guardar_cuenta(GMAIL_CONFIG_PATH, correo_nuevo, clave_nueva)
                st.success("¡Gmail conectado!")
                st.rerun()

if not MODO_DEMO:
    modo_importacion = st.sidebar.radio(
        "Importar correos desde",
        ["Últimos 2 meses", "Un mes específico"],
        horizontal=True,
        key="modo_importacion",
    )
    inicio_importacion: date | None = None
    if modo_importacion == "Un mes específico":
        col_mes_imp, col_anio_imp = st.sidebar.columns(2)
        mes_elegido_imp = col_mes_imp.selectbox(
            "Mes",
            list(range(12)),
            index=date.today().month - 1,
            format_func=lambda i: MESES_ES[i],
            key="importar_mes",
        )
        anio_elegido_imp = col_anio_imp.number_input(
            "Año",
            min_value=2020,
            max_value=2100,
            value=date.today().year,
            step=1,
            key="importar_anio",
        )
        inicio_importacion = date(int(anio_elegido_imp), mes_elegido_imp + 1, 1)
        if inicio_importacion > date.today():
            st.sidebar.warning("Ese mes aún no existe: elige un mes pasado.")
        else:
            st.sidebar.caption(
                f"Se importarán los correos desde el {inicio_importacion.strftime('%d/%m/%Y')} "
                "(los duplicados se omiten automáticamente)."
            )

    if st.sidebar.button(
        "🔄 Sincronizar Gmail",
        width="stretch",
        disabled=(
            (cuenta_gmail is None and not CREDENTIALS_PATH.exists())
            or (inicio_importacion is not None and inicio_importacion > date.today())
        ),
    ):
        with st.spinner("Sincronizando marcaciones de GeoVictoria…"):
            try:
                if cuenta_gmail is not None:
                    resultado = sync_gmail_imap(
                        db,
                        cuenta_gmail.correo,
                        cuenta_gmail.clave,
                        import_start=inicio_importacion,
                    )
                else:
                    resultado = sync_gmail(
                        db,
                        CREDENTIALS_PATH,
                        TOKEN_PATH,
                        import_start=inicio_importacion,
                    )
                st.session_state.ultimo_resultado = resultado
                st.rerun()
            except (FileNotFoundError, ErrorConexionGmail) as error:
                st.error(str(error))
            except Exception as error:  # errores de red/Google: se muestran tal cual
                st.error(f"No se pudo sincronizar: {error}")

ultimo_resultado = st.session_state.get("ultimo_resultado")
if ultimo_resultado is not None:
    st.sidebar.caption(
        f"Última sync: {ultimo_resultado.escaneados} correos revisados, "
        f"{ultimo_resultado.insertados} nuevos, "
        f"{ultimo_resultado.omitidos} duplicados."
    )
    if ultimo_resultado.errores:
        st.sidebar.warning(f"{len(ultimo_resultado.errores)} correo(s) no se pudieron leer.")

ultima_sync = db.obtener_ultima_sincronizacion()
st.sidebar.caption(
    f"Marcaciones guardadas: {db.contar_marcas()} | "
    f"Última sincronización: {ultima_sync.strftime('%d/%m/%Y %H:%M') if ultima_sync else '—'}"
)
tarjeta_horas_extras(
    "★ Total histórico de horas extras realizadas",
    totales_historicos.minutos_extra,
)

st.sidebar.divider()
col_anterior, col_siguiente = st.sidebar.columns(2)
if col_anterior.button("← Semana anterior", width="stretch"):
    st.session_state.semana -= timedelta(weeks=1)
    st.rerun()
if col_siguiente.button("Semana siguiente →", width="stretch"):
    st.session_state.semana += timedelta(weeks=1)
    st.rerun()

# ------------------------------------------------------------ horario ---
with st.sidebar.expander("Horario semanal (20/30/40 h)", expanded=False):
    opciones_preset: list[object] = [20, 30, 40, "Personalizado"]
    indice_preset = (
        opciones_preset.index(horario_guardado.contrato_horas)
        if horario_guardado.contrato_horas in PRESETS
        else 3
    )
    eleccion = st.selectbox(
        "Tipo de horario", opciones_preset, index=indice_preset, key="tipo_horario"
    )
    base = preset(eleccion) if isinstance(eleccion, int) else horario_guardado

    horas_editadas: dict[int, float] = {}
    for dia in range(7):
        programado = st.checkbox(
            f"{DIAS_SEMANA[dia]}: día de horario",
            value=base.horas_por_dia.get(dia, 0.0) > 0,
            key=f"dia_{eleccion}_{dia}",
        )
        horas = st.number_input(
            f"{DIAS_SEMANA[dia]} (h)",
            min_value=0.0,
            max_value=24.0,
            step=0.5,
            value=float(base.horas_por_dia.get(dia, 0.0)) if programado else 0.0,
            disabled=not programado,
            key=f"horas_{eleccion}_{dia}_{'on' if programado else 'off'}",
        )
        horas_editadas[dia] = horas if programado else 0.0

    usar_entrada = st.checkbox(
        "Configurar hora de entrada esperada",
        value=any(base.entrada_esperada_por_dia.values()),
        key=f"usar_entrada_{eleccion}",
    )
    entradas_editadas: dict[int, str | None] = {dia: None for dia in range(7)}
    if usar_entrada:
        for dia in range(7):
            valor = st.time_input(
                f"Entrada {DIAS_SEMANA[dia].lower()}",
                value=_hora_defecto(base.entrada_esperada_por_dia.get(dia)),
                key=f"entrada_{eleccion}_{dia}",
            )
            entradas_editadas[dia] = valor.strftime("%H:%M")

    tolerancia = st.number_input(
        "Tolerancia de tardanza (min)",
        min_value=0,
        max_value=240,
        step=5,
        value=int(base.tolerancia_minutos),
        key=f"tolerancia_{eleccion}",
    )
    st.caption(
        f"Total según los días de horario: {sum(horas_editadas.values()):g} h/semana. "
        "Los días trabajados fuera de este horario cuentan como horas extras."
    )

    if st.button("Guardar horario", width="stretch"):
        contrato = (
            eleccion
            if isinstance(eleccion, int)
            else int(round(sum(horas_editadas.values())))
        )
        db.guardar_horario(
            ScheduleSettings(
                contrato_horas=contrato,
                horas_por_dia=horas_editadas,
                entrada_esperada_por_dia=entradas_editadas,
                tolerancia_minutos=int(tolerancia),
            )
        )
        st.success("Horario guardado.")
        st.rerun()

with st.sidebar.expander("Horario de una semana específica", expanded=False):
    st.caption(
        "Ajusta una semana puntual (por ejemplo, si esa semana cambian tus turnos) "
        "sin tocar el horario base."
    )
    dia_elegido = st.date_input(
        "Semana (elige cualquier día)",
        value=st.session_state.semana,
        key="semana_horario_fecha",
    )
    semana_edit = monday_of(dia_elegido)
    semana_actual = horarios_semana_guardados.get(semana_edit)
    base_semana = (
        semana_actual.horas_por_dia
        if semana_actual is not None
        else horario_guardado.horas_por_dia
    )
    st.caption(
        f"Semana del {semana_edit.strftime('%d/%m/%Y')} "
        f"al {(semana_edit + timedelta(days=6)).strftime('%d/%m/%Y')}"
        + (" · con horario propio" if semana_actual is not None else "")
    )
    horas_semana: dict[int, float] = {}
    for dia in range(7):
        horas_semana[dia] = st.number_input(
            f"{DIAS_SEMANA[dia]} (h)",
            min_value=0.0,
            max_value=24.0,
            step=0.5,
            value=float(base_semana.get(dia, 0.0)),
            key=f"sem_horas_{semana_edit.isoformat()}_{dia}",
        )
    nota_semana = st.text_input(
        "Nota (opcional)",
        value=semana_actual.nota or "" if semana_actual else "",
        key=f"sem_nota_{semana_edit.isoformat()}",
    )
    st.caption(f"Total de esta semana: {sum(horas_semana.values()):g} h.")
    col_guardar_sem, col_quitar_sem = st.columns(2)
    if col_guardar_sem.button(
        "Guardar esta semana", width="stretch", key="guardar_semana_horario"
    ):
        db.guardar_horario_semana(
            WeekSchedule(
                inicio=semana_edit,
                horas_por_dia=horas_semana,
                nota=nota_semana.strip() or None,
            )
        )
        st.rerun()
    if col_quitar_sem.button(
        "Volver al horario base",
        width="stretch",
        disabled=semana_actual is None,
        key="quitar_semana_horario",
    ):
        db.borrar_horario_semana(semana_edit)
        st.rerun()
    if horarios_semana_guardados:
        semanas_con_horario = ", ".join(
            s.strftime("%d/%m/%Y") for s in sorted(horarios_semana_guardados)
        )
        st.caption(f"Semanas con horario propio: {semanas_con_horario}")

# ------------------------------------------------- salir (arriba a la derecha) ---
_col_espacio_salir, col_salir_top = st.columns([4, 1])
if not st.session_state.get("confirmar_salida"):
    if col_salir_top.button(
        "⏻ Salir de la app",
        width="stretch",
        type="primary",
        key="salir_app_top",
    ):
        st.session_state.confirmar_salida = True
        st.rerun()
else:
    # Fondo translúcido difuminado ("censura") detrás de la ventana modal.
    st.markdown(
        """
        <style>
        div[data-testid="stDialog"] {
          backdrop-filter: blur(10px) saturate(0.6);
          -webkit-backdrop-filter: blur(10px) saturate(0.6);
          background-color: rgba(15, 23, 42, 0.45) !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    _confirmar_salida_dialog()

# ------------------------------------------------------------------- tabs ---
tab_resumen, tab_calendario, tab_mensual = st.tabs(
    ["Resumen semanal", "Calendario de turnos", "Extras por mes"]
)

with tab_resumen:
    semana_inicio: date = st.session_state.semana
    semana_fin = semana_inicio + timedelta(days=6)
    semana_propia = horarios_semana_guardados.get(semana_inicio)
    st.title("Control de horas")
    st.subheader(
        f"Semana del {semana_inicio.strftime('%d/%m/%Y')} al {semana_fin.strftime('%d/%m/%Y')}"
        f" · Contrato de {horario_guardado.contrato_horas} h"
        + (
            f" · Horario propio de la semana: {semana_propia.total_horas:g} h"
            if semana_propia is not None
            else ""
        )
    )
    col_sem_ant, col_sem_sig, _col_sem_vacia = st.columns([1, 1, 2])
    if col_sem_ant.button(
        "‹ Semana anterior", width="stretch", key="semana_anterior_top"
    ):
        st.session_state.semana -= timedelta(weeks=1)
        st.rerun()
    if col_sem_sig.button(
        "Semana siguiente ›", width="stretch", key="semana_siguiente_top"
    ):
        st.session_state.semana += timedelta(weeks=1)
        st.rerun()

    marcas_semana = db.marcas_entre(semana_inicio, semana_fin)
    excepciones_semana = db.excepciones_entre(semana_inicio, semana_fin)
    resumen = summarize_week(
        marcas_semana,
        semana_inicio,
        horario_guardado,
        excepciones_semana,
        horarios_semana_guardados,
    )

    columnas = st.columns(3)
    columnas[0].metric(
        "Trabajadas",
        fmt_minutos(resumen.minutos_trabajados),
        help="Suma real de tus marcaciones, sin contar la colación.",
    )
    columnas[1].metric(
        "En turnos programados",
        fmt_minutos(resumen.minutos_normales),
        help="La parte de tus turnos que calza con lo esperado; si te pasas, el excedente va a Extras.",
    )
    columnas[2].metric(
        "Faltan o sobran",
        formatear_faltan_sobran(resumen.diferencia_minutos),
        help="Compara lo trabajado con lo programado en tu horario: si trabajaste menos, faltan; si más, sobran.",
    )
    st.caption(
        f"Días completos: {resumen.dias_completos} · "
        f"Días incompletos: {resumen.dias_incompletos} · "
        f"Déficit diario acumulado: {fmt_minutos(resumen.minutos_deficit_diario)}"
    )

    # El registro de extras es mensual: tarjeta del mes elegido en Extras por mes.
    etiquetas_con_datos = [etiqueta_mes(t) for t in totales_por_mes]
    etiqueta_principal = st.session_state.get("mes_extras_selector")
    if not isinstance(etiqueta_principal, str) or not etiqueta_principal:
        etiqueta_principal = (
            etiquetas_con_datos[-1]
            if etiquetas_con_datos
            else _etiqueta_mes(date.today().year, date.today().month)
        )
    anio_principal, mes_principal_num = _anio_mes_de_etiqueta(etiqueta_principal)
    total_principal = next(
        (
            t
            for t in totales_por_mes
            if t.anio == anio_principal and t.mes == mes_principal_num
        ),
        monthly_total_for_month(
            marcas_guardadas,
            horario_guardado,
            anio_principal,
            mes_principal_num,
            excepciones_guardadas,
            horarios_semana_guardados,
        ),
    )
    tarjeta_horas_extras(
        f"★ Horas extras de {etiqueta_principal}", total_principal.minutos_extra
    )
    st.caption(
        "Las horas extras se registran por mes: cámbialo en la pestaña "
        "«Extras por mes» (ahí ves normales, trabajadas y el detalle diario)."
    )

    if not marcas_semana:
        st.info(
            "Aún no hay marcaciones en esta semana. "
            "Conecta tu Gmail en el panel lateral y pulsa «Sincronizar Gmail»: "
            "la primera vez importará los últimos 2 meses y luego seguirá con "
            "las nuevas."
        )

    for dia in resumen.dias:
        if dia.anomalias:
            mensaje = "; ".join(dia.anomalias)
            if "Sin salida" in mensaje:
                mensaje += " (revisa si te faltó marcar la salida)"
            st.warning(
                f"{dia.fecha.strftime('%d/%m/%Y')} ({DIAS_SEMANA[dia.fecha.weekday()]})"
                f": {mensaje}."
            )
        if dia.es_turno_extra:
            st.info(
                f"{dia.fecha.strftime('%d/%m/%Y')} ({DIAS_SEMANA[dia.fecha.weekday()]}): "
                f"día extra (no era tu horario) — {fmt_minutos(dia.minutos_extra)} de extras."
            )

    filas = weekly_rows(resumen)

    def _resaltar_extras(valor: object) -> str:
        if _es_extra_positivo(valor):
            return (
                f"background-color:{COLOR_EXTRAS};"
                f"color:{COLOR_EXTRAS_TEXTO};font-weight:700"
            )
        return ""

    tabla_semana = (
        _tabla_legible(
            filas,
            [
                "Horas trabajadas",
                "Horas en turnos programados",
                "Horas extras",
            ],
        )
        .style.map(_resaltar_extras, subset=["Horas extras"])
        .map(_color_faltan_sobran, subset=["Faltan / Sobran"])
    )
    st.dataframe(tabla_semana, width="stretch", hide_index=True)

    datos_grafico = pd.DataFrame(chart_rows(resumen))
    grafico = (
        alt.Chart(datos_grafico)
        .mark_bar()
        .encode(
            x=alt.X("Día:N", sort=list(DIAS_SEMANA), title=None),
            y=alt.Y("Horas (h):Q", title="Horas"),
            color=alt.Color(
                "Serie:N",
                title=None,
                scale=alt.Scale(
                    domain=["Trabajadas"],
                    range=["#2563EB"],
                ),
            ),
            xOffset="Serie:N",
            tooltip=["Día", "Serie", "Horas (h)"],
        )
        .properties(height=320)
    )
    st.altair_chart(grafico, width="stretch")

    st.download_button(
        "⬇ Descargar Excel de la semana",
        data=build_excel(
            resumen,
            marcas_semana,
            excepciones_semana,
            total_historico_extra_minutos=totales_historicos.minutos_extra,
            totales_mensuales=totales_por_mes,
        ),
        file_name=nombre_archivo_excel(resumen),
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    with st.expander("Ver marcaciones de la semana"):
        if marcas_semana:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Fecha": m.fecha.isoformat(),
                            "Hora": m.hora.strftime("%H:%M:%S"),
                            "Tipo": m.tipo,
                            "Ubicación": m.ubicacion or "",
                        }
                        for m in marcas_semana
                    ]
                ),
                width="stretch",
                hide_index=True,
            )
        else:
            st.caption("Sin marcaciones en esta semana.")

with tab_calendario:
    st.title("Calendario de turnos")
    st.caption(
        "Marca turnos puntuales por fecha (ej. cambiar un miércoles por un martes): "
        "la excepción del calendario manda sobre el horario propio de la semana "
        "y sobre el horario semanal base."
    )

    mes_inicio: date = st.session_state.calendario_mes
    col_mes_ant, col_mes_hoy, col_mes_sig = st.columns(3)
    if col_mes_ant.button("‹ Mes anterior", width="stretch"):
        nuevo_mes = subtract_months(mes_inicio, 1)
        st.session_state.calendario_mes = nuevo_mes
        st.session_state.fecha_calendario = nuevo_mes
        st.rerun()
    if col_mes_hoy.button("Mes actual", width="stretch"):
        hoy = date.today()
        st.session_state.calendario_mes = hoy.replace(day=1)
        st.session_state.fecha_calendario = hoy
        st.rerun()
    if col_mes_sig.button("Mes siguiente ›", width="stretch"):
        nuevo_mes = subtract_months(mes_inicio, -1)
        st.session_state.calendario_mes = nuevo_mes
        st.session_state.fecha_calendario = nuevo_mes
        st.rerun()

    st.subheader(f"{MESES_ES[mes_inicio.month - 1]} {mes_inicio.year}")
    st.markdown(
        "**●** turno normal · **★** turno extra (sin horario) · "
        "**⚠** incompleto o programado sin registro · **✎** excepción de calendario · "
        "**◈** horario propio de esa semana · "
        f"**fondo amarillo** = día con horas extras"
    )

    ultimo_dia = date(
        mes_inicio.year,
        mes_inicio.month,
        calendario_modulo.monthrange(mes_inicio.year, mes_inicio.month)[1],
    )
    marcas_mes = db.marcas_entre(mes_inicio, ultimo_dia)
    excepciones_mes = db.excepciones_entre(mes_inicio, ultimo_dia)
    celdas = build_month(
        mes_inicio.year,
        mes_inicio.month,
        marcas_mes,
        horario_guardado,
        excepciones_mes,
        horarios_semana_guardados,
    )
    fecha_seleccionada: date = st.session_state.fecha_calendario

    # Días con horas extras: botón amarillo bien visible.
    fechas_con_extras = [c.fecha for c in celdas if c.resumen.minutos_extra > 0]
    if fechas_con_extras:
        reglas: list[str] = []
        for fecha_extra in fechas_con_extras:
            clave = f"cal_{fecha_extra.isoformat()}"
            reglas.append(
                f'[class*="st-key-{clave}"] button {{'
                f"background-color:{COLOR_EXTRAS} !important;"
                f"color:{COLOR_EXTRAS_TEXTO} !important;"
                "border:2px solid #B45309 !important;font-weight:700;}"
                "\n"
                f'[class*="st-key-{clave}"] button p '
                f"{{color:{COLOR_EXTRAS_TEXTO} !important;}}"
            )
        st.markdown(f"<style>{''.join(reglas)}</style>", unsafe_allow_html=True)

    encabezado = st.columns(7)
    for indice, nombre in enumerate(["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]):
        encabezado[indice].markdown(f"**{nombre}**")

    desplazamiento = celdas[0].fecha.weekday()
    posicion = 0
    while posicion < len(celdas) + desplazamiento:
        fila_cols = st.columns(7)
        for col in range(7):
            indice = posicion - desplazamiento
            if 0 <= indice < len(celdas):
                celda = celdas[indice]
                simbolos = ""
                if celda.estado in {"extra", "incompleto", "programado_sin_registro"}:
                    simbolos += "★ " if celda.estado == "extra" else "⚠ "
                elif celda.estado == "normal":
                    simbolos += "● "
                if celda.resumen.es_excepcion:
                    simbolos += "✎"
                elif celda.resumen.fuente_asignacion == "horario_semana":
                    simbolos += "◈"
                detalle = ""
                if celda.resumen.marcas:
                    detalle = f"\n{fmt_minutos(celda.resumen.minutos_trabajados)}" + (
                        " extra" if celda.estado == "extra" else ""
                    )
                etiqueta = f"{celda.fecha.day} {simbolos}{detalle}".strip()
                if fila_cols[col].button(
                    etiqueta,
                    key=f"cal_{celda.fecha.isoformat()}",
                    width="stretch",
                    type="primary" if celda.fecha == fecha_seleccionada else "secondary",
                    help=f"{celda.fecha.strftime('%d/%m/%Y')} — {celda.estado}",
                ):
                    st.session_state.fecha_calendario = celda.fecha
                    st.rerun()
            posicion += 1

    # Detalle y edición del día seleccionado.
    inicio_mes_sel = fecha_seleccionada.replace(day=1)
    fin_mes_sel = date(
        fecha_seleccionada.year,
        fecha_seleccionada.month,
        calendario_modulo.monthrange(
            fecha_seleccionada.year, fecha_seleccionada.month
        )[1],
    )
    celda_detalle = cell_for_date(
        fecha_seleccionada,
        db.marcas_entre(inicio_mes_sel, fin_mes_sel),
        horario_guardado,
        db.excepciones_entre(inicio_mes_sel, fin_mes_sel),
        horarios_semana_guardados,
    )
    resumen_dia = celda_detalle.resumen
    excepcion_actual = db.obtener_excepcion(fecha_seleccionada)
    semana_del_dia = horarios_semana_guardados.get(monday_of(fecha_seleccionada))

    st.divider()
    st.subheader(
        f"{fecha_seleccionada.strftime('%d/%m/%Y')} · "
        f"{DIAS_SEMANA[fecha_seleccionada.weekday()]}"
    )
    col_detalle, col_edicion = st.columns(2)
    with col_detalle:
        st.caption(
            f"Lo que tenías programado: {FUENTES_LABEL.get(resumen_dia.fuente_asignacion, resumen_dia.fuente_asignacion)}"
            + (f" · Nota: {celda_detalle.nota}" if celda_detalle.nota else "")
            + (
                f" · Semana con horario propio ({semana_del_dia.total_horas:g} h)"
                if semana_del_dia is not None
                else ""
            )
        )
        metricas = st.columns(3)
        metricas[0].metric("Programado", fmt_minutos(resumen_dia.minutos_esperados))
        metricas[1].metric("Trabajaste", fmt_minutos(resumen_dia.minutos_trabajados))
        with metricas[2]:
            tarjeta_horas_extras("★ Extras del día", resumen_dia.minutos_extra)
        if resumen_dia.marcas:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Hora": m.hora.strftime("%H:%M:%S"),
                            "Tipo": m.tipo,
                            "Ubicación": m.ubicacion or "",
                        }
                        for m in resumen_dia.marcas
                    ]
                ),
                width="stretch",
                hide_index=True,
            )
            if resumen_dia.minutos_colacion is not None:
                st.caption(f"Colación: {resumen_dia.minutos_colacion} min")
        else:
            st.caption("Sin marcaciones sincronizadas para este día.")
        if resumen_dia.anomalias:
            st.warning("; ".join(resumen_dia.anomalias) + ".")

    with col_edicion:
        opciones_asignacion = [
            "Usar mi horario normal",
            "Turno normal este día",
            "Sin turno este día",
        ]
        indice_asignacion = 0
        if excepcion_actual is not None:
            indice_asignacion = 1 if excepcion_actual.tipo == "normal" else 2
        asignacion = st.radio(
            "Asignar este día",
            opciones_asignacion,
            index=indice_asignacion,
            key=f"asig_{fecha_seleccionada.isoformat()}",
        )

        horas_puntuales = 0.0
        if asignacion == "Turno normal este día":
            horas_base_dia = (
                semana_del_dia.horas_dia(fecha_seleccionada)
                if semana_del_dia is not None
                else horario_guardado.horas_por_dia.get(
                    fecha_seleccionada.weekday(), 0.0
                )
            )
            if excepcion_actual is not None and excepcion_actual.tipo == "normal":
                sugeridas = excepcion_actual.horas_esperadas
            elif horas_base_dia > 0:
                sugeridas = horas_base_dia
            elif horario_guardado.contrato_horas <= 20:
                sugeridas = 5.0
            elif horario_guardado.contrato_horas <= 30:
                sugeridas = 6.0
            else:
                sugeridas = 8.0
            horas_puntuales = st.number_input(
                "Horas esperadas este día",
                min_value=0.5,
                max_value=24.0,
                step=0.5,
                value=float(sugeridas),
                key=f"horas_punt_{fecha_seleccionada.isoformat()}",
            )

        nota = st.text_input(
            "Nota (opcional)",
            value=excepcion_actual.nota or "" if excepcion_actual else "",
            key=f"nota_{fecha_seleccionada.isoformat()}",
        )

        esperado_previo = (
            0
            if asignacion == "Sin turno este día"
            else int(round(horas_puntuales * 60))
            if asignacion == "Turno normal este día"
            else resumen_dia.minutos_esperados
        )
        extra_previo = max(0, resumen_dia.minutos_trabajados - esperado_previo)
        st.caption(
            f"Con esto: {fmt_minutos(min(resumen_dia.minutos_trabajados, esperado_previo))} "
            f"en turnos programados · {fmt_minutos(extra_previo)} extras."
        )

        col_guardar, col_quitar = st.columns(2)
        if col_guardar.button("Guardar este día", width="stretch"):
            if asignacion == "Usar mi horario normal":
                db.borrar_excepcion(fecha_seleccionada)
            elif asignacion == "Turno normal este día":
                db.guardar_excepcion(
                    CalendarOverride(
                        fecha=fecha_seleccionada,
                        tipo="normal",
                        horas_esperadas=float(horas_puntuales),
                        nota=nota.strip() or None,
                    )
                )
            else:
                db.guardar_excepcion(
                    CalendarOverride(
                        fecha=fecha_seleccionada,
                        tipo="sin_turno",
                        nota=nota.strip() or None,
                    )
                )
            st.rerun()
        if col_quitar.button(
            "Quitar excepción",
            width="stretch",
            disabled=excepcion_actual is None,
        ):
            db.borrar_excepcion(fecha_seleccionada)
            st.rerun()

    st.markdown("#### Excepciones marcadas en este mes")
    if excepciones_mes:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Fecha": exc.fecha.isoformat(),
                        "Tipo": "Turno normal" if exc.tipo == "normal" else "Sin turno",
                        "Horas programadas": exc.horas_esperadas,
                        "Nota": exc.nota or "",
                    }
                    for exc in sorted(
                        excepciones_mes.values(), key=lambda exc: exc.fecha
                    )
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.caption("Ninguna excepción este mes: rige el horario semanal base.")

with tab_mensual:
    st.title("Horas extras por mes")
    st.caption(
        "Totales mensuales calculados con el mismo criterio semanal: "
        "horas normales hasta lo esperado y excedente como extra (amarillo)."
    )

    if not marcas_guardadas:
        st.info(
            "Aún no hay marcaciones sincronizadas. Pulsa «Sincronizar Gmail» "
            "en el panel lateral para importar los últimos 2 meses."
        )
    else:
        hoy = date.today()
        mes_actual = next(
            (t for t in totales_por_mes if t.anio == hoy.year and t.mes == hoy.month),
            None,
        )
        # Navegación y búsqueda amigable entre meses (arriba de todo).
        etiquetas_meses = [etiqueta_mes(t) for t in totales_por_mes]
        if "mes_extras_selector" not in st.session_state:
            st.session_state.mes_extras_selector = etiquetas_meses[-1]
        # Opciones = meses con datos + el buscado a mano si no tenía datos.
        opciones_meses = list(etiquetas_meses)
        etiqueta_actual = st.session_state.mes_extras_selector
        if etiqueta_actual not in opciones_meses:
            clave_nueva = _anio_mes_de_etiqueta(etiqueta_actual)
            posicion = 0
            for etiqueta_datos in opciones_meses:
                if _anio_mes_de_etiqueta(etiqueta_datos) < clave_nueva:
                    posicion += 1
            opciones_meses.insert(posicion, etiqueta_actual)
        indice_mes = opciones_meses.index(st.session_state.mes_extras_selector)

        # Los botones cambian el mes vía callback: corre antes de dibujar
        # el selector, evitando el error de tocar su estado ya instanciado.
        def _ir_a_mes(etiqueta: str) -> None:
            st.session_state["mes_extras_selector"] = etiqueta

        def _buscar_mes_callback(anio: int, mes: int) -> None:
            _ir_a_mes(_etiqueta_mes(anio, mes))

        col_mes_ant, col_mes_sel, col_mes_sig, col_mes_hoy = st.columns([1, 2, 1, 1])
        col_mes_ant.button(
            "‹ Mes anterior",
            width="stretch",
            disabled=indice_mes == 0,
            key="extras_mes_anterior",
            on_click=_ir_a_mes,
            args=(opciones_meses[indice_mes - 1] if indice_mes > 0 else "",),
        )
        mes_elegido = col_mes_sel.selectbox(
            "Mes a revisar",
            opciones_meses,
            key="mes_extras_selector",
        )
        col_mes_sig.button(
            "Mes siguiente ›",
            width="stretch",
            disabled=indice_mes >= len(opciones_meses) - 1,
            key="extras_mes_siguiente",
            on_click=_ir_a_mes,
            args=(
                opciones_meses[indice_mes + 1]
                if indice_mes < len(opciones_meses) - 1
                else "",
            ),
        )
        col_mes_hoy.button(
            "Ir al mes actual",
            width="stretch",
            key="extras_mes_hoy",
            on_click=_ir_a_mes,
            args=(_etiqueta_mes(hoy.year, hoy.month),),
        )

        anio_elegido, mes_elegido_num = _anio_mes_de_etiqueta(mes_elegido)
        col_buscar_mes, col_buscar_anio, col_buscar_btn = st.columns([2, 1, 1])
        mes_buscado = col_buscar_mes.selectbox(
            "Buscar mes",
            list(range(12)),
            index=mes_elegido_num - 1,
            format_func=lambda i: MESES_ES[i],
            key="buscar_mes_nombre",
        )
        anio_buscado = col_buscar_anio.number_input(
            "Año",
            min_value=2020,
            max_value=2100,
            value=anio_elegido,
            step=1,
            key="buscar_anio_num",
        )
        col_buscar_btn.button(
            "Buscar mes",
            width="stretch",
            key="buscar_mes_btn",
            on_click=_buscar_mes_callback,
            args=(int(anio_buscado), mes_buscado + 1),
        )

        total_elegido = next(
            (
                t
                for t in totales_por_mes
                if t.anio == anio_elegido and t.mes == mes_elegido_num
            ),
            monthly_total_for_month(
                marcas_guardadas,
                horario_guardado,
                anio_elegido,
                mes_elegido_num,
                excepciones_guardadas,
                horarios_semana_guardados,
            ),
        )
        cols_totales = st.columns(3)
        with cols_totales[0]:
            tarjeta_horas_extras(
                "★ Total histórico de horas extras",
                totales_historicos.minutos_extra,
            )
        with cols_totales[1]:
            tarjeta_horas_extras(
                f"★ Extras en {MESES_ES[hoy.month - 1]} {hoy.year}",
                mes_actual.minutos_extra if mes_actual else 0,
            )
        cols_totales[2].metric("Meses con datos", len(totales_por_mes))

        cols_mes = st.columns(4)
        with cols_mes[0]:
            tarjeta_horas_extras(
                f"★ Extras en {mes_elegido}", total_elegido.minutos_extra
            )
        cols_mes[1].metric(
            "Trabajadas",
            fmt_minutos(total_elegido.minutos_trabajados),
            help="Suma real de tus marcaciones, sin contar la colación.",
        )
        cols_mes[2].metric(
            "En turnos programados",
            fmt_minutos(total_elegido.minutos_normales),
            help="La parte de tus turnos que calza con lo esperado; si te pasas, el excedente va a Extras.",
        )
        cols_mes[3].metric(
            "Faltan o sobran",
            formatear_faltan_sobran(
                total_elegido.minutos_trabajados - total_elegido.minutos_esperados
            ),
            help="Compara lo trabajado con lo programado en tu horario: si trabajaste menos, faltan; si más, sobran.",
        )

        hay_marcas_mes = any(
            m.fecha.year == anio_elegido and m.fecha.month == mes_elegido_num
            for m in marcas_guardadas
        )
        if not hay_marcas_mes:
            st.info(
                f"Sin marcaciones en {mes_elegido}. Si hay correos de ese mes, "
                "impórtalos desde «Un mes específico» en el panel lateral y vuelve aquí."
            )

        fecha_previa = subtract_months(date(anio_elegido, mes_elegido_num, 1), 1)
        previo = next(
            (
                t
                for t in totales_por_mes
                if t.anio == fecha_previa.year and t.mes == fecha_previa.month
            ),
            monthly_total_for_month(
                marcas_guardadas,
                horario_guardado,
                fecha_previa.year,
                fecha_previa.month,
                excepciones_guardadas,
                horarios_semana_guardados,
            ),
        )

        def _con_signo(minutos: int) -> str:
            return ("+" if minutos > 0 else "") + fmt_minutos(minutos)

        st.caption(
            f"Extras vs. {etiqueta_mes(previo)}: "
            f"{_con_signo(total_elegido.minutos_extra - previo.minutos_extra)} "
            f"· Trabajadas vs. {etiqueta_mes(previo)}: "
            f"{_con_signo(total_elegido.minutos_trabajados - previo.minutos_trabajados)}"
        )
        st.caption(
            "Lectura: **Trabajadas** = suma real de marcaciones (sin colación). "
            "**En turnos programados** = parte dentro del horario hasta lo esperado "
            "(el excedente va a Extras). **Faltan / Sobran** compara lo trabajado "
            "con lo programado en tu horario (actual más excepciones del calendario), "
            "en palabras simples."
        )

        # Gráfico mensual agrupado: dos barras por mes, con colores a elección.
        with st.expander("🎨 Colores del gráfico"):
            col_color_prog, col_color_extra = st.columns(2)
            color_programados = col_color_prog.color_picker(
                "En turnos programados", "#F97316", key="color_programados"
            )
            color_extras = col_color_extra.color_picker(
                "Extras", COLOR_EXTRAS, key="color_extras"
            )
        st.caption(
            "Cada mes trae dos barras lado a lado: en turnos programados y extras."
        )
        datos_mensuales = pd.DataFrame(monthly_chart_rows(totales_por_mes))
        etiquetas_meses = [etiqueta_mes(t) for t in totales_por_mes]
        grafico_mensual = (
            alt.Chart(datos_mensuales)
            .mark_bar()
            .encode(
                x=alt.X("Mes:N", sort=etiquetas_meses, title=None),
                y=alt.Y("Horas (h):Q", title="Horas"),
                color=alt.Color(
                    "Serie:N",
                    title=None,
                    scale=alt.Scale(
                        domain=["En turnos programados", "Extras"],
                        range=[color_programados, color_extras],
                    ),
                ),
                xOffset="Serie:N",
                tooltip=["Mes", "Serie", "Horas (h)"],
            )
            .properties(height=340)
        )
        st.altair_chart(grafico_mensual, width="stretch")

        def _resaltar_extra_mensual(valor: object) -> str:
            if _es_extra_positivo(valor):
                return (
                    f"background-color:{COLOR_EXTRAS};"
                    f"color:{COLOR_EXTRAS_TEXTO};font-weight:700"
                )
            return ""

        tabla_mensual = (
            _tabla_legible(
                monthly_rows(totales_por_mes),
                [
                    "Horas trabajadas",
                    "Horas en turnos programados",
                    "Horas extras",
                ],
            )
            .style.map(_resaltar_extra_mensual, subset=["Horas extras"])
            .map(_color_faltan_sobran, subset=["Faltan / Sobran"])
        )
        st.dataframe(tabla_mensual, width="stretch", hide_index=True)

        # Detalle diario del mes elegido (selector arriba), fijo al final.
        st.subheader(f"Día a día de {mes_elegido}")
        inicio_mes = date(total_elegido.anio, total_elegido.mes, 1)
        fin_mes = date(
            total_elegido.anio,
            total_elegido.mes,
            calendario_modulo.monthrange(total_elegido.anio, total_elegido.mes)[1],
        )
        celdas_mes = build_month(
            total_elegido.anio,
            total_elegido.mes,
            db.marcas_entre(inicio_mes, fin_mes),
            horario_guardado,
            db.excepciones_entre(inicio_mes, fin_mes),
            horarios_semana_guardados,
        )
        st.caption(
            f"Días programados en {mes_elegido}: "
            f"{sum(1 for c in celdas_mes if c.resumen.es_dia_programado)}"
        )
        ver_todos_los_dias = st.checkbox(
            "Ver todos los días del mes", key="detalle_todos_los_dias"
        )
        filas_detalle = [
            {
                "Fecha": celda.fecha.isoformat(),
                "Día": DIAS_SEMANA[celda.fecha.weekday()],
                "Programado": "Sí" if celda.resumen.es_dia_programado else "No",
                "Trabajadas (h)": round(celda.resumen.minutos_trabajados / 60, 2),
                "En turnos programados (h)": round(
                    celda.resumen.minutos_normales / 60, 2
                ),
                "Extras (h)": round(celda.resumen.minutos_extra / 60, 2),
                "Excepción": "Sí" if celda.resumen.es_excepcion else "No",
                "Horario propio": (
                    "Sí" if celda.resumen.fuente_asignacion == "horario_semana" else "No"
                ),
                "Estado": celda.estado,
            }
            for celda in sorted(celdas_mes, key=lambda c: c.fecha)
            if ver_todos_los_dias or celda.resumen.marcas or celda.resumen.es_excepcion
        ]
        if filas_detalle:
            tabla_detalle = _tabla_legible(
                filas_detalle,
                ["Trabajadas (h)", "En turnos programados (h)", "Extras (h)"],
            ).style.map(_resaltar_extra_mensual, subset=["Extras (h)"])
            st.dataframe(tabla_detalle, width="stretch", hide_index=True)
        else:
            st.caption("Sin días con marcaciones ni excepciones en este mes.")
