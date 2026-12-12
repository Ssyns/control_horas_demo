# Control de Horas · Demo de prueba

Esta es una **versión de demostración** de Control de Horas, la app que
calcula tus horas trabajadas y tus horas extras a partir de tus marcaciones.
Sirve solo para probar y mostrar la app: no es la versión real.

## Cómo abrirla

1. Descarga o copia la carpeta completa (no separes el `.exe` de `_internal`).
2. Haz doble clic en **`ControlDeHoras.exe`**.
3. Se abre sola en el navegador (normalmente `http://localhost:8501`).

Requiere Windows.

## Qué tiene de especial esta demo

- **Datos de ejemplo inventados**: ~5 meses de marcaciones ficticias (jornadas,
  atrasos, horas extras, vacaciones, un día incompleto, un sábado extra y un
  feriado trabajado). No hay datos de personas reales.
- **Sin conexión a Gmail**: no se puede ingresar correo ni contraseña, y no lee
  ningún buzón real.
- **Se borra sola**: 2 minutos después de abrirla, la app se cierra y la
  carpeta se elimina automáticamente.

¿Necesitas más tiempo para la demostración? Abre una consola en esta carpeta:

```bat
set CONTROL_HORAS_DEMO_MINUTOS=15
ControlDeHoras.exe
```

## Qué puedes probar

- Resumen de la semana: horas trabajadas, en turnos programados y extras.
- Tabla día a día con marcaciones y colación.
- Calendario de turnos (excepciones por fecha).
- Horario por semana (ajustar una semana puntual).
- Extras por mes y descarga del Excel.

## Desinstalar

Se borra sola al terminar, o haz doble clic en **`Desinstalar-demo.exe`**.

Más detalles en `LEEME-DEMO.txt` y el guion de la demo en `GUION-DEMO.md`.
