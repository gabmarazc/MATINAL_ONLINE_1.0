# AU.py
# Comparacion empirica READ ONLY de Venta HOY para un vendedor.
# Escrituras productivas: NINGUNA

from __future__ import annotations

import argparse
import logging
import sqlite3
from pathlib import Path

import pandas as pd

# Reduce mensajes de Streamlit al ejecutar los CORE en modo terminal.
logging.getLogger("streamlit").setLevel(logging.ERROR)
logging.getLogger("streamlit.runtime").setLevel(logging.ERROR)

from modules.core.core_rutas import obtener_core_rutas
from modules.core.core_ventas_base import obtener_core_ventas_base

TIPOS = {
    "Venta",
    "Devolución por Rechazo",
    "Devolución por Canje",
    "Débito",
}


def fecha_normalizada(valor) -> pd.Timestamp:
    if isinstance(valor, pd.Timestamp):
        return valor.normalize()
    texto = str(valor).strip()
    for formato in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        fecha = pd.to_datetime(texto, format=formato, errors="coerce")
        if not pd.isna(fecha):
            return pd.Timestamp(fecha).normalize()
    raise ValueError(f"Fecha no reconocida: {valor!r}")


def obtener_dia_venta(db_path: Path = Path("data") / "matinal.db") -> pd.Timestamp:
    ruta = db_path.resolve().as_posix()
    with sqlite3.connect(f"file:{ruta}?mode=ro", uri=True) as conn:
        conn.execute("PRAGMA query_only=ON")
        fila = conn.execute(
            "SELECT VALOR FROM parametros WHERE PARAMETRO = 'Dia Venta' LIMIT 1"
        ).fetchone()
    if not fila or fila[0] is None or not str(fila[0]).strip():
        raise RuntimeError("No se encontró 'Dia Venta' en SQLite.parametros.")
    return fecha_normalizada(fila[0])


def preparar_ventas() -> pd.DataFrame:
    v = obtener_core_ventas_base().copy()
    requeridas = {"Cliente", "CodVendedor", "FechaCarga_dt", "TipoDeVenta", "CantBase"}
    faltan = sorted(requeridas - set(v.columns))
    if faltan:
        raise RuntimeError(f"CORE_VENTAS_BASE: faltan columnas {faltan}")

    col_importe = "ImporteNeto" if "ImporteNeto" in v.columns else "ImporteNetoItem"
    col_kilos = "PesoKg" if "PesoKg" in v.columns else "PesoKilos"
    for col in (col_importe, col_kilos):
        if col not in v.columns:
            raise RuntimeError(f"CORE_VENTAS_BASE: falta {col}")

    out = pd.DataFrame(index=v.index)
    out["Cliente"] = pd.to_numeric(v["Cliente"], errors="coerce").astype("Int64")
    out["CodVendedor"] = pd.to_numeric(v["CodVendedor"], errors="coerce").astype(
        "Int64"
    )
    out["FechaCarga"] = pd.to_datetime(
        v["FechaCarga_dt"], errors="coerce"
    ).dt.normalize()
    out["TipoDeVenta"] = v["TipoDeVenta"].astype("string").str.strip()
    out["Importe"] = pd.to_numeric(v[col_importe], errors="coerce").fillna(0.0)
    out["Kilos"] = pd.to_numeric(v[col_kilos], errors="coerce").fillna(0.0)
    out["Cantidad"] = pd.to_numeric(v["CantBase"], errors="coerce").fillna(0.0)
    return out.loc[out["TipoDeVenta"].isin(TIPOS)].copy()


def clientes_ruta_dia(dia_venta: pd.Timestamp, vendedor: int) -> set[int]:
    r = obtener_core_rutas().copy()
    requeridas = {"Cliente", "CodVendedor", "FechaRuta"}
    faltan = sorted(requeridas - set(r.columns))
    if faltan:
        raise RuntimeError(f"CORE_RUTAS: faltan columnas {faltan}")
    r["Cliente"] = pd.to_numeric(r["Cliente"], errors="coerce").astype("Int64")
    r["CodVendedor"] = pd.to_numeric(r["CodVendedor"], errors="coerce").astype("Int64")
    r["FechaRuta"] = pd.to_datetime(r["FechaRuta"], errors="coerce").dt.normalize()
    s = r.loc[
        r["CodVendedor"].eq(vendedor) & r["FechaRuta"].eq(dia_venta), "Cliente"
    ].dropna()
    return set(int(x) for x in s.unique())


def sumar(df: pd.DataFrame) -> dict[str, float]:
    return {
        "filas": int(len(df)),
        "clientes": int(df["Cliente"].nunique()),
        "importe": float(df["Importe"].sum()),
        "kilos": float(df["Kilos"].sum()),
        "cantidad": float(df["Cantidad"].sum()),
    }


def fmt(v: float) -> str:
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def imprimir(nombre: str, d: dict[str, float]) -> None:
    print(f"\n{nombre}")
    print(f"Filas: {d['filas']}")
    print(f"Clientes: {d['clientes']}")
    print(f"ImporteNetoItem: $ {fmt(d['importe'])}")
    print(f"PesoKg: {fmt(d['kilos'])}")
    print(f"CantBase: {fmt(d['cantidad'])}")


def auditar(vendedor: int, exportar: bool) -> int:
    print("=" * 110)
    print("AU - COMPARACION VENTA HOY: REPORTE VS TODA LA VENTA DEL DIA")
    print("Escrituras productivas: NINGUNA")
    print(f"Vendedor: {vendedor}")
    print("=" * 110)

    dv = obtener_dia_venta()
    ventas = preparar_ventas()
    base_dia_vendedor = ventas.loc[
        ventas["FechaCarga"].eq(dv) & ventas["CodVendedor"].eq(vendedor)
    ].copy()
    cartera = clientes_ruta_dia(dv, vendedor)

    # Forma 1: replica Venta HOY del reporte actual.
    forma_reporte = base_dia_vendedor.loc[
        base_dia_vendedor["Cliente"].isin(cartera)
    ].copy()
    # Forma 2: toda la venta cargada en Dia Venta para el vendedor, sin exigir visita en RUTAS.
    forma_dia = base_dia_vendedor.copy()
    diferencia = forma_dia.loc[~forma_dia["Cliente"].isin(cartera)].copy()

    print(f"Dia Venta: {dv:%d/%m/%Y}")
    print(
        f"Clientes programados en CORE_RUTAS para vendedor {vendedor}: {len(cartera)}"
    )
    imprimir(
        "FORMA 1 - COMO LO CALCULA EL REPORTE ACTUAL (Dia Venta + clientes en RUTAS)",
        sumar(forma_reporte),
    )
    imprimir(
        "FORMA 2 - SOLO DIA VENTA Y VENDEDOR (sin filtro de RUTAS)", sumar(forma_dia)
    )
    imprimir("DIFERENCIA - VENTA DEL DIA FUERA DE RUTAS", sumar(diferencia))

    por_cliente = (
        diferencia.groupby("Cliente", as_index=False)[["Importe", "Kilos", "Cantidad"]]
        .sum()
        .sort_values("Importe", ascending=False, kind="stable")
    )
    print("\nCLIENTES QUE EXPLICAN LA DIFERENCIA")
    if por_cliente.empty:
        print("Ninguno. Ambas formas coinciden.")
    else:
        print("Cliente | Importe | Kilos | Cantidad")
        print("-" * 75)
        for r in por_cliente.itertuples(index=False):
            print(
                f"{int(r.Cliente)} | $ {fmt(r.Importe)} | {fmt(r.Kilos)} | {fmt(r.Cantidad)}"
            )

    if exportar:
        salida = Path(f"AU_comparacion_vendedor_{vendedor}_{dv:%Y%m%d}.xlsx")
        with pd.ExcelWriter(salida, engine="openpyxl") as writer:
            forma_reporte.to_excel(writer, sheet_name="Forma_reporte", index=False)
            forma_dia.to_excel(writer, sheet_name="Solo_dia_venta", index=False)
            diferencia.to_excel(writer, sheet_name="Fuera_de_rutas", index=False)
            por_cliente.to_excel(writer, sheet_name="Diferencia_cliente", index=False)
        print(f"\nExcel de auditoria: {salida.resolve()}")

    print("\nEscrituras productivas: NINGUNA")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="AU READ ONLY: compara Venta HOY para un vendedor"
    )
    ap.add_argument("--vendedor", type=int, default=32)
    ap.add_argument(
        "--sin-excel", action="store_true", help="No genera el Excel auxiliar"
    )
    args = ap.parse_args()
    return auditar(args.vendedor, not args.sin_excel)


if __name__ == "__main__":
    raise SystemExit(main())
