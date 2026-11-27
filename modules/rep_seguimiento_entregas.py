# modules/rep_seguimiento_entregas.py
from __future__ import annotations

from io import BytesIO
from typing import Iterable

import pandas as pd
import streamlit as st
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from modules.core.core_clientes import obtener_core_clientes
from modules.core.core_rutas import obtener_core_rutas
from modules.core.core_vendedores import obtener_core_vendedores
from modules.core.core_ventas_base import obtener_core_ventas_base

TIPOS_VENTA_INCLUIDOS = {
    "Venta",
    "Devolución por Rechazo",
    "Devolución por Canje",
    "Débito",
}

DIMENSIONES = {
    "Importe ($)": "Importe",
    "Kilos": "Kilos",
    "Cantidad": "Cantidad",
}

ESTADOS = ("VentaHoy", "Pendiente", "Entregado3D")


def _validar_columnas(
    df: pd.DataFrame,
    requeridas: Iterable[str],
    nombre: str,
) -> None:
    faltantes = [col for col in requeridas if col not in df.columns]
    if faltantes:
        raise ValueError(
            f"{nombre} no cumple el contrato requerido. "
            f"Faltan columnas: {faltantes}. Disponibles: {list(df.columns)}"
        )


def _primera_columna(df: pd.DataFrame, candidatas: Iterable[str]) -> str | None:
    return next((col for col in candidatas if col in df.columns), None)


def _fecha_normalizada(valor) -> pd.Timestamp:
    fecha = pd.to_datetime(valor, errors="coerce")
    if pd.isna(fecha):
        raise ValueError(f"Dia Venta inválido: {valor!r}")
    return pd.Timestamp(fecha).normalize()


def _normalizar_texto(serie: pd.Series) -> pd.Series:
    salida = serie.astype("string").str.strip()
    return salida.mask(
        salida.isna() | salida.str.upper().isin(["", "NAN", "NONE", "NAT", "<NA>"]),
        pd.NA,
    )


def _resolver_cartera_dia(dia_venta, ventas: pd.DataFrame) -> pd.DataFrame:
    """Universo: clientes en ruta del Dia Venta UNION clientes con Venta HOY."""
    dv = _fecha_normalizada(dia_venta)
    rutas = obtener_core_rutas().copy()
    clientes = obtener_core_clientes().copy()
    vendedores = obtener_core_vendedores(incluir_vendedor_20=True).copy()

    _validar_columnas(
        rutas,
        ["Cliente", "NombreClienteRuta", "CodVendedor", "FechaRuta"],
        "CORE_RUTAS",
    )
    _validar_columnas(clientes, ["Cliente"], "CORE_CLIENTES")
    _validar_columnas(vendedores, ["CodVendedor", "Nombre"], "CORE_VENDEDORES")

    rutas["Cliente"] = pd.to_numeric(rutas["Cliente"], errors="coerce").astype("Int64")
    rutas["CodVendedor"] = pd.to_numeric(rutas["CodVendedor"], errors="coerce").astype(
        "Int64"
    )
    rutas["FechaRuta"] = pd.to_datetime(
        rutas["FechaRuta"], errors="coerce"
    ).dt.normalize()
    rutas_dia = rutas.loc[rutas["FechaRuta"].eq(dv)].copy()

    vendedores_por_cliente = rutas_dia.groupby("Cliente")["CodVendedor"].nunique(
        dropna=True
    )
    conflictivos = vendedores_por_cliente[vendedores_por_cliente.gt(1)]
    if not conflictivos.empty:
        muestra = conflictivos.head(10).index.tolist()
        raise ValueError(
            "CORE_RUTAS contiene clientes asignados a más de un vendedor en Dia Venta. "
            f"Muestra de clientes: {muestra}"
        )

    rutas_dia = (
        rutas_dia.sort_values(["Cliente", "CodVendedor"], kind="stable")
        .drop_duplicates(subset=["Cliente"], keep="first")
        .reset_index(drop=True)
    )

    # Venta HOY aporta también clientes vendidos fuera de la ruta programada.
    ventas_hoy = ventas.loc[
        ventas["FechaCarga_dt"].eq(dv), ["Cliente", "CodVendedor"]
    ].dropna(subset=["Cliente"])
    ventas_hoy = ventas_hoy.drop_duplicates(subset=["Cliente"], keep="first")

    universo = pd.DataFrame(
        {
            "Cliente": pd.concat(
                [rutas_dia["Cliente"], ventas_hoy["Cliente"]], ignore_index=True
            )
            .dropna()
            .drop_duplicates()
        }
    )
    universo = universo.merge(
        rutas_dia[["Cliente", "CodVendedor", "NombreClienteRuta"]],
        on="Cliente",
        how="left",
        validate="1:1",
    )
    universo = universo.merge(
        ventas_hoy.rename(columns={"CodVendedor": "CodVendedorVenta"}),
        on="Cliente",
        how="left",
        validate="1:1",
    )
    universo["EnRuta"] = universo["CodVendedor"].notna().map({True: "SI", False: "NO"})
    universo["CodVendedor"] = universo["CodVendedor"].combine_first(
        universo["CodVendedorVenta"]
    )

    clientes["Cliente"] = pd.to_numeric(clientes["Cliente"], errors="coerce").astype(
        "Int64"
    )
    col_razon = _primera_columna(
        clientes,
        ["RazonSocial", "Razon_Social", "Razon Social", "NombreCliente", "Nombre"],
    )
    col_subramo = _primera_columna(clientes, ["SubRamo", "Subramo", "SUBRAMO"])
    col_dia = _primera_columna(clientes, ["DiaVisita", "DIA VISITA", "Dia Visita"])

    columnas_clientes = ["Cliente"] + [
        c for c in (col_razon, col_subramo, col_dia) if c
    ]
    maestro_clientes = clientes[columnas_clientes].copy().dropna(subset=["Cliente"])
    for col in [c for c in (col_razon, col_subramo, col_dia) if c]:
        maestro_clientes[col] = _normalizar_texto(maestro_clientes[col])
    maestro_clientes = maestro_clientes.drop_duplicates(
        subset=["Cliente"], keep="first"
    )

    cartera = universo.merge(maestro_clientes, on="Cliente", how="left", validate="1:1")
    vendedores = vendedores[["CodVendedor", "Nombre"]].drop_duplicates("CodVendedor")
    cartera = cartera.merge(vendedores, on="CodVendedor", how="left", validate="m:1")

    razon_universo = (
        cartera[col_razon]
        if col_razon
        else pd.Series(pd.NA, index=cartera.index, dtype="string")
    )
    nombre_ruta = (
        cartera["NombreClienteRuta"]
        if "NombreClienteRuta" in cartera.columns
        else pd.Series(pd.NA, index=cartera.index, dtype="string")
    )
    cartera["RazonSocial"] = _normalizar_texto(razon_universo).combine_first(
        _normalizar_texto(nombre_ruta)
    )
    cartera["SubRamo"] = (
        _normalizar_texto(cartera[col_subramo])
        if col_subramo
        else pd.Series(pd.NA, index=cartera.index, dtype="string")
    )
    cartera["DiaVisita"] = (
        _normalizar_texto(cartera[col_dia])
        if col_dia
        else pd.Series(pd.NA, index=cartera.index, dtype="string")
    )
    cartera["Vendedor"] = _normalizar_texto(cartera["Nombre"])

    salida = cartera.rename(columns={"Cliente": "Codigo", "CodVendedor": "IDVEND"})
    return salida[
        [
            "Codigo",
            "RazonSocial",
            "SubRamo",
            "DiaVisita",
            "EnRuta",
            "IDVEND",
            "Vendedor",
        ]
    ].copy()


def _resolver_ventas() -> pd.DataFrame:
    """Adapta CORE_VENTAS_BASE al contrato de métricas de este reporte."""
    ventas = obtener_core_ventas_base()
    if ventas is None or ventas.empty:
        return pd.DataFrame(
            columns=[
                "Cliente",
                "CodVendedor",
                "FechaCarga_dt",
                "FechaEntrega_dt",
                "FechaLiquidacion_dt",
                "TipoDeVenta",
                "Importe",
                "Kilos",
                "Cantidad",
            ]
        )

    ventas = ventas.copy()
    _validar_columnas(
        ventas,
        [
            "Cliente",
            "CodVendedor",
            "FechaCarga_dt",
            "FechaEntrega_dt",
            "TipoDeVenta",
            "CantBase",
        ],
        "CORE_VENTAS_BASE",
    )

    if "FechaLiquidacion_dt" not in ventas.columns:
        if "FechaLiquidacion" not in ventas.columns:
            raise ValueError(
                "CORE_VENTAS_BASE no contiene FechaLiquidacion_dt ni FechaLiquidacion."
            )
        ventas["FechaLiquidacion_dt"] = pd.to_datetime(
            ventas["FechaLiquidacion"], errors="coerce"
        )

    col_importe = _primera_columna(ventas, ["ImporteNeto", "ImporteNetoItem"])
    col_kilos = _primera_columna(ventas, ["PesoKg", "PesoKilos"])
    if col_importe is None:
        raise ValueError("CORE_VENTAS_BASE no contiene ImporteNeto ni ImporteNetoItem.")
    if col_kilos is None:
        raise ValueError("CORE_VENTAS_BASE no contiene PesoKg ni PesoKilos.")

    salida = pd.DataFrame(index=ventas.index)
    salida["Cliente"] = pd.to_numeric(ventas["Cliente"], errors="coerce").astype(
        "Int64"
    )
    salida["CodVendedor"] = pd.to_numeric(
        ventas["CodVendedor"], errors="coerce"
    ).astype("Int64")
    salida["FechaCarga_dt"] = pd.to_datetime(
        ventas["FechaCarga_dt"], errors="coerce"
    ).dt.normalize()
    salida["FechaEntrega_dt"] = pd.to_datetime(
        ventas["FechaEntrega_dt"], errors="coerce"
    ).dt.normalize()
    salida["FechaLiquidacion_dt"] = pd.to_datetime(
        ventas["FechaLiquidacion_dt"], errors="coerce"
    ).dt.normalize()
    salida["TipoDeVenta"] = _normalizar_texto(ventas["TipoDeVenta"])
    salida["Importe"] = pd.to_numeric(ventas[col_importe], errors="coerce").fillna(0.0)
    salida["Kilos"] = pd.to_numeric(ventas[col_kilos], errors="coerce").fillna(0.0)
    salida["Cantidad"] = pd.to_numeric(ventas["CantBase"], errors="coerce").fillna(0.0)

    return salida.loc[salida["TipoDeVenta"].isin(TIPOS_VENTA_INCLUIDOS)].copy()


def construir_tabla_seguimiento(dia_venta) -> pd.DataFrame:
    """Construye la tabla completa, con una fila por cliente programado en Dia Venta."""
    dv = _fecha_normalizada(dia_venta)
    ventas = _resolver_ventas()
    cartera = _resolver_cartera_dia(dv, ventas)

    columnas_metricas = [
        f"{estado}_{dimension}"
        for estado in ESTADOS
        for dimension in ("Importe", "Kilos", "Cantidad")
    ]

    if cartera.empty:
        return cartera.assign(
            **{col: pd.Series(dtype="float64") for col in columnas_metricas}
        )

    mascaras = {
        "VentaHoy": ventas["FechaCarga_dt"].eq(dv),
        "Pendiente": ventas["FechaCarga_dt"].lt(dv)
        & ventas["FechaLiquidacion_dt"].isna()
        & ventas["FechaEntrega_dt"].isna(),
        "Entregado3D": ventas["FechaLiquidacion_dt"].ge(dv - pd.Timedelta(days=3))
        & ventas["FechaLiquidacion_dt"].lt(dv),
    }

    resultado = cartera.copy()
    for estado, mascara in mascaras.items():
        agregado = (
            ventas.loc[mascara, ["Cliente", "Importe", "Kilos", "Cantidad"]]
            .dropna(subset=["Cliente"])
            .groupby("Cliente", as_index=False)[["Importe", "Kilos", "Cantidad"]]
            .sum()
            .rename(
                columns={
                    "Importe": f"{estado}_Importe",
                    "Kilos": f"{estado}_Kilos",
                    "Cantidad": f"{estado}_Cantidad",
                }
            )
        )
        resultado = resultado.merge(
            agregado,
            left_on="Codigo",
            right_on="Cliente",
            how="left",
            validate="1:1",
        ).drop(columns=["Cliente"], errors="ignore")

    resultado[columnas_metricas] = resultado[columnas_metricas].fillna(0.0)
    return (
        resultado[
            [
                "Codigo",
                "RazonSocial",
                "SubRamo",
                "DiaVisita",
                "EnRuta",
                "IDVEND",
                "Vendedor",
            ]
            + columnas_metricas
        ]
        .sort_values(["Vendedor", "RazonSocial", "Codigo"], kind="stable")
        .reset_index(drop=True)
    )


def construir_vista_dimension(tabla: pd.DataFrame, dimension: str) -> pd.DataFrame:
    if dimension not in DIMENSIONES:
        raise ValueError(f"Dimensión inválida: {dimension}")

    sufijo = DIMENSIONES[dimension]
    vista = tabla[
        [
            "Codigo",
            "RazonSocial",
            "SubRamo",
            "DiaVisita",
            "EnRuta",
            "Vendedor",
            f"VentaHoy_{sufijo}",
            f"Pendiente_{sufijo}",
            f"Entregado3D_{sufijo}",
        ]
    ].copy()
    return vista.rename(
        columns={
            "RazonSocial": "Razon Social",
            "DiaVisita": "DIA VISITA",
            "EnRuta": "EN RUTA",
            "Vendedor": "Vend.",
            f"VentaHoy_{sufijo}": "Venta HOY",
            f"Pendiente_{sufijo}": "Pendiente Entrega",
            f"Entregado3D_{sufijo}": "Entregado 3D",
        }
    )


def generar_excel(
    tabla_filtrada_completa: pd.DataFrame,
    tabla_visible: pd.DataFrame,
    dimension: str,
) -> bytes:
    """Genera el Excel bajo demanda con vista y datos completos filtrados."""
    salida = BytesIO()
    with pd.ExcelWriter(salida, engine="openpyxl") as writer:
        tabla_visible.to_excel(writer, sheet_name="Vista filtrada", index=False)
        tabla_filtrada_completa.to_excel(
            writer, sheet_name="Datos completos", index=False
        )

        for ws in writer.book.worksheets:
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            ws.sheet_view.showGridLines = False

            for celda in ws[1]:
                celda.fill = PatternFill("solid", fgColor="1F4E78")
                celda.font = Font(color="FFFFFF", bold=True)
                celda.alignment = Alignment(horizontal="center", vertical="center")

            for indice, columna in enumerate(ws.iter_cols(), start=1):
                ancho = min(
                    max(len(str(celda.value or "")) for celda in columna) + 2, 38
                )
                ws.column_dimensions[get_column_letter(indice)].width = max(ancho, 11)

            encabezados = {celda.value: celda.column for celda in ws[1]}
            if ws.title == "Vista filtrada":
                for nombre in ("Venta HOY", "Pendiente Entrega", "Entregado 3D"):
                    numero_columna = encabezados.get(nombre)
                    if not numero_columna:
                        continue
                    formato = (
                        "$ #,##0.00;[Red]($ #,##0.00);-"
                        if dimension == "Importe ($)"
                        else "#,##0.00;[Red](#,##0.00);-"
                    )
                    for fila in range(2, ws.max_row + 1):
                        ws.cell(fila, numero_columna).number_format = formato
            else:
                for celda in ws[1]:
                    nombre = str(celda.value or "")
                    if any(
                        token in nombre for token in ("_Importe", "_Kilos", "_Cantidad")
                    ):
                        formato = (
                            "$ #,##0.00;[Red]($ #,##0.00);-"
                            if "_Importe" in nombre
                            else "#,##0.00;[Red](#,##0.00);-"
                        )
                        for fila in range(2, ws.max_row + 1):
                            ws.cell(fila, celda.column).number_format = formato

    salida.seek(0)
    return salida.getvalue()


@st.fragment
def render_reporte_seguimiento_entregas(dia_venta) -> pd.DataFrame:
    """Renderiza el reporte integrado y devuelve su tabla completa sin filtrar."""
    st.subheader("Seguimiento de pedidos y entregas")
    st.caption(
        "Venta HOY: FechaCarga = Día Venta. Pendiente: pedido anterior sin "
        "FechaLiquidacion. Entregado 3D: liquidado desde Día Venta - 3 hasta "
        "el día anterior."
    )

    tabla = construir_tabla_seguimiento(dia_venta)
    if tabla.empty:
        st.info("No hay clientes programados en RUTAS para el Día Venta seleccionado.")
        return tabla

    opciones_vendedor = sorted(
        tabla["Vendedor"].dropna().astype(str).str.strip().unique().tolist()
    )
    opciones_subramo = sorted(
        tabla["SubRamo"].dropna().astype(str).str.strip().unique().tolist()
    )

    # Filtros locales con el mismo patrón visual y funcional de rep_ccc_core:
    # selección vacía = todos los valores disponibles.
    c1, c2, c3 = st.columns(3)
    with c1:
        vendedores = st.multiselect(
            "Vendedor",
            options=opciones_vendedor,
            default=[],
            placeholder="Seleccionar preventistas...",
            key="seguimiento_vendedores",
        )
    with c2:
        subramos = st.multiselect(
            "SubRamo",
            options=opciones_subramo,
            default=[],
            placeholder="Seleccionar subramos...",
            key="seguimiento_subramos",
        )
    with c3:
        dimensiones_seleccionadas = st.multiselect(
            "Dimensión",
            options=list(DIMENSIONES.keys()),
            default=[],
            placeholder="Seleccionar dimensión...",
            key="seguimiento_dimension",
        )

    if not vendedores:
        vendedores = opciones_vendedor
    if not subramos:
        subramos = opciones_subramo
    dimension = (
        dimensiones_seleccionadas[0] if dimensiones_seleccionadas else "Importe ($)"
    )
    if len(dimensiones_seleccionadas) > 1:
        st.caption("Para la tabla se utiliza la primera dimensión seleccionada.")

    filtrada = tabla.loc[
        tabla["Vendedor"].astype(str).str.strip().isin(vendedores)
        & tabla["SubRamo"].astype(str).str.strip().isin(subramos)
    ].copy()

    vista = construir_vista_dimension(filtrada, dimension)

    formatos = {
        "Codigo": st.column_config.NumberColumn("Codigo", format="%d"),
        "Venta HOY": st.column_config.NumberColumn(
            "Venta HOY", format="$ %.2f" if dimension == "Importe ($)" else "%.2f"
        ),
        "Pendiente Entrega": st.column_config.NumberColumn(
            "Pendiente Entrega",
            format="$ %.2f" if dimension == "Importe ($)" else "%.2f",
        ),
        "Entregado 3D": st.column_config.NumberColumn(
            "Entregado 3D", format="$ %.2f" if dimension == "Importe ($)" else "%.2f"
        ),
    }

    st.dataframe(
        vista,
        width="stretch",
        hide_index=True,
        column_config=formatos,
    )

    excel = generar_excel(filtrada, vista, dimension)
    st.download_button(
        "Descargar Excel",
        data=excel,
        file_name=f"seguimiento_pedidos_{_fecha_normalizada(dia_venta):%Y%m%d}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="descargar_seguimiento_entregas",
    )

    return tabla
