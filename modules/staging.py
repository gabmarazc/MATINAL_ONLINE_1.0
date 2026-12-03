# modules/staging.py
import time
import streamlit as st
import pandas as pd
import numpy as np
from modules import database as db
from modules.utils import (
    parsear_fecha_robusta,
    parsear_decimal_robusto,
)


@st.cache_data(show_spinner=False)
def obtener_staging_vta():
    """
    Capa Staging (Técnica Pura Definitiva): Ingesta exclusiva desde la tabla RAW 'vta'.
    Aplica únicamente tipado estricto, parseo de fechas y normalización de marcas.
    Cero reglas de negocio, cero exclusiones y cero filtros de registros.
    """
    t0 = time.perf_counter()
    try:
        df_raw = db.cargar_tabla_sql("""
            SELECT
                Cliente,
                Direccion,
                FechaEntrega,
                FechaCarga,
                FechaLiquidacion,
                TipoDeVenta,
                Codigo,
                CantBase,
                ImporteNetoItem,
                PrecioCosto,
                NetoItem,
                CodVendedor,
                Vendedor,
                Articulo,
                Proveedor,
                PesoKg,
                Marca,
                Rubro,
                Ramo,
                Subramo,
                Taxonomia,
                SegmentoRentabilidad,
                RazonSocial,
                Origen,
                Pendiente
            FROM vta
        """)
    except Exception:
        df_raw = pd.DataFrame()

    if df_raw.empty:
        print(
            f"[PERF_CORE] 1) obtener_staging_vta (vacío) -> {time.perf_counter() - t0:.4f} s"
        )
        return pd.DataFrame()

    df = df_raw.copy()

    # Normalización tipográfica estricta con soporte robusto de coma decimal
    df["PesoKg"] = parsear_decimal_robusto(df.get("PesoKg", 0.0), default=0.0)

    col_pesos = next(
        (
            c
            for c in ["ImporteNetoItem", "ImporteNeto", "IMIMPORTENETO", "Neto"]
            if c in df.columns
        ),
        None,
    )
    df["ImporteNetoItem"] = (
        parsear_decimal_robusto(df[col_pesos], default=0.0) if col_pesos else 0.0
    )

    df["PrecioCosto"] = parsear_decimal_robusto(df.get("PrecioCosto", 0.0), default=0.0)

    col_cant = next(
        (
            c
            for c in [
                "CantBase",
                "CANTBASE",
                "Cantidad",
                "CANTIDAD",
                "Unidades",
                "UNIDADES",
            ]
            if c in df.columns
        ),
        df.columns[0],
    )
    df["CantBase"] = parsear_decimal_robusto(df[col_cant], default=0.0)

    # Parseo de fechas robusto unificado
    df["FechaCarga_dt"] = parsear_fecha_robusta(df.get("FechaCarga"))
    df["FechaEntrega_dt"] = parsear_fecha_robusta(df.get("FechaEntrega"))

    # Tipado de identificadores relacionales
    col_vend_tit = next(
        (
            cand
            for cand in ["CodVendedor", "Cod_Vendedor", "CodVen", "Vendedor"]
            if cand in df.columns
        ),
        "CodVendedor",
    )
    df["CodVendedor"] = pd.to_numeric(df.get(col_vend_tit, 0), errors="coerce").astype(
        "Int64"
    )

    col_cli_tit = next(
        (
            cand
            for cand in ["Cliente", "CLIENTE", "NroCliente", "CodCliente"]
            if cand in df.columns
        ),
        "Cliente",
    )
    df["Cliente"] = pd.to_numeric(df.get(col_cli_tit, 0), errors="coerce").astype(
        "Int64"
    )

    # Normalización sintáctica de marca
    col_m = next((c for c in ["Marca", "MARCA", "marca"] if c in df.columns), None)
    df["Marca"] = (
        df[col_m].fillna("").astype(str).str.strip().str.upper()
        if col_m
        else "SIN MARCA"
    )

    print("[AUDIT] STAGING PesoKg Total:", df["PesoKg"].sum())

    print(f"[PERF_CORE] 1) obtener_staging_vta -> {time.perf_counter() - t0:.4f} s")
    return df


@st.cache_data(show_spinner=False)
def obtener_staging_clientes():
    """
    Capa Staging (Técnica Pura Definitiva): Ingesta exclusiva desde la tabla RAW 'universo'.
    Normaliza taxonomías, claves y razones sociales sin excluir empleados ni asignar supervisores de negocio.
    """
    try:
        univ = db.cargar_tabla_sql("SELECT * FROM universo")
    except Exception:
        univ = pd.DataFrame()

    if univ.empty:
        return pd.DataFrame()

    df = univ.copy()

    col_cu = next(
        (
            c
            for c in ["Codigo", "Cliente", "NroCliente", "CodCliente"]
            if c in df.columns
        ),
        df.columns[0],
    )
    df["Cliente"] = pd.to_numeric(df[col_cu], errors="coerce").astype("Int64")

    col_tax_univ = next(
        (
            c
            for c in df.columns
            if str(c).strip().lower().replace("_", "") == "segmentoclientecodigo"
            or any(k in str(c).lower() for k in ["taxonomia", "clasificacion", "tax"])
        ),
        None,
    )
    if col_tax_univ:
        df["Taxonomia"] = (
            df[col_tax_univ].fillna("").astype(str).str.strip().str.upper()
        )
    else:
        df["Taxonomia"] = "SIN TAXONOMIA"

    df["Taxonomia"] = df["Taxonomia"].replace(
        ["", "NAN", "NONE", "NAT"], "SIN TAXONOMIA"
    )

    col_nom_c = next(
        (
            c
            for c in [
                "Razon_Social",
                "RazonSocial",
                "NombreCliente",
                "Nombre_Cliente",
                "ClienteDesc",
            ]
            if c in df.columns
        ),
        col_cu,
    )
    df["NombreCliente"] = (
        df[col_nom_c].fillna("").astype(str) if col_nom_c in df.columns else ""
    )

    pos_v_u = next(
        (
            c
            for c in df.columns
            if any(k in str(c).lower() for k in ["codven", "vendedor"])
        ),
        None,
    )
    if pos_v_u:
        df["CodVendedor"] = pd.to_numeric(df[pos_v_u], errors="coerce").astype("Int64")

    col_dir = next(
        (
            c
            for c in df.columns
            if str(c).strip().lower()
            in [
                "direccioncliente",
                "direccion_cliente",
                "direccion",
                "domicilio",
                "calle",
            ]
        ),
        None,
    )
    df["DireccionCliente"] = (
        df[col_dir].fillna("").astype(str).str.strip() if col_dir else ""
    )

    col_ruta = next(
        (
            c
            for c in df.columns
            if str(c).strip().lower()
            in [
                "ruta",
                "codruta",
                "cod_ruta",
                "dia_visita",
                "diavisita",
                "visita",
                "dia",
            ]
        ),
        None,
    )
    df["Ruta"] = (
        df[col_ruta].fillna("").astype(str).str.strip() if col_ruta else "SIN RUTA"
    )

    return df


@st.cache_data(show_spinner=False)
def obtener_staging_rutas():
    """
    Capa Staging (Técnica Pura): ingesta institucional desde rutas_hist.
    Conserva exactamente el contrato histórico consumido aguas abajo:
    Fecha, Codigo, Razon_Social y codven.
    """
    t0 = time.perf_counter()
    columnas = ["Fecha", "Codigo", "Razon_Social", "codven"]
    try:
        rutas = db.cargar_tabla_sql(
            """
            SELECT
                Fecha,
                Codigo,
                Razon_Social,
                codven
            FROM rutas_hist
            """
        )
    except Exception:
        rutas = pd.DataFrame(columns=columnas)
    print(
        f"[PERF_CORE] 2) obtener_staging_rutas -> "
        f"{time.perf_counter() - t0:.4f} s | filas={len(rutas)}"
    )
    return rutas


@st.cache_data(show_spinner=False)
def obtener_staging_ausencias():
    """
    Capa Staging (Técnica Pura): Ingesta exclusiva desde la tabla RAW 'ausencias'.
    Aplica tipado estricto, detección robusta de columnas candidatas, parseo de fechas y normalización.
    """
    t0 = time.perf_counter()
    try:
        df_raw = db.cargar_tabla_sql("SELECT * FROM ausencias")
    except Exception:
        df_raw = pd.DataFrame()

    if df_raw.empty:
        print(
            f"[PERF_CORE] obtener_staging_ausencias (vacío) -> {time.perf_counter() - t0:.4f} s"
        )
        return pd.DataFrame()

    df = df_raw.copy()

    cols_vend_cand = [
        "Ausente",
        "CodVend",
        "CodVendedor",
        "Vendedor",
        "Cod_Vendedor",
    ]
    col_aus_vend = next((c for c in cols_vend_cand if c in df.columns), None)
    if not col_aus_vend:
        raise ValueError("No se encontró columna de vendedor en la tabla de ausencias.")

    cols_f_cand = ["Fecha", "FechaAusencia", "Dia"]
    col_aus_fecha = next((c for c in cols_f_cand if c in df.columns), None)
    if not col_aus_fecha:
        raise ValueError("No se encontró columna de fecha en la tabla de ausencias.")

    cols_reemp_cand = [
        "Reemplazo",
        "CodReemplazo",
        "Cod_Reemplazo",
        "PreventistaReemplazo",
    ]
    col_aus_reemp = next((c for c in cols_reemp_cand if c in df.columns), None)
    if not col_aus_reemp:
        raise ValueError(
            "No se encontró columna de reemplazo en la tabla de ausencias."
        )

    df["Fecha_dt"] = parsear_fecha_robusta(df[col_aus_fecha])
    df["CodVend_clean"] = pd.to_numeric(df[col_aus_vend], errors="coerce").astype(
        "Int64"
    )
    df["Reemplazo_clean"] = pd.to_numeric(df[col_aus_reemp], errors="coerce").astype(
        "Int64"
    )

    print(f"[PERF_CORE] obtener_staging_ausencias -> {time.perf_counter() - t0:.4f} s")
    return df


@st.cache_data(show_spinner=False)
def obtener_staging_maestros():
    """
    Capa Staging (Técnica Pura): Carga y centraliza los maestros base del sistema.
    """
    t0 = time.perf_counter()
    maestros = {}
    for tabla in [
        "maestro_vendedores",
        "maestro_ccc",
        "maestro_marcas_cebe",
        "ausencias",
        "maestro_segmentos",
    ]:
        try:
            maestros[tabla] = db.cargar_tabla_sql(f"SELECT * FROM {tabla}")
        except Exception:
            maestros[tabla] = pd.DataFrame()
    print(
        f"[PERF_CORE] 3) obtener_staging_maestros -> {time.perf_counter() - t0:.4f} s"
    )
    return maestros


@st.cache_data(show_spinner=False)
def obtener_staging_chkin():
    """
    Capa STAGING tecnica de CHKIN.

    Lee exclusivamente SQLite.chkin, conserva una fila por evento y realiza
    solo normalizacion tecnica. No calcula validez operativa ni KPI.
    """
    t0 = time.perf_counter()
    columnas = [
        "Codigo Cliente",
        "Cliente",
        "Codigo Empleado",
        "Supervisor",
        "Coordenadas Check-in",
        "Coordenadas Check-out",
        "Fecha Check-in",
        "Fecha Check-out",
        "Motivo Invalidez Check-in",
        "Motivo Invalidez Check-out",
        "Existe Carga",
        "Tiempo en PDV",
        "Valido",
    ]

    try:
        df_raw = db.cargar_tabla_sql(
            """
            SELECT
                "Codigo Cliente",
                "Cliente",
                "Codigo Empleado",
                "Supervisor",
                "Coordenadas Check-in",
                "Coordenadas Check-out",
                "Fecha Check-in",
                "Fecha Check-out",
                "Motivo Invalidez Check-in",
                "Motivo Invalidez Check-out",
                "Existe Carga",
                "Tiempo en PDV",
                "Valido"
            FROM chkin
            """
        )
    except Exception:
        df_raw = pd.DataFrame(columns=columnas)

    if df_raw.empty:
        print(
            f"[PERF_CORE] obtener_staging_chkin (vacio) -> "
            f"{time.perf_counter() - t0:.4f} s"
        )
        return pd.DataFrame(columns=columnas)

    faltantes = [col for col in columnas if col not in df_raw.columns]
    if faltantes:
        raise ValueError(
            "SQLite.chkin no cumple el contrato esperado por STAGING_CHKIN. "
            f"Columnas faltantes: {faltantes}."
        )

    df = df_raw[columnas].copy()

    df["Codigo Cliente"] = pd.to_numeric(df["Codigo Cliente"], errors="coerce").astype(
        "Int64"
    )

    for col in ["Codigo Empleado", "Supervisor"]:
        serie = df[col].astype("string").str.strip()
        df[col] = serie.mask(
            serie.isna() | serie.str.upper().isin(["", "NAN", "NONE", "NAT", "<NA>"]),
            pd.NA,
        )

    df["Fecha Check-in"] = pd.to_datetime(df["Fecha Check-in"], errors="coerce")
    df["Fecha Check-out"] = pd.to_datetime(df["Fecha Check-out"], errors="coerce")
    df["Tiempo en PDV"] = pd.to_timedelta(df["Tiempo en PDV"], errors="coerce")

    columnas_texto = [
        "Cliente",
        "Coordenadas Check-in",
        "Coordenadas Check-out",
        "Motivo Invalidez Check-in",
        "Motivo Invalidez Check-out",
        "Existe Carga",
        "Valido",
    ]
    for col in columnas_texto:
        serie = df[col].astype("string").str.strip()
        df[col] = serie.mask(
            serie.isna() | serie.str.upper().isin(["", "NAN", "NONE", "NAT", "<NA>"]),
            pd.NA,
        )

    print(
        f"[PERF_CORE] obtener_staging_chkin -> "
        f"{time.perf_counter() - t0:.4f} s | filas={len(df)}"
    )
    return df
