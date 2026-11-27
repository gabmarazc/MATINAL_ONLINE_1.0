from __future__ import annotations

"""
modules/snapshot_matinal.py

Constructor centralizado del snapshot diario de MATINAL ONLINE.

Objetivo
--------
Generar un unico archivo Excel denominado:

    Matinal DD-MM-AAAA.xlsx

La fecha se toma exclusivamente de filtros_globales['dia_matinal'].
El archivo contiene solo resultados finales visibles:

- KPIs visibles.
- Tablas agregadas de resultados visibles.
- Rankings, matrices o resúmenes visibles.

No guarda bases, staging, detalle transaccional, batallas, auditorías,
oportunidades por cliente ni estructuras necesarias para recalcular MATINAL.

Este modulo no ejecuta CORE, BUSINESS_RULES, SQL ni recalculos. Los reportes
registran aqui los mismos objetos finales que utilizan para renderizar.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Iterable, Mapping
import re

import pandas as pd

try:
    import streamlit as st
except ImportError:  # Permite validar o usar el generador fuera de Streamlit.
    st = None


# -----------------------------------------------------------------------------
# CONTRATO INSTITUCIONAL
# -----------------------------------------------------------------------------

MODULOS_SNAPSHOT: dict[str, dict[str, Any]] = {
    "GERENCIAL": {"orden": 10, "activo": True, "futuro": False},
    "KILOS_CONSOLIDADO": {"orden": 20, "activo": True, "futuro": False},
    "KILOS": {"orden": 30, "activo": True, "futuro": False},
    "CCC": {"orden": 40, "activo": True, "futuro": False},
    "COBERTURA": {"orden": 50, "activo": True, "futuro": False},
    "RYC": {"orden": 60, "activo": True, "futuro": False},
    "MINEGOCIO": {"orden": 70, "activo": True, "futuro": False},
    "TP": {"orden": 80, "activo": True, "futuro": False},
    "COMPROMISOS": {"orden": 90, "activo": True, "futuro": False},
    # Modulo previsto. Se activara cuando exista un reporte final renderizado.
    "VESPERTINA": {"orden": 100, "activo": False, "futuro": True},
}

MODULOS_EXCLUIDOS = {
    "OBJ_KILOS",
    "SEGUIMIENTO_ENTREGAS",
}

CLAVE_SESSION_STATE = "_snapshot_matinal_registro"
CLAVE_ESCENARIO = "_snapshot_matinal_escenario"
CLAVE_CICLO = "_snapshot_matinal_ciclo"
CLAVE_CICLO_ACTIVO = "_snapshot_matinal_ciclo_activo"

CARACTERES_INVALIDOS_HOJA = re.compile(r"[\\/*?:\[\]]")


# -----------------------------------------------------------------------------
# MODELO DE REGISTRO
# -----------------------------------------------------------------------------


@dataclass
class BloqueTabla:
    titulo: str
    tabla: pd.DataFrame


@dataclass
class SeccionSnapshot:
    modulo: str
    titulo: str
    kpis: list[tuple[str, Any]] = field(default_factory=list)
    tablas: list[BloqueTabla] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


# -----------------------------------------------------------------------------
# FECHAS Y NOMBRES
# -----------------------------------------------------------------------------


def _parsear_dia_matinal(valor: Any) -> date:
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor

    texto = str(valor or "").strip()
    if not texto:
        raise ValueError("El Día Matinal está vacío.")

    formatos = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y")
    for formato in formatos:
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            continue

    convertido = pd.to_datetime(texto, errors="coerce", dayfirst=True)
    if pd.isna(convertido):
        raise ValueError(f"No se pudo interpretar Día Matinal: {valor!r}")
    return convertido.date()


def obtener_dia_matinal(filtros_globales: Mapping[str, Any]) -> date:
    if not isinstance(filtros_globales, Mapping):
        raise TypeError("filtros_globales debe ser un mapping.")
    if "dia_matinal" not in filtros_globales:
        raise ValueError("Falta filtros_globales['dia_matinal'].")
    return _parsear_dia_matinal(filtros_globales["dia_matinal"])


def nombre_archivo_snapshot(filtros_globales: Mapping[str, Any]) -> str:
    dia = obtener_dia_matinal(filtros_globales)
    return f"Matinal {dia.strftime('%d-%m-%Y')}.xlsx"


def _nombre_hoja_seguro(nombre: str, usados: set[str]) -> str:
    base = CARACTERES_INVALIDOS_HOJA.sub("_", str(nombre).strip()) or "RESULTADOS"
    base = base[:31]
    candidato = base
    numero = 2
    while candidato.upper() in usados:
        sufijo = f"_{numero}"
        candidato = f"{base[: 31 - len(sufijo)]}{sufijo}"
        numero += 1
    usados.add(candidato.upper())
    return candidato


# -----------------------------------------------------------------------------
# REGISTRO EN MEMORIA DE RESULTADOS YA RENDERIZADOS
# -----------------------------------------------------------------------------


def _state() -> dict[str, Any]:
    if st is None:
        raise RuntimeError("El registro interactivo requiere Streamlit.")
    return st.session_state


def _normalizar_modulo(modulo: str) -> str:
    clave = str(modulo or "").strip().upper()
    if not clave:
        raise ValueError("El nombre del módulo está vacío.")
    if clave in MODULOS_EXCLUIDOS:
        raise ValueError(f"El módulo {clave} está excluido del snapshot diario.")
    if clave not in MODULOS_SNAPSHOT:
        raise ValueError(
            f"Módulo no registrado para snapshot: {clave}. "
            "Debe agregarse explícitamente a MODULOS_SNAPSHOT."
        )
    if not MODULOS_SNAPSHOT[clave]["activo"]:
        estado = "futuro" if MODULOS_SNAPSHOT[clave].get("futuro") else "inactivo"
        raise ValueError(
            f"El módulo {clave} está definido como {estado} y aún no está activo."
        )
    return clave


def _normalizar_kpis(
    kpis: Mapping[str, Any] | Iterable[tuple[str, Any]] | None,
) -> list[tuple[str, Any]]:
    if kpis is None:
        return []
    items = list(kpis.items()) if isinstance(kpis, Mapping) else list(kpis)
    salida: list[tuple[str, Any]] = []
    for etiqueta, valor in items:
        etiqueta_txt = str(etiqueta or "").strip()
        if etiqueta_txt:
            salida.append((etiqueta_txt, valor))
    return salida


def _normalizar_tablas(
    tablas: Mapping[str, pd.DataFrame] | Iterable[tuple[str, pd.DataFrame]] | None,
) -> list[BloqueTabla]:
    if tablas is None:
        return []
    items = list(tablas.items()) if isinstance(tablas, Mapping) else list(tablas)
    salida: list[BloqueTabla] = []
    for titulo, tabla in items:
        if tabla is None:
            continue
        if not isinstance(tabla, pd.DataFrame):
            raise TypeError(f"La tabla {titulo!r} no es un pandas.DataFrame.")
        salida.append(
            BloqueTabla(titulo=str(titulo).strip() or "RESULTADOS", tabla=tabla.copy())
        )
    return salida


def iniciar_snapshot(
    filtros_globales: Mapping[str, Any], limpiar: bool = False
) -> None:
    """Inicializa el registro para el escenario aplicado sin generar ningún archivo."""
    dia = obtener_dia_matinal(filtros_globales)
    escenario = {
        "dia_matinal": dia.strftime("%d/%m/%Y"),
        "dia_venta": str(filtros_globales.get("dia_venta", "")),
        "anio": filtros_globales.get("anio"),
        "mes": filtros_globales.get("mes"),
        "supervisor": filtros_globales.get("supervisor", "TODOS"),
    }

    state = _state()
    escenario_anterior = state.get(CLAVE_ESCENARIO)
    cambio_escenario = escenario_anterior != escenario

    if limpiar or cambio_escenario or CLAVE_SESSION_STATE not in state:
        state[CLAVE_SESSION_STATE] = {}
    state[CLAVE_ESCENARIO] = escenario


def iniciar_orquestacion_central(
    filtros_globales: Mapping[str, Any],
    *,
    limpiar: bool = True,
) -> dict[str, Any]:
    """
    Abre un ciclo central de snapshot para el escenario aplicado.

    Debe llamarse una sola vez desde app.py, antes de renderizar los reportes que
    registrarán resultados. Por defecto elimina cualquier fotografía anterior para
    impedir que se mezclen módulos de ejecuciones distintas.
    """
    iniciar_snapshot(filtros_globales, limpiar=limpiar)
    state = _state()
    ciclo = {
        "iniciado": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        "escenario": dict(state.get(CLAVE_ESCENARIO, {})),
    }
    state[CLAVE_CICLO] = ciclo
    state[CLAVE_CICLO_ACTIVO] = True
    return ciclo.copy()


def cerrar_orquestacion_central() -> None:
    """Cierra lógicamente el ciclo sin borrar los resultados registrados."""
    state = _state()
    state[CLAVE_CICLO_ACTIVO] = False


def estado_orquestacion(
    modulos_requeridos: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Devuelve el estado central, los módulos presentes y los faltantes."""
    state = _state()
    presentes = obtener_modulos_registrados()

    if modulos_requeridos is None:
        requeridos = [
            modulo
            for modulo, cfg in sorted(
                MODULOS_SNAPSHOT.items(), key=lambda item: item[1]["orden"]
            )
            if cfg.get("activo") and not cfg.get("futuro")
        ]
    else:
        requeridos = []
        for modulo in modulos_requeridos:
            clave = str(modulo or "").strip().upper()
            if not clave:
                continue
            if clave in MODULOS_EXCLUIDOS:
                raise ValueError(
                    f"El módulo {clave} está excluido del snapshot diario."
                )
            if clave not in MODULOS_SNAPSHOT:
                raise ValueError(f"Módulo no registrado para snapshot: {clave}.")
            if MODULOS_SNAPSHOT[clave].get("futuro"):
                continue
            if clave not in requeridos:
                requeridos.append(clave)
        requeridos.sort(key=lambda clave: MODULOS_SNAPSHOT[clave]["orden"])

    faltantes = [modulo for modulo in requeridos if modulo not in presentes]
    return {
        "ciclo_activo": bool(state.get(CLAVE_CICLO_ACTIVO, False)),
        "ciclo": dict(state.get(CLAVE_CICLO, {})),
        "escenario": dict(state.get(CLAVE_ESCENARIO, {})),
        "presentes": presentes,
        "requeridos": requeridos,
        "faltantes": faltantes,
        "completo": not faltantes,
    }


def validar_orquestacion(
    modulos_requeridos: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Valida que el ciclo central tenga todos los módulos solicitados."""
    estado = estado_orquestacion(modulos_requeridos)
    if not estado["presentes"]:
        raise RuntimeError("El ciclo central no contiene resultados registrados.")
    if estado["faltantes"]:
        raise RuntimeError(
            "El snapshot central está incompleto. Faltan módulos: "
            + ", ".join(estado["faltantes"])
        )
    return estado


def limpiar_snapshot() -> None:
    state = _state()
    state[CLAVE_SESSION_STATE] = {}
    state.pop(CLAVE_ESCENARIO, None)
    state.pop(CLAVE_CICLO, None)
    state.pop(CLAVE_CICLO_ACTIVO, None)


def registrar_resultados(
    modulo: str,
    titulo: str,
    *,
    kpis: Mapping[str, Any] | Iterable[tuple[str, Any]] | None = None,
    tablas: Mapping[str, pd.DataFrame]
    | Iterable[tuple[str, pd.DataFrame]]
    | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> None:
    """
    Registra exclusivamente resultados finales visibles de un reporte.

    Debe llamarse después de construir los mismos KPIs y tablas que se envían a
    st.metric, st.dataframe o AgGrid. No admite módulos excluidos o futuros.
    """
    clave = _normalizar_modulo(modulo)
    if not str(titulo or "").strip():
        raise ValueError("El título de la sección está vacío.")

    seccion = SeccionSnapshot(
        modulo=clave,
        titulo=str(titulo).strip(),
        kpis=_normalizar_kpis(kpis),
        tablas=_normalizar_tablas(tablas),
        metadata=dict(metadata or {}),
    )

    if not seccion.kpis and not seccion.tablas:
        raise ValueError(f"La sección {titulo!r} no contiene KPIs ni tablas.")

    state = _state()
    registro = state.setdefault(CLAVE_SESSION_STATE, {})
    registro[clave] = seccion


def obtener_modulos_registrados() -> list[str]:
    registro = _state().get(CLAVE_SESSION_STATE, {})
    return sorted(
        registro.keys(),
        key=lambda clave: MODULOS_SNAPSHOT.get(clave, {}).get("orden", 9999),
    )


def faltantes_snapshot() -> list[str]:
    presentes = set(obtener_modulos_registrados())
    esperados = {
        modulo
        for modulo, cfg in MODULOS_SNAPSHOT.items()
        if cfg.get("activo") and not cfg.get("futuro")
    }
    return sorted(
        esperados - presentes,
        key=lambda clave: MODULOS_SNAPSHOT[clave]["orden"],
    )


# -----------------------------------------------------------------------------
# CONSTRUCCIÓN DEL EXCEL
# -----------------------------------------------------------------------------


def _valor_excel(valor: Any) -> Any:
    if valor is None:
        return ""
    try:
        if pd.isna(valor):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(valor, (pd.Timestamp, datetime)):
        return valor.to_pydatetime() if isinstance(valor, pd.Timestamp) else valor
    if isinstance(valor, date):
        return valor
    if isinstance(valor, (list, tuple, set, dict)):
        return str(valor)
    return valor


def _escribir_titulo(ws, fila: int, texto: str, ancho: int = 8) -> int:
    from openpyxl.styles import Alignment, Font, PatternFill

    ws.cell(fila, 1, texto)
    ws.merge_cells(
        start_row=fila, start_column=1, end_row=fila, end_column=max(2, ancho)
    )
    celda = ws.cell(fila, 1)
    celda.font = Font(bold=True, color="FFFFFF", size=14)
    celda.fill = PatternFill("solid", fgColor="1E3A5F")
    celda.alignment = Alignment(horizontal="left")
    return fila + 2


def _escribir_kpis(ws, fila: int, kpis: list[tuple[str, Any]]) -> int:
    from openpyxl.styles import Alignment, Font, PatternFill

    if not kpis:
        return fila

    fila = _escribir_titulo(ws, fila, "KPIs VISIBLES", 4)
    ws.cell(fila, 1, "Indicador")
    ws.cell(fila, 2, "Valor")
    for col in (1, 2):
        celda = ws.cell(fila, col)
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="475569")
        celda.alignment = Alignment(horizontal="center")
    fila += 1

    for etiqueta, valor in kpis:
        ws.cell(fila, 1, etiqueta)
        ws.cell(fila, 2, _valor_excel(valor))
        fila += 1
    return fila + 1


def _escribir_dataframe(ws, fila: int, titulo: str, df: pd.DataFrame) -> int:
    from openpyxl.styles import Alignment, Font, PatternFill

    ancho = max(2, len(df.columns))
    fila = _escribir_titulo(ws, fila, titulo, ancho)

    if df.empty:
        ws.cell(fila, 1, "Sin datos visibles para el escenario del snapshot.")
        return fila + 2

    for col_idx, columna in enumerate(df.columns, start=1):
        celda = ws.cell(fila, col_idx, str(columna))
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="334155")
        celda.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True
        )

    fila += 1
    for valores in df.itertuples(index=False, name=None):
        for col_idx, valor in enumerate(valores, start=1):
            ws.cell(fila, col_idx, _valor_excel(valor))
        fila += 1

    return fila + 1


def _ajustar_hoja(ws, max_ancho: int = 42) -> None:
    from openpyxl.styles import Alignment
    from openpyxl.utils import get_column_letter

    for col_idx in range(1, ws.max_column + 1):
        longitud = 0
        for fila in range(1, min(ws.max_row, 250) + 1):
            valor = ws.cell(fila, col_idx).value
            if valor is not None:
                longitud = max(longitud, len(str(valor)))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(
            max(longitud + 2, 11), max_ancho
        )

    for row in ws.iter_rows():
        for celda in row:
            if celda.value is not None:
                celda.alignment = Alignment(
                    horizontal=celda.alignment.horizontal or "left",
                    vertical="center",
                    wrap_text=True,
                )
    ws.freeze_panes = "A3"
    ws.sheet_view.showGridLines = False


def _escribir_control(
    writer: pd.ExcelWriter,
    filtros_globales: Mapping[str, Any],
    secciones: list[SeccionSnapshot],
) -> None:
    from openpyxl.styles import Font, PatternFill

    wb = writer.book
    ws = wb.create_sheet("CONTROL", 0)
    dia = obtener_dia_matinal(filtros_globales)

    filas = [
        ("Archivo", nombre_archivo_snapshot(filtros_globales)),
        ("Tipo", "Snapshot diario de resultados visibles"),
        ("Día Matinal", dia.strftime("%d/%m/%Y")),
        ("Día Venta", filtros_globales.get("dia_venta", "")),
        ("Año operativo", filtros_globales.get("anio", "")),
        ("Mes operativo", filtros_globales.get("mes", "")),
        ("Supervisor global", filtros_globales.get("supervisor", "TODOS")),
        ("Generado", datetime.now().strftime("%d/%m/%Y %H:%M:%S")),
        (
            "Contenido",
            "KPIs y tablas finales visibles; sin bases ni detalle de recálculo",
        ),
    ]

    ws.append(["CONTROL DEL SNAPSHOT", "VALOR"])
    for celda in ws[1]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="1E3A5F")

    for campo, valor in filas:
        ws.append([campo, _valor_excel(valor)])

    ws.append([])
    ws.append(["MÓDULOS INCLUIDOS", "TABLAS", "KPIs"])
    for celda in ws[ws.max_row]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="475569")

    for seccion in secciones:
        ws.append([seccion.titulo, len(seccion.tablas), len(seccion.kpis)])

    ws.append([])
    ws.append(["MÓDULO FUTURO", "ESTADO"])
    ws.append(
        [
            "VESPERTINA",
            "Previsto; no activo hasta disponer de reporte final renderizado",
        ]
    )

    _ajustar_hoja(ws)


def construir_excel_snapshot(
    filtros_globales: Mapping[str, Any],
    *,
    exigir_todos: bool = False,
) -> bytes:
    """Construye el Excel en memoria sin escribir en disco."""
    obtener_dia_matinal(filtros_globales)
    registro = _state().get(CLAVE_SESSION_STATE, {})

    if not registro:
        raise RuntimeError(
            "No hay resultados visibles registrados para generar el snapshot."
        )

    faltantes = faltantes_snapshot()
    if exigir_todos and faltantes:
        raise RuntimeError(
            "Faltan módulos activos en el snapshot: " + ", ".join(faltantes)
        )

    secciones = sorted(
        registro.values(),
        key=lambda sec: MODULOS_SNAPSHOT.get(sec.modulo, {}).get("orden", 9999),
    )

    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        _escribir_control(writer, filtros_globales, secciones)
        usados = {"CONTROL"}

        for seccion in secciones:
            nombre_hoja = _nombre_hoja_seguro(seccion.titulo, usados)
            ws = writer.book.create_sheet(nombre_hoja)
            fila = _escribir_titulo(ws, 1, seccion.titulo, 8)
            fila = _escribir_kpis(ws, fila, seccion.kpis)
            for bloque in seccion.tablas:
                fila = _escribir_dataframe(ws, fila, bloque.titulo, bloque.tabla)
            _ajustar_hoja(ws)

    buffer.seek(0)
    return buffer.getvalue()


def construir_snapshot_central(
    filtros_globales: Mapping[str, Any],
    *,
    modulos_requeridos: Iterable[str] | None = None,
    exigir_completo: bool = True,
) -> bytes:
    """
    Construye el único Excel central del Día Matinal.

    Si exigir_completo=True, falla antes de crear el archivo cuando falta alguno
    de los módulos requeridos. No genera archivos parciales silenciosamente.
    """
    if exigir_completo:
        validar_orquestacion(modulos_requeridos)
    elif not obtener_modulos_registrados():
        raise RuntimeError("No hay resultados registrados para el snapshot central.")

    contenido = construir_excel_snapshot(filtros_globales, exigir_todos=False)
    cerrar_orquestacion_central()
    return contenido


def datos_descarga_snapshot_central(
    filtros_globales: Mapping[str, Any],
    *,
    modulos_requeridos: Iterable[str] | None = None,
    exigir_completo: bool = True,
) -> tuple[str, bytes, dict[str, Any]]:
    """Devuelve nombre, bytes y estado para el único botón central de app.py."""
    estado = estado_orquestacion(modulos_requeridos)
    contenido = construir_snapshot_central(
        filtros_globales,
        modulos_requeridos=modulos_requeridos,
        exigir_completo=exigir_completo,
    )
    return nombre_archivo_snapshot(filtros_globales), contenido, estado


def guardar_snapshot_central_en_carpeta(
    filtros_globales: Mapping[str, Any],
    carpeta_destino: str | Path,
    *,
    modulos_requeridos: Iterable[str] | None = None,
    sobrescribir: bool = False,
    exigir_completo: bool = True,
) -> Path:
    """Guarda el único Excel central en la carpeta elegida, de forma atómica."""
    carpeta = Path(carpeta_destino).expanduser()
    if not carpeta.exists():
        raise FileNotFoundError(f"No existe la carpeta de snapshot: {carpeta}")
    if not carpeta.is_dir():
        raise NotADirectoryError(f"La ruta de snapshot no es una carpeta: {carpeta}")

    destino = carpeta / nombre_archivo_snapshot(filtros_globales)
    if destino.exists() and not sobrescribir:
        raise FileExistsError(
            f"Ya existe el snapshot del Día Matinal en: {destino}. "
            "No se sobrescribió ningún archivo."
        )

    contenido = construir_snapshot_central(
        filtros_globales,
        modulos_requeridos=modulos_requeridos,
        exigir_completo=exigir_completo,
    )
    temporal = destino.with_suffix(".xlsx.tmp")
    try:
        temporal.write_bytes(contenido)
        temporal.replace(destino)
    finally:
        if temporal.exists():
            temporal.unlink()
    return destino


def guardar_snapshot_en_carpeta(
    filtros_globales: Mapping[str, Any],
    carpeta_destino: str | Path,
    *,
    sobrescribir: bool = False,
    exigir_todos: bool = False,
) -> Path:
    """Genera y guarda la fotografía diaria en la carpeta seleccionada."""
    carpeta = Path(carpeta_destino).expanduser()
    if not carpeta.exists():
        raise FileNotFoundError(f"No existe la carpeta de snapshot: {carpeta}")
    if not carpeta.is_dir():
        raise NotADirectoryError(f"La ruta de snapshot no es una carpeta: {carpeta}")

    destino = carpeta / nombre_archivo_snapshot(filtros_globales)
    if destino.exists() and not sobrescribir:
        raise FileExistsError(
            f"Ya existe el snapshot del Día Matinal en: {destino}. "
            "No se sobrescribió ningún archivo."
        )

    contenido = construir_excel_snapshot(
        filtros_globales,
        exigir_todos=exigir_todos,
    )

    temporal = destino.with_suffix(".xlsx.tmp")
    try:
        temporal.write_bytes(contenido)
        temporal.replace(destino)
    finally:
        if temporal.exists():
            temporal.unlink()

    return destino


def datos_descarga_snapshot(
    filtros_globales: Mapping[str, Any],
    *,
    exigir_todos: bool = False,
) -> tuple[str, bytes]:
    """Devuelve nombre y bytes para un st.download_button opcional."""
    return (
        nombre_archivo_snapshot(filtros_globales),
        construir_excel_snapshot(filtros_globales, exigir_todos=exigir_todos),
    )
