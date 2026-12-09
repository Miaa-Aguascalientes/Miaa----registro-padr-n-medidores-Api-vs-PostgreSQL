# ==========================================
# 1. CONFIGURACIÓN DE PÁGINA Y ESTILOS
# ==========================================
from datetime import datetime, timedelta
import time
from zoneinfo import ZoneInfo
import pandas as pd
import requests
from sqlalchemy import create_engine, text
import streamlit as st

ZONA_MEXICO = ZoneInfo("America/Mexico_City")

st.set_page_config(
    page_title="Sistema Scada",
    page_icon="https://www.miaa.mx/favicon.ico",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
        /* Ocultar elementos predeterminados de la interfaz de Streamlit */
        #MainMenu {visibility: hidden;}
        header {visibility: hidden;}
        footer {visibility: hidden;}
        
        /* BLOQUEAR LA BARRA LATERAL PARA QUE NUNCA SE PUEDA OCULTAR O COLAPSAR */
        [data-testid="stSidebar"] {
            min-width: 280px !important;
            max-width: 320px !important;
            transform: none !important;
        }
        [data-testid="collapsedControl"] {
            display: none !important;
        }
        button[kind="header"] {
            display: none !important;
        }
        
        /* EVITAR COMPLETAMENTE LA OPACIDAD O EFECTO GRIS CUANDO STREAMLIT SE EJECUTA O ACTUALIZA */
        .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"], .main, .block-container {
            opacity: 1 !important;
            filter: none !important;
            pointer-events: auto !important;
        }
        [data-testid="stStatusWidget"] {
            display: none !important;
        }
        
        /* Eliminar el espacio superior por defecto de la página */
        .block-container {
            padding-top: 1rem !important;
            padding-bottom: 0rem !important;
        }
        
        header hr, .stApp > header + div hr, [data-testid="stHeader"] hr, hr {
            display: none !important;
        }
        
        .metric-card {
            background-color: #1e293b;
            border: 1px solid #334155;
            padding: 15px;
            border-radius: 8px;
            display: flex;
            align-items: center;
        }
        .metric-content {
            display: flex;
            flex-direction: column;
        }
        .metric-title {
            font-size: 12px;
            color: #94a3b8;
        }
        .metric-value {
            font-size: 20px;
            font-weight: bold;
            color: #f8fafc;
        }
        
        /* Consola con altura exacta alineada */
        .terminal-box {
            background-color: #0b0f19;
            border: 1px solid #22c55e;
            color: #22c55e;
            font-family: 'Courier New', Courier, monospace;
            padding: 15px;
            border-radius: 6px;
            height: 505px;
            overflow-y: scroll;
            font-size: 13px;
            line-height: 1.4;
        }
        
        [data-testid="stVerticalBlock"] [data-testid="stVerticalBlockBorderWrapper"] {
            background-color: #0e1322 !important;
            border: 1px solid #334155 !important;
            border-radius: 8px !important;
            height: 567px !important;
            overflow-y: auto !important;
            padding: 15px !important;
        }
    </style>
""",
    unsafe_allow_html=True,
)

# ==========================================
# 2. GESTIÓN DE LOGS (CONSOLA - HORA MÉXICO)
# ==========================================
if "logs" not in st.session_state:
  st.session_state.logs = [
      f"[{datetime.now(ZONA_MEXICO).strftime('%H:%M:%S')}] Sistema inicializado"
      " correctamente. Esperando ciclo de ejecución..."
  ]


def agregar_log(mensaje, consola_placeholder=None):
  timestamp = datetime.now(ZONA_MEXICO).strftime("%H:%M:%S")
  st.session_state.logs.insert(0, f"[{timestamp}] {mensaje}")
  if len(st.session_state.logs) > 300:
    st.session_state.logs.pop()
  if consola_placeholder is not None:
    logs_html = "<br>".join(st.session_state.logs)
    consola_placeholder.markdown(
        f'<div class="terminal-box">{logs_html}</div>', unsafe_allow_html=True
    )


# ==========================================
# 3. CONEXIONES Y CONSULTAS (SQL Y API)
# ==========================================
BASE_URL = "https://prelec.miaa.mx"
URL_LOGIN_CORRECTA = "/auth/login"
URL_INSTALACIONES = "https://prelec.miaa.mx/msvc-tecnica/medidores/instalaciones"
SHEET_ID_PRINCIPAL = "1Ovj2DZ19Y8H4BtamnVwB71c2dyHC3dyVmau-tMbWre8"
SHEET_ETAPA1_URL = (
    f"https://docs.google.com/spreadsheets/d/{SHEET_ID_PRINCIPAL}/export?format=csv&gid=632917467"
)
SHEET_ETAPA2_URL = (
    f"https://docs.google.com/spreadsheets/d/{SHEET_ID_PRINCIPAL}/export?format=csv&gid=1668332296"
)


def obtener_motor_postgres():
  pg = st.secrets["postgres"]
  connection_string = f"postgresql+psycopg2://{pg['user']}:{pg['password']}@{pg['host']}:{pg['port']}/{pg['database']}"
  return create_engine(connection_string, pool_pre_ping=True)


def construir_select_geom_wkt(engine_pg, schema, table, alias="t"):
  """Construye una lista de columnas SQL convirtiendo cualquier columna 'geom' a WKT con ST_AsText."""
  query_cols = text("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = :schema
          AND table_name = :table
        ORDER BY ordinal_position
    """)
  with engine_pg.connect() as conn:
    cols = [
        row[0]
        for row in conn.execute(
            query_cols, {"schema": schema, "table": table}
        ).fetchall()
    ]

  if not cols:
    return f"{alias}.*"

  select_parts = []
  for c in cols:
    if c.lower() == "geom":
      select_parts.append(f'ST_AsText({alias}."{c}") AS "{c}"')
    else:
      select_parts.append(f'{alias}."{c}"')
  return ", ".join(select_parts)


def obtener_columnas_y_tipos_tabla(engine_pg, schema, table):
  query_cols = text("""
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = :schema
          AND table_name = :table
        ORDER BY ordinal_position
    """)
  with engine_pg.connect() as conn:
    rows = conn.execute(
        query_cols, {"schema": schema, "table": table}
    ).fetchall()
  return {r[0]: r[1].lower() for r in rows}


def _expresion_select_casteada(col_name, pg_type, alias="s"):
  expr = f'{alias}."{col_name}"'
  if "double precision" in pg_type or "real" in pg_type or "numeric" in pg_type:
    pg_target = (
        "DOUBLE PRECISION"
        if "double" in pg_type
        else ("REAL" if "real" in pg_type else "NUMERIC")
    )
    return (
        f"CASE WHEN {expr} IS NULL OR TRIM(CAST({expr} AS TEXT)) = '' "
        f"OR LOWER(TRIM(CAST({expr} AS TEXT))) IN ('none', 'nan', 'null') "
        f"THEN NULL ELSE CAST(REPLACE(TRIM(CAST({expr} AS TEXT)), ',', '') AS"
        f" {pg_target}) END"
    )
  if "bigint" in pg_type:
    return (
        f"CASE WHEN {expr} IS NULL OR TRIM(CAST({expr} AS TEXT)) = '' "
        f"OR LOWER(TRIM(CAST({expr} AS TEXT))) IN ('none', 'nan', 'null') "
        f"THEN NULL ELSE CAST(CAST(TRIM(CAST({expr} AS TEXT)) AS NUMERIC) AS"
        " BIGINT) END"
    )
  if "integer" in pg_type or "smallint" in pg_type:
    pg_target = "INTEGER" if "integer" in pg_type else "SMALLINT"
    return (
        f"CASE WHEN {expr} IS NULL OR TRIM(CAST({expr} AS TEXT)) = '' "
        f"OR LOWER(TRIM(CAST({expr} AS TEXT))) IN ('none', 'nan', 'null') "
        f"THEN NULL ELSE CAST(CAST(TRIM(CAST({expr} AS TEXT)) AS NUMERIC) AS"
        f" {pg_target}) END"
    )
  if "timestamp with time zone" in pg_type:
    return (
        f"CASE WHEN {expr} IS NULL OR TRIM(CAST({expr} AS TEXT)) = '' "
        f"OR LOWER(TRIM(CAST({expr} AS TEXT))) IN ('none', 'nan', 'null') "
        f"THEN NULL ELSE CAST(TRIM(CAST({expr} AS TEXT)) AS TIMESTAMP WITH TIME"
        " ZONE) END"
    )
  if "timestamp without time zone" in pg_type:
    return (
        f"CASE WHEN {expr} IS NULL OR TRIM(CAST({expr} AS TEXT)) = '' "
        f"OR LOWER(TRIM(CAST({expr} AS TEXT))) IN ('none', 'nan', 'null') "
        f"THEN NULL ELSE CAST(TRIM(CAST({expr} AS TEXT)) AS TIMESTAMP WITHOUT"
        " TIME ZONE) END"
    )
  if "date" in pg_type and "time" not in pg_type:
    return (
        f"CASE WHEN {expr} IS NULL OR TRIM(CAST({expr} AS TEXT)) = '' "
        f"OR LOWER(TRIM(CAST({expr} AS TEXT))) IN ('none', 'nan', 'null') "
        f"THEN NULL ELSE CAST(TRIM(CAST({expr} AS TEXT)) AS DATE) END"
    )
  return expr


def calcular_candidatos_sheets_etapa2(engine_pg):
  """Descarga la hoja etapa2 (gid=1668332296) y prepara todos los registros válidos para INSERT o UPDATE en usuarios_miaa_conmedidor."""
  df_s2 = pd.read_csv(SHEET_ETAPA2_URL)
  if df_s2.empty:
    return {
        "total_hoja": 0,
        "candidatos": 0,
        "nuevos_estimados": 0,
        "existentes_a_actualizar": 0,
        "omitidos_existentes_o_duplicados": 0,
        "df_insertar": pd.DataFrame(),
        "cols_pg_tabla": set(),
        "tipos_pg_tabla": {},
    }

  df_s2.columns = [str(c).strip() for c in df_s2.columns]
  lower_map = {c.lower(): c for c in df_s2.columns}

  def pick_col(*candidates):
    for cand in candidates:
      if cand in df_s2.columns:
        return cand
      if cand.lower() in lower_map:
        return lower_map[cand.lower()]
    return None

  c_cli = pick_col("Cliente", "cliente", "numeroCliente", "numero_cliente")
  c_pred = pick_col("Predio_Viv", "predio_viv", "predio", "Predio")
  c_ser = pick_col("_Serie", "_serie", "serie", "Serie")
  c_col = pick_col("_Colonia", "_colonia", "colonia", "Colonia")
  c_dom = pick_col("_Domicilio", "_domicilio", "domicilio", "Domicilio")
  c_inst = pick_col(
      "_Instalador", "_instalador", "instalador", "usuarioNombre"
  )
  c_tipo = pick_col("_Tipo_instalador", "_tipo_instalador", "tipo_instalador")
  c_lec = pick_col(
      "_Lectura_actual", "_lectura_actual", "lecturaActual", "lectura"
  )
  c_freg = pick_col("_Fecha_registro", "_fecha_registro", "fechaRegistro")
  c_fins = pick_col(
      "_Fecha_instalacion",
      "_fecha_instalacion",
      "fechaInstalacion",
      "fecha_lev",
  )
  c_etapa = pick_col("etapa", "Etapa")
  c_geom = pick_col("geom", "Geom", "wkt", "WKT")

  invalidos = {"", "none", "nan", "null", "0"}
  tipos_pg_tabla = obtener_columnas_y_tipos_tabla(
      engine_pg, "Usuarios", "usuarios_miaa_conmedidor"
  )
  cols_pg_tabla = set(tipos_pg_tabla.keys())

  with engine_pg.connect() as conn_s2:
    df_exist = pd.read_sql(
        text("""
            SELECT
                TRIM(CAST("Cliente" AS TEXT)) AS cli_ex,
                TRIM(CAST("Predio_Viv" AS TEXT)) AS pred_ex,
                TRIM(CAST("_Serie" AS TEXT)) AS ser_ex
            FROM "Usuarios"."usuarios_miaa_conmedidor"
        """),
        con=conn_s2,
    )

  pares_existentes = set()
  clientes_existentes = set()
  series_existentes = set()

  for _, r_ex in df_exist.iterrows():
    c_e = (
        str(r_ex["cli_ex"]).strip()
        if r_ex["cli_ex"] is not None and pd.notna(r_ex["cli_ex"])
        else ""
    )
    p_e = (
        str(r_ex["pred_ex"]).strip()
        if r_ex["pred_ex"] is not None and pd.notna(r_ex["pred_ex"])
        else ""
    )
    s_e = (
        str(r_ex["ser_ex"]).strip()
        if r_ex["ser_ex"] is not None and pd.notna(r_ex["ser_ex"])
        else ""
    )
    c_e_k = c_e.lower()
    p_e_k = p_e.lower()
    s_e_k = s_e.lower()

    if c_e_k not in invalidos or p_e_k not in invalidos:
      pares_existentes.add((c_e_k, p_e_k))
    if c_e_k not in invalidos:
      clientes_existentes.add(c_e_k)
    if s_e_k not in invalidos:
      series_existentes.add(s_e_k)

  vistos_fila_lote = set()
  filas_a_procesar = []
  nuevos_estimados = 0
  existentes_a_actualizar = 0
  ahora_mx = datetime.now(ZONA_MEXICO)

  for _, row in df_s2.iterrows():
    cli_val = (
        str(row[c_cli]).strip() if c_cli and pd.notna(row[c_cli]) else ""
    )
    ser_val = (
        str(row[c_ser]).strip() if c_ser and pd.notna(row[c_ser]) else ""
    )
    pred_val = (
        str(row[c_pred]).strip() if c_pred and pd.notna(row[c_pred]) else ""
    )

    cli_key = cli_val.lower()
    ser_key = ser_val.lower()
    pred_key = pred_val.lower()

    tiene_cli = cli_key not in invalidos
    tiene_pred = pred_key not in invalidos
    tiene_ser = ser_key not in invalidos

    if not tiene_cli and not tiene_pred and not tiene_ser:
      continue

    clave_lote = (
        cli_key if tiene_cli else "",
        pred_key if tiene_pred else "",
        ser_key if tiene_ser else "",
    )
    if clave_lote in vistos_fila_lote:
      continue
    vistos_fila_lote.add(clave_lote)

    ya_existe = False
    if (tiene_cli or tiene_pred) and (cli_key, pred_key) in pares_existentes:
      ya_existe = True
    elif tiene_cli and not tiene_pred and cli_key in clientes_existentes:
      ya_existe = True
    elif tiene_ser and ser_key in series_existentes:
      ya_existe = True

    if ya_existe:
      existentes_a_actualizar += 1
    else:
      nuevos_estimados += 1

    etapa_val = (
        str(row[c_etapa]).strip()
        if c_etapa
        and pd.notna(row[c_etapa])
        and str(row[c_etapa]).strip() != ""
        else "2"
    )

    item = {}
    if "Cliente" in cols_pg_tabla:
      item["Cliente"] = cli_val if cli_val else None
    if "Predio_Viv" in cols_pg_tabla:
      item["Predio_Viv"] = pred_val if pred_val else None
    if "_Serie" in cols_pg_tabla:
      item["_Serie"] = ser_val if ser_val else None
    if "_Colonia" in cols_pg_tabla and c_col:
      item["_Colonia"] = (
          str(row[c_col]).strip() if pd.notna(row[c_col]) else None
      )
    if "_Domicilio" in cols_pg_tabla and c_dom:
      item["_Domicilio"] = (
          str(row[c_dom]).strip() if pd.notna(row[c_dom]) else None
      )
    if "_Instalador" in cols_pg_tabla and c_inst:
      item["_Instalador"] = (
          str(row[c_inst]).strip() if pd.notna(row[c_inst]) else None
      )
    if "_Tipo_instalador" in cols_pg_tabla and c_tipo:
      item["_Tipo_instalador"] = (
          str(row[c_tipo]).strip() if pd.notna(row[c_tipo]) else None
      )
    if "_Lectura_actual" in cols_pg_tabla and c_lec:
      lec_str = str(row[c_lec]).strip() if pd.notna(row[c_lec]) else ""
      item["_Lectura_actual"] = lec_str if lec_str else None
    if "_Fecha_registro" in cols_pg_tabla and c_freg:
      freg_str = str(row[c_freg]).strip() if pd.notna(row[c_freg]) else ""
      item["_Fecha_registro"] = freg_str if freg_str else None
    if "_Fecha_instalacion" in cols_pg_tabla and c_fins:
      fins_str = str(row[c_fins]).strip() if pd.notna(row[c_fins]) else ""
      item["_Fecha_instalacion"] = fins_str if fins_str else None
    if "_Ultima_actualizacion" in cols_pg_tabla:
      item["_Ultima_actualizacion"] = ahora_mx.isoformat()
    if "etapa" in cols_pg_tabla:
      item["etapa"] = etapa_val
    if "geom" in cols_pg_tabla and c_geom and pd.notna(row[c_geom]):
      g_str = str(row[c_geom]).strip()
      if g_str.upper().startswith(("POINT", "SRID=")):
        item["geom_wkt"] = g_str
      elif g_str.lower().startswith("01"):
        item["geom_hex"] = g_str

    filas_a_procesar.append(item)

  df_ins = (
      pd.DataFrame(filas_a_procesar) if filas_a_procesar else pd.DataFrame()
  )
  total_hoja = len(df_s2)
  candidatos = len(df_ins)
  omitidos = max(0, total_hoja - candidatos)

  return {
      "total_hoja": total_hoja,
      "candidatos": candidatos,
      "nuevos_estimados": nuevos_estimados,
      "existentes_a_actualizar": existentes_a_actualizar,
      "omitidos_existentes_o_duplicados": omitidos,
      "df_insertar": df_ins,
      "cols_pg_tabla": cols_pg_tabla,
      "tipos_pg_tabla": tipos_pg_tabla,
  }


def guardar_o_actualizar_sheets_etapa2(
    engine_pg, df_ins, cols_pg_tabla, tipos_pg_tabla
):
  """Inserta registros nuevos y actualiza existentes en Usuarios.usuarios_miaa_conmedidor desde la tabla staging."""
  df_work = df_ins.copy()
  for col_tmp in df_work.columns:
    if col_tmp not in ("geom_wkt", "geom_hex"):
      df_work[col_tmp] = df_work[col_tmp].where(pd.notna(df_work[col_tmp]), None)

  df_work.to_sql(
      "_staging_sheets_etapa2_insert",
      con=engine_pg,
      schema="Usuarios",
      if_exists="replace",
      index=False,
      chunksize=2000,
  )

  cols_destino = [
      c for c in df_work.columns if c in cols_pg_tabla and c != "geom"
  ]
  tiene_geom_wkt = (
      "geom_wkt" in df_work.columns and "geom" in cols_pg_tabla
  )
  tiene_geom_hex = (
      "geom_hex" in df_work.columns and "geom" in cols_pg_tabla
  )

  dest_list = [f'"{c}"' for c in cols_destino]
  sel_list = [
      _expresion_select_casteada(c, tipos_pg_tabla.get(c, "text"), alias="s")
      for c in cols_destino
  ]

  if tiene_geom_wkt or tiene_geom_hex:
    dest_list.append('"geom"')
    if tiene_geom_wkt and tiene_geom_hex:
      sel_list.append("""
          CASE
              WHEN s."geom_wkt" IS NOT NULL AND TRIM(CAST(s."geom_wkt" AS TEXT)) != ''
                  THEN ST_GeomFromText(TRIM(CAST(s."geom_wkt" AS TEXT)))
              WHEN s."geom_hex" IS NOT NULL AND TRIM(CAST(s."geom_hex" AS TEXT)) != ''
                  THEN ST_GeomFromWKB(decode(TRIM(CAST(s."geom_hex" AS TEXT)), 'hex'))
              ELSE NULL
          END
      """)
    elif tiene_geom_wkt:
      sel_list.append("""
          CASE
              WHEN s."geom_wkt" IS NOT NULL AND TRIM(CAST(s."geom_wkt" AS TEXT)) != ''
                  THEN ST_GeomFromText(TRIM(CAST(s."geom_wkt" AS TEXT)))
              ELSE NULL
          END
      """)
    else:
      sel_list.append("""
          CASE
              WHEN s."geom_hex" IS NOT NULL AND TRIM(CAST(s."geom_hex" AS TEXT)) != ''
                  THEN ST_GeomFromWKB(decode(TRIM(CAST(s."geom_hex" AS TEXT)), 'hex'))
              ELSE NULL
          END
      """)

  cols_a_actualizar = [
      c for c in cols_destino if c not in ("Cliente", "Predio_Viv")
  ]
  if "Predio_Viv" in cols_destino:
    cols_a_actualizar.append("Predio_Viv")
  if "Cliente" in cols_destino:
    cols_a_actualizar.append("Cliente")
  if tiene_geom_wkt or tiene_geom_hex:
    cols_a_actualizar.append("geom")

  with engine_pg.connect() as conn_ins:
    actualizados_total = 0
    if (
        cols_a_actualizar
        and "Cliente" in cols_destino
        and "Predio_Viv" in cols_destino
    ):
      set_direct_list = []
      for c in cols_a_actualizar:
        if c == "geom":
          geom_expr = (
              'CASE WHEN s."geom_wkt" IS NOT NULL AND TRIM(CAST(s."geom_wkt" AS TEXT)) != \'\''
              ' THEN ST_GeomFromText(TRIM(CAST(s."geom_wkt" AS TEXT)))'
              ' WHEN s."geom_hex" IS NOT NULL AND TRIM(CAST(s."geom_hex" AS TEXT)) != \'\''
              ' THEN ST_GeomFromWKB(decode(TRIM(CAST(s."geom_hex" AS TEXT)), \'hex\'))'
              ' ELSE u."geom" END'
              if (tiene_geom_wkt and tiene_geom_hex)
              else (
                  'CASE WHEN s."geom_wkt" IS NOT NULL AND TRIM(CAST(s."geom_wkt" AS TEXT)) != \'\''
                  ' THEN ST_GeomFromText(TRIM(CAST(s."geom_wkt" AS TEXT))) ELSE u."geom" END'
                  if tiene_geom_wkt
                  else 'CASE WHEN s."geom_hex" IS NOT NULL AND TRIM(CAST(s."geom_hex" AS TEXT)) != \'\''
                  ' THEN ST_GeomFromWKB(decode(TRIM(CAST(s."geom_hex" AS TEXT)), \'hex\')) ELSE u."geom" END'
              )
          )
          set_direct_list.append(f'"geom" = {geom_expr}')
        else:
          cast_expr = _expresion_select_casteada(
              c, tipos_pg_tabla.get(c, "text"), alias="s"
          )
          set_direct_list.append(f'"{c}" = COALESCE({cast_expr}, u."{c}")')

      query_upd_par = text(f"""
          UPDATE "Usuarios"."usuarios_miaa_conmedidor" AS u
          SET {", ".join(set_direct_list)}
          FROM "Usuarios"."_staging_sheets_etapa2_insert" AS s
          WHERE s."Predio_Viv" IS NOT NULL
            AND TRIM(CAST(s."Predio_Viv" AS TEXT)) != ''
            AND LOWER(TRIM(CAST(u."Cliente" AS TEXT))) = LOWER(TRIM(CAST(s."Cliente" AS TEXT)))
            AND LOWER(TRIM(CAST(u."Predio_Viv" AS TEXT))) = LOWER(TRIM(CAST(s."Predio_Viv" AS TEXT)))
      """)
      res_upd_par = conn_ins.execute(query_upd_par)
      actualizados_total += (
          res_upd_par.rowcount if hasattr(res_upd_par, "rowcount") else 0
      )

      query_ins_new = text(f"""
          INSERT INTO "Usuarios"."usuarios_miaa_conmedidor" ({", ".join(dest_list)})
          SELECT {", ".join(sel_list)}
          FROM "Usuarios"."_staging_sheets_etapa2_insert" AS s
          WHERE NOT EXISTS (
              SELECT 1
              FROM "Usuarios"."usuarios_miaa_conmedidor" AS u
              WHERE LOWER(TRIM(CAST(u."Cliente" AS TEXT))) = LOWER(TRIM(CAST(s."Cliente" AS TEXT)))
                AND LOWER(TRIM(CAST(u."Predio_Viv" AS TEXT))) = LOWER(TRIM(CAST(s."Predio_Viv" AS TEXT)))
                AND s."Predio_Viv" IS NOT NULL
                AND TRIM(CAST(s."Predio_Viv" AS TEXT)) != ''
          )
      """)
      res_ins = conn_ins.execute(query_ins_new)
      insertados_total = (
          res_ins.rowcount if hasattr(res_ins, "rowcount") else len(df_work)
      )
    else:
      query_ins = text(f"""
          INSERT INTO "Usuarios"."usuarios_miaa_conmedidor" ({", ".join(dest_list)})
          SELECT {", ".join(sel_list)}
          FROM "Usuarios"."_staging_sheets_etapa2_insert" AS s
      """)
      res_ins = conn_ins.execute(query_ins)
      insertados_total = (
          res_ins.rowcount if hasattr(res_ins, "rowcount") else len(df_work)
      )

    conn_ins.commit()
    conn_ins.execute(
        text('DROP TABLE IF EXISTS "Usuarios"."_staging_sheets_etapa2_insert"')
    )
    conn_ins.commit()

  return insertados_total, actualizados_total


def consultar_duplicados_columna(engine_pg, columna):
  """Devuelve DataFrame con los grupos duplicados, conteos de predios/clientes/series distintos y descripción."""
  query_rows = text("""
      SELECT
          ctid::text AS _pg_ctid,
          TRIM(CAST("Cliente" AS TEXT)) AS cli,
          TRIM(CAST("Predio_Viv" AS TEXT)) AS pred,
          TRIM(CAST("_Serie" AS TEXT)) AS ser
      FROM "Usuarios"."usuarios_miaa_conmedidor"
  """)
  with engine_pg.connect() as conn_dup:
    df_all = pd.read_sql(query_rows, con=conn_dup)

  invalidos = {"", "none", "nan", "null", "0"}

  def limpiar_col(s):
    return s.fillna("").astype(str).str.strip()

  df_all["cli_c"] = limpiar_col(df_all["cli"])
  df_all["pred_c"] = limpiar_col(df_all["pred"])
  df_all["ser_c"] = limpiar_col(df_all["ser"])

  col_map = {"_Serie": "ser_c", "Predio_Viv": "pred_c", "Cliente": "cli_c"}
  target_c = col_map[columna]

  df_val = df_all[~df_all[target_c].str.lower().isin(invalidos)].copy()
  if df_val.empty:
    return pd.DataFrame()

  conteos = df_val[target_c].value_counts()
  dup_keys = set(conteos[conteos > 1].index)
  if not dup_keys:
    return pd.DataFrame()

  df_dup_only = df_val[df_val[target_c].isin(dup_keys)].copy()

  def distintos_limpios(series_vals):
    vals = sorted(set(v for v in series_vals if v.lower() not in invalidos))
    return len(vals), ", ".join(vals) if vals else "—"

  registros_resumen = []
  for key_val, grp in df_dup_only.groupby(target_c):
    veces = len(grp)
    n_cli, txt_cli = distintos_limpios(grp["cli_c"])
    n_pred, txt_pred = distintos_limpios(grp["pred_c"])
    n_ser, txt_ser = distintos_limpios(grp["ser_c"])

    if columna == "Cliente":
      detalle = (
          f"Repetido {veces} veces: {n_pred} predio(s) distinto(s)"
          f" ({txt_pred}) y {n_ser} serie(s) distinta(s) ({txt_ser})."
      )
    elif columna == "Predio_Viv":
      detalle = (
          f"Repetido {veces} veces: {n_cli} cliente(s) distinto(s)"
          f" ({txt_cli}) y {n_ser} serie(s) distinta(s) ({txt_ser})."
      )
    else:
      detalle = (
          f"Serie repetida {veces} veces (NO debe repetirse): {n_cli}"
          f" cliente(s) ({txt_cli}) y {n_pred} predio(s) ({txt_pred})."
      )

    registros_resumen.append({
        columna: key_val,
        "total_duplicados": veces,
        "clientes_distintos": n_cli,
        "predios_distintos": n_pred,
        "series_distintas": n_ser,
        "clientes": txt_cli,
        "predios": txt_pred,
        "series": txt_ser,
        "detalle": detalle,
    })

  df_res = pd.DataFrame(registros_resumen)
  return df_res.sort_values(
      by=["total_duplicados", columna], ascending=[False, True]
  ).reset_index(drop=True)


def eliminar_filas_por_ctid(engine_pg, ctids_lista):
  """Elimina únicamente las filas exactas indicadas por su ctid en usuarios_miaa_conmedidor."""
  if not ctids_lista:
    return 0
  placeholders = ", ".join([f":ct_{i}" for i in range(len(ctids_lista))])
  params = {f"ct_{i}": str(c).strip() for i, c in enumerate(ctids_lista)}
  query_delete = text(f"""
      DELETE FROM "Usuarios"."usuarios_miaa_conmedidor"
      WHERE ctid::text IN ({placeholders});
  """)
  with engine_pg.connect() as conn_del:
    res_del = conn_del.execute(query_delete, params)
    conn_del.commit()
    return res_del.rowcount if hasattr(res_del, "rowcount") else 0


def eliminar_duplicados_columna(
    engine_pg, columna, conservar="primero", valores_especificos=None
):
  """Elimina filas duplicadas en usuarios_miaa_conmedidor para una columna dada."""
  keep_mode = "MIN(ctid)" if conservar == "primero" else "MAX(ctid)"
  if valores_especificos:
    placeholders = ", ".join(
        [f":v_{i}" for i in range(len(valores_especificos))]
    )
    params = {f"v_{i}": str(v) for i, v in enumerate(valores_especificos)}
    query_delete = text(f"""
        DELETE FROM "Usuarios"."usuarios_miaa_conmedidor"
        WHERE TRIM(CAST("{columna}" AS TEXT)) IN ({placeholders})
          AND ctid NOT IN (
              SELECT {keep_mode}
              FROM "Usuarios"."usuarios_miaa_conmedidor"
              WHERE TRIM(CAST("{columna}" AS TEXT)) IN ({placeholders})
              GROUP BY TRIM(CAST("{columna}" AS TEXT))
          );
    """)
  else:
    params = {}
    query_delete = text(f"""
        DELETE FROM "Usuarios"."usuarios_miaa_conmedidor"
        WHERE ctid NOT IN (
            SELECT {keep_mode}
            FROM "Usuarios"."usuarios_miaa_conmedidor"
            WHERE "{columna}" IS NOT NULL 
              AND TRIM(CAST("{columna}" AS TEXT)) NOT IN ('', 'none', 'nan', 'null', '0')
            GROUP BY "{columna}"
        )
        AND "{columna}" IS NOT NULL
        AND TRIM(CAST("{columna}" AS TEXT)) NOT IN ('', 'none', 'nan', 'null', '0');
    """)

  with engine_pg.connect() as conn_del:
    res_del = conn_del.execute(query_delete, params)
    conn_del.commit()
    return res_del.rowcount if hasattr(res_del, "rowcount") else 0


@st.cache_data(ttl=600)
def obtener_total_registros():
  try:
    engine_pg = obtener_motor_postgres()
    with engine_pg.connect() as conn:
      result = conn.execute(
          text('SELECT COUNT(*) FROM "Usuarios"."usuarios_miaa_conmedidor"')
      )
      return result.scalar()
  except Exception as e:
    agregar_log(f"⚠️ [AVISO DB] No se pudo obtener el conteo de registros: {e}")
    return 0


@st.cache_data(ttl=60)
def obtener_total_etapa_1():
  try:
    engine_pg = obtener_motor_postgres()
    with engine_pg.connect() as conn:
      result = conn.execute(
          text(
              'SELECT COUNT(*) FROM "Usuarios"."usuarios_miaa_conmedidor"'
              " WHERE etapa = '1'"
          )
      )
      return result.scalar() or 0
  except Exception as e:
    agregar_log(f"⚠️ [AVISO DB] No se pudo obtener el conteo de etapa 1: {e}")
    return 0


@st.cache_data(ttl=60)
def obtener_total_etapa_2():
  try:
    engine_pg = obtener_motor_postgres()
    with engine_pg.connect() as conn:
      result = conn.execute(
          text(
              'SELECT COUNT(*) FROM "Usuarios"."usuarios_miaa_conmedidor"'
              " WHERE etapa = '2'"
          )
      )
      return result.scalar() or 0
  except Exception as e:
    agregar_log(f"⚠️ [AVISO DB] No se pudo obtener el conteo de etapa 2: {e}")
    return 0


@st.cache_data(ttl=60)
def cargar_pagina_usuarios_db(limit=50, offset=0):
  try:
    engine_pg = obtener_motor_postgres()
    cols_sql = construir_select_geom_wkt(
        engine_pg, "Usuarios", "usuarios_miaa_conmedidor", alias="u"
    )
    query = text(
        f'SELECT {cols_sql} FROM "Usuarios"."usuarios_miaa_conmedidor" AS u'
        " LIMIT :lim OFFSET :off"
    )
    return pd.read_sql(
        query, con=engine_pg, params={"lim": limit, "off": offset}
    )
  except Exception as e:
    agregar_log(f"❌ [ERROR DB] Error al cargar página de PostgreSQL: {e}")
    return pd.DataFrame()


@st.cache_data(ttl=60)
def cargar_pagina_medidores_inteligentes(limit=50, offset=0):
  try:
    engine_pg = obtener_motor_postgres()
    cols_sql = construir_select_geom_wkt(
        engine_pg, "Medidores", "medidores_inteligentes", alias="m"
    )
    query = text(
        f'SELECT {cols_sql} FROM "Medidores"."medidores_inteligentes" AS m'
        " LIMIT :lim OFFSET :off"
    )
    return pd.read_sql(
        query, con=engine_pg, params={"lim": limit, "off": offset}
    )
  except Exception as e:
    agregar_log(
        "❌ [ERROR DB] Error al cargar página de medidores_inteligentes:"
        f" {e}"
    )
    return pd.DataFrame()


@st.cache_data(ttl=300)
def cargar_datos_api():
  """Conecta con la API de MIAA con reintentos inteligentes (Backoff exponencial) para mitigar errores 503."""
  usuario = st.secrets["api"]["usuario"]
  password = st.secrets["api"]["password"]
  url_login = BASE_URL + URL_LOGIN_CORRECTA

  token = None
  max_intentos = 5
  data = None

  for intento in range(1, max_intentos + 1):
    try:
      res_login = requests.post(
          url_login,
          json={"username": usuario, "password": password},
          headers={"Content-Type": "application/json"},
          timeout=20,
      )
      if res_login.status_code == 200:
        data_login = res_login.json()
        token = data_login.get("token") or data_login.get("access_token")
        if token:
          break
      tiempo_espera = intento * 3
      time.sleep(tiempo_espera)
    except Exception:
      time.sleep(3)

  if not token:
    agregar_log(
        "⚠️ [AVISO API] No se pudo autenticar en la API tras varios"
        " intentos. Operando con base local."
    )
    return pd.DataFrame()

  for intento in range(1, max_intentos + 1):
    try:
      res_inst = requests.get(
          URL_INSTALACIONES,
          headers={
              "Content-Type": "application/json",
              "Authorization": f"Bearer {token}",
          },
          timeout=60,
      )

      if res_inst.status_code == 503:
        tiempo_espera = intento * 5
        agregar_log(
            f"⚠️ [AVISO API] Intento {intento}/{max_intentos}: Servidor ocupado"
            f" (HTTP 503). Reintentando en {tiempo_espera}s..."
        )
        time.sleep(tiempo_espera)
        continue

      if res_inst.status_code != 200:
        agregar_log(
            f"⚠️ [AVISO API] Error HTTP {res_inst.status_code} al consultar"
            f" instalaciones."
        )
        return pd.DataFrame()

      data = res_inst.json()
      break

    except requests.exceptions.RequestException as e:
      agregar_log(
          f"⚠️ [AVISO API] Error de red en intento {intento}/{max_intentos}: {e}"
      )
      time.sleep(5)

  if data is None:
    return pd.DataFrame()

  df = pd.DataFrame()
  if isinstance(data, list):
    df = pd.DataFrame(data)
  elif isinstance(data, dict):
    for key in ["data", "result", "items", "instalaciones"]:
      if key in data and isinstance(data[key], list):
        df = pd.DataFrame(data[key])
        break
    if df.empty:
      df = pd.DataFrame([data])

  if not df.empty:
    if "numeroCliente" in df.columns:
      df["Cliente"] = df["numeroCliente"]
    elif "numero_cliente" in df.columns:
      df["Cliente"] = df["numero_cliente"]
    elif "numCliente" in df.columns:
      df["Cliente"] = df["numCliente"]

    col_api_predio = next(
        (
            c
            for c in ["predio", "predioViv", "predio_viv", "numeroPredio"]
            if c in df.columns
        ),
        None,
    )
    col_api_unidad = next(
        (c for c in ["unidad", "unidadViv", "unidad_viv"] if c in df.columns),
        None,
    )

    def construir_predio_viv(row):
      if not col_api_predio:
        return ""
      p = row[col_api_predio]
      if pd.isna(p) or str(p).strip().lower() in ["none", "nan", ""]:
        return ""

      p_str = str(p).strip()
      u = (
          row[col_api_unidad]
          if col_api_unidad and pd.notna(row[col_api_unidad])
          else 0
      )
      u_str = str(u).strip()

      if u_str.lower() in ["none", "nan", ""]:
        u_str = "0"

      return f"{p_str}-{u_str}"

    df["Predio_Viv"] = df.apply(construir_predio_viv, axis=1)

    mapa_fotos_api = {
        "fotomedidoranterior": "fotoMedidorAnterior",
        "fotofachada": "fotoFachada",
        "fotomedidoractual": "fotoMedidorActual",
        "fotocolumpioregistro": "fotocolumpioregistro",
        "fotomedidoridvisible": "fotomedidoridvisible",
    }

    for col_actual in df.columns:
      col_lower = col_actual.lower()
      if col_lower in mapa_fotos_api:
        nombre_correcto = mapa_fotos_api[col_lower]
        if col_actual != nombre_correcto:
          df[nombre_correcto] = df[col_actual]

    for col_foto_req in [
        "fotoMedidorAnterior",
        "fotoFachada",
        "fotoMedidorActual",
        "fotocolumpioregistro",
        "fotomedidoridvisible",
    ]:
      if col_foto_req not in df.columns:
        df[col_foto_req] = None

    columnas_a_quitar = [
        "predio",
        "predioViv",
        "predio_viv",
        "numeroPredio",
        "unidad",
        "unidadViv",
        "unidad_viv",
        "uuid",
        "numeroCliente",
        "numero_cliente",
        "numCliente",
    ]
    df = df.drop(columns=columnas_a_quitar, errors="ignore")

    cols_prioritarias = [c for c in ["Cliente", "Predio_Viv"] if c in df.columns]
    otras_cols = [c for c in df.columns if c not in cols_prioritarias]
    df = df[cols_prioritarias + otras_cols]

  return df


# ==========================================
# 4. FUNCIÓN DE CRUCE ULTRA RÁPIDO (STAGING + SQL)
# ==========================================
def ejecutar_sincronizacion_automatica(
    barra_progreso_placeholder=None,
    texto_estado_placeholder=None,
    consola_placeholder=None,
):
  def actualizar_progreso(valor_pct, mensaje):
    agregar_log(mensaje, consola_placeholder=consola_placeholder)
    if barra_progreso_placeholder is not None:
      barra_progreso_placeholder.progress(
          valor_pct,
          text=f"Progreso de ejecución: {int(valor_pct * 100)}% - {mensaje}",
      )
    if texto_estado_placeholder is not None:
      texto_estado_placeholder.markdown(
          f"🔄 **{mensaje}** ({int(valor_pct * 100)}%)"
      )
    time.sleep(0.05)

  actualizar_progreso(
      0.15,
      "[PASO 1/4] Conectando con API de instalaciones para descargar registros...",
  )
  df_filtrado = cargar_datos_api()

  if df_filtrado.empty:
    actualizar_progreso(
        1.0,
        "[AVISO] La API devolvió HTTP 503 o está vacía. El sistema opera"
        " con PostgreSQL.",
    )
    return False

  total_descargados = len(df_filtrado)
  actualizar_progreso(
      0.35,
      f"[PASO 2/4] API OK. {total_descargados:,} registros descargados."
      " Preparando tabla temporal en PostgreSQL...",
  )

  try:
    engine_pg = obtener_motor_postgres()

    df_staging = df_filtrado.copy()
    if "Predio_Viv" not in df_staging.columns:
      actualizar_progreso(
          1.0, "[ERROR] La columna Predio_Viv no existe en los datos de la API."
      )
      return False

    df_staging["Predio_Viv_clean"] = (
        df_staging["Predio_Viv"].astype(str).str.strip()
    )

    actualizar_progreso(
        0.55,
        "[PASO 3/4] Cargando datos de la API a la tabla temporal (Staging)"
        " en PostgreSQL...",
    )

    df_staging.to_sql(
        "_staging_api_instalaciones",
        con=engine_pg,
        schema="Usuarios",
        if_exists="replace",
        index=False,
        chunksize=5000,
    )

    actualizar_progreso(
        0.75,
        "[PASO 4/4] Ejecutando actualización masiva (UPDATE FROM JOIN) en"
        " PostgreSQL...",
    )

    query_update_masivo = text("""
            UPDATE "Usuarios"."usuarios_miaa_conmedidor" AS u
            SET 
                "_Serie" = COALESCE(s.serie, u."_Serie"),
                "_Colonia" = COALESCE(s.colonia, u."_Colonia"),
                "_Domicilio" = COALESCE(s.domicilio, u."_Domicilio"),
                "_Instalador" = COALESCE(s."usuarioNombre", u."_Instalador"),
                "_Tipo_instalador" = CASE 
                    WHEN TRIM(CAST(s."usuarioExterno" AS TEXT)) IN ('true', 'True', '1', 'YES', 'yes', 'S', 's', 'TRUE') THEN 'Externo'
                    ELSE 'MIAA'
                END,
                "_Lectura_actual" = CASE 
                    WHEN s."lecturaActual" IS NOT NULL AND TRIM(CAST(s."lecturaActual" AS TEXT)) NOT IN ('', 'none', 'nan', 'null') 
                    THEN CAST(s."lecturaActual" AS DOUBLE PRECISION)
                    ELSE u."_Lectura_actual"
                END,
                "_Fecha_registro" = CASE 
                    WHEN s."fechaRegistro" IS NOT NULL AND TRIM(CAST(s."fechaRegistro" AS TEXT)) NOT IN ('', 'none', 'nan', 'null') 
                    THEN CAST(s."fechaRegistro" AS TIMESTAMP WITH TIME ZONE)
                    ELSE u."_Fecha_registro"
                END,
                "_Fecha_instalacion" = CASE 
                    WHEN s."fechaInstalacion" IS NOT NULL AND TRIM(CAST(s."fechaInstalacion" AS TEXT)) NOT IN ('', 'none', 'nan', 'null') 
                    THEN CAST(s."fechaInstalacion" AS TIMESTAMP WITH TIME ZONE)
                    ELSE u."_Fecha_instalacion"
                END,
                "_Ultima_actualizacion" = :tiempo_actual,
                "fotoMedidorAnterior" = COALESCE(s."fotoMedidorAnterior", u."fotoMedidorAnterior"),
                "fotoFachada" = COALESCE(s."fotoFachada", u."fotoFachada"),
                "fotoMedidorActual" = COALESCE(s."fotoMedidorActual", u."fotoMedidorActual"),
                "fotocolumpioregistro" = COALESCE(s."fotocolumpioregistro", u."fotocolumpioregistro"),
                "fotomedidoridvisible" = COALESCE(s."fotomedidoridvisible", u."fotomedidoridvisible"),
                etapa = '2'
            FROM "Usuarios"."_staging_api_instalaciones" AS s
            WHERE TRIM(CAST(u."Predio_Viv" AS TEXT)) = s."Predio_Viv_clean"
              AND s."Predio_Viv_clean" NOT IN ('none', 'nan', '', 'nat', '0', 'null', 'None', 'NaN');
        """)

    with engine_pg.connect() as conn:
      result_up = conn.execute(
          query_update_masivo,
          {"tiempo_actual": datetime.now(ZONA_MEXICO)},
      )
      conn.commit()
      filas_actualizadas = (
          result_up.rowcount if hasattr(result_up, "rowcount") else 0
      )

      conn.execute(
          text('DROP TABLE IF EXISTS "Usuarios"."_staging_api_instalaciones"')
      )
      conn.commit()

    actualizar_progreso(
        1.0,
        f"🎉 [CICLO EXITOSO] Sincronización completada en segundos. Registros"
        f" cruzados y actualizados en DB: {filas_actualizadas:,}.",
    )
    return True

  except Exception as ex:
    actualizar_progreso(
        1.0, f"[ERROR CRÍTICO] Falló la sincronización en base de datos: {ex}"
    )
    return False


# ==========================================
# 5. TEMPORIZADOR Y RELOJ (HORA MÉXICO)
# ==========================================
def calcular_siguiente_tiempo_reloj(minutos_intervalo):
  ahora = datetime.now(ZONA_MEXICO)
  minuto_actual = ahora.minute
  segundo_actual = ahora.second

  residuo = minuto_actual % minutos_intervalo
  minutos_faltantes = (
      minutos_intervalo - residuo
      if residuo != 0
      else (0 if segundo_actual == 0 else minutos_intervalo)
  )

  if minutos_faltantes == 0 and segundo_actual > 0:
    minutos_faltantes = minutos_intervalo

  siguiente_tiempo = (
      ahora.replace(second=0, microsecond=0)
      + timedelta(minutes=minutos_faltantes)
  )
  total_segundos_hasta_siguiente = (
      siguiente_tiempo - ahora
  ).total_seconds()

  return siguiente_tiempo, int(total_segundos_hasta_siguiente)


if "is_running" not in st.session_state:
  st.session_state.is_running = False
if "next_run_time" not in st.session_state:
  st.session_state.next_run_time = None
if "intervalo_minutos_sel" not in st.session_state:
  st.session_state.intervalo_minutos_sel = 5

# ==========================================
# 6. CARGA DE DATOS PARA INDICADORES Y VISTAS
# ==========================================
total_registros_db = obtener_total_registros()
total_etapa_1_db = obtener_total_etapa_1()
total_etapa_2_db = obtener_total_etapa_2()
df_filtrado = cargar_datos_api()

total_serie_api = 0
if not df_filtrado.empty:
  if "serie" in df_filtrado.columns:
    ts = df_filtrado["serie"].dropna().astype(str).str.strip()
    total_serie_api = ts[
        ~ts.str.lower().isin(["", "none", "nan", "null"])
    ].count()

total_serie_pg_lleno = 0
try:
  engine_pg = obtener_motor_postgres()
  with engine_pg.connect() as conn:
    res_serie_pg = conn.execute(
        text("""
            SELECT COUNT(*) FROM "Usuarios"."usuarios_miaa_conmedidor" 
            WHERE "_Serie" IS NOT NULL 
              AND TRIM(CAST("_Serie" AS TEXT)) != '' 
              AND LOWER(TRIM(CAST("_Serie" AS TEXT))) NOT IN ('none', 'nan', 'null')
        """)
    )
    total_serie_pg_lleno = res_serie_pg.scalar()
except Exception:
  total_serie_pg_lleno = 0

# ==========================================
# 7. BARRA LATERAL IZQUIERDA (SIDEBAR - NUNCA SE OCULTA)
# ==========================================
with st.sidebar:
  st.image(
      "https://raw.githubusercontent.com/Miaa-Aguascalientes/Logos/38504978c8f77a4dac38ad476f74dbdee6af2cad/LogoMIAA.svg",
      use_container_width=True,
  )
  st.markdown("### 🚰 Panel de Control MIAA")
  st.markdown("---")
  st.markdown("#### ⚙ Configuración")

  opciones_intervalo = {
      "Cada 1 minuto": 1,
      "Cada 5 minutos": 5,
      "Cada 10 minutos": 10,
      "Cada 15 minutos": 15,
      "Cada 30 minutos": 30,
      "Cada hora": 60,
  }
  intervalo_sel = st.selectbox(
      "Intervalo de sincronización", list(opciones_intervalo.keys())
  )
  minutos_seleccionados = opciones_intervalo[intervalo_sel]

  col_s1, col_s2 = st.columns(2)
  with col_s1:
    btn_iniciar = st.button("INICIAR", type="primary", use_container_width=True)
  with col_s2:
    btn_parar = st.button("PARAR", type="secondary", use_container_width=True)

  if btn_iniciar:
    st.session_state.is_running = True
    st.session_state.intervalo_minutos_sel = minutos_seleccionados
    sig_tiempo, _ = calcular_siguiente_tiempo_reloj(minutos_seleccionados)
    st.session_state.next_run_time = sig_tiempo
    agregar_log(
        f"▶ Temporizador activado. Próxima ejecución sincronizada al reloj a"
        f" las {sig_tiempo.strftime('%H:%M:%S')}."
    )
    st.success(
        f"¡Temporizador iniciado! Siguiente ejecución a las"
        f" {sig_tiempo.strftime('%H:%M:%S')}."
    )
    st.rerun()

  if btn_parar:
    st.session_state.is_running = False
    st.session_state.next_run_time = None
    agregar_log("⏹ Temporizador detenido manualmente por el usuario.")
    st.warning("Temporizador detenido.")
    st.rerun()

# ==========================================
# 8. INTERFAZ PRINCIPAL Y BARRAS DE PROGRESO
# ==========================================
st.markdown(
    """
    <div style="text-align: center; margin-top: -20px; margin-bottom: 10px;">
        <h2 style="color: #f8fafc; font-weight: 700;">MIAA - Sistema de Registros e Instalaciones</h2>
    </div>
    """,
    unsafe_allow_html=True,
)

col_ind1, col_ind2, col_ind3, col_ind4 = st.columns(4)

with col_ind1:
  st.markdown(
      f"""
        <div class="metric-card">
            <div style="font-size: 28px; margin-right: 15px;">🎯</div>
            <div class="metric-content">
                <div class="metric-title">REGISTROS API CON SERIE</div>
                <div class="metric-value">{total_serie_api:,}</div>
            </div>
        </div>
    """,
      unsafe_allow_html=True,
  )

with col_ind2:
  st.markdown(
      f"""
        <div class="metric-card">
            <div style="font-size: 28px; margin-right: 15px;">✅</div>
            <div class="metric-content">
                <div class="metric-title">POSTGRESQL (_SERIE LLENO)</div>
                <div class="metric-value">{total_serie_pg_lleno:,}</div>
            </div>
        </div>
    """,
      unsafe_allow_html=True,
  )

with col_ind3:
  st.markdown(
      f"""
        <div class="metric-card">
            <div style="font-size: 28px; margin-right: 15px;">🔢</div>
            <div class="metric-content">
                <div class="metric-title">MEDIDORES ETAPA 1 / 2</div>
                <div class="metric-value" style="font-size: 16px; margin-top: 2px;">1: {total_etapa_1_db:,} | 2: {total_etapa_2_db:,}</div>
            </div>
        </div>
    """,
      unsafe_allow_html=True,
  )

with col_ind4:
  porcentaje_cobertura = (
      min(100.0, (total_serie_pg_lleno / total_serie_api) * 100)
      if total_serie_api > 0
      else 0.0
  )
  st.markdown(
      f"""
        <div class="metric-card">
            <div style="font-size: 28px; margin-right: 15px;">📊</div>
            <div class="metric-content">
                <div class="metric-title">SINCRONIZACIÓN</div>
                <div class="metric-value">{porcentaje_cobertura:.1f}%</div>
            </div>
        </div>
    """,
      unsafe_allow_html=True,
  )

st.markdown(
    "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
)

st.markdown("#### 🔄 Estado y Progreso del Sistema")
estado_ejecucion_placeholder = st.empty()
barra_progreso_placeholder = st.empty()

col_consola, col_limpieza = st.columns([1, 1], gap="medium")

with col_consola:
  st.markdown("#### 🖥️ Consola de Registros del Sistema")
  consola_placeholder = st.empty()
  logs_html = "<br>".join(st.session_state.logs)
  consola_placeholder.markdown(
      f'<div class="terminal-box">{logs_html}</div>', unsafe_allow_html=True
  )

if st.session_state.is_running and st.session_state.next_run_time:
  ahora = datetime.now(ZONA_MEXICO)
  if ahora >= st.session_state.next_run_time:
    ejecutar_sincronizacion_automatica(
        barra_progreso_placeholder,
        estado_ejecucion_placeholder,
        consola_placeholder,
    )
    sig_tiempo, _ = calcular_siguiente_tiempo_reloj(
        st.session_state.intervalo_minutos_sel
    )
    st.session_state.next_run_time = sig_tiempo
    st.rerun()
  else:
    segundos_totales_intervalo = st.session_state.intervalo_minutos_sel * 60
    segundos_restantes = max(
        0,
        int(
            (
                st.session_state.next_run_time
                - datetime.now(ZONA_MEXICO)
            ).total_seconds()
        ),
    )

    progreso_espera = max(
        0.0,
        min(
            1.0,
            1.0 - (segundos_restantes / float(segundos_totales_intervalo)),
        ),
    )

    mins_r = segundos_restantes // 60
    secs_r = segundos_restantes % 60
    tiempo_formateado = f"{mins_r:02d}:{secs_r:02d}"

    estado_ejecucion_placeholder.markdown(
        f"⏳ **Temporizador activo.** Próxima ejecución automática a las"
        f" **{st.session_state.next_run_time.strftime('%H:%M:%S')}** (Faltan"
        f" **{tiempo_formateado}**)"
    )
    barra_progreso_placeholder.progress(
        progreso_espera,
        text=(
            f"Tiempo en espera para ejecución: {int(progreso_espera * 100)}%"
            f" completado — Restan {tiempo_formateado}"
        ),
    )

    time.sleep(1)
    st.rerun()
else:
  estado_ejecucion_placeholder.markdown(
      "⏸️ **Temporizador inactivo.** Presiona **INICIAR** en la barra lateral."
  )
  barra_progreso_placeholder.progress(
      0, text="Listo para iniciar temporizador..."
  )

st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

with col_limpieza:
  st.markdown("#### &nbsp;")
  with st.container(border=True):
    st.markdown(
        """
            <h4 style="margin-top: 0; color: #f8fafc; font-size: 18px; display: flex; align-items: center;">
                🧹 <span style="margin-left: 8px;">Limpieza Masiva de Campos (Sin eliminar registros)</span>
            </h4>
            <p style="font-size: 13px; color: #94a3b8; margin-bottom: 15px;">
                Selecciona las columnas cuyos datos deseas <b>vaciar por completo en toda la tabla</b> a la vez. Las filas se mantendrán intactas.
            </p>
          """,
        unsafe_allow_html=True,
    )

    campos_disponibles = [
        "_Serie",
        "_Colonia",
        "_Domicilio",
        "_Instalador",
        "_Tipo_instalador",
        "_Lectura_actual",
        "_Fecha_registro",
        "_Fecha_instalacion",
        "_Ultima_actualizacion",
        "etapa",
        "fotoMedidorAnterior",
        "fotoFachada",
        "fotoMedidorActual",
        "fotocolumpioregistro",
        "fotomedidoridvisible",
    ]

    campos_a_limpiar_masivo = []
    cols_check = st.columns(2)
    for i, campo in enumerate(campos_disponibles):
      with cols_check[i % 2]:
        if st.checkbox(f"Vaciar {campo}", key=f"chk_masivo_{campo}"):
          campos_a_limpiar_masivo.append(campo)

    confirmar_masivo = st.checkbox(
        "⚠️ Confirmo que quiero vaciar masivamente estos campos en TODA la tabla",
        key="chk_confirmar_masivo",
    )

    if st.button(
        "Ejecutar Limpieza Masiva",
        type="primary",
        key="btn_ejecutar_masivo",
        use_container_width=True,
    ):
      if not campos_a_limpiar_masivo:
        st.error("Por favor, selecciona al menos un campo para limpiar.")
      elif not confirmar_masivo:
        st.error(
            "Debes marcar la casilla de confirmación para ejecutar esta acción"
            " masiva."
        )
      else:
        try:
          engine_pg = obtener_motor_postgres()
          set_clausulas = [
              f'"{campo}" = NULL' for campo in campos_a_limpiar_masivo
          ]
          set_sql = ", ".join(set_clausulas)
          query_update_masivo = text(
              f'UPDATE "Usuarios"."usuarios_miaa_conmedidor" SET {set_sql}'
          )

          with engine_pg.connect() as conn_up:
            conn_up.execute(query_update_masivo)
            conn_up.commit()

          agregar_log(
              f"🧹 Limpieza masiva ejecutada. Campos vaciados en toda la tabla:"
              f" {campos_a_limpiar_masivo}",
              consola_placeholder=consola_placeholder,
          )
          st.success(
              "¡Los campos seleccionados fueron vaciados en todos los"
              " registros!"
          )
          st.rerun()
        except Exception as e:
          st.error(f"Error al ejecutar la limpieza masiva: {e}")

st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

# ==========================================
# 9. PESTAÑAS DE LA APLICACIÓN
# ==========================================
tab1, tab2, tab3, tab4 = st.tabs([
    "🚰 Panel Principal y Gestión",
    "📋 Tablas de Datos (PostgreSQL y API)",
    "🛠️ Gestión Medidores Inteligentes",
    "🔎 Auditoría Medidores vs Usuarios",
])

with tab1:
  st.markdown(
      "<p style='font-size:16px; font-weight:bold; margin-bottom:10px;'>Gestión"
      ' de Tabla PostgreSQL: usuarios_miaa_conmedidor</p>',
      unsafe_allow_html=True,
  )
  if total_registros_db > 0:
    c_m1, c_m2, c_m3 = st.columns(3)
    with c_m1:
      st.markdown(
          """
                <div class="metric-card">
                    <div class="metric-content">
                        <div class="metric-title">Total Registros (PG)</div>
                        <div class="metric-value">{:,}</div>
                    </div>
                </div>
            """.format(total_registros_db),
          unsafe_allow_html=True,
      )
    with c_m2:
      st.markdown(
          """
                <div class="metric-card">
                    <div class="metric-content">
                        <div class="metric-title">Estado de Carga</div>
                        <div class="metric-value" style="font-size: 15px; margin-top: 5px;">Consola en Vivo (Staging SQL)</div>
                    </div>
                </div>
            """,
          unsafe_allow_html=True,
      )
    with c_m3:
      st.markdown(
          """
                <div class="metric-card">
                    <div class="metric-content">
                        <div class="metric-title">Rendimiento</div>
                        <div class="metric-value" style="font-size: 15px; margin-top: 5px;">Ultra Rápido (Servidor DB)</div>
                    </div>
                </div>
            """,
          unsafe_allow_html=True,
      )
  else:
    st.warning("No se encontraron registros en la tabla.")

  st.markdown(
      "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
  )

  # ==========================================
  # SECCIÓN NUEVA: AUDITORÍA DE DISCREPANCIA (SERIE LLENA VS ETAPA 2)
  # ==========================================
  with st.container(border=True):
    st.markdown(
        "#### 🔍 Auditoría de Discrepancia: Serie Llena vs Etapa 2 (Los 2"
        " Registros)"
    )
    st.markdown(
        "Detecta aquellos registros en PostgreSQL que **tienen número de serie"
        " (`_Serie` lleno)** pero cuyo campo **etapa NO es '2'** (o está en"
        " blanco/etapa 1), explicando exactamente la discrepancia numérica."
    )

    col_disc1, col_disc2 = st.columns(2)
    with col_disc1:
      btn_analizar_disc = st.button(
          "Ver los Registros con Discrepancia",
          key="btn_ver_discrepancia_serie_etapa",
          use_container_width=True,
      )
    with col_disc2:
      btn_sinc_disc = st.button(
          "Corregir y Marcar Etapa = '2' a estos registros",
          type="primary",
          key="btn_corregir_discrepancia",
          use_container_width=True,
      )

    if btn_analizar_disc:
      try:
        engine_pg = obtener_motor_postgres()
        cols_disc = construir_select_geom_wkt(
            engine_pg, "Usuarios", "usuarios_miaa_conmedidor", alias="u"
        )
        query_disc = text(f"""
                    SELECT {cols_disc}
                    FROM "Usuarios"."usuarios_miaa_conmedidor" AS u
                    WHERE u."_Serie" IS NOT NULL 
                      AND TRIM(CAST(u."_Serie" AS TEXT)) != '' 
                      AND LOWER(TRIM(CAST(u."_Serie" AS TEXT))) NOT IN ('none', 'nan', 'null')
                      AND (u.etapa IS NULL OR TRIM(CAST(u.etapa AS TEXT)) != '2');
                """)
        with engine_pg.connect() as conn_disc:
          df_discrepancias = pd.read_sql(query_disc, con=conn_disc)

        if df_discrepancias.empty:
          st.success(
              "¡No hay discrepancias! Todos los medidores con serie tienen"
              " exactamente etapa 2."
          )
        else:
          st.warning(
              f"Se encontraron **{len(df_discrepancias):,}** registros con"
              " serie llena que no tienen etapa 2:"
          )
          st.dataframe(df_discrepancias, use_container_width=True, height=300)
      except Exception as e:
        st.error(f"Error al analizar la discrepancia: {e}")

    if btn_sinc_disc:
      try:
        engine_pg = obtener_motor_postgres()
        query_fix = text("""
                    UPDATE "Usuarios"."usuarios_miaa_conmedidor"
                    SET etapa = '2'
                    WHERE "_Serie" IS NOT NULL 
                      AND TRIM(CAST("_Serie" AS TEXT)) != '' 
                      AND LOWER(TRIM(CAST("_Serie" AS TEXT))) NOT IN ('none', 'nan', 'null')
                      AND (etapa IS NULL OR TRIM(CAST(etapa AS TEXT)) != '2');
                """)
        with engine_pg.connect() as conn_fix:
          res_fix = conn_fix.execute(query_fix)
          conn_fix.commit()
          filas_corregidas = (
              res_fix.rowcount if hasattr(res_fix, "rowcount") else 0
          )

        agregar_log(
            f"🛠 [CORRECCIÓN DISCREPANCIA] Se actualizaron {filas_corregidas}"
            " registros para establecer etapa = '2'.",
            consola_placeholder=consola_placeholder,
        )
        st.success(
            f"¡Se han actualizado correctamente **{filas_corregidas}**"
            " registros al etapa '2'!"
        )
        st.rerun()
      except Exception as e:
        st.error(f"Error al corregir la discrepancia: {e}")

  st.markdown(
      "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
  )

  # ==========================================
  # SECCIÓN: AUDITORÍA DE MEDIDORES DE LA API NO CRUZADOS
  # ==========================================
  with st.container(border=True):
    st.markdown("#### 🔍 Diagnóstico de Medidores de la API No Cruzados")
    st.markdown(
        "Analiza los registros obtenidos desde la API de instalaciones y detecta"
        " aquellos medidores que **no pudieron ser cruzados ni insertados** en"
        " la tabla `usuarios_miaa_conmedidor`, indicando la razón exacta."
    )

    if st.button(
        "Ejecutar Auditoría de Medidores API No Cruzados",
        key="btn_auditar_api_no_cruzados",
        use_container_width=True,
    ):
      if df_filtrado.empty:
        st.warning("No hay datos cargados desde la API en este momento.")
      else:
        try:
          engine_pg = obtener_motor_postgres()

          with engine_pg.connect() as conn_pg:
            df_pg_predios = pd.read_sql(
                'SELECT DISTINCT TRIM(CAST("Predio_Viv" AS TEXT)) as predio_pg FROM'
                ' "Usuarios"."usuarios_miaa_conmedidor" WHERE "Predio_Viv" IS'
                " NOT NULL",
                con=conn_pg,
            )
          set_predios_pg = set(
              df_pg_predios["predio_pg"].dropna().astype(str).str.strip()
          )

          df_api_diag = df_filtrado.copy()
          df_api_diag["key_predio"] = (
              df_api_diag["Predio_Viv"].astype(str).str.strip()
              if "Predio_Viv" in df_api_diag.columns
              else ""
          )
          invalidos_diag = {
              "none",
              "nan",
              "",
              "nat",
              "0",
              "null",
              "None",
              "NaN",
          }

          registros_no_cruzados_api = []

          for _, row in df_api_diag.iterrows():
            kp = str(row.get("key_predio", "")).strip()
            motivo = None

            if pd.isna(row.get("Predio_Viv")) or kp == "":
              motivo = "Predio Nulo o Vacío en la API"
            elif kp.lower() in invalidos_diag:
              motivo = f"Predio Inválido o Cero ('{kp}')"
            elif kp not in set_predios_pg:
              motivo = (
                  "El Predio_Viv de la API no existe en la tabla"
                  " usuarios_miaa_conmedidor"
              )

            if motivo:
              row_dict = row.to_dict()
              row_dict["Motivo_No_Cruzado"] = motivo
              registros_no_cruzados_api.append(row_dict)

          if not registros_no_cruzados_api:
            st.success(
                "¡Excelente! Absolutamente todos los medidores y registros de la"
                " API encontraron coincidencia y fueron cruzados"
                " correctamente."
            )
          else:
            df_no_cruzados_api = pd.DataFrame(registros_no_cruzados_api)
            st.warning(
                f"Se detectaron **{len(df_no_cruzados_api):,}** medidores de la"
                " API que NO pudieron cruzarse en la tabla de usuarios."
            )

            st.markdown(
                "##### 📊 Resumen de Motivos por los que no se cruzaron:"
            )
            conteo_motivos_api = df_no_cruzados_api[
                "Motivo_No_Cruzado"
            ].value_counts()
            st.dataframe(conteo_motivos_api, use_container_width=True)

            st.markdown(
                "##### 📋 Listado Detallado de Medidores API No Cruzados:"
            )
            cols_mostrar = [
                c
                for c in df_no_cruzados_api.columns
                if c not in ["key_predio"]
            ]
            st.dataframe(
                df_no_cruzados_api[cols_mostrar],
                use_container_width=True,
                height=350,
            )
        except Exception as e:
          st.error(f"Error al ejecutar la auditoría de la API: {e}")

  # ==========================================
  # SECCIÓN: GESTIÓN Y DETECCIÓN DE DUPLICADOS
  # ==========================================
  if "dup_resultado_data" not in st.session_state:
    st.session_state.dup_resultado_data = None

  with st.container(border=True):
    st.markdown("#### 👥 Detección y Gestión de Registros Duplicados")
    st.markdown(
        "Detecta registros duplicados en `usuarios_miaa_conmedidor` por"
        " **`_Serie`**, **`Predio_Viv`** o **`Cliente`**, mostrando cuántos"
        " predios, clientes o series distintos tiene cada caso. Recuerda que en"
        " **`_Serie`** **no debe existir ningún número de serie repetido**."
    )

    col_dup1, col_dup2 = st.columns(2)
    with col_dup1:
      columna_duplicidad = st.selectbox(
          "Columna para evaluar duplicidad",
          ["_Serie", "Predio_Viv", "Cliente"],
          key="sel_col_duplicados",
      )
    with col_dup2:
      criterio_conservar = st.selectbox(
          "Criterio al eliminar duplicados (para acciones masivas/por grupo)",
          [
              "Mantener el primero (MIN ctid)",
              "Mantener el último (MAX ctid)",
          ],
          key="sel_conservar_duplicados",
      )

    modo_conservar = (
        "primero" if "primero" in criterio_conservar.lower() else "ultimo"
    )

    if st.button(
        "Ejecutar Análisis de Duplicados",
        key="btn_ejecutar_duplicados",
        use_container_width=True,
    ):
      try:
        engine_pg = obtener_motor_postgres()
        df_dup_res = consultar_duplicados_columna(engine_pg, columna_duplicidad)
        df_rows_dup = pd.DataFrame()
        if not df_dup_res.empty:
          lista_valores_dup = df_dup_res[columna_duplicidad].tolist()
          if lista_valores_dup:
            format_strings = ",".join(
                [f":val_{i}" for i in range(len(lista_valores_dup))]
            )
            params = {
                f"val_{i}": val for i, val in enumerate(lista_valores_dup)
            }
            cols_dup_rows = construir_select_geom_wkt(
                engine_pg, "Usuarios", "usuarios_miaa_conmedidor", alias="u"
            )
            query_rows_dup = text(f"""
                SELECT u.ctid::text AS _pg_ctid, {cols_dup_rows}
                FROM "Usuarios"."usuarios_miaa_conmedidor" AS u
                WHERE TRIM(CAST(u."{columna_duplicidad}" AS TEXT)) IN ({format_strings})
                ORDER BY TRIM(CAST(u."{columna_duplicidad}" AS TEXT)), u.ctid;
            """)
            with engine_pg.connect() as conn_drows:
              df_rows_dup = pd.read_sql(
                  query_rows_dup, con=conn_drows, params=params
              )
            if not df_rows_dup.empty:
              df_rows_dup["num_en_grupo"] = (
                  df_rows_dup.groupby(columna_duplicidad).cumcount() + 1
              )
              df_rows_dup["total_en_grupo"] = df_rows_dup.groupby(
                  columna_duplicidad
              )["_pg_ctid"].transform("count")

        st.session_state.dup_resultado_data = {
            "columna": columna_duplicidad,
            "df_resumen": df_dup_res,
            "df_filas": df_rows_dup,
        }
      except Exception as e:
        st.error(f"❌ Error al analizar duplicados: {e}")

    st.markdown("##### ⚡ Acciones Rápidas por Campo (Eliminar Duplicados)")
    col_b_ser, col_b_pred, col_b_cli = st.columns(3)

    with col_b_ser:
      if st.button(
          "🗑️ Eliminar Duplicados de _Serie",
          key="btn_del_dup_serie",
          use_container_width=True,
      ):
        try:
          engine_pg = obtener_motor_postgres()
          eliminados = eliminar_duplicados_columna(
              engine_pg, "_Serie", conservar=modo_conservar
          )
          agregar_log(
              f"🗑️ [DUPLICADOS _SERIE] Eliminados {eliminados:,} registros"
              f" duplicados ({modo_conservar}).",
              consola_placeholder=consola_placeholder,
          )
          st.success(
              f"Se eliminaron **{eliminados:,}** duplicados de **`_Serie`**."
          )
          st.session_state.dup_resultado_data = None
          st.cache_data.clear()
          st.rerun()
        except Exception as e:
          st.error(f"❌ Error al eliminar duplicados de _Serie: {e}")

    with col_b_pred:
      if st.button(
          "🗑️ Eliminar Duplicados de Predio_Viv",
          key="btn_del_dup_predio",
          use_container_width=True,
      ):
        try:
          engine_pg = obtener_motor_postgres()
          eliminados = eliminar_duplicados_columna(
              engine_pg, "Predio_Viv", conservar=modo_conservar
          )
          agregar_log(
              f"🗑️ [DUPLICADOS PREDIO_VIV] Eliminados {eliminados:,} registros"
              f" duplicados ({modo_conservar}).",
              consola_placeholder=consola_placeholder,
          )
          st.success(
              f"Se eliminaron **{eliminados:,}** duplicados de"
              " **`Predio_Viv`**."
          )
          st.session_state.dup_resultado_data = None
          st.cache_data.clear()
          st.rerun()
        except Exception as e:
          st.error(f"❌ Error al eliminar duplicados de Predio_Viv: {e}")

    with col_b_cli:
      if st.button(
          "🗑️ Eliminar Duplicados de Cliente",
          key="btn_del_dup_cliente",
          use_container_width=True,
      ):
        try:
          engine_pg = obtener_motor_postgres()
          eliminados = eliminar_duplicados_columna(
              engine_pg, "Cliente", conservar=modo_conservar
          )
          agregar_log(
              f"🗑️ [DUPLICADOS CLIENTE] Eliminados {eliminados:,} registros"
              f" duplicados ({modo_conservar}).",
              consola_placeholder=consola_placeholder,
          )
          st.success(
              f"Se eliminaron **{eliminados:,}** duplicados de"
              " **`Cliente`**."
          )
          st.session_state.dup_resultado_data = None
          st.cache_data.clear()
          st.rerun()
        except Exception as e:
          st.error(f"❌ Error al eliminar duplicados de Cliente: {e}")

    dup_data = st.session_state.dup_resultado_data
    if dup_data is not None:
      col_analizada = dup_data["columna"]
      df_dup_res = dup_data["df_resumen"]
      df_rows_dup = dup_data["df_filas"]

      if df_dup_res.empty:
        st.success(
            f"✨ ¡No se encontraron registros duplicados evaluando por el"
            f" campo **{col_analizada}**!"
        )
      else:
        total_grupos_dup = len(df_dup_res)
        total_filas_en_grupos = int(df_dup_res["total_duplicados"].sum())
        total_filas_excedentes = total_filas_en_grupos - total_grupos_dup
        st.warning(
            f"⚠️ Se detectaron **{total_grupos_dup:,}** valores duplicados"
            f" que suman **{total_filas_en_grupos:,}** registros totales"
            f" (**{total_filas_excedentes:,}** registros excedentes/repetidos)"
            f" en el campo `{col_analizada}`."
        )

        st.markdown(
            "##### 📋 Detalle de Grupos Duplicados en la Base de Datos:"
        )
        st.dataframe(df_dup_res, use_container_width=True, height=240)

        st.markdown("##### 📝 Lectura Detallada por Registro:")
        for _, r_det in df_dup_res.iterrows():
          st.markdown(
              f"- **`{r_det[col_analizada]}`**: {r_det['detalle']}"
          )

        if not df_rows_dup.empty:
          st.markdown(
              f"##### 🧾 Los {len(df_rows_dup):,} Registros Individuales"
              " Encontrados (Selecciona cuáles eliminar):"
          )

          opciones_filas = []
          mapa_etiqueta_ctid = {}
          for _, r_row in df_rows_dup.iterrows():
            ctid_str = str(r_row.get("_pg_ctid", "")).strip()
            idx_g = int(r_row.get("num_en_grupo", 1))
            tot_g = int(r_row.get("total_en_grupo", 1))
            cli_v = r_row.get("Cliente", "—")
            pred_v = r_row.get("Predio_Viv", "—")
            ser_v = r_row.get("_Serie", "—")
            etapa_v = r_row.get("etapa", "—")
            etiqueta = (
                f"[{idx_g}/{tot_g}] {col_analizada}: {r_row.get(col_analizada)}"
                f" | Cliente: {cli_v} | Predio_Viv: {pred_v} | _Serie:"
                f" {ser_v} | etapa: {etapa_v} | ctid: {ctid_str}"
            )
            opciones_filas.append(etiqueta)
            mapa_etiqueta_ctid[etiqueta] = ctid_str

          filas_a_eliminar = st.multiselect(
              "Selecciona uno o varios registros específicos (por ejemplo, el"
              " 1.º o el 2.º registro duplicado) para eliminar:",
              options=opciones_filas,
              key="ms_filas_individuales_dup",
          )

          if st.button(
              "🗑️ Eliminar Solo los Registros Seleccionados"
              f" ({len(filas_a_eliminar)})",
              type="primary",
              key="btn_del_filas_individuales",
              use_container_width=True,
          ):
            if not filas_a_eliminar:
              st.error(
                  "Selecciona al menos un registro de la lista para eliminarlo."
              )
            else:
              try:
                ctids_sel = [
                    mapa_etiqueta_ctid[etq]
                    for etq in filas_a_eliminar
                    if etq in mapa_etiqueta_ctid
                ]
                engine_pg = obtener_motor_postgres()
                eliminados = eliminar_filas_por_ctid(engine_pg, ctids_sel)
                agregar_log(
                    f"🗑️ [ELIMINACIÓN PUNTUAL] Eliminados {eliminados:,}"
                    f" registro(s) exacto(s) por ctid: {ctids_sel}.",
                    consola_placeholder=consola_placeholder,
                )
                st.success(
                    f"¡Se eliminaron **{eliminados:,}** registro(s)"
                    " seleccionado(s)!"
                )
                st.session_state.dup_resultado_data = None
                st.cache_data.clear()
                st.rerun()
              except Exception as e:
                st.error(
                    f"❌ Error al eliminar los registros seleccionados: {e}"
                )

          st.markdown(
              "##### 🔍 Tabla de Registros Completos (Incluye `num_en_grupo`"
              " y `_pg_ctid`):"
          )
          cols_orden_vis = [
              c
              for c in [
                  "num_en_grupo",
                  "total_en_grupo",
                  "_pg_ctid",
                  "Cliente",
                  "Predio_Viv",
                  "_Serie",
                  "etapa",
              ]
              if c in df_rows_dup.columns
          ]
          resto_cols = [
              c for c in df_rows_dup.columns if c not in cols_orden_vis
          ]
          st.dataframe(
              df_rows_dup[cols_orden_vis + resto_cols],
              use_container_width=True,
              height=350,
          )

        valores_disponibles = [
            str(v).strip()
            for v in df_dup_res[col_analizada].dropna().tolist()
            if str(v).strip() != ""
        ]
        valores_seleccionados = st.multiselect(
            f"O selecciona grupos completos de `{col_analizada}` para aplicar"
            f" el criterio '{criterio_conservar}':",
            options=valores_disponibles,
            key="ms_valores_dup_eliminar",
        )

        col_sel_del1, col_sel_del2 = st.columns(2)
        with col_sel_del1:
          if st.button(
              "🗑️ Aplicar Criterio a Grupos Seleccionados"
              f" ({len(valores_seleccionados)})",
              key="btn_del_dup_seleccionados",
              use_container_width=True,
          ):
            if not valores_seleccionados:
              st.error(
                  "Selecciona al menos un grupo de la lista para eliminar sus"
                  " duplicados."
              )
            else:
              try:
                engine_pg = obtener_motor_postgres()
                eliminados = eliminar_duplicados_columna(
                    engine_pg,
                    col_analizada,
                    conservar=modo_conservar,
                    valores_especificos=valores_seleccionados,
                )
                agregar_log(
                    f"🗑️ [DUPLICADOS SELECCIONADOS] Columna '{col_analizada}',"
                    f" valores {valores_seleccionados}: eliminados"
                    f" {eliminados:,} registros.",
                    consola_placeholder=consola_placeholder,
                )
                st.success(
                    f"¡Se eliminaron **{eliminados:,}** registros duplicados"
                    f" para los grupos seleccionados de `{col_analizada}`!"
                )
                st.session_state.dup_resultado_data = None
                st.cache_data.clear()
                st.rerun()
              except Exception as e:
                st.error(
                    f"❌ Error al eliminar duplicados seleccionados: {e}"
                )

        with col_sel_del2:
          if st.button(
              f"🗑️ Eliminar TODOS los Duplicados de `{col_analizada}`",
              key="btn_del_todos_dup_col_actual",
              use_container_width=True,
          ):
            try:
              engine_pg = obtener_motor_postgres()
              eliminados = eliminar_duplicados_columna(
                  engine_pg, col_analizada, conservar=modo_conservar
              )
              agregar_log(
                  f"🗑️ [TODOS DUPLICADOS {col_analizada}] Eliminados"
                  f" {eliminados:,} registros.",
                  consola_placeholder=consola_placeholder,
              )
              st.success(
                  f"¡Se eliminaron **{eliminados:,}** registros duplicados"
                  f" de `{col_analizada}`!"
              )
              st.session_state.dup_resultado_data = None
              st.cache_data.clear()
              st.rerun()
            except Exception as e:
              st.error(f"❌ Error al eliminar duplicados: {e}")

with tab2:
  st.subheader(
      "🚰 Tabla 1: usuarios_miaa_conmedidor (PostgreSQL - Bloques SQL)"
  )
  if total_registros_db > 0:
    t2_filas = 50
    t2_total_pags = max(
        1,
        (total_registros_db // t2_filas)
        + (1 if total_registros_db % t2_filas > 0 else 0),
    )
    t2_pag = st.selectbox(
        "Seleccionar página", range(1, t2_total_pags + 1), key="select_pag_t2"
    )

    t2_off = (t2_pag - 1) * t2_filas
    df_t2 = cargar_pagina_usuarios_db(limit=t2_filas, offset=t2_off)

    st.dataframe(df_t2, use_container_width=True, height=350)
  else:
    st.warning("No hay datos cargados de PostgreSQL.")

  st.markdown(
      "<div style='margin-bottom: 20px;'></div>", unsafe_allow_html=True
  )

  st.subheader(
      "🌐 Tabla 2: Datos Completos de la API de Instalación (Sin Fotos)"
  )


  @st.cache_data(ttl=300)
  def cargar_datos_api_con_fotos():
    try:
      usuario = st.secrets["api"]["usuario"]
      password = st.secrets["api"]["password"]
      res_login = requests.post(
          BASE_URL + URL_LOGIN_CORRECTA,
          json={"username": usuario, "password": password},
          headers={"Content-Type": "application/json"},
          timeout=15,
      )
      if res_login.status_code == 200:
        token = res_login.json().get("token") or res_login.json().get(
            "access_token"
        )
        if token:
          res_inst = requests.get(
              URL_INSTALACIONES,
              headers={
                  "Content-Type": "application/json",
                  "Authorization": f"Bearer {token}",
              },
              timeout=45,
          )
          if res_inst.status_code == 200:
            data = res_inst.json()
            if isinstance(data, list):
              df = pd.DataFrame(data)
            elif isinstance(data, dict):
              df = pd.DataFrame()
              for key in ["data", "result", "items", "instalaciones"]:
                if key in data and isinstance(data[key], list):
                  df = pd.DataFrame(data[key])
                  break
              if df.empty:
                df = pd.DataFrame([data])

            if not df.empty:
              if "numeroCliente" in df.columns:
                df["Cliente"] = df["numeroCliente"]
              elif "numero_cliente" in df.columns:
                df["Cliente"] = df["numero_cliente"]
              elif "numCliente" in df.columns:
                df["Cliente"] = df["numCliente"]

              col_api_predio = next(
                  (
                      c
                      for c in [
                          "predio",
                          "predioViv",
                          "predio_viv",
                          "numeroPredio",
                      ]
                      if c in df.columns
                  ),
                  None,
              )
              col_api_unidad = next(
                  (
                      c
                      for c in ["unidad", "unidadViv", "unidad_viv"]
                      if c in df.columns
                  ),
                  None,
              )

              if col_api_predio:

                def construir_predio_viv(row):
                  p = row[col_api_predio]
                  if pd.isna(p) or str(p).strip().lower() in [
                      "none",
                      "nan",
                      "",
                  ]:
                    return ""

                  p_str = str(p).strip()
                  u = (
                      row[col_api_unidad]
                      if col_api_unidad and pd.notna(row[col_api_unidad])
                      else 0
                  )
                  u_str = str(u).strip()

                  if u_str.lower() in ["none", "nan", ""]:
                    u_str = "0"

                  return f"{p_str}-{u_str}"

                df["Predio_Viv"] = df.apply(construir_predio_viv, axis=1)

            return df
      return pd.DataFrame()
    except Exception:
      return pd.DataFrame()


  df_api_full = cargar_datos_api_con_fotos()
  if not df_api_full.empty:
    cols_sin_fotos = [
        c
        for c in df_api_full.columns
        if not any(
            term in c.lower() for term in ["foto", "imagen", "img", "fotografia"]
        )
    ]
    df_api_sin_fotos = df_api_full[cols_sin_fotos]
    st.dataframe(df_api_sin_fotos, use_container_width=True, height=350)
  else:
    st.warning("No hay datos cargados desde la API.")

  st.markdown(
      "<div style='margin-bottom: 20px;'></div>", unsafe_allow_html=True
  )

  st.subheader(
      "📸 Tabla 3: Cliente, Predio_Viv y Campos de Fotos Disponibles (API)"
  )
  if not df_api_full.empty:
    cols_fotos = [
        c
        for c in df_api_full.columns
        if any(
            term in c.lower() for term in ["foto", "imagen", "img", "fotografia"]
        )
    ]

    cols_a_mostrar_t3 = []
    if "Cliente" in df_api_full.columns:
      cols_a_mostrar_t3.append("Cliente")
    if "Predio_Viv" in df_api_full.columns:
      cols_a_mostrar_t3.append("Predio_Viv")

    cols_a_mostrar_t3.extend(cols_fotos)

    df_t3_fotos = df_api_full[
        [c for c in cols_a_mostrar_t3 if c in df_api_full.columns]
    ]

    if not df_t3_fotos.empty and len(cols_fotos) > 0:
      st.markdown(
          f"Se encontraron **{len(cols_fotos)}** campos de fotos en la API:"
          f" `{'`, `'.join(cols_fotos)}`"
      )
      st.dataframe(df_t3_fotos, use_container_width=True, height=350)
    else:
      st.info(
          "Se muestran `Cliente` y `Predio_Viv`, pero no se detectaron columnas"
          " específicas de fotos en la respuesta actual de la API."
      )
      st.dataframe(df_t3_fotos, use_container_width=True, height=200)
  else:
    st.warning("No hay datos de la API disponibles para mostrar la tabla 3.")

with tab3:
  st.subheader("🛠 Gestión de la tabla: medidores_inteligentes")
  st.markdown(
      "Desde aquí puedes gestionar y actualizar de forma masiva los campos"
      " requeridos de la tabla `medidores_inteligentes` dentro del esquema"
      " `Medidores` en tu base de datos PostgreSQL, e insertar o actualizar"
      " registros desde Google Sheets (`etapa2`) hacia"
      " `usuarios_miaa_conmedidor`."
  )

  # ==========================================
  # SECCIÓN 0: INSERTAR / ACTUALIZAR REGISTROS DE SHEETS ETAPA2 A USUARIOS_MIAA_CONMEDIDOR
  # ==========================================
  if "preview_sheets_etapa2" not in st.session_state:
    st.session_state.preview_sheets_etapa2 = None

  with st.container(border=True):
    st.markdown(
        "#### 📥 Insertar o Actualizar Registros de Google Sheets (`etapa2`) a"
        " `usuarios_miaa_conmedidor`"
    )
    st.markdown(
        "Primero consulta cuántos registros de la hoja **`etapa2`** están"
        " listos para insertarse o actualizarse en"
        ' `"Usuarios"."usuarios_miaa_conmedidor"` (permitiendo `Cliente`'
        " repetido con `Predio_Viv` distinto y actualizando los demás campos"
        " si el registro ya existe), y después decide si deseas aplicarlos."
    )

    if st.button(
        "1. Calcular cuántos registros de Sheets (etapa2) se pueden insertar o"
        " actualizar",
        key="btn_calcular_sheets_etapa2",
        use_container_width=True,
    ):
      try:
        agregar_log(
            "🔎 [SHEETS ETAPA2] Calculando registros candidatos a insertar o"
            " actualizar en usuarios_miaa_conmedidor...",
            consola_placeholder=consola_placeholder,
        )
        engine_pg = obtener_motor_postgres()
        res_calc = calcular_candidatos_sheets_etapa2(engine_pg)
        st.session_state.preview_sheets_etapa2 = res_calc
        agregar_log(
            f"📊 [SHEETS ETAPA2] Hoja: {res_calc['total_hoja']:,} | A procesar:"
            f" {res_calc['candidatos']:,} (Nuevos:"
            f" {res_calc['nuevos_estimados']:,}, Existentes a actualizar:"
            f" {res_calc['existentes_a_actualizar']:,}) | Omitidos:"
            f" {res_calc['omitidos_existentes_o_duplicados']:,}.",
            consola_placeholder=consola_placeholder,
        )
      except Exception as e:
        st.error(f"Error al consultar la hoja `etapa2`: {e}")
        agregar_log(
            f"❌ [ERROR SHEETS ETAPA2] {e}",
            consola_placeholder=consola_placeholder,
        )

    prev_s2 = st.session_state.preview_sheets_etapa2
    if prev_s2 is not None:
      c_s2_1, c_s2_2, c_s2_3 = st.columns(3)
      with c_s2_1:
        st.markdown(
            f"""
                <div class="metric-card">
                    <div class="metric-content">
                        <div class="metric-title">TOTAL FILAS EN HOJA ETAPA2</div>
                        <div class="metric-value">{prev_s2['total_hoja']:,}</div>
                    </div>
                </div>
            """,
            unsafe_allow_html=True,
        )
      with c_s2_2:
        st.markdown(
            f"""
                <div class="metric-card">
                    <div class="metric-content">
                        <div class="metric-title">LISTOS (INSERTAR / ACTUALIZAR)</div>
                        <div class="metric-value" style="font-size: 16px; margin-top: 2px;">Total: {prev_s2['candidatos']:,} (N:{prev_s2.get('nuevos_estimados', 0):,} / A:{prev_s2.get('existentes_a_actualizar', 0):,})</div>
                    </div>
                </div>
            """,
            unsafe_allow_html=True,
        )
      with c_s2_3:
        st.markdown(
            f"""
                <div class="metric-card">
                    <div class="metric-content">
                        <div class="metric-title">OMITIDOS (VACÍOS / DUPL. HOJA)</div>
                        <div class="metric-value">{prev_s2['omitidos_existentes_o_duplicados']:,}</div>
                    </div>
                </div>
            """,
            unsafe_allow_html=True,
        )

      st.markdown(
          "<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True
      )

      if prev_s2["candidatos"] > 0:
        st.info(
            f"Hay **{prev_s2['candidatos']:,}** registros listos para"
            " insertar o actualizar en `usuarios_miaa_conmedidor`."
        )
        st.dataframe(
            prev_s2["df_insertar"], use_container_width=True, height=240
        )

        confirmar_insert_etapa2 = st.checkbox(
            f"⚠️ Confirmo que deseo insertar y actualizar estos"
            f" {prev_s2['candidatos']:,} registros en"
            " `usuarios_miaa_conmedidor`",
            key="chk_confirmar_insert_sheets_etapa2",
        )

        if st.button(
            f"2. Insertar / Actualizar {prev_s2['candidatos']:,} Registros en"
            " usuarios_miaa_conmedidor",
            type="primary",
            key="btn_insert_sheets_etapa2",
            use_container_width=True,
        ):
          if not confirmar_insert_etapa2:
            st.error(
                "Debes marcar la casilla de confirmación para ejecutar la"
                " inserción/actualización."
            )
          else:
            try:
              engine_pg = obtener_motor_postgres()
              insertados, actualizados = guardar_o_actualizar_sheets_etapa2(
                  engine_pg,
                  prev_s2["df_insertar"],
                  prev_s2["cols_pg_tabla"],
                  prev_s2.get("tipos_pg_tabla", {}),
              )

              agregar_log(
                  f"✅ [SHEETS ETAPA2] Insertados: {insertados:,} | Actualizados:"
                  f" {actualizados:,} en usuarios_miaa_conmedidor.",
                  consola_placeholder=consola_placeholder,
              )
              st.success(
                  f"¡Proceso completado! Insertados: **{insertados:,}** | Actualizados:"
                  f" **{actualizados:,}** en `usuarios_miaa_conmedidor`."
              )
              st.session_state.preview_sheets_etapa2 = None
              st.cache_data.clear()
              st.rerun()

            except Exception as e:
              st.error(
                  "Error al insertar/actualizar registros desde Google Sheets"
                  f" (`etapa2`): {e}"
              )
              agregar_log(
                  f"❌ [ERROR SHEETS ETAPA2] {e}",
                  consola_placeholder=consola_placeholder,
              )
      else:
        st.info(
            "No hay registros válidos para insertar o actualizar desde la hoja"
            " `etapa2`."
        )

  st.markdown(
      "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
  )

  # ==========================================
  # SECCIÓN 1: ACTUALIZAR DESDE GOOGLE SHEETS (HOJA ETAPA1)
  # ==========================================
  with st.container(border=True):
    st.markdown(
        "#### 📊 Actualizar Registros de `medidores_inteligentes` desde Google"
        " Sheets (`etapa1`)"
    )
    st.markdown(
        "Esta función lee los datos del Google Sheet en la hoja **`etapa1`**"
        " y actualiza de forma masiva los campos correspondientes en la tabla"
        ' `"Medidores"."medidores_inteligentes"` realizando la coincidencia'
        " por el campo **`predio`**."
    )

    confirmar_update_sheets = st.checkbox(
        "⚠️ Confirmo que deseo actualizar la tabla `medidores_inteligentes` con"
        " los datos cargados desde el Google Sheet",
        key="chk_confirmar_update_sheets",
    )

    if st.button(
        "Ejecutar Actualización desde Google Sheets",
        type="primary",
        key="btn_ejecutar_update_sheets",
        use_container_width=True,
    ):
      if not confirmar_update_sheets:
        st.error(
            "Debes marcar la casilla de confirmación para ejecutar la"
            " actualización desde Google Sheets."
        )
      else:
        try:
          agregar_log(
              "📥 [GOOGLE SHEETS] Descargando datos de la hoja 'etapa1'...",
              consola_placeholder=consola_placeholder,
          )
          df_sheets = pd.read_csv(SHEET_ETAPA1_URL)

          if df_sheets.empty:
            st.error(
                "No se pudieron obtener datos desde el Google Sheet o la hoja"
                " está vacía."
            )
          else:
            df_sheets.columns = df_sheets.columns.str.strip().str.lower()

            renombrar_columnas = {
                "en_columpi": "en_columpi",
                "en_columpio": "en_columpi",
                "nivel tarifario": "nivel_tarifario",
                "nivel_tarifario": "nivel_tarifario",
                "tipo de giro": "tipo_de_giro",
                "tipo_de_giro": "tipo_de_giro",
                "primer instalación": "primer_instalacion",
                "primer instalacion": "primer_instalacion",
            }
            df_sheets.rename(columns=renombrar_columnas, inplace=True)

            if "predio" not in df_sheets.columns:
              st.error(
                  "El archivo de Google Sheets no contiene la columna"
                  " clave 'predio'."
              )
            else:
              engine_pg = obtener_motor_postgres()

              df_sheets_clean = df_sheets.dropna(subset=["predio"]).copy()
              df_sheets_clean["predio_clean"] = (
                  df_sheets_clean["predio"].astype(str).str.strip()
              )

              agregar_log(
                  "📦 [GOOGLE SHEETS] Se obtuvieron"
                  f" {len(df_sheets_clean):,} registros. Subiendo a staging...",
                  consola_placeholder=consola_placeholder,
              )

              df_sheets_clean.to_sql(
                  "_staging_medidores_sheets",
                  con=engine_pg,
                  schema="Medidores",
                  if_exists="replace",
                  index=False,
                  chunksize=5000,
              )

              agregar_log(
                  "⚡ [DB UPDATE] Ejecutando UPDATE masivo en"
                  ' "Medidores"."medidores_inteligentes"...',
                  consola_placeholder=consola_placeholder,
              )

              query_update_sheets = text("""
                            UPDATE "Medidores"."medidores_inteligentes" AS m
                            SET 
                                geom = CASE 
                                    WHEN s.geom IS NOT NULL 
                                         AND TRIM(CAST(s.geom AS TEXT)) NOT IN ('', 'none', 'nan', 'null', 'None', 'NaN')
                                         AND TRIM(CAST(s.geom AS TEXT)) LIKE '01%'
                                    THEN ST_GeomFromWKB(decode(TRIM(CAST(s.geom AS TEXT)), 'hex'))
                                    WHEN s.geom IS NOT NULL 
                                         AND TRIM(CAST(s.geom AS TEXT)) NOT IN ('', 'none', 'nan', 'null', 'None', 'NaN')
                                         AND (TRIM(CAST(s.geom AS TEXT)) LIKE 'POINT%' OR TRIM(CAST(s.geom AS TEXT)) LIKE 'SRID=%')
                                    THEN ST_GeomFromText(TRIM(CAST(s.geom AS TEXT)))
                                    ELSE m.geom 
                                END,
                                cliente = CASE 
                                    WHEN s.cliente IS NOT NULL AND TRIM(CAST(s.cliente AS TEXT)) NOT IN ('', 'none', 'nan', 'null') 
                                    THEN CAST(s.cliente AS INTEGER) ELSE m.cliente END,
                                serie = CASE 
                                    WHEN s.serie IS NOT NULL AND TRIM(CAST(s.serie AS TEXT)) NOT IN ('', 'none', 'nan', 'null') 
                                    THEN CAST(s.serie AS BIGINT) ELSE m.serie END,
                                fecha_lev = COALESCE(s.fecha_lev, m.fecha_lev),
                                domicilio = COALESCE(s.domicilio, m.domicilio),
                                colonia = COALESCE(s.colonia, m.colonia),
                                accesible = COALESCE(s.accesible, m.accesible),
                                en_columpi = COALESCE(s.en_columpi, m.en_columpi),
                                estatus = COALESCE(s.estatus, m.estatus),
                                marca = COALESCE(s.marca, m.marca),
                                modelo = COALESCE(s.modelo, m.modelo),
                                diametro_m = COALESCE(s.diametro_m, m.diametro_m),
                                observacio = COALESCE(s.observacio, m.observacio),
                                nom_sup = COALESCE(s.nom_sup, m.nom_sup),
                                ult_editor = COALESCE(s.ult_editor, m.ult_editor),
                                fecha_act = CASE 
                                    WHEN s.fecha_act IS NOT NULL AND TRIM(CAST(s.fecha_act AS TEXT)) NOT IN ('', 'none', 'nan', 'null') 
                                    THEN CAST(s.fecha_act AS TIMESTAMP WITH TIME ZONE) ELSE m.fecha_act END,
                                "nivel tarifario" = COALESCE(s.nivel_tarifario, m."nivel tarifario"),
                                "tipo de giro" = COALESCE(s.tipo_de_giro, m."tipo de giro"),
                                "primer instalación" = CASE 
                                    WHEN s.primer_instalacion IS NOT NULL AND TRIM(CAST(s.primer_instalacion AS TEXT)) NOT IN ('', 'none', 'nan', 'null') 
                                    THEN CAST(s.primer_instalacion AS TIMESTAMP WITH TIME ZONE) ELSE m."primer instalación" END,
                                obs = COALESCE(s.obs, m.obs),
                                etapa = COALESCE(CAST(s.etapa AS TEXT), m.etapa)
                            FROM "Medidores"."_staging_medidores_sheets" AS s
                            WHERE TRIM(CAST(m.predio AS TEXT)) = s.predio_clean
                              AND s.predio_clean NOT IN ('none', 'nan', '', 'nat', '0', 'null', 'None', 'NaN');
                        """)

              with engine_pg.connect() as conn_up:
                result_up = conn_up.execute(query_update_sheets)
                conn_up.commit()
                filas_actualizadas = (
                    result_up.rowcount if hasattr(result_up, "rowcount") else 0
                )

                conn_up.execute(
                    text(
                        'DROP TABLE IF EXISTS'
                        ' "Medidores"."_staging_medidores_sheets"'
                    )
                )
                conn_up.commit()

              agregar_log(
                  "🎉 [ACTUALIZACIÓN COMPLETADA] Registros actualizados en"
                  f" medidores_inteligentes: {filas_actualizadas:,} desde Google"
                  " Sheets.",
                  consola_placeholder=consola_placeholder,
              )
              st.success(
                  "¡Actualización completada exitosamente! Registros"
                  f" actualizados: **{filas_actualizadas:,}**"
              )
              st.rerun()

        except Exception as e:
          st.error(
              f"Error al actualizar la tabla desde Google Sheets: {e}"
          )

  st.markdown(
      "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
  )

  # ==========================================
  # SECCIÓN 2: ASIGNAR ETAPA 1 A TODOS LOS REGISTROS
  # ==========================================
  with st.container(border=True):
    st.markdown("#### 🔢 Asignar Etapa 1 a todos los registros")
    st.markdown(
        "Esta acción actualizará el campo **etapa** con el valor **1** en"
        " absolutamente todos los registros de la tabla"
        " `medidores_inteligentes`."
    )

    confirmar_etapa = st.checkbox(
        "⚠️ Confirmo que deseo actualizar el campo etapa a 1 para todos los"
        " registros de medidores_inteligentes",
        key="chk_confirmar_etapa_1",
    )

    if st.button(
        "Establecer etapa = 1 en toda la tabla",
        type="primary",
        key="btn_ejecutar_etapa_1",
        use_container_width=True,
    ):
      if not confirmar_etapa:
        st.error(
            "Debes marcar la casilla de confirmación para ejecutar esta"
            " actualización masiva."
        )
      else:
        try:
          engine_pg = obtener_motor_postgres()
          query_update_etapa = text(
              'UPDATE "Medidores"."medidores_inteligentes" SET etapa = \'1\''
          )

          with engine_pg.connect() as conn_etapa:
            conn_etapa.execute(query_update_etapa)
            conn_etapa.commit()

          agregar_log(
              "⚡ [DB UPDATE] Se actualizó exitosamente el campo 'etapa' a '1'"
              " en todos los registros de Medidores.medidores_inteligentes.",
              consola_placeholder=consola_placeholder,
          )
          st.success(
              "¡Se han actualizado correctamente todos los registros con la"
              " etapa 1!"
          )
          st.rerun()
        except Exception as e:
          st.error(f"Error al actualizar la tabla medidores_inteligentes: {e}")

  st.markdown(
      "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
  )

  # ==========================================
  # SECCIÓN 3: SINCRONIZAR ETAPA HACIA USUARIOS MIAA
  # ==========================================
  with st.container(border=True):
    st.markdown(
        "#### 🔗 Sincronizar Etapa desde `medidores_inteligentes` hacia"
        " `usuarios_miaa_conmedidor`"
    )
    st.markdown(
        "Esta acción realiza un `JOIN` utilizando el campo de predio"
        " (`Predio_Viv`) para insertar o actualizar el número del campo"
        " **etapa** desde `medidores_inteligentes` hacia la tabla"
        ' `"Usuarios"."usuarios_miaa_conmedidor"`.'
    )

    confirmar_join_etapa = st.checkbox(
        "⚠️ Confirmo que deseo actualizar el campo etapa en"
        " `usuarios_miaa_conmedidor` basado en la coincidencia de predio",
        key="chk_confirmar_join_etapa",
    )

    if st.button(
        "Ejecutar Sincronización de Etapa por Predio",
        type="primary",
        key="btn_ejecutar_join_etapa",
        use_container_width=True,
    ):
      if not confirmar_join_etapa:
        st.error(
            "Debes marcar la casilla de confirmación para ejecutar la"
            " sincronización."
        )
      else:
        try:
          engine_pg = obtener_motor_postgres()
          query_update_join = text("""
                        UPDATE "Usuarios"."usuarios_miaa_conmedidor" AS u
                        SET etapa = m.etapa
                        FROM "Medidores"."medidores_inteligentes" AS m
                        WHERE TRIM(CAST(u."Predio_Viv" AS TEXT)) = TRIM(CAST(m.predio AS TEXT))
                          AND m.etapa IS NOT NULL
                    """)

          with engine_pg.connect() as conn_join:
            resultado_update = conn_join.execute(query_update_join)
            conn_join.commit()
            filas_afectadas = (
                resultado_update.rowcount
                if hasattr(resultado_update, "rowcount")
                else "desconocido"
            )

          agregar_log(
              "🔗 [JOIN EXITOSO] Se sincronizó el campo 'etapa' desde"
              " medidores_inteligentes hacia usuarios_miaa_conmedidor por"
              f" predio. Filas afectadas: {filas_afectadas}",
              consola_placeholder=consola_placeholder,
          )
          st.success(
              f"¡Sincronización por predio completada con éxito! Filas"
              f" actualizadas: {filas_afectadas}"
          )
          st.rerun()
        except Exception as e:
          st.error(f"Error al ejecutar la actualización por JOIN: {e}")

  st.markdown(
      "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
  )

  # ==========================================
  # SECCIÓN 4: DIAGNÓSTICO DE PREDIOS NO CRUZADOS
  # ==========================================
  with st.container(border=True):
    st.markdown("#### 🔍 Diagnóstico de Predios No Insertados / No Cruzados")
    st.markdown(
        "Identifica qué registros de `medidores_inteligentes` **no encontraron"
        " coincidencia** en `usuarios_miaa_conmedidor` y descubre la razón"
        " exacta por la que no se insertaron."
    )

    if st.button(
        "Analizar Predios No Cruzados (Auditoría)",
        key="btn_auditar_predios",
        use_container_width=True,
    ):
      try:
        engine_pg = obtener_motor_postgres()
        cols_nc = construir_select_geom_wkt(
            engine_pg, "Medidores", "medidores_inteligentes", alias="m"
        )
        query_no_cruzados = text(f"""
                    SELECT {cols_nc}
                    FROM "Medidores"."medidores_inteligentes" AS m
                    WHERE NOT EXISTS (
                        SELECT 1 
                        FROM "Usuarios"."usuarios_miaa_conmedidor" AS u
                        WHERE TRIM(CAST(u."Predio_Viv" AS TEXT)) = TRIM(CAST(m.predio AS TEXT))
                    )
                """)
        df_no_cruzados = pd.read_sql(query_no_cruzados, con=engine_pg)

        if df_no_cruzados.empty:
          st.success(
              "¡Excelente! Todos los registros de `medidores_inteligentes`"
              " tienen un predio válido que coincide en"
              " `usuarios_miaa_conmedidor`."
          )
        else:
          st.warning(
              f"Se encontraron **{len(df_no_cruzados):,}** registros en"
              " `medidores_inteligentes` que NO pudieron cruzarse."
          )

          def clasificar_motivo(row):
            p = row.get("predio")
            if pd.isna(p):
              return "Predio Nulo (NULL en base de datos)"
            p_str = str(p).strip()
            if p_str == "" or p_str.lower() in ["none", "nan", "null", "0"]:
              return "Predio Vacío, Cero o Inválido"
            return "Predio no existe en la tabla usuarios_miaa_conmedidor"

          df_no_cruzados["Motivo_No_Insercion"] = df_no_cruzados.apply(
              clasificar_motivo, axis=1
          )

          st.markdown(
              "##### 📊 Resumen de Motivos por los que no se cruzaron:"
          )
          conteo_motivos = df_no_cruzados["Motivo_No_Insercion"].value_counts()
          st.dataframe(conteo_motivos, use_container_width=True)

          st.markdown(
              "##### 📋 Listado Detallado de Registros No Cruzados:"
          )
          st.dataframe(df_no_cruzados, use_container_width=True, height=350)
      except Exception as e:
        st.error(f"Error al realizar el diagnóstico de predios: {e}")

  st.markdown(
      "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
  )

  # ==========================================
  # SECCIÓN 5: VISTA PREVIA
  # ==========================================
  st.markdown("#### 👁️ Vista previa de registros: `medidores_inteligentes`")

  try:
    engine_pg = obtener_motor_postgres()
    with engine_pg.connect() as conn_count:
      res_cnt = conn_count.execute(
          text('SELECT COUNT(*) FROM "Medidores"."medidores_inteligentes"')
      )
      total_mi = res_cnt.scalar() or 0

    if total_mi > 0:
      t3_filas = 50
      t3_total_pags = max(
          1,
          (total_mi // t3_filas)
          + (1 if total_mi % t3_filas > 0 else 0),
      )
      t3_pag = st.selectbox(
          "Seleccionar página (medidores_inteligentes)",
          range(1, t3_total_pags + 1),
          key="select_pag_t3",
      )
      t3_off = (t3_pag - 1) * t3_filas
      df_t3 = cargar_pagina_medidores_inteligentes(
          limit=t3_filas, offset=t3_off
      )
      st.dataframe(df_t3, use_container_width=True, height=400)
    else:
      st.warning("La tabla `medidores_inteligentes` está actualmente vacía.")
  except Exception as e:
    st.warning(
        f"No se pudo cargar la vista previa de `medidores_inteligentes`: {e}"
    )

with tab4:
  st.subheader(
      "🔎 Auditoría Integral: medidores_inteligentes vs"
      " usuarios_miaa_conmedidor"
  )
  st.markdown(
      "Audita `medidores_inteligentes` frente a `usuarios_miaa_conmedidor`,"
      " verifica **números de `Cliente` duplicados** y **números de serie"
      " (`_Serie` / `serie`) repetidos**, y analiza por qué existen más"
      " registros con `etapa = '1'` en `usuarios_miaa_conmedidor` que en"
      " `medidores_inteligentes` (teniendo en cuenta que `Predio_Viv` sí puede"
      " repetirse, pero `Cliente` y serie del medidor no)."
  )

  if "auditoria_tab4_data" not in st.session_state:
    st.session_state.auditoria_tab4_data = None

  if st.button(
      "Ejecutar Auditoría Completa (Cantidad, Ausentes, Etapas y Duplicados)",
      type="primary",
      key="btn_auditoria_tab4",
      use_container_width=True,
  ):
    try:
      agregar_log(
          "🔎 [AUDITORÍA TAB 4] Iniciando auditoría rápida entre"
          " medidores_inteligentes y usuarios_miaa_conmedidor...",
          consola_placeholder=consola_placeholder,
      )
      engine_pg = obtener_motor_postgres()
      valores_invalidos = (
          "",
          "none",
          "nan",
          "null",
          "None",
          "NaN",
          "0",
      )

      with engine_pg.connect() as conn_aud:
        agregar_log(
            "📊 [AUDITORÍA TAB 4] Paso 1/6: Contando totales y etapas...",
            consola_placeholder=consola_placeholder,
        )
        total_mi_aud = (
            conn_aud.execute(
                text('SELECT COUNT(*) FROM "Medidores"."medidores_inteligentes"')
            ).scalar()
            or 0
        )

        total_u_e1 = (
            conn_aud.execute(
                text("""
                    SELECT COUNT(*)
                    FROM "Usuarios"."usuarios_miaa_conmedidor"
                    WHERE TRIM(CAST(etapa AS TEXT)) = '1'
                """)
            ).scalar()
            or 0
        )

        total_mi_e1 = (
            conn_aud.execute(
                text("""
                    SELECT COUNT(*)
                    FROM "Medidores"."medidores_inteligentes"
                    WHERE TRIM(CAST(etapa AS TEXT)) = '1'
                """)
            ).scalar()
            or 0
        )

        df_etapas_mi = pd.read_sql(
            text("""
                SELECT COALESCE(NULLIF(TRIM(CAST(etapa AS TEXT)), ''), 'Sin etapa') AS etapa_mi,
                       COUNT(*) AS total_registros
                FROM "Medidores"."medidores_inteligentes"
                GROUP BY 1
                ORDER BY 1
            """),
            con=conn_aud,
        )

        agregar_log(
            "🔍 [AUDITORÍA TAB 4] Paso 2/6: Cargando claves y calculando"
            " medidores ausentes en usuarios...",
            consola_placeholder=consola_placeholder,
        )
        df_u_keys = pd.read_sql(
            text("""
                SELECT
                    TRIM(CAST("Cliente" AS TEXT)) AS cli_u,
                    TRIM(CAST("_Serie" AS TEXT)) AS ser_u,
                    TRIM(CAST("Predio_Viv" AS TEXT)) AS pred_u,
                    TRIM(CAST(etapa AS TEXT)) AS etapa_u
                FROM "Usuarios"."usuarios_miaa_conmedidor"
            """),
            con=conn_aud,
        )

        df_m_full = pd.read_sql(
            text("""
                SELECT
                    fid,
                    TRIM(CAST(predio AS TEXT)) AS predio,
                    cliente,
                    TRIM(CAST(cliente AS TEXT)) AS cli_m,
                    serie,
                    TRIM(CAST(serie AS TEXT)) AS ser_m,
                    COALESCE(NULLIF(TRIM(CAST(etapa AS TEXT)), ''), 'Sin etapa') AS etapa_m,
                    domicilio,
                    colonia
                FROM "Medidores"."medidores_inteligentes"
            """),
            con=conn_aud,
        )

        set_cli_u = set(
            df_u_keys["cli_u"][~df_u_keys["cli_u"].isin(valores_invalidos)].dropna()
        )
        set_ser_u = set(
            df_u_keys["ser_u"][~df_u_keys["ser_u"].isin(valores_invalidos)].dropna()
        )

        mask_ausente = (
            ~df_m_full["cli_m"].isin(set_cli_u)
            & ~df_m_full["ser_m"].isin(set_ser_u)
        )
        df_ausentes_usuarios = df_m_full.loc[
            mask_ausente,
            ["fid", "predio", "cliente", "serie", "etapa_m", "domicilio", "colonia"],
        ].copy()

        agregar_log(
            "🔄 [AUDITORÍA TAB 4] Paso 3/6: Detectando casos etapa 2 en"
            " usuarios y etapa 1 en medidores_inteligentes...",
            consola_placeholder=consola_placeholder,
        )
        df_u2 = df_u_keys[df_u_keys["etapa_u"] == "2"].copy()
        df_m1 = df_m_full[df_m_full["etapa_m"] == "1"].copy()

        m1_valid_cli = df_m1[~df_m1["cli_m"].isin(valores_invalidos)]
        u2_valid_cli = df_u2[~df_u2["cli_u"].isin(valores_invalidos)]
        cruce_u2_m1_cli = pd.merge(
            m1_valid_cli,
            u2_valid_cli,
            left_on="cli_m",
            right_on="cli_u",
            how="inner",
        )
        cruce_u2_m1_cli["criterio_cruce"] = "Por Cliente"

        m1_valid_ser = df_m1[~df_m1["ser_m"].isin(valores_invalidos)]
        u2_valid_ser = df_u2[~df_u2["ser_u"].isin(valores_invalidos)]
        cruce_u2_m1_ser = pd.merge(
            m1_valid_ser,
            u2_valid_ser,
            left_on="ser_m",
            right_on="ser_u",
            how="inner",
        )
        cruce_u2_m1_ser["criterio_cruce"] = "Por Serie"

        df_u2_m1 = pd.concat(
            [cruce_u2_m1_cli, cruce_u2_m1_ser], ignore_index=True
        ).drop_duplicates(subset=["fid", "cli_m", "ser_m"])

        if not df_u2_m1.empty:
          df_u2_m1 = df_u2_m1[[
              "criterio_cruce",
              "fid",
              "predio",
              "pred_u",
              "cliente",
              "cli_u",
              "serie",
              "ser_u",
              "etapa_m",
              "etapa_u",
              "domicilio",
              "colonia",
          ]].rename(
              columns={
                  "pred_u": "predio_viv_u",
                  "cliente": "cliente_mi",
                  "cli_u": "cliente_u",
                  "serie": "serie_mi",
                  "ser_u": "_Serie",
                  "etapa_m": "etapa_medidores_inteligentes",
                  "etapa_u": "etapa_usuarios_miaa",
              }
          )

        agregar_log(
            "🚫 [AUDITORÍA TAB 4] Paso 4/6: Verificando duplicados de Cliente"
            " y _Serie / serie...",
            consola_placeholder=consola_placeholder,
        )
        u_cli_val = df_u_keys[~df_u_keys["cli_u"].isin(valores_invalidos)]
        dup_cli_u_counts = u_cli_val["cli_u"].value_counts()
        dup_cli_u_ids = dup_cli_u_counts[dup_cli_u_counts > 1].index
        if len(dup_cli_u_ids) > 0:
          df_dup_cliente_u = (
              u_cli_val[u_cli_val["cli_u"].isin(dup_cli_u_ids)]
              .groupby("cli_u", as_index=False)
              .agg(
                  veces_repetido=("cli_u", "count"),
                  predios_asociados=(
                      "pred_u",
                      lambda s: ", ".join(sorted(set(x for x in s if x))),
                  ),
                  series_asociadas=(
                      "ser_u",
                      lambda s: ", ".join(sorted(set(x for x in s if x))),
                  ),
              )
              .rename(columns={"cli_u": "cliente"})
              .sort_values(
                  by=["veces_repetido", "cliente"], ascending=[False, True]
              )
          )
        else:
          df_dup_cliente_u = pd.DataFrame(
              columns=[
                  "cliente",
                  "veces_repetido",
                  "predios_asociados",
                  "series_asociadas",
              ]
          )

        m_cli_val = df_m_full[~df_m_full["cli_m"].isin(valores_invalidos)]
        dup_cli_m_counts = m_cli_val["cli_m"].value_counts()
        dup_cli_m_ids = dup_cli_m_counts[dup_cli_m_counts > 1].index
        if len(dup_cli_m_ids) > 0:
          df_dup_cliente_m = (
              m_cli_val[m_cli_val["cli_m"].isin(dup_cli_m_ids)]
              .groupby("cli_m", as_index=False)
              .agg(
                  veces_repetido=("cli_m", "count"),
                  predios_asociados=(
                      "predio",
                      lambda s: ", ".join(sorted(set(x for x in s if x))),
                  ),
                  series_asociadas=(
                      "ser_m",
                      lambda s: ", ".join(sorted(set(x for x in s if x))),
                  ),
              )
              .rename(columns={"cli_m": "cliente"})
              .sort_values(
                  by=["veces_repetido", "cliente"], ascending=[False, True]
              )
          )
        else:
          df_dup_cliente_m = pd.DataFrame(
              columns=[
                  "cliente",
                  "veces_repetido",
                  "predios_asociados",
                  "series_asociadas",
              ]
          )

        u_ser_val = df_u_keys[~df_u_keys["ser_u"].isin(valores_invalidos)]
        dup_ser_u_counts = u_ser_val["ser_u"].value_counts()
        dup_ser_u_ids = dup_ser_u_counts[dup_ser_u_counts > 1].index
        if len(dup_ser_u_ids) > 0:
          df_dup_serie_u = (
              u_ser_val[u_ser_val["ser_u"].isin(dup_ser_u_ids)]
              .groupby("ser_u", as_index=False)
              .agg(
                  veces_repetida=("ser_u", "count"),
                  clientes_distintos=(
                      "cli_u",
                      lambda s: len(set(x for x in s if x)),
                  ),
                  clientes=(
                      "cli_u",
                      lambda s: ", ".join(sorted(set(x for x in s if x))),
                  ),
                  predios=(
                      "pred_u",
                      lambda s: ", ".join(sorted(set(x for x in s if x))),
                  ),
              )
              .rename(columns={"ser_u": "_Serie"})
              .sort_values(
                  by=["veces_repetida", "_Serie"], ascending=[False, True]
              )
          )
        else:
          df_dup_serie_u = pd.DataFrame(
              columns=[
                  "_Serie",
                  "veces_repetida",
                  "clientes_distintos",
                  "clientes",
                  "predios",
              ]
          )

        m_ser_val = df_m_full[~df_m_full["ser_m"].isin(valores_invalidos)]
        dup_ser_m_counts = m_ser_val["ser_m"].value_counts()
        dup_ser_m_ids = dup_ser_m_counts[dup_ser_m_counts > 1].index
        if len(dup_ser_m_ids) > 0:
          df_dup_serie_m = (
              m_ser_val[m_ser_val["ser_m"].isin(dup_ser_m_ids)]
              .groupby("ser_m", as_index=False)
              .agg(
                  veces_repetida=("ser_m", "count"),
                  clientes_distintos=(
                      "cli_m",
                      lambda s: len(set(x for x in s if x)),
                  ),
                  clientes=(
                      "cli_m",
                      lambda s: ", ".join(sorted(set(x for x in s if x))),
                  ),
                  predios=(
                      "predio",
                      lambda s: ", ".join(sorted(set(x for x in s if x))),
                  ),
              )
              .rename(columns={"ser_m": "serie_medidor"})
              .sort_values(
                  by=["veces_repetida", "serie_medidor"], ascending=[False, True]
              )
          )
        else:
          df_dup_serie_m = pd.DataFrame(
              columns=[
                  "serie_medidor",
                  "veces_repetida",
                  "clientes_distintos",
                  "clientes",
                  "predios",
              ]
          )

        agregar_log(
            "📌 [AUDITORÍA TAB 4] Paso 5/6: Analizando diferencia de Etapa 1"
            " entre ambas tablas...",
            consola_placeholder=consola_placeholder,
        )
        set_cli_m1 = set(m1_valid_cli["cli_m"].dropna())
        set_ser_m1 = set(m1_valid_ser["ser_m"].dropna())

        df_u1 = df_u_keys[df_u_keys["etapa_u"] == "1"].copy()
        mask_u1_sin_match = (
            ~df_u1["cli_u"].isin(set_cli_m1)
            & ~df_u1["ser_u"].isin(set_ser_m1)
        )
        df_u1_sin_match_mi = df_u1.loc[
            mask_u1_sin_match, ["pred_u", "cli_u", "ser_u", "etapa_u"]
        ].rename(
            columns={
                "pred_u": "Predio_Viv",
                "cli_u": "Cliente",
                "ser_u": "_Serie",
                "etapa_u": "etapa",
            }
        )

        m_otra_etapa = df_m_full[df_m_full["etapa_m"] != "1"]
        m_otra_cli = m_otra_etapa[~m_otra_etapa["cli_m"].isin(valores_invalidos)]
        u1_valid_cli = df_u1[~df_u1["cli_u"].isin(valores_invalidos)]

        df_u1_en_mi_otra_etapa = pd.merge(
            u1_valid_cli,
            m_otra_cli,
            left_on="cli_u",
            right_on="cli_m",
            how="inner",
        )
        if not df_u1_en_mi_otra_etapa.empty:
          df_u1_en_mi_otra_etapa = df_u1_en_mi_otra_etapa[[
              "pred_u",
              "predio",
              "cli_u",
              "cliente",
              "ser_u",
              "serie",
              "etapa_u",
              "etapa_m",
          ]].rename(
              columns={
                  "pred_u": "predio_viv_u",
                  "predio": "predio_mi",
                  "cli_u": "cliente_u",
                  "cliente": "cliente_mi",
                  "ser_u": "_Serie",
                  "serie": "serie_mi",
                  "etapa_u": "etapa_usuarios",
                  "etapa_m": "etapa_medidores_inteligentes",
              }
          )

      st.session_state.auditoria_tab4_data = {
          "total_mi_aud": total_mi_aud,
          "total_u_e1": total_u_e1,
          "total_mi_e1": total_mi_e1,
          "df_etapas_mi": df_etapas_mi,
          "df_ausentes_usuarios": df_ausentes_usuarios,
          "df_u2_m1": df_u2_m1,
          "df_dup_cliente_u": df_dup_cliente_u,
          "df_dup_cliente_m": df_dup_cliente_m,
          "df_dup_serie_u": df_dup_serie_u,
          "df_dup_serie_m": df_dup_serie_m,
          "df_u1_sin_match_mi": df_u1_sin_match_mi,
          "df_u1_en_mi_otra_etapa": df_u1_en_mi_otra_etapa,
          "ejecutado_en": datetime.now(ZONA_MEXICO).strftime("%H:%M:%S"),
      }
      agregar_log(
          f"✅ [AUDITORÍA TAB 4] Paso 6/6: Completada. Total MI:"
          f" {total_mi_aud:,} | Ausentes en usuarios:"
          f" {len(df_ausentes_usuarios):,} | Etapa 1 U vs MI: {total_u_e1:,}"
          f" vs {total_mi_e1:,} | U etapa 2 / MI etapa 1: {len(df_u2_m1):,}.",
          consola_placeholder=consola_placeholder,
      )

    except Exception as e:
      st.error(f"❌ Error al ejecutar la auditoría en la pestaña 4: {e}")
      agregar_log(
          f"❌ [ERROR AUDITORÍA TAB 4] {e}",
          consola_placeholder=consola_placeholder,
      )

  aud_data = st.session_state.auditoria_tab4_data
  if aud_data is not None:
    total_mi_aud = aud_data["total_mi_aud"]
    total_u_e1 = aud_data["total_u_e1"]
    total_mi_e1 = aud_data["total_mi_e1"]
    df_etapas_mi = aud_data["df_etapas_mi"]
    df_ausentes_usuarios = aud_data["df_ausentes_usuarios"]
    df_u2_m1 = aud_data["df_u2_m1"]
    df_dup_cliente_u = aud_data["df_dup_cliente_u"]
    df_dup_cliente_m = aud_data["df_dup_cliente_m"]
    df_dup_serie_u = aud_data["df_dup_serie_u"]
    df_dup_serie_m = aud_data["df_dup_serie_m"]
    df_u1_sin_match_mi = aud_data["df_u1_sin_match_mi"]
    df_u1_en_mi_otra_etapa = aud_data["df_u1_en_mi_otra_etapa"]

    st.success(
        f"Auditoría actualizada a las **{aud_data['ejecutado_en']}**."
    )

    c_a1, c_a2, c_a3, c_a4 = st.columns(4)
    with c_a1:
      st.markdown(
          f"""
              <div class="metric-card">
                  <div class="metric-content">
                      <div class="metric-title">TOTAL MEDIDORES INTELIGENTES</div>
                      <div class="metric-value">{total_mi_aud:,}</div>
                  </div>
              </div>
          """,
          unsafe_allow_html=True,
      )
    with c_a2:
      st.markdown(
          f"""
              <div class="metric-card">
                  <div class="metric-content">
                      <div class="metric-title">NO APARECEN EN USUARIOS</div>
                      <div class="metric-value">{len(df_ausentes_usuarios):,}</div>
                  </div>
              </div>
          """,
          unsafe_allow_html=True,
      )
    with c_a3:
      st.markdown(
          f"""
              <div class="metric-card">
                  <div class="metric-content">
                      <div class="metric-title">ETAPA 1 (USUARIOS VS MI)</div>
                      <div class="metric-value" style="font-size: 16px; margin-top: 2px;">U: {total_u_e1:,} | MI: {total_mi_e1:,}</div>
                  </div>
              </div>
          """,
          unsafe_allow_html=True,
      )
    with c_a4:
      st.markdown(
          f"""
              <div class="metric-card">
                  <div class="metric-content">
                      <div class="metric-title">USUARIOS ETAPA 2 / MI ETAPA 1</div>
                      <div class="metric-value">{len(df_u2_m1):,}</div>
                  </div>
              </div>
          """,
          unsafe_allow_html=True,
      )

    st.markdown(
        "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
    )

    diferencia_e1 = total_u_e1 - total_mi_e1
    with st.container(border=True):
      st.markdown(
          "#### 📌 ¿Por qué existen más registros con Etapa 1 en"
          " `usuarios_miaa_conmedidor` que en `medidores_inteligentes`?"
      )
      st.markdown(
          "El campo `Predio_Viv` **sí puede repetirse** entre distintos"
          " clientes/unidades, pero **cada `Cliente` y cada número de serie"
          " (`_Serie` / `serie`) debe ser único**.\n"
          f"- **Etapa 1 en `usuarios_miaa_conmedidor`:** **{total_u_e1:,}**\n"
          f"- **Etapa 1 en `medidores_inteligentes`:** **{total_mi_e1:,}**\n"
          f"- **Diferencia neta (`usuarios` − `medidores_inteligentes`):**"
          f" **{diferencia_e1:+,}**"
      )
      st.markdown(
          "Detalle de las causas de esta diferencia:\n"
          "1. **Registros en `usuarios_miaa_conmedidor` con etapa `'1'` sin"
          " correspondencia en etapa `'1'` de `medidores_inteligentes` (por"
          " `Cliente` o `_Serie` / `serie`):**"
          f" **{len(df_u1_sin_match_mi):,}** registros.\n"
          "2. **Registros con etapa `'1'` en `usuarios_miaa_conmedidor` que"
          " aparecen en `medidores_inteligentes` con etapa distinta de"
          " `'1'`:**"
          f" **{len(df_u1_en_mi_otra_etapa):,}** registros.\n"
          "3. **Incumplimiento de unicidad de `Cliente` o `_Serie` / `serie`**"
          " (ver tablas de duplicados abajo)."
      )

      if not df_u1_sin_match_mi.empty:
        st.markdown(
            "##### 📋 Registros Etapa 1 en `usuarios_miaa_conmedidor` sin"
            " pareja en Etapa 1 de `medidores_inteligentes`:"
        )
        st.dataframe(df_u1_sin_match_mi, use_container_width=True, height=260)

      if not df_u1_en_mi_otra_etapa.empty:
        st.markdown(
            "##### 📋 Registros Etapa 1 en `usuarios_miaa_conmedidor` cuya"
            " pareja en `medidores_inteligentes` tiene otra etapa:"
        )
        st.dataframe(
            df_u1_en_mi_otra_etapa, use_container_width=True, height=260
        )

    st.markdown(
        "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
    )

    with st.container(border=True):
      st.markdown(
          "#### 🚫 Control de Unicidad: `Cliente` Repetidos y Números de"
          " Serie Repetidos"
      )
      st.markdown(
          "Verifica que ningún número de **`Cliente`** esté repetido y que"
          " ningún **número de serie de medidor** (`_Serie` / `serie`) se"
          " repita o pertenezca a más de un cliente."
      )

      col_u_dup1, col_u_dup2 = st.columns(2)
      with col_u_dup1:
        st.markdown(
            "##### 👤 `Cliente` repetidos en `usuarios_miaa_conmedidor`:"
        )
        if df_dup_cliente_u.empty:
          st.success("Sin números de Cliente repetidos en usuarios.")
        else:
          st.warning(
              f"Se encontraron **{len(df_dup_cliente_u):,}** números de"
              " Cliente repetidos."
          )
          st.dataframe(df_dup_cliente_u, use_container_width=True, height=240)

      with col_u_dup2:
        st.markdown(
            "##### 👤 `Cliente` repetidos en `medidores_inteligentes`:"
        )
        if df_dup_cliente_m.empty:
          st.success(
              "Sin números de Cliente repetidos en medidores_inteligentes."
          )
        else:
          st.warning(
              f"Se encontraron **{len(df_dup_cliente_m):,}** números de"
              " Cliente repetidos."
          )
          st.dataframe(df_dup_cliente_m, use_container_width=True, height=240)

      st.markdown(
          "<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True
      )

      col_s_dup1, col_s_dup2 = st.columns(2)
      with col_s_dup1:
        st.markdown(
            "##### 🔢 Números de Serie (`_Serie`) repetidos en"
            " `usuarios_miaa_conmedidor`:"
        )
        if df_dup_serie_u.empty:
          st.success("Sin números de serie (`_Serie`) repetidos en usuarios.")
        else:
          st.warning(
              f"Se encontraron **{len(df_dup_serie_u):,}** números de serie"
              " (`_Serie`) repetidos."
          )
          st.dataframe(df_dup_serie_u, use_container_width=True, height=240)

      with col_s_dup2:
        st.markdown(
            "##### 🔢 Números de Serie (`serie`) repetidos en"
            " `medidores_inteligentes`:"
        )
        if df_dup_serie_m.empty:
          st.success(
              "Sin números de serie repetidos en medidores_inteligentes."
          )
        else:
          st.warning(
              f"Se encontraron **{len(df_dup_serie_m):,}** números de serie"
              " repetidos."
          )
          st.dataframe(df_dup_serie_m, use_container_width=True, height=240)

    st.markdown(
        "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
    )

    st.markdown(
        "##### 📊 Cantidad de registros en `medidores_inteligentes` por"
        " etapa:"
    )
    st.dataframe(df_etapas_mi, use_container_width=True)

    st.markdown(
        "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
    )

    st.markdown(
        "##### 📋 Medidores de `medidores_inteligentes` que NO aparecen en"
        " `usuarios_miaa_conmedidor`:"
    )
    if df_ausentes_usuarios.empty:
      st.success(
          "Todos los medidores de `medidores_inteligentes` aparecen en"
          " `usuarios_miaa_conmedidor`."
      )
    else:
      st.warning(
          f"Cantidad de medidores que NO aparecen en"
          f" `usuarios_miaa_conmedidor`: **{len(df_ausentes_usuarios):,}**"
      )
      st.dataframe(
          df_ausentes_usuarios, use_container_width=True, height=320
      )

    st.markdown(
        "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
    )

    st.markdown(
        "##### ⚠️ Registros con `etapa = '2'` en `usuarios_miaa_conmedidor`"
        " y `etapa = '1'` en `medidores_inteligentes`:"
    )
    if df_u2_m1.empty:
      st.info(
          "No hay registros que cumplan exactamente `usuarios.etapa = '2'` y"
          " `medidores_inteligentes.etapa = '1'`."
      )
    else:
      st.warning(
          f"Se encontraron **{len(df_u2_m1):,}** registros en"
          " `usuarios_miaa_conmedidor` con etapa `'2'` que en"
          " `medidores_inteligentes` están en etapa `'1'`."
      )
      st.dataframe(df_u2_m1, use_container_width=True, height=300)

  st.markdown(
      "<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True
  )

  with st.container(border=True):
    st.markdown(
        "#### 🔄 Alinear Etapa en `medidores_inteligentes` donde"
        " `usuarios_miaa_conmedidor` está en Etapa '2' y `medidores_inteligentes`"
        " en Etapa '1'"
    )
    confirmar_alinear_etapa = st.checkbox(
        "⚠️ Confirmo que deseo actualizar `etapa = '2'` en"
        " `medidores_inteligentes` para los registros que ya están en"
        " `etapa = '2'` en `usuarios_miaa_conmedidor` y en `etapa = '1'` en"
        " `medidores_inteligentes`",
        key="chk_confirmar_alinear_u2_m1",
    )
    if st.button(
        "Actualizar medidores_inteligentes a etapa = '2' (casos etapa 1 -> 2)",
        type="primary",
        key="btn_alinear_u2_m1",
        use_container_width=True,
    ):
      if not confirmar_alinear_etapa:
        st.error(
            "Debes marcar la casilla de confirmación para aplicar la"
            " actualización."
        )
      else:
        try:
          engine_pg = obtener_motor_postgres()
          query_alinear = text("""
                        UPDATE "Medidores"."medidores_inteligentes" AS m
                        SET etapa = '2'
                        FROM "Usuarios"."usuarios_miaa_conmedidor" AS u
                        WHERE (
                            (
                                TRIM(CAST(u."Cliente" AS TEXT)) = TRIM(CAST(m.cliente AS TEXT))
                                AND m.cliente IS NOT NULL
                                AND TRIM(CAST(m.cliente AS TEXT)) NOT IN ('', 'none', 'nan', 'null', 'None', 'NaN', '0')
                            )
                            OR (
                                TRIM(CAST(u."_Serie" AS TEXT)) = TRIM(CAST(m.serie AS TEXT))
                                AND m.serie IS NOT NULL
                                AND TRIM(CAST(m.serie AS TEXT)) NOT IN ('', 'none', 'nan', 'null', 'None', 'NaN', '0')
                            )
                        )
                          AND TRIM(CAST(u.etapa AS TEXT)) = '2'
                          AND TRIM(CAST(m.etapa AS TEXT)) = '1'
                    """)
          with engine_pg.connect() as conn_al:
            res_al = conn_al.execute(query_alinear)
            conn_al.commit()
            filas_al = res_al.rowcount if hasattr(res_al, "rowcount") else 0

          agregar_log(
              f"🔄 [ALINEACIÓN ETAPA] Se actualizaron {filas_al:,} registros"
              " en medidores_inteligentes a etapa = '2'.",
              consola_placeholder=consola_placeholder,
          )
          st.success(
              f"¡Se actualizaron **{filas_al:,}** registros en"
              " `medidores_inteligentes` a etapa `'2'`!"
          )
          st.session_state.auditoria_tab4_data = None
          st.rerun()
        except Exception as e:
          st.error(f"Error al alinear etapas: {e}")
