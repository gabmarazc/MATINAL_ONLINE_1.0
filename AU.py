from __future__ import annotations

"""
AU READ ONLY SOBRE PRODUCCION / ESCRITURA SOLO EN COPIA TEMPORAL.

Objetivo:
- Detectar fechas de rutas_hist con Codigo o codven almacenados como BLOB.
- Copiar data/matinal.db a un directorio temporal.
- Reconstruir SOLO esas fechas desde data/RUTAS/D.M.AA.xlsx.
- Insertar valores SQLite nativos (int/str/None).
- Verificar BLOB=0, conciliacion por fecha, total estable e idempotencia lógica.

Escrituras productivas: NINGUNA.
"""
import json
import shutil
import sqlite3
import tempfile
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
DB_PROD = ROOT / "data" / "matinal.db"
DIR_RUTAS = ROOT / "data" / "RUTAS"
OUT = ROOT / "AU_REPARACION_RUTAS_HIST_BLOB_TEMP.json"

COLS_ORIGEN = [
    "Codigo",
    "Razon_Social",
    "Direccion",
    "Localidad",
    "Telefono",
    "ramo",
    "codven",
    "Vendedor",
    "RutaPreventa",
    "Orden",
    "DigitalID",
]
COLS_SQL = ["Fecha"] + COLS_ORIGEN + ["ArchivoOrigen"]


def conectar(path: Path, solo_lectura: bool = False) -> sqlite3.Connection:
    if solo_lectura:
        c = sqlite3.connect(
            f"file:{path.resolve().as_posix()}?mode=ro", uri=True, timeout=120
        )
        c.execute("PRAGMA query_only=ON")
    else:
        c = sqlite3.connect(path, timeout=120)
    return c


def resumen_tipos(c: sqlite3.Connection) -> dict:
    return {
        "total": int(c.execute("SELECT COUNT(*) FROM rutas_hist").fetchone()[0]),
        "codigo_blob": int(
            c.execute(
                "SELECT COUNT(*) FROM rutas_hist WHERE typeof(Codigo)='blob'"
            ).fetchone()[0]
        ),
        "codven_blob": int(
            c.execute(
                "SELECT COUNT(*) FROM rutas_hist WHERE typeof(codven)='blob'"
            ).fetchone()[0]
        ),
        "codigo_no_integer": int(
            c.execute(
                "SELECT COUNT(*) FROM rutas_hist WHERE typeof(Codigo)<>'integer'"
            ).fetchone()[0]
        ),
        "codven_no_integer": int(
            c.execute(
                "SELECT COUNT(*) FROM rutas_hist WHERE typeof(codven)<>'integer'"
            ).fetchone()[0]
        ),
        "fechas": int(
            c.execute("SELECT COUNT(DISTINCT Fecha) FROM rutas_hist").fetchone()[0]
        ),
        "control": int(
            c.execute("SELECT COUNT(*) FROM rutas_hist_archivos_control").fetchone()[0]
        ),
    }


def fechas_afectadas(c: sqlite3.Connection) -> list[str]:
    return [
        str(r[0])
        for r in c.execute(
            """
            SELECT DISTINCT Fecha
            FROM rutas_hist
            WHERE typeof(Codigo)='blob' OR typeof(codven)='blob'
            ORDER BY Fecha
            """
        ).fetchall()
    ]


def archivo_para_fecha(fecha_iso: str) -> Path:
    dt = datetime.strptime(fecha_iso, "%Y-%m-%d")
    return DIR_RUTAS / f"{dt.day}.{dt.month}.{str(dt.year)[2:]}.xlsx"


def nativo(v):
    if pd.isna(v):
        return None
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, (bytearray, memoryview)):
        v = bytes(v)
    return v


def leer_fecha(fecha_iso: str) -> tuple[pd.DataFrame, Path]:
    archivo = archivo_para_fecha(fecha_iso)
    if not archivo.is_file() or archivo.stat().st_size == 0:
        raise FileNotFoundError(f"Falta XLSX válido para {fecha_iso}: {archivo}")
    xls = pd.ExcelFile(archivo)
    if "Principal" not in xls.sheet_names:
        raise ValueError(f"{archivo.name}: falta hoja Principal")
    df = pd.read_excel(archivo, sheet_name="Principal", dtype=object)
    df.columns = [str(x).strip() for x in df.columns]
    if list(df.columns) != COLS_ORIGEN:
        raise ValueError(f"{archivo.name}: esquema inválido {list(df.columns)}")
    df = df.dropna(how="all").copy()
    if df.empty:
        raise ValueError(f"{archivo.name}: sin filas")
    for col in ("Codigo", "codven", "Orden"):
        s = pd.to_numeric(df[col], errors="coerce")
        if col in ("Codigo", "codven") and s.isna().any():
            raise ValueError(f"{archivo.name}: {col} tiene nulos/no numéricos")
        if (s.dropna() % 1 != 0).any():
            raise ValueError(f"{archivo.name}: {col} tiene valores no enteros")
        df[col] = s.astype("Int64")
    df.insert(0, "Fecha", fecha_iso)
    df["ArchivoOrigen"] = archivo.name
    return df[COLS_SQL], archivo


def reparar_copia(c: sqlite3.Connection, fechas: list[str]) -> dict:
    columnas = ", ".join(f'"{x}"' for x in COLS_SQL)
    marks = ", ".join("?" for _ in COLS_SQL)
    sql = f"INSERT INTO rutas_hist ({columnas}) VALUES ({marks})"
    detalle = []
    preparados = {}
    for i, fecha in enumerate(fechas, 1):
        df, archivo = leer_fecha(fecha)
        preparados[fecha] = (df, archivo)
        print(
            f"      [{i}/{len(fechas)}] {fecha} | {archivo.name} | filas={len(df)}",
            flush=True,
        )
    try:
        c.execute("BEGIN IMMEDIATE")
        for fecha, (df, archivo) in preparados.items():
            antes = int(
                c.execute(
                    "SELECT COUNT(*) FROM rutas_hist WHERE Fecha=?", (fecha,)
                ).fetchone()[0]
            )
            c.execute("DELETE FROM rutas_hist WHERE Fecha=?", (fecha,))
            filas = [
                tuple(nativo(v) for v in row)
                for row in df.itertuples(index=False, name=None)
            ]
            c.executemany(sql, filas)
            despues = int(
                c.execute(
                    "SELECT COUNT(*) FROM rutas_hist WHERE Fecha=?", (fecha,)
                ).fetchone()[0]
            )
            blobs = c.execute(
                """SELECT
                     SUM(CASE WHEN typeof(Codigo)='blob' THEN 1 ELSE 0 END),
                     SUM(CASE WHEN typeof(codven)='blob' THEN 1 ELSE 0 END)
                   FROM rutas_hist WHERE Fecha=?""",
                (fecha,),
            ).fetchone()
            if despues != len(df) or int(blobs[0] or 0) or int(blobs[1] or 0):
                raise AssertionError(
                    f"Conciliación fallida {fecha}: origen={len(df)} sql={despues} blobs={blobs}"
                )
            detalle.append(
                {
                    "fecha": fecha,
                    "archivo": archivo.name,
                    "eliminadas": antes,
                    "insertadas": despues,
                }
            )
        c.commit()
    except Exception:
        c.rollback()
        raise
    return {"fechas": len(detalle), "detalle": detalle}


def main():
    t0 = time.perf_counter()
    print("=== AU REPARACION RUTAS_HIST BLOB SOBRE COPIA TEMPORAL ===", flush=True)
    print(f"SQLite productivo: {DB_PROD}", flush=True)
    print(f"RUTAS fuente: {DIR_RUTAS}", flush=True)
    print("Escrituras productivas: NINGUNA", flush=True)
    if not DB_PROD.is_file():
        raise FileNotFoundError(DB_PROD)
    if not DIR_RUTAS.is_dir():
        raise FileNotFoundError(DIR_RUTAS)

    prod = conectar(DB_PROD, solo_lectura=True)
    try:
        prod_antes = resumen_tipos(prod)
        afectadas = fechas_afectadas(prod)
    finally:
        prod.close()
    print(f"[1/6] Producción: {prod_antes}", flush=True)
    print(f"[2/6] Fechas afectadas por BLOB: {len(afectadas)}", flush=True)
    if not afectadas:
        raise RuntimeError("No se detectaron fechas BLOB; no hay nada que probar")

    with tempfile.TemporaryDirectory(prefix="AU_RUTAS_BLOB_") as td:
        copia = Path(td) / "matinal_AU.db"
        shutil.copy2(DB_PROD, copia)
        print(f"[3/6] Copia temporal creada: {copia}", flush=True)
        c = conectar(copia)
        try:
            total_inicial = resumen_tipos(c)["total"]
            print("[4/6] Reconstruyendo fechas afectadas SOLO EN COPIA...", flush=True)
            reparacion = reparar_copia(c, afectadas)
            copia_final = resumen_tipos(c)
            fechas_post = fechas_afectadas(c)
            total_estable = copia_final["total"] == total_inicial
            aprobada = (
                copia_final["codigo_blob"] == 0
                and copia_final["codven_blob"] == 0
                and copia_final["codigo_no_integer"] == 0
                and copia_final["codven_no_integer"] == 0
                and not fechas_post
                and total_estable
            )
        finally:
            c.close()

        prod = conectar(DB_PROD, solo_lectura=True)
        try:
            prod_despues = resumen_tipos(prod)
        finally:
            prod.close()
        productivo_intacto = prod_antes == prod_despues
        aprobada = aprobada and productivo_intacto
        print(f"[5/6] Copia final: {copia_final}", flush=True)
        print(
            f"      total estable={total_estable} | productivo intacto={productivo_intacto}",
            flush=True,
        )

        out = {
            "generada": datetime.now().isoformat(),
            "escrituras_productivas": "NINGUNA",
            "db_productivo": str(DB_PROD),
            "rutas_fuente": str(DIR_RUTAS),
            "productivo_antes": prod_antes,
            "fechas_afectadas": afectadas,
            "reparacion_copia": reparacion,
            "copia_final": copia_final,
            "fechas_blob_post": fechas_post,
            "total_estable": total_estable,
            "productivo_despues": prod_despues,
            "productivo_intacto": productivo_intacto,
            "aprobada": aprobada,
            "duracion_segundos": round(time.perf_counter() - t0, 3),
        }
        OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            f"[6/6] Resultado: {'APROBADA' if aprobada else 'NO APROBADA'}", flush=True
        )
        print(OUT, flush=True)
        print("Escrituras productivas: NINGUNA", flush=True)
        if not aprobada:
            raise RuntimeError("AU NO APROBADA. Revisar JSON")


if __name__ == "__main__":
    main()
