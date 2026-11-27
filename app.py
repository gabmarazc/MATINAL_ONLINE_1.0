# app.py
import streamlit as st
import pandas as pd
import time
import subprocess
import sys
from pathlib import Path
from datetime import date, timedelta
from data_loader import cargar_todas_las_bases
from modules.parametros import (
    render_parametros_view,
    es_entorno_local,
)
from modules.rep_kilos_core import render_rep_kilos_core
from modules.rep_kilos_consolidado_core import (
    render_rep_kilos_consolidado_core,
)
from modules.rep_obj_kilos_core import render_rep_obj_kilos_core
from modules.rep_ccc_core import render_rep_ccc_core
from modules.rep_cobertura_core import render_rep_cobertura_core
from modules.rep_MN_core import render_rep_mn_core
from modules.rep_gerencial_core import render_rep_gerencial_core
from modules.rep_tp_core import render_rep_tp_core
from modules.rep_compromisos_core import render_rep_compromisos_core
from modules.rep_ryc_core import render_rep_ryc_core
from modules.rep_seguimiento_entregas import render_reporte_seguimiento_entregas
from modules import database as db
from modules.core.core_validacion_periodo import validar_integridad_periodo_operativo
from modules.snapshot_matinal import (
    iniciar_orquestacion_central,
    estado_orquestacion,
    datos_descarga_snapshot_central,
)

# Módulos ya integrados al Excel central durante esta etapa incremental.
# Esta lista se ampliará a medida que cada reporte sea validado empíricamente.
SNAPSHOT_MODULOS_ACTUALES = [
    "GERENCIAL",
    "KILOS_CONSOLIDADO",
    "KILOS",
    "CCC",
    "COBERTURA",
    "RYC",
    "MINEGOCIO",
    "TP",
    "COMPROMISOS",
]


def obtener_modulos_snapshot_para_nivel(nivel_actual: str) -> list[str]:
    """Módulos de snapshot que el nivel actual realmente renderiza."""
    if "Nivel 1" in nivel_actual:
        return list(SNAPSHOT_MODULOS_ACTUALES)
    if "Nivel 2" in nivel_actual:
        return [m for m in SNAPSHOT_MODULOS_ACTUALES if m != "KILOS"]
    return [m for m in SNAPSHOT_MODULOS_ACTUALES if m not in {"GERENCIAL", "KILOS"}]


st.set_page_config(
    page_title="Sistema de Gestión de Ventas - MABELHERDI S.A",
    page_icon="📊",
    layout="wide",
)

# Inyección CSS apuntando correctamente a los span de BaseWeb para forzar un tono gris en los tags seleccionados
st.markdown(
    """
    <style>
        span[data-baseweb="tag"] {
            background-color: #475569 !important;
            border: 1px solid #64748b !important;
        }
        span[data-baseweb="tag"] span {
            color: #f8fafc !important;
        }
        span[data-baseweb="tag"] svg {
            fill: #cbd5e1 !important;
        }
    </style>
""",
    unsafe_allow_html=True,
)


def calcular_fechas_operativas_default():
    hoy = date.today()
    if hoy.weekday() == 0:
        dia_vta = hoy - timedelta(days=2)
    elif hoy.weekday() == 6:
        dia_vta = hoy - timedelta(days=1)
    else:
        dia_vta = hoy - timedelta(days=1)

    return hoy, dia_vta


def verificar_autenticacion():
    """Valida el ingreso por nivel de usuario y contraseña antes de permitir operar."""
    if "autenticado" not in st.session_state:
        st.session_state["autenticado"] = False
        st.session_state["nivel_usuario"] = None

    if not st.session_state["autenticado"]:
        st.title("🔒 Sistema de Gestión de Ventas - MABELHERDI S.A")
        st.markdown("### Acceso Restringido")

        with st.form("form_login"):
            nivel_sel = st.selectbox(
                "Seleccione Nivel de Acceso",
                ["Nivel 1: Administrador", "Nivel 2: Gerencia", "Nivel 3: Supervisión"],
            )
            password = st.text_input("Contraseña de Acceso", type="password")
            btn_login = st.form_submit_button("Ingresar al Sistema")

            if btn_login:
                passwords_validos = {
                    "Nivel 1: Administrador": "admin2026",
                    "Nivel 2: Gerencia": "gerencia2026",
                    "Nivel 3: Supervisión": "sup2026",
                }

                if passwords_validos.get(nivel_sel) == password:
                    st.session_state["autenticado"] = True
                    st.session_state["nivel_usuario"] = nivel_sel
                    st.success("¡Acceso concedido! Cargando sistema...")
                    st.rerun()
                else:
                    st.error("Contraseña incorrecta. Verifique sus credenciales.")
        return False
    return True


def main():
    t_rerun_start = time.perf_counter()

    # Telemetría forense: Control de Reruns Globales (Requisitos A y B)
    if "_global_rerun_count" not in st.session_state:
        st.session_state["_global_rerun_count"] = 0
    st.session_state["_global_rerun_count"] += 1
    print(
        f"[PERF_FORENSIC] === INICIO RERUN GLOBAL N° {st.session_state['_global_rerun_count']} === [Timestamp: {t_rerun_start:.4f}]"
    )

    if "_cache_limpiado_inicio" not in st.session_state:
        st.cache_data.clear()
        st.cache_resource.clear()
        st.session_state["_cache_limpiado_inicio"] = True

    if not verificar_autenticacion():
        return

    st.title("Sistema de Gestión de Ventas - MABELHERDI S.A")

    nivel_actual = st.session_state.get("nivel_usuario", "")
    st.sidebar.info(f"Sesión activa: **{nivel_actual}**")
    if st.sidebar.button("🔒 Cerrar Sesión", width="stretch"):
        st.session_state["autenticado"] = False
        st.session_state["nivel_usuario"] = None
        st.rerun()

    def_matinal, def_vta = calcular_fechas_operativas_default()

    # Fechas editables: cambiar estos campos no modifica el escenario aplicado.
    if "input_dia_matinal" not in st.session_state:
        st.session_state["input_dia_matinal"] = def_matinal
    if "input_dia_venta" not in st.session_state:
        st.session_state["input_dia_venta"] = def_vta

    # Fechas aplicadas: unica fuente temporal para filtros_globales.
    if "applied_dia_matinal" not in st.session_state:
        st.session_state["applied_dia_matinal"] = def_matinal
    if "applied_dia_venta" not in st.session_state:
        st.session_state["applied_dia_venta"] = def_vta

    st.sidebar.header("⚙️ Control de Datos")

    # Descarga manual GESCOM: exclusiva del Administrador.
    if "Nivel 1" in nivel_actual:
        if st.sidebar.button("⬇️ Descargar datos desde GESCOM", width="stretch"):
            downloader_path = Path(__file__).resolve().parent / "gescom_downloader.py"
            if not downloader_path.exists():
                st.sidebar.error(f"No se encontró el downloader: {downloader_path}")
            else:
                info_ejecucion = st.sidebar.empty()
                info_ejecucion.info(f"Ejecutando: {downloader_path}")
                salida_panel = st.sidebar.empty()
                lineas_salida = []

                with st.spinner("Ejecutando downloader de GESCOM..."):
                    proceso = subprocess.Popen(
                        [sys.executable, "-u", str(downloader_path)],
                        cwd=str(downloader_path.parent),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        bufsize=1,
                    )

                    if proceso.stdout is None:
                        st.sidebar.error(
                            "No se pudo capturar la salida del downloader."
                        )
                        proceso.kill()
                        resultado_codigo = 1
                    else:
                        for linea in proceso.stdout:
                            linea = linea.rstrip()
                            if linea:
                                lineas_salida.append(linea)
                                salida_panel.code(
                                    "\n".join(lineas_salida[-12:]),
                                    language="text",
                                )
                        resultado_codigo = proceso.wait()

                if resultado_codigo == 0:
                    evidencia_login = any(
                        "Autenticacion GESCOM: OK" in linea for linea in lineas_salida
                    )
                    if evidencia_login:
                        info_ejecucion.empty()
                        salida_panel.empty()
                        st.sidebar.success("Descarga GESCOM finalizada correctamente.")
                    else:
                        st.sidebar.error(
                            "El proceso terminó sin error, pero no confirmó autenticación GESCOM."
                        )
                else:
                    st.sidebar.error(
                        f"El downloader terminó con error (código {resultado_codigo})."
                    )

    if st.sidebar.button("🔄 Recargar Bases", width="stretch"):
        t_inicio = time.time()
        with st.status(
            "Sincronizando motores de datos y SQLite...", expanded=True
        ) as status:
            st.write("Leyendo archivos fuente Excel...")
            prog_bar = st.progress(20, text="Iniciando lectura de bases...")
            time.sleep(0.1)
            prog_bar.progress(50, text="Procesando registros en SQLite...")
            st.cache_data.clear()
            st.cache_resource.clear()
            st.session_state["bases"] = cargar_todas_las_bases(forzar=True)
            prog_bar.progress(100, text="¡Sincronización completada!")
            t_fin = time.time()
            duracion = t_fin - t_inicio
            status.update(
                label=f"¡Bases recargadas desde disco en {duracion:.2f} segundos!",
                state="complete",
                expanded=False,
            )
        st.rerun()

    if "bases" not in st.session_state or st.session_state["bases"] is None:
        with st.status(
            "Cargando bases de datos y ausencias...", expanded=True
        ) as status:
            st.write("Conectando con motores de almacenamiento...")
            prog_bar = st.progress(20, text="Iniciando conexión con bases...")
            time.sleep(0.1)
            prog_bar.progress(60, text="Cargando tablas operativas...")
            st.session_state["bases"] = cargar_todas_las_bases()
            prog_bar.progress(100, text="¡Carga completada!")

    datos = st.session_state["bases"]

    print(f"[AUDIT] TP_SESSION = {len(st.session_state['bases']['TP'])}")
    print(f"[AUDIT] TP_SQLITE  = {len(db.cargar_tabla_sql('SELECT * FROM tp'))}")
    print(f"[AUDIT] ID_SESSION_BASES = {id(st.session_state['bases'])}")
    print(f"[AUDIT] ID_DATOS = {id(datos)}")

    df_vta = datos.get("VTA") if datos else pd.DataFrame()
    df_universo = datos.get("UNIVERSO") if datos else pd.DataFrame()
    df_rutas = datos.get("RUTAS") if datos else pd.DataFrame()
    df_ausencias = datos.get("AUSENCIAS") if datos else pd.DataFrame()

    if df_vta is None or df_universo is None or df_vta.empty or df_universo.empty:
        st.warning(
            "⚠️ No se encontraron datos operativos en la base de datos local. Por favor, sube los archivos iniciales para poblar SQLite:"
        )
        col1, col2 = st.columns(2)
        with col1:
            up_vta = st.file_uploader(
                "Subir Archivo VTA (.xlsx)", type=["xlsx", "xls"], key="up_vta"
            )
            up_univ = st.file_uploader(
                "Subir Archivo UNIVERSO (.xlsx)", type=["xlsx", "xls"], key="up_univ"
            )
        with col2:
            up_rutas = st.file_uploader(
                "Subir Archivo RUTAS (.xlsx)", type=["xlsx", "xls"], key="up_rutas"
            )

        if (
            up_vta
            and up_univ
            and up_rutas
            and not st.session_state.get("bd_inicializada", False)
        ):
            with st.status(
                "Procesando y guardando archivos en SQLite...", expanded=True
            ) as status:
                archivos_dict = {"vta": up_vta, "universo": up_univ, "rutas": up_rutas}
                db.inicializar_bd_desde_excel(archivos_dict)
                st.session_state["bd_inicializada"] = True
            st.success(
                "¡Base de datos inicializada con éxito! Recargando aplicación..."
            )
            st.rerun()
        elif not st.session_state.get("bd_inicializada", False):
            st.info(
                "ℹ Sube los tres archivos requeridos (VTA, Universo y Rutas) para habilitar el sistema."
            )
            return

    supervisores_disponibles = ["TODOS"]
    col_sup = None
    for cand in ["Supervisor", "SUPERVISOR", "Cod_Supervisor", "Cod_Sup"]:
        if cand in df_vta.columns:
            col_sup = cand
            break

    if col_sup:
        sups_unicos = sorted(
            [str(s) for s in df_vta[col_sup].dropna().unique() if str(s).strip() != ""]
        )
        supervisores_disponibles.extend(sups_unicos)
    else:
        try:
            df_m = db.cargar_tabla_sql(
                "SELECT DISTINCT Supervisor FROM maestro_vendedores"
            )
            if not df_m.empty and "Supervisor" in df_m.columns:
                sups_unicos = sorted(
                    [
                        str(s)
                        for s in df_m["Supervisor"].dropna().unique()
                        if str(s).strip() != ""
                    ]
                )
                supervisores_disponibles.extend(sups_unicos)
        except Exception:
            pass

    st.sidebar.header("🎛️ Filtros Globales")

    with st.sidebar.expander("📅 Fechas de Referencia", expanded=True):
        input_dia_matinal = st.date_input(
            "Día Matinal",
            min_value=date(2020, 1, 1),
            format="DD/MM/YYYY",
            key="input_dia_matinal",
        )
        input_dia_venta = st.date_input(
            "Día Venta",
            min_value=date(2020, 1, 1),
            format="DD/MM/YYYY",
            key="input_dia_venta",
        )

        if st.button("🧪 Aplicar Fechas y Recalcular", width="stretch"):
            if input_dia_venta > input_dia_matinal:
                st.error("Día Venta no puede ser posterior a Día Matinal.")
            else:
                filtros_aplicados = {
                    "anio": int(input_dia_venta.year),
                    "mes": int(input_dia_venta.month),
                    "dia_matinal": input_dia_matinal.strftime("%d/%m/%Y"),
                    "dia_venta": input_dia_venta.strftime("%d/%m/%Y"),
                }
                try:
                    db.sincronizar_parametros_desde_filtros(filtros_aplicados)
                except Exception as e:
                    st.error(
                        f"Error al sincronizar parámetros globales con SQLite: {e}"
                    )
                else:
                    st.session_state["applied_dia_matinal"] = input_dia_matinal
                    st.session_state["applied_dia_venta"] = input_dia_venta
                    st.cache_data.clear()
                    st.cache_resource.clear()
                    st.rerun()

        st.caption(
            "Escenario aplicado: "
            f"Matinal {st.session_state['applied_dia_matinal'].strftime('%d/%m/%Y')} | "
            f"Venta {st.session_state['applied_dia_venta'].strftime('%d/%m/%Y')}"
        )

    applied_dia_matinal = st.session_state["applied_dia_matinal"]
    applied_dia_venta = st.session_state["applied_dia_venta"]

    anio_sugerido = applied_dia_venta.year
    mes_sugerido = applied_dia_venta.month

    opciones_anio = [2023, 2024, 2025, 2026, 2027, 2028]
    idx_anio = (
        opciones_anio.index(anio_sugerido) if anio_sugerido in opciones_anio else 3
    )
    anio_operativo = st.sidebar.selectbox(
        "Año Operativo",
        opciones_anio,
        index=idx_anio,
        key="sel_anio_op",
        disabled=True,
    )

    opciones_mes = list(range(1, 13))
    mes_operativo = st.sidebar.selectbox(
        "Mes Operativo",
        opciones_mes,
        index=mes_sugerido - 1,
        key="sel_mes_op",
        disabled=True,
    )

    sel_supervisor = st.sidebar.selectbox(
        "Supervisor", supervisores_disponibles, index=0, key="sel_sup_op"
    )

    filtros_globales = {
        "anio": int(applied_dia_venta.year),
        "mes": int(applied_dia_venta.month),
        "supervisor": sel_supervisor,
        "dia_matinal": applied_dia_matinal.strftime("%d/%m/%Y"),
        "dia_venta": applied_dia_venta.strftime("%d/%m/%Y"),
    }

    try:
        db.sincronizar_parametros_desde_filtros(filtros_globales)
    except Exception as e:
        st.sidebar.error(f"Error al sincronizar parámetros globales con SQLite: {e}")

    # Integración de la validación de integridad del período operativo
    estado_periodo = validar_integridad_periodo_operativo(
        filtros_globales["anio"], filtros_globales["mes"]
    )

    # Renderizado del semáforo visual en el sidebar usando st.sidebar.success o st.sidebar.error
    st.sidebar.markdown("---")
    if estado_periodo["completo"]:
        st.sidebar.success(
            f"✅ Período {estado_periodo['mes']}/{estado_periodo['anio']} completo"
        )
    else:
        st.sidebar.error(
            f"⚠️ Período {estado_periodo['mes']}/{estado_periodo['anio']} incompleto\n\n"
            f"{estado_periodo['bases_ok']} / {estado_periodo['bases_total']} bases cargadas"
        )

    # Renderizado del banner superior global cuando existan faltantes
    if not estado_periodo["completo"]:
        faltantes_str = "\n".join([f"• {b}" for b in estado_periodo["faltantes"]])
        st.warning(
            f"⚠️ **PERÍODO OPERATIVO INCOMPLETO**\n\n"
            f"**Período:** {estado_periodo['mes']}/{estado_periodo['anio']}\n\n"
            f"**Faltan cargar:**\n{faltantes_str}\n\n"
            f"Diríjase a Parámetros para completar la carga."
        )

    es_local = es_entorno_local()

    # Construcción dinámica oficial: Simetría absoluta por nivel de usuario (Navegación Unificada)
    titulos_tabs_maestro = []
    claves_tabs_maestro = []

    # Tablero Gerencial (Nivel 1 y Nivel 2)
    if "Nivel 1" in nivel_actual or "Nivel 2" in nivel_actual:
        titulos_tabs_maestro.append("📈 Tablero Gerencial")
        claves_tabs_maestro.append("GERENCIAL")

    # Kilos Consolidado (Todos los niveles)
    titulos_tabs_maestro.append("📊 Kilos Consolidado")
    claves_tabs_maestro.append("KILOS_CONSOLIDADO")
    # Avance Kilos actual (Exclusivo Administrador)
    if "Nivel 1" in nivel_actual:
        titulos_tabs_maestro.append("📊 Avance Kilos")
        claves_tabs_maestro.append("KILOS")

    # Composición Objetivos Kilos (Nivel 1 y Nivel 2 exclusivamente)
    if "Nivel 1" in nivel_actual or "Nivel 2" in nivel_actual:
        titulos_tabs_maestro.append("📦 Composición Obj Kilos")
        claves_tabs_maestro.append("OBJ_KILOS")

    # Avance CCC (Todos los niveles)
    titulos_tabs_maestro.append("📈 Avance CCC")
    claves_tabs_maestro.append("CCC")

    # Cobertura (Todos los niveles)
    titulos_tabs_maestro.append("🎯 Cobertura")
    claves_tabs_maestro.append("COBERTURA")
    # RyC - Rechazos y Cambios (Todos los niveles)
    titulos_tabs_maestro.append("🔁 RyC")
    claves_tabs_maestro.append("RYC")

    # Adopción MiNegocio (Todos los niveles)
    titulos_tabs_maestro.append("📱 Adopción MiNegocio")
    claves_tabs_maestro.append("MN")

    # Tienda Perfecta (Todos los niveles)
    titulos_tabs_maestro.append("⭐ Tienda Perfecta")
    claves_tabs_maestro.append("TP")
    # Compromisos (Todos los niveles)
    titulos_tabs_maestro.append("🤝 Compromisos")
    claves_tabs_maestro.append("COMPROMISOS")

    # Seguimiento de pedidos y entregas (Exclusivo Administrador)
    if "Nivel 1" in nivel_actual:
        titulos_tabs_maestro.append("🚚 Seguimiento Entregas")
        claves_tabs_maestro.append("SEGUIMIENTO_ENTREGAS")
    # Parámetros (Exclusivo Administrador en entorno local)
    if "Nivel 1" in nivel_actual and es_local:
        titulos_tabs_maestro.append("⚙️ Parámetros")
        claves_tabs_maestro.append("PARAMETROS")

    # Desempaquetado dinámico exacto de st.tabs
    objetos_tabs = st.tabs(titulos_tabs_maestro)
    mapping_tabs = dict(zip(claves_tabs_maestro, objetos_tabs))

    # Renderizado oficial de módulos según perfil
    # Un periodo incompleto NO debe abortar la aplicación: Parámetros queda
    # siempre operativo para que el administrador pueda completar las bases.
    if not estado_periodo["completo"]:
        for clave_tab, objeto_tab in mapping_tabs.items():
            with objeto_tab:
                if clave_tab == "PARAMETROS":
                    render_parametros_view(filtros_globales)
                else:
                    st.info(
                        "⚠️ Período operativo incompleto. "
                        "Complete las bases faltantes desde la pestaña Parámetros."
                    )
    else:
        # Un único ciclo central por rerun y escenario operativo. Los reportes
        # integrados registran aquí sus KPIs y tablas finales visibles.
        iniciar_orquestacion_central(filtros_globales, limpiar=True)

        if "Nivel 1" in nivel_actual:
            if "GERENCIAL" in mapping_tabs:
                with mapping_tabs["GERENCIAL"]:
                    t0_gc = time.perf_counter()
                    render_rep_gerencial_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_gerencial_core: {time.perf_counter() - t0_gc:.2f} s"
                    )
            if "KILOS_CONSOLIDADO" in mapping_tabs:
                with mapping_tabs["KILOS_CONSOLIDADO"]:
                    t0_kcc = time.perf_counter()
                    render_rep_kilos_consolidado_core(
                        df_vta, df_rutas, df_ausencias, filtros_globales
                    )
                    print(
                        f"[PERF] render_rep_kilos_consolidado_core: {time.perf_counter() - t0_kcc:.2f} s"
                    )
            if "KILOS" in mapping_tabs:
                with mapping_tabs["KILOS"]:
                    t0_kc = time.perf_counter()
                    render_rep_kilos_core(
                        df_vta, df_rutas, df_ausencias, filtros_globales
                    )
                    print(
                        f"[PERF] render_rep_kilos_core: {time.perf_counter() - t0_kc:.2f} s"
                    )
            if "OBJ_KILOS" in mapping_tabs:
                with mapping_tabs["OBJ_KILOS"]:
                    t0_okc = time.perf_counter()
                    render_rep_obj_kilos_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_obj_kilos_core: {time.perf_counter() - t0_okc:.2f} s"
                    )
            if "CCC" in mapping_tabs:
                with mapping_tabs["CCC"]:
                    t0_cccc = time.perf_counter()
                    render_rep_ccc_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_ccc_core: {time.perf_counter() - t0_cccc:.2f} s"
                    )
            if "COBERTURA" in mapping_tabs:
                with mapping_tabs["COBERTURA"]:
                    t0_cob = time.perf_counter()
                    render_rep_cobertura_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_cobertura_core: {time.perf_counter() - t0_cob:.2f} s"
                    )
            if "RYC" in mapping_tabs:
                with mapping_tabs["RYC"]:
                    t0_ryc = time.perf_counter()
                    render_rep_ryc_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_ryc_core: {time.perf_counter() - t0_ryc:.2f} s"
                    )
            if "MN" in mapping_tabs:
                with mapping_tabs["MN"]:
                    t0_mnc = time.perf_counter()
                    render_rep_mn_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_mn_core: {time.perf_counter() - t0_mnc:.2f} s"
                    )
            if "TP" in mapping_tabs:
                with mapping_tabs["TP"]:
                    t0_tpc = time.perf_counter()
                    render_rep_tp_core(filtros_globales=filtros_globales)
                    print(
                        f"[PERF] render_rep_tp_core: {time.perf_counter() - t0_tpc:.2f} s"
                    )
            if "COMPROMISOS" in mapping_tabs:
                with mapping_tabs["COMPROMISOS"]:
                    t0_comp = time.perf_counter()
                    render_rep_compromisos_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_compromisos_core: {time.perf_counter() - t0_comp:.2f} s"
                    )
            if "SEGUIMIENTO_ENTREGAS" in mapping_tabs:
                with mapping_tabs["SEGUIMIENTO_ENTREGAS"]:
                    t0_seg = time.perf_counter()
                    render_reporte_seguimiento_entregas(filtros_globales["dia_venta"])
                    print(
                        f"[PERF] render_reporte_seguimiento_entregas: {time.perf_counter() - t0_seg:.2f} s"
                    )
            if "PARAMETROS" in mapping_tabs:
                with mapping_tabs["PARAMETROS"]:
                    render_parametros_view(filtros_globales)

        elif "Nivel 2" in nivel_actual:
            if "GERENCIAL" in mapping_tabs:
                with mapping_tabs["GERENCIAL"]:
                    t0_gc = time.perf_counter()
                    render_rep_gerencial_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_gerencial_core: {time.perf_counter() - t0_gc:.2f} s"
                    )
            if "KILOS_CONSOLIDADO" in mapping_tabs:
                with mapping_tabs["KILOS_CONSOLIDADO"]:
                    t0_kcc = time.perf_counter()
                    render_rep_kilos_consolidado_core(
                        df_vta, df_rutas, df_ausencias, filtros_globales
                    )
                    print(
                        f"[PERF] render_rep_kilos_consolidado_core: {time.perf_counter() - t0_kcc:.2f} s"
                    )
            if "OBJ_KILOS" in mapping_tabs:
                with mapping_tabs["OBJ_KILOS"]:
                    t0_okc = time.perf_counter()
                    render_rep_obj_kilos_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_obj_kilos_core: {time.perf_counter() - t0_okc:.2f} s"
                    )
            if "CCC" in mapping_tabs:
                with mapping_tabs["CCC"]:
                    t0_cccc = time.perf_counter()
                    render_rep_ccc_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_ccc_core: {time.perf_counter() - t0_cccc:.2f} s"
                    )
            if "COBERTURA" in mapping_tabs:
                with mapping_tabs["COBERTURA"]:
                    t0_cob = time.perf_counter()
                    render_rep_cobertura_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_cobertura_core: {time.perf_counter() - t0_cob:.2f} s"
                    )
            if "RYC" in mapping_tabs:
                with mapping_tabs["RYC"]:
                    t0_ryc = time.perf_counter()
                    render_rep_ryc_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_ryc_core: {time.perf_counter() - t0_ryc:.2f} s"
                    )
            if "MN" in mapping_tabs:
                with mapping_tabs["MN"]:
                    t0_mnc = time.perf_counter()
                    render_rep_mn_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_mn_core: {time.perf_counter() - t0_mnc:.2f} s"
                    )
            if "TP" in mapping_tabs:
                with mapping_tabs["TP"]:
                    t0_tpc = time.perf_counter()
                    render_rep_tp_core(filtros_globales=filtros_globales)
                    print(
                        f"[PERF] render_rep_tp_core: {time.perf_counter() - t0_tpc:.2f} s"
                    )
            if "COMPROMISOS" in mapping_tabs:
                with mapping_tabs["COMPROMISOS"]:
                    t0_comp = time.perf_counter()
                    render_rep_compromisos_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_compromisos_core: {time.perf_counter() - t0_comp:.2f} s"
                    )

        else:
            # Nivel 3: Supervisión (Simétrico: sin tabs huérfanas ni vacías)
            if "KILOS_CONSOLIDADO" in mapping_tabs:
                with mapping_tabs["KILOS_CONSOLIDADO"]:
                    t0_kcc = time.perf_counter()
                    render_rep_kilos_consolidado_core(
                        df_vta, df_rutas, df_ausencias, filtros_globales
                    )
                    print(
                        f"[PERF] render_rep_kilos_consolidado_core: {time.perf_counter() - t0_kcc:.2f} s"
                    )
            if "CCC" in mapping_tabs:
                with mapping_tabs["CCC"]:
                    t0_cccc = time.perf_counter()
                    render_rep_ccc_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_ccc_core: {time.perf_counter() - t0_cccc:.2f} s"
                    )
            if "COBERTURA" in mapping_tabs:
                with mapping_tabs["COBERTURA"]:
                    t0_cob = time.perf_counter()
                    render_rep_cobertura_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_cobertura_core: {time.perf_counter() - t0_cob:.2f} s"
                    )
            if "RYC" in mapping_tabs:
                with mapping_tabs["RYC"]:
                    t0_ryc = time.perf_counter()
                    render_rep_ryc_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_ryc_core: {time.perf_counter() - t0_ryc:.2f} s"
                    )
            if "MN" in mapping_tabs:
                with mapping_tabs["MN"]:
                    t0_mnc = time.perf_counter()
                    render_rep_mn_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_mn_core: {time.perf_counter() - t0_mnc:.2f} s"
                    )
            if "TP" in mapping_tabs:
                with mapping_tabs["TP"]:
                    t0_tpc = time.perf_counter()
                    render_rep_tp_core(filtros_globales=filtros_globales)
                    print(
                        f"[PERF] render_rep_tp_core: {time.perf_counter() - t0_tpc:.2f} s"
                    )
            if "COMPROMISOS" in mapping_tabs:
                with mapping_tabs["COMPROMISOS"]:
                    t0_comp = time.perf_counter()
                    render_rep_compromisos_core(filtros_globales)
                    print(
                        f"[PERF] render_rep_compromisos_core: {time.perf_counter() - t0_comp:.2f} s"
                    )

    # ÚNICO PUNTO DE DESCARGA DEL SNAPSHOT DIARIO.
    # Visible para todos los niveles. Cada perfil exige únicamente los módulos
    # que realmente renderiza y tiene habilitados en su navegación.
    if estado_periodo["completo"]:
        modulos_snapshot_nivel = obtener_modulos_snapshot_para_nivel(nivel_actual)
        st.sidebar.markdown("---")
        st.sidebar.subheader("📸 Snapshot Matinal")
        estado_snapshot = estado_orquestacion(modulos_snapshot_nivel)
        st.sidebar.caption("Día Matinal: " + filtros_globales["dia_matinal"])

        if estado_snapshot["completo"]:
            try:
                nombre_snapshot, bytes_snapshot, _ = datos_descarga_snapshot_central(
                    filtros_globales,
                    modulos_requeridos=modulos_snapshot_nivel,
                    exigir_completo=True,
                )
                st.sidebar.download_button(
                    label="📥 Descargar Snapshot Diario",
                    data=bytes_snapshot,
                    file_name=nombre_snapshot,
                    mime=(
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                    width="stretch",
                    key="btn_snapshot_matinal_central",
                )
                st.sidebar.success(
                    "Snapshot listo: " + ", ".join(estado_snapshot["presentes"])
                )
            except Exception as exc:
                st.sidebar.error(f"No se pudo construir el snapshot central: {exc}")
        else:
            st.sidebar.warning(
                "Snapshot incompleto. Faltan: "
                + ", ".join(estado_snapshot["faltantes"])
            )

    t_rerun_total = time.perf_counter() - t_rerun_start
    print(
        f"[PERF_FORENSIC] === FIN RERUN GLOBAL N° {st.session_state['_global_rerun_count']} | Duración Total: {t_rerun_total:.2f} s ==="
    )


if __name__ == "__main__":
    main()
