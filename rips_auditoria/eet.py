"""Equipos Extramurales en Territorio (EET) de Nueva EPS: frecuencias de CUPS mes a mes con el modelo de la propuesta.

Modelo (lo negociado): la lista de CUPS con grupo, ruta, eventos y valor por municipio y régimen.

* **Excel de propuesta** (p. ej. «PROPUESTA MUNICIPIO DE FORTUL CONTRIBUTIVO - NUEVA EPS.xlsx»): hoja
  «FORTUL CONTRIBUTIVO» con ``CODIGOCUP``, ``DESCRIPCIONCUP``, ``GRUPO``, ``RUTA``, ``EVENTOS``,
  ``VALOR UNITARIO`` (y ``TOTALES``). Municipio y régimen salen del nombre de la hoja.
* **Acta de negociación EET** (Word .docx): una tabla por municipio (``CodigoCUP``, ``DescripcionCUP``,
  ``Grupo``, ``Ruta``, ``eventos``, ``Valor Extramural``) precedida por el nombre del municipio y la tabla de
  población, número de equipos y valor de los EAE. El régimen sale de «Régimen:» y el plazo de «Plazo pactado».

Los eventos y el valor del modelo son **mensuales** (confirmado por la ESE): la meta del período es eventos ×
meses analizados, sin límite de plazo (el contrato se prorrogó después de los 12 meses iniciales).

Ejecución (lo que dicen los RIPS JSON de Drive): atenciones de **Nueva EPS** (NIT o nombre de la FEV) en
modalidad **extramural** (``modalidadGrupoServicioTecSal`` 02 unidad móvil, 03 domiciliaria, 04 jornada de
salud; configurable), separadas por **régimen** con ``tipoUsuario`` (01-03 contributivo, 04 subsidiado) y por
**municipio** con la sede (``nota_tecnica.SEDES_MUNICIPIO``). Por CUPS y mes: eventos (cantidad), pacientes
únicos y valor facturado; frente al modelo: % de cumplimiento, valor a tarifa de la propuesta, proyección a 12
meses y frecuencia por 1.000 afiliados (si el modelo trae la población).
"""

from __future__ import annotations

import datetime as dt
import html
import json
import re
import unicodedata
import zipfile
from pathlib import Path

import pandas as pd

from .catalogo_cups import normalizar_codigo
from .config import carpeta_datos

MODALIDADES = {"01": "Intramural", "02": "Extramural unidad móvil", "03": "Extramural domiciliaria",
               "04": "Extramural jornada de salud", "06": "Telemedicina interactiva", "07": "Telemedicina no interactiva",
               "08": "Telexperticia", "09": "Telemonitoreo"}
EXTRAMURALES = ["02", "03", "04"]
REGIMEN_USUARIO = {"01": "CONTRIBUTIVO", "02": "CONTRIBUTIVO", "03": "CONTRIBUTIVO", "04": "SUBSIDIADO"}
MUNICIPIOS = ["ARAUQUITA", "TAME", "FORTUL", "SARAVENA", "ARAUCA", "CRAVO NORTE", "PUERTO RONDON"]
# Código DANE del municipio de residencia del afiliado (codMunicipioResidencia del JSON) -> municipio
DANE = {"81001": "ARAUCA", "81065": "ARAUQUITA", "81220": "CRAVO NORTE", "81300": "FORTUL", "81591": "PUERTO RONDON",
        "81736": "SARAVENA", "81794": "TAME"}
VARIOS = "VARIOS"  # JSON unificado con varios municipios: el municipio sale de cada atención
NUEVA_EPS = {"textos": ["NUEVA EPS", "NUEVA EMPRESA PROMOTORA"], "nits": ["900156264"]}
COLS_MODELO = ["regimen", "municipio", "codigo", "descripcion", "grupo", "ruta", "eventos", "valor_unitario"]


def _n(t) -> str:
    t = unicodedata.normalize("NFKD", str(t if t is not None else "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]+", " ", t).strip()


def _num(v) -> float:
    if v is None:
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    t = re.sub(r"[^0-9,.\-]", "", str(v))
    if t.count(".") > 1 or (t.count(".") == 1 and "," not in t and len(t.split(".")[1]) == 3):
        t = t.replace(".", "")  # 16.851.750 -> 16851750
    t = t.replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return 0.0


def _regimen_de(texto: str) -> str:
    n = _n(texto)
    return "CONTRIBUTIVO" if "CONTRIBUTIVO" in n else "SUBSIDIADO" if "SUBSIDIADO" in n else ""


def _municipio_de(texto: str) -> str:
    n = _n(texto)
    return next((m for m in sorted(MUNICIPIOS, key=len, reverse=True) if re.search(rf"\b{m}\b", n)), "")


# ---------------------------------------------------------------------------
# Modelo de la propuesta
# ---------------------------------------------------------------------------

def _filas_tabla(filas: list[list], regimen: str, municipio: str) -> list[dict]:
    """Filas de una tabla con encabezado CodigoCUP / Descripción / Grupo / Ruta / eventos / valor."""
    if not filas:
        return []
    enc = [_n(x) for x in filas[0]]

    def col(*claves):
        return next((j for j, n in enumerate(enc) if any(k in n for k in claves)), None)

    c_cod, c_des, c_gru, c_rut = col("CODIGOCUP", "CODIGO"), col("DESCRIP"), col("GRUPO"), col("RUTA")
    c_ev, c_vu, c_vt = col("EVENTOS"), col("VALOR UNITARIO"), col("VALOR EXTRAMURAL", "TOTAL")
    if c_cod is None or c_ev is None:
        return []
    salida = []
    for f in filas[1:]:
        cod = normalizar_codigo(f[c_cod] if c_cod < len(f) else "")
        if not cod or not re.search(r"\d", cod):
            continue
        ev = _num(f[c_ev]) if c_ev < len(f) else 0.0
        vu = _num(f[c_vu]) if c_vu is not None and c_vu < len(f) else 0.0
        if not vu and c_vt is not None and c_vt < len(f) and ev:
            vu = _num(f[c_vt]) / ev  # el acta trae el valor total del código
        salida.append({"regimen": regimen, "municipio": municipio, "codigo": cod,
                       "descripcion": re.sub(r"\s+", " ", str(f[c_des] if c_des is not None else "")).strip(),
                       "grupo": str(f[c_gru] if c_gru is not None else "").strip(),
                       "ruta": str(f[c_rut] if c_rut is not None else "").strip(), "eventos": ev, "valor_unitario": vu})
    return salida


def _leer_xlsx(ruta: Path, regimen: str, municipio: str) -> tuple[list[dict], list[dict]]:
    import openpyxl

    wb = openpyxl.load_workbook(ruta, data_only=True)
    filas, metas = [], []
    for ws in wb.worksheets:
        valores = [list(r) for r in ws.iter_rows(values_only=True)]
        i = next((k for k, r in enumerate(valores[:20]) if any("CODIGOCUP" in _n(x).replace(" ", "") for x in r)), None)
        if i is None:
            continue
        reg = regimen or _regimen_de(ws.title) or _regimen_de(ruta.name)
        mun = municipio or _municipio_de(ws.title) or _municipio_de(ruta.name)
        f = _filas_tabla(valores[i:], reg, mun)
        if f:
            filas += f
            metas.append({"regimen": reg, "municipio": mun, "poblacion": None, "equipos": None,
                          "valor_eae": sum(x["eventos"] * x["valor_unitario"] for x in f), "meses": 12})
    return filas, metas


def _leer_docx(ruta: Path, regimen: str, municipio: str) -> tuple[list[dict], list[dict]]:
    x = zipfile.ZipFile(ruta).read("word/document.xml").decode("utf-8")

    def texto(frag: str) -> str:
        return html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", " ", frag))).strip()

    def celdas(tbl: str) -> list[list[str]]:
        return [[texto(c) for c in re.findall(r"<w:tc>.*?</w:tc>", tr, re.S)]
                for tr in re.findall(r"<w:tr[ >].*?</w:tr>", tbl, re.S)]

    plano = texto(x)
    reg_doc = regimen or _regimen_de(re.search(r"R[ée]gimen:?\s*([A-Za-zé]+)", plano).group(1)
                                     if re.search(r"R[ée]gimen:?\s*([A-Za-zé]+)", plano) else "") or "SUBSIDIADO"
    m = re.search(r"[Pp]lazo pactado[^0-9]{0,80}?(\d{1,2})\s*mes", plano)
    meses = int(m.group(1)) if m else 12
    filas, metas, mun_actual, info = [], [], municipio, {}
    for bloque in re.finditer(r"<w:tbl>.*?</w:tbl>|<w:p[ >].*?</w:p>", x, re.S):
        frag = bloque.group(0)
        if frag.startswith("<w:p"):
            t = texto(frag)
            if not municipio and t and len(t) <= 40 and _municipio_de(t) and _n(t) == _municipio_de(t):
                mun_actual, info = _municipio_de(t), {}
            continue
        tabla = celdas(frag)
        if tabla and _n(tabla[0][0]) == "ITEM":  # población, equipos y valor del municipio
            for f in tabla[1:]:
                if len(f) >= 2:
                    k = _n(f[0])
                    if k.startswith("POBLACION"):  # no «TIPO DE POBLACIÓN»
                        info["poblacion"] = _num(f[1])
                    elif "EQUIPOS" in k:
                        info["equipos"] = _num(f[1])
                    elif "TOTAL" in k:
                        info["valor_eae"] = _num(f[1])
            continue
        f = _filas_tabla(tabla, reg_doc, mun_actual or "")
        if f:
            filas += f
            metas.append({"regimen": reg_doc, "municipio": mun_actual or "", "poblacion": info.get("poblacion"),
                          "equipos": info.get("equipos"),
                          "valor_eae": info.get("valor_eae") or sum(r["eventos"] * r["valor_unitario"] for r in f),
                          "meses": meses})
    return filas, metas


def leer_modelo(ruta: str | Path, regimen: str = "", municipio: str = "") -> tuple[pd.DataFrame, list[dict]]:
    """Lee la propuesta (xlsx) o el acta (docx): (CUPS por régimen y municipio, datos de cada municipio)."""
    ruta = Path(ruta)
    regimen, municipio = _regimen_de(regimen), _municipio_de(municipio)
    if ruta.suffix.lower() == ".docx":
        filas, metas = _leer_docx(ruta, regimen, municipio)
    elif ruta.suffix.lower() in (".xlsx", ".xlsm"):
        filas, metas = _leer_xlsx(ruta, regimen, municipio)
    else:
        raise ValueError("El modelo debe ser el Excel de la propuesta (.xlsx) o el acta de negociación (.docx).")
    if not filas:
        raise ValueError("No se encontró la tabla de CUPS (CodigoCUP, Descripción, Grupo, Ruta, eventos, valor).")
    df = pd.DataFrame(filas, columns=COLS_MODELO)
    if (df["municipio"] == "").any() or (df["regimen"] == "").any():
        raise ValueError("No se pudo saber el municipio o el régimen de la propuesta: indíquelos al cargarla.")
    return df.drop_duplicates(["regimen", "municipio", "codigo"]).reset_index(drop=True), metas


def carpeta_eet() -> Path:
    return carpeta_datos() / "eet"


def _leer_json(nombre: str, defecto):
    try:
        return json.loads((carpeta_eet() / nombre).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defecto


def _guardar_json(nombre: str, datos) -> None:
    ruta = carpeta_eet() / nombre
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(ruta)


def guardar_modelo(ruta: str | Path, regimen: str = "", municipio: str = "") -> list[dict]:
    """Guarda el modelo: reemplaza sólo los municipio-régimen que trae el archivo."""
    df, metas = leer_modelo(ruta, regimen, municipio)
    actual = _leer_json("modelos.json", {"cups": [], "municipios": []})
    claves = {(m["regimen"], m["municipio"]) for m in metas}
    cups = [r for r in actual["cups"] if (r["regimen"], r["municipio"]) not in claves] + df.to_dict("records")
    hoy = dt.datetime.now().isoformat(timespec="seconds")
    muni = [m for m in actual["municipios"] if (m["regimen"], m["municipio"]) not in claves] + [
        {**m, "archivo": Path(ruta).name, "cargado": hoy,
         "codigos": int(((df["regimen"] == m["regimen"]) & (df["municipio"] == m["municipio"])).sum())} for m in metas]
    _guardar_json("modelos.json", {"cups": cups, "municipios": muni})
    return muni


def modelos() -> tuple[pd.DataFrame, list[dict]]:
    d = _leer_json("modelos.json", {"cups": [], "municipios": []})
    return pd.DataFrame(d["cups"], columns=COLS_MODELO), d["municipios"]


def eliminar_modelo(regimen: str, municipio: str) -> None:
    d = _leer_json("modelos.json", {"cups": [], "municipios": []})
    d["cups"] = [r for r in d["cups"] if (r["regimen"], r["municipio"]) != (regimen, municipio)]
    d["municipios"] = [m for m in d["municipios"] if (m["regimen"], m["municipio"]) != (regimen, municipio)]
    _guardar_json("modelos.json", d)


# ---------------------------------------------------------------------------
# Ejecución: atenciones extramurales de Nueva EPS
# ---------------------------------------------------------------------------

def es_nueva_eps(at: pd.DataFrame) -> pd.Series:
    nom = at["nombre_entidad"].fillna("").map(_n)
    nit = at["cod_entidad"].fillna("").astype(str).str.replace(r"\D", "", regex=True).str[:9]
    return nom.map(lambda x: any(t in x for t in NUEVA_EPS["textos"])) | nit.isin(NUEVA_EPS["nits"])


def mes_de(texto) -> str | None:
    """'2026-01', '01/01/2026', '2026-01-15', '1/2026' -> '2026-01' (None si no se entiende)."""
    t = str(texto or "").strip()
    if not t:
        return None
    for patron, orden in ((r"^(\d{4})[-/](\d{1,2})(?:[-/]\d{1,2})?$", "am"), (r"^\d{1,2}[-/](\d{1,2})[-/](\d{4})$", "ma"),
                          (r"^(\d{1,2})[-/](\d{4})$", "ma")):
        m = re.match(patron, t)
        if m:
            a, mes = (m.group(1), m.group(2)) if orden == "am" else (m.group(2), m.group(1))
            if 1 <= int(mes) <= 12:
                return f"{int(a):04d}-{int(mes):02d}"
    return None


def filtrar_eet(at: pd.DataFrame, modalidades=None, sedes_municipio: dict | None = None,
                todas_son_eet: bool = False, sin_fev_es_nueva_eps: bool = False) -> pd.DataFrame:
    """Atenciones extramurales de Nueva EPS con régimen, municipio y mes.

    * ``sin_fev_es_nueva_eps`` (JSON cargados en la pestaña como de los EET de Nueva EPS): los que no traen la FEV
      (XML) se toman como de Nueva EPS.
    * ``todas_son_eet``: además, no se filtra por modalidad (todas sus atenciones son de los EET)."""
    from .nota_tecnica import SEDES_MUNICIPIO, municipio_de_sede

    modalidades = [str(m).zfill(2) if str(m) else "" for m in (modalidades or EXTRAMURALES)]
    if at.empty:
        return at.assign(regimen=[], municipio=[], mes=[], codigo=[], paciente=[])
    eps = es_nueva_eps(at)
    if todas_son_eet or sin_fev_es_nueva_eps:
        eps = eps | ((at["nombre_entidad"].fillna("") == "") & (at["cod_entidad"].fillna("") == ""))
    d = at[eps if todas_son_eet else eps & at["modalidad"].fillna("").isin(modalidades)].copy()
    d["regimen"] = d["tipo_usuario"].fillna("").map(lambda t: REGIMEN_USUARIO.get(t, f"OTRO ({t or 'sin tipo'})"))
    mapa = {**SEDES_MUNICIPIO, **(sedes_municipio or {})}
    por_sede = d["sede"].fillna("").map({s: municipio_de_sede(s, MUNICIPIOS, mapa) for s in d["sede"].fillna("").unique()})
    # sin municipio por la sede (p. ej. JSON unificado de varios municipios): el de residencia del afiliado (DANE)
    dane = (d["municipio_residencia"] if "municipio_residencia" in d else pd.Series("", index=d.index)).fillna("")
    por_dane = dane.astype(str).str.replace(r"\D", "", regex=True).str[-5:].map(DANE)
    d["municipio"] = por_sede.where(por_sede != "", por_dane).fillna("SIN MUNICIPIO")
    d["fecha"] = pd.to_datetime(d["fecha"], errors="coerce")
    d["mes"] = d["fecha"].dt.strftime("%Y-%m")
    d["codigo"] = d["codigo_rips"].map(normalizar_codigo)
    d["paciente"] = d["tipo_id"].fillna("") + "-" + d["num_id"].fillna("")
    d = d[d["mes"].notna() & (d["nota"].fillna("") != "NC")]
    return d.reset_index(drop=True)


def calcular(at: pd.DataFrame, modelo: pd.DataFrame | None = None, municipios: list[dict] | None = None,
             desde: str | None = None, hasta: str | None = None, modalidades=None,
             sedes_municipio: dict | None = None, municipio: str | None = None, todas_son_eet: bool = False,
             sin_fev_es_nueva_eps: bool = False) -> dict:
    """Frecuencias de CUPS por régimen y municipio, mes a mes, frente al modelo de la propuesta.
    Con ``municipio`` sólo se calcula ese municipio (sus dos regímenes)."""
    if modelo is None:
        modelo, municipios = modelos()
    municipios = municipios or []
    desde, hasta = mes_de(desde) if desde else None, mes_de(hasta) if hasta else None
    d = filtrar_eet(at, modalidades, sedes_municipio, todas_son_eet, sin_fev_es_nueva_eps or todas_son_eet)
    if desde:
        d = d[d["mes"] >= desde]
    if hasta:
        d = d[d["mes"] <= hasta]
    municipio = _municipio_de(municipio or "") or (municipio or "").strip().upper()
    if municipio:
        d = d[d["municipio"] == municipio]
        modelo = modelo[modelo["municipio"] == municipio]
    meses = sorted(d["mes"].unique()) if len(d) else []
    if meses:
        meses = [str(p) for p in pd.period_range(meses[0], meses[-1], freq="M")]
    grupos = sorted(set(zip(d["regimen"], d["municipio"], strict=False))
                    | set(zip(modelo["regimen"], modelo["municipio"], strict=False)))
    info = {(m["regimen"], m["municipio"]): m for m in municipios}
    tablas, resumen = {}, []
    for reg, mun in grupos:
        g = d[(d["regimen"] == reg) & (d["municipio"] == mun)]
        mo = modelo[(modelo["regimen"] == reg) & (modelo["municipio"] == mun)].set_index("codigo")
        m = info.get((reg, mun), {})
        meses_contrato = 1.0  # eventos del modelo = eventos por mes
        ev = (g.groupby(["codigo", "mes"])["cantidad"].sum().unstack("mes").reindex(columns=meses).fillna(0)
              if len(g) else pd.DataFrame(columns=meses))
        codigos = list(mo.index) + sorted(set(ev.index) - set(mo.index))
        ev = ev.reindex(codigos).fillna(0)
        pac = g.groupby("codigo")["paciente"].nunique().reindex(codigos).fillna(0)
        val = g.groupby("codigo")["valor"].sum().reindex(codigos).fillna(0)
        t = pd.DataFrame({"codigo": codigos})
        t["descripcion"] = [mo["descripcion"].get(c, "") if c in mo.index else "" for c in codigos]
        t["grupo"] = [mo["grupo"].get(c, "") if c in mo.index else "FUERA DE LA PROPUESTA" for c in codigos]
        t["ruta"] = [mo["ruta"].get(c, "") if c in mo.index else "" for c in codigos]
        t["eventos_propuesta"] = [float(mo["eventos"].get(c, 0)) if c in mo.index else 0.0 for c in codigos]
        t["valor_unitario"] = [float(mo["valor_unitario"].get(c, 0)) if c in mo.index else 0.0 for c in codigos]
        for mes in meses:
            t[mes] = ev[mes].values if mes in ev else 0.0
        t["total_ejecutado"] = ev.sum(axis=1).values if len(meses) else 0.0
        t["pacientes_unicos"] = pac.values
        t["valor_facturado_rips"] = val.values
        n = max(len(meses), 1)
        t["promedio_mes"] = t["total_ejecutado"] / n
        t["meses_contrato"] = meses_contrato
        t["meta_periodo"] = t["eventos_propuesta"] / meses_contrato * n
        t["cumplimiento_pct"] = (t["total_ejecutado"] / t["meta_periodo"] * 100).where(t["meta_periodo"] > 0)
        t["valor_ejecutado_tarifa"] = t["total_ejecutado"] * t["valor_unitario"]
        t["eventos_proyectados_12m"] = t["promedio_mes"] * 12
        t["valor_proyectado_12m"] = t["eventos_proyectados_12m"] * t["valor_unitario"]
        pob = float(m.get("poblacion") or 0)
        t["frecuencia_x1000"] = (t["eventos_proyectados_12m"] / pob * 1000) if pob else None
        clave = f"{reg} · {mun}"
        tablas[clave] = t
        con_meta = t["meta_periodo"] > 0
        resumen.append({
            "clave": clave, "regimen": reg, "municipio": mun, "poblacion": m.get("poblacion"), "equipos": m.get("equipos"),
            "valor_eae_propuesta": m.get("valor_eae"),
            "valor_eae_periodo": (m.get("valor_eae") or 0) * max(len(meses), 1) if m.get("valor_eae") else None,
            "codigos_propuesta": int(len(mo)),
            "codigos_con_atenciones": int((t["total_ejecutado"] > 0).sum()),
            "codigos_fuera_propuesta": int((t["grupo"] == "FUERA DE LA PROPUESTA").sum()),
            "atenciones": float(t["total_ejecutado"].sum()), "pacientes_unicos": int(g["paciente"].nunique()),
            "cumplimiento_pct": (float(t.loc[con_meta, "total_ejecutado"].sum() / t.loc[con_meta, "meta_periodo"].sum() * 100)
                                 if con_meta.any() and t.loc[con_meta, "meta_periodo"].sum() else None),
            "valor_ejecutado_tarifa": float(t["valor_ejecutado_tarifa"].sum()),
            "valor_facturado_rips": float(t["valor_facturado_rips"].sum()),
            "valor_proyectado_12m": float(t["valor_proyectado_12m"].sum()),
            "con_modelo": bool(len(mo)),
        })
    sin_mun = sorted(set(d.loc[d["municipio"] == "SIN MUNICIPIO", "sede"]))
    return {"meses": meses, "tablas": tablas, "resumen": resumen, "atenciones": d, "municipio": municipio or "TODOS",
            "sedes_sin_municipio": sin_mun, "modalidades": [str(x).zfill(2) for x in (modalidades or EXTRAMURALES)],
            "por_modalidad": d.groupby("modalidad")["cantidad"].sum().rename(lambda k: f"{k} {MODALIDADES.get(k, '')}")
                              .to_dict() if len(d) else {}}


# ---------------------------------------------------------------------------
# Excel con el modelo de la propuesta
# ---------------------------------------------------------------------------

class _Fila(dict):
    __getattr__ = dict.__getitem__


def exportar(calc: dict, ruta: str | Path) -> Path:
    import xlsxwriter
    from xlsxwriter.utility import xl_col_to_name, xl_rowcol_to_cell

    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    wb = xlsxwriter.Workbook(str(ruta), {"strings_to_numbers": False, "nan_inf_to_errors": True})
    tit = wb.add_format({"bold": True, "font_size": 14, "font_color": "#0E6B16"})
    sub = wb.add_format({"italic": True, "font_color": "#5F6B63"})
    enc = wb.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": "#18A020", "border": 1, "text_wrap": True,
                         "valign": "vcenter"})
    enc_mes = wb.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": "#A01038", "border": 1, "align": "center"})
    num = wb.add_format({"num_format": "#,##0.##", "border": 1, "border_color": "#DCE3DD"})
    pes = wb.add_format({"num_format": "$ #,##0", "border": 1, "border_color": "#DCE3DD"})
    pct = wb.add_format({"num_format": "0.0%", "border": 1, "border_color": "#DCE3DD"})
    txt = wb.add_format({"border": 1, "border_color": "#DCE3DD", "text_wrap": True, "valign": "top"})
    tot = wb.add_format({"bold": True, "num_format": "#,##0.##", "bg_color": "#E8F6E9", "border": 1})
    totp = wb.add_format({"bold": True, "num_format": "$ #,##0", "bg_color": "#E8F6E9", "border": 1})
    fuera = wb.add_format({"border": 1, "border_color": "#DCE3DD", "bg_color": "#FFF6D5"})
    meses = calc["meses"]

    w = wb.add_worksheet("Resumen EET")
    w.write(0, 0, "Equipos Extramurales en Territorio (EET) · Nueva EPS · frecuencias por CUPS frente a la propuesta", tit)
    w.write(1, 0, f"Municipio: {calc.get('municipio', 'TODOS')} · período {meses[0] if meses else '—'} a "
                  f"{meses[-1] if meses else '—'} · modalidades "
                  f"{', '.join(calc['modalidades'])} · generado {dt.datetime.now():%Y-%m-%d %H:%M}", sub)
    cols = [("regimen", "Régimen"), ("municipio", "Municipio"), ("poblacion", "Población"), ("equipos", "N.º equipos"),
            ("valor_eae_propuesta", "Valor EAE mes (propuesta)"), ("valor_eae_periodo", "Valor EAE del período"),
            ("codigos_propuesta", "CUPS propuesta"),
            ("codigos_con_atenciones", "CUPS con atenciones"), ("codigos_fuera_propuesta", "CUPS fuera de la propuesta"),
            ("atenciones", "Eventos ejecutados"), ("pacientes_unicos", "Pacientes únicos"),
            ("cumplimiento_pct", "% cumplimiento eventos"), ("valor_ejecutado_tarifa", "Valor ejecutado (tarifa propuesta)"),
            ("valor_facturado_rips", "Valor facturado RIPS"), ("valor_proyectado_12m", "Valor proyectado 12 meses")]
    w.write_row(3, 0, [c[1] for c in cols], enc)
    for i, r in enumerate(calc["resumen"], start=4):
        for j, (k, _e) in enumerate(cols):
            v = r.get(k)
            if v is None:
                continue
            f = pes if k.startswith("valor") else pct if k == "cumplimiento_pct" else num if isinstance(v, (int, float)) else txt
            w.write(i, j, v / 100 if k == "cumplimiento_pct" else v, f)
    w.set_column(0, 1, 16)
    w.set_column(2, len(cols), 15)
    fila = 6 + len(calc["resumen"])
    if calc["sedes_sin_municipio"]:
        w.write(fila, 0, "Sedes sin municipio (no entran en ningún municipio): " + ", ".join(calc["sedes_sin_municipio"]), sub)
        fila += 1
    w.write(fila, 0, "Eventos ejecutados = cantidad de los servicios extramurales de Nueva EPS en los RIPS JSON. Meta del "
                     "período = eventos mensuales de la propuesta × meses analizados.", sub)

    for clave, t in calc["tablas"].items():
        ws = wb.add_worksheet(re.sub(r"[\[\]:*?/\\]", "", clave.replace(" · ", " "))[:31])
        ws.write(0, 0, f"Nueva EPS EET {clave} · modelo de la propuesta con lo ejecutado mes a mes", tit)
        base = ["CODIGOCUP", "DESCRIPCIONCUP", "GRUPO", "RUTA", "EVENTOS MES (PROPUESTA)", "VALOR UNITARIO",
                "TOTALES MES (PROPUESTA)"]
        fin = ["TOTAL EJECUTADO", "PACIENTES ÚNICOS", "PROMEDIO MES", "META DEL PERÍODO", "% CUMPLIMIENTO",
               "VALOR EJECUTADO (TARIFA)", "EVENTOS PROYECTADOS 12 MESES", "VALOR PROYECTADO 12 MESES",
               "FRECUENCIA x 1.000 AFILIADOS", "VALOR FACTURADO RIPS"]
        ws.write_row(2, 0, base, enc)
        for j, mes in enumerate(meses):
            ws.write(2, len(base) + j, mes, enc_mes)
        c0 = len(base) + len(meses)
        ws.write_row(2, c0, fin, enc)
        n_m = max(len(meses), 1)
        for i, fila in enumerate(t.to_dict("records"), start=3):
            r = _Fila(fila)
            fx = fuera if r.grupo == "FUERA DE LA PROPUESTA" else txt
            ws.write_string(i, 0, r.codigo, fx)
            ws.write_string(i, 1, r.descripcion, fx)
            ws.write_string(i, 2, r.grupo, fx)
            ws.write_string(i, 3, r.ruta, fx)
            ws.write_number(i, 4, r.eventos_propuesta, num)
            ws.write_number(i, 5, r.valor_unitario, pes)
            ws.write_formula(i, 6, f"={xl_rowcol_to_cell(i, 4)}*{xl_rowcol_to_cell(i, 5)}", pes,
                             r.eventos_propuesta * r.valor_unitario)
            for j, mes in enumerate(meses):
                ws.write_number(i, len(base) + j, float(fila[mes]), num)
            primera, ultima = xl_rowcol_to_cell(i, len(base)), xl_rowcol_to_cell(i, c0 - 1)
            tot_c = xl_rowcol_to_cell(i, c0)
            ws.write_formula(i, c0, f"=SUM({primera}:{ultima})" if meses else "=0", num, r.total_ejecutado)
            ws.write_number(i, c0 + 1, r.pacientes_unicos, num)
            ws.write_formula(i, c0 + 2, f"={tot_c}/{n_m}", num, r.promedio_mes)
            ws.write_formula(i, c0 + 3, f"={xl_rowcol_to_cell(i, 4)}*{n_m}", num, r.meta_periodo)
            meta_c = xl_rowcol_to_cell(i, c0 + 3)
            ws.write_formula(i, c0 + 4, f'=IF({meta_c}>0,{tot_c}/{meta_c},"")', pct,
                             (r.cumplimiento_pct / 100) if pd.notna(r.cumplimiento_pct) else "")
            ws.write_formula(i, c0 + 5, f"={tot_c}*{xl_rowcol_to_cell(i, 5)}", pes, r.valor_ejecutado_tarifa)
            ws.write_formula(i, c0 + 6, f"={xl_rowcol_to_cell(i, c0 + 2)}*12", num, r.eventos_proyectados_12m)
            ws.write_formula(i, c0 + 7, f"={xl_rowcol_to_cell(i, c0 + 6)}*{xl_rowcol_to_cell(i, 5)}", pes,
                             r.valor_proyectado_12m)
            if r.frecuencia_x1000 is not None and pd.notna(r.frecuencia_x1000):
                ws.write_number(i, c0 + 8, float(r.frecuencia_x1000), num)
            ws.write_number(i, c0 + 9, r.valor_facturado_rips, pes)
        ult = len(t) + 2
        ws.write(ult + 1, 1, "TOTALES", tot)
        for j in [4, 6, *range(len(base), c0 + 2), c0 + 3, c0 + 5, c0 + 6, c0 + 7, c0 + 9]:
            col = xl_col_to_name(j)
            ws.write_formula(ult + 1, j, f"=SUM({col}4:{col}{ult + 1})", totp if j in (6, c0 + 5, c0 + 7, c0 + 9) else tot)
        ws.freeze_panes(3, 2)
        ws.autofilter(2, 0, ult, c0 + len(fin) - 1)
        ws.set_column(0, 0, 11)
        ws.set_column(1, 1, 52)
        ws.set_column(2, 3, 20)
        ws.set_column(4, c0 + len(fin), 13)
    comp = calc.get("comparacion")
    if comp:
        for nombre, tabla in (("Comparación CUPS EET-Drive", comp["cups"]), ("Comparación facturas", comp["facturas"])):
            wc = wb.add_worksheet(nombre[:31])
            cols_c = list(tabla.columns)
            wc.write_row(0, 0, [c.upper().replace("_", " ") for c in cols_c], enc)
            for i, fila in enumerate(tabla.itertuples(index=False, name=None), start=1):
                for j, v in enumerate(fila):
                    if v is None or (isinstance(v, float) and pd.isna(v)):
                        continue
                    (wc.write_number if isinstance(v, (int, float)) else wc.write_string)(
                        i, j, v if isinstance(v, (int, float)) else str(v))
            wc.autofilter(0, 0, max(len(tabla), 1), max(len(cols_c) - 1, 0))
            wc.freeze_panes(1, 0)
            wc.set_column(0, len(cols_c), 18)
    # Atenciones (detalle) para auditar cada cifra
    d = calc["atenciones"]
    wd = wb.add_worksheet("Atenciones EET")
    cols_d = ["regimen", "municipio", "sede", "mes", "fecha", "codigo", "cantidad", "valor", "modalidad", "tipo_usuario",
              "tipo_id", "num_id", "factura", "contrato_fev", "zona"]
    wd.write_row(0, 0, [c.upper() for c in cols_d], enc)
    for i, r in enumerate(d[cols_d].itertuples(index=False, name=None), start=1):
        for j, v in enumerate(r):
            if isinstance(v, pd.Timestamp):
                v = v.strftime("%Y-%m-%d")
            if v is None or (isinstance(v, float) and pd.isna(v)):
                continue
            (wd.write_number if isinstance(v, (int, float)) else wd.write_string)(i, j, v if isinstance(v, (int, float)) else str(v))
    wd.autofilter(0, 0, max(len(d), 1), len(cols_d) - 1)
    wd.freeze_panes(1, 0)
    wb.close()
    return ruta


# ---------------------------------------------------------------------------
# JSON de los EET cargados en la pestaña (por municipio)
# ---------------------------------------------------------------------------

def carpeta_json() -> Path:
    return carpeta_eet() / "json"


def json_cargados() -> list[dict]:
    """Por municipio: cuántos JSON, XML y ZIP de los EET hay cargados en la pestaña."""
    salida = []
    if carpeta_json().exists():
        for d in sorted(x for x in carpeta_json().iterdir() if x.is_dir()):
            archivos = [f for f in d.rglob("*") if f.is_file()]
            salida.append({"municipio": d.name, "json": sum(f.suffix.lower() == ".json" for f in archivos),
                           "xml": sum(f.suffix.lower() == ".xml" for f in archivos),
                           "zip": sum(f.suffix.lower() == ".zip" for f in archivos)})
    return salida


def quitar_json(municipio: str) -> None:
    import shutil

    destino = (carpeta_json() / municipio).resolve()
    if carpeta_json().resolve() in destino.parents:
        shutil.rmtree(destino, ignore_errors=True)


def atenciones_cargadas(municipio: str | None = None):
    """Atenciones de los JSON cargados en la pestaña; la sede es el municipio de la carpeta."""
    from .nota_tecnica import COLS_AT, atenciones_json

    partes = []
    for d in sorted(x for x in carpeta_json().iterdir() if x.is_dir()) if carpeta_json().exists() else []:
        if municipio and d.name != municipio:
            continue
        archivos = sorted(f for f in d.rglob("*") if f.is_file() and f.suffix.lower() in (".json", ".xml", ".zip"))
        if archivos:
            at = atenciones_json(archivos, d.name)
            if len(at):
                partes.append(at)
    return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame(columns=COLS_AT)


# ---------------------------------------------------------------------------
# Comparación: JSON de los EET cargados en la pestaña vs. JSON de Drive
# ---------------------------------------------------------------------------

def _base(at: pd.DataFrame, municipio: str, desde, hasta, **kw) -> pd.DataFrame:
    d = filtrar_eet(at, **kw)
    if desde:
        d = d[d["mes"] >= desde]
    if hasta:
        d = d[d["mes"] <= hasta]
    if municipio:
        d = d[d["municipio"] == municipio]
    return d


def comparar(at_eet: pd.DataFrame, at_drive: pd.DataFrame, desde=None, hasta=None, municipio: str | None = None,
             modalidades=None) -> dict:
    """Lo de los JSON de los EET frente a lo que hay en Drive para Nueva EPS en el mismo municipio y período.

    * Por CUPS y mes: eventos en los JSON de los EET, en Drive como extramurales (modalidades elegidas) y en Drive en
      cualquier modalidad para las mismas facturas.
    * Por factura: si la factura EET está en Drive, con qué modalidad quedó allí y facturas extramurales de Drive que
      no vinieron en los JSON de los EET."""
    desde, hasta = mes_de(desde) if desde else None, mes_de(hasta) if hasta else None
    municipio = _municipio_de(municipio or "") or (municipio or "").strip().upper()
    e = _base(at_eet, municipio, desde, hasta, todas_son_eet=True)
    dx = _base(at_drive, municipio, desde, hasta, modalidades=modalidades)            # Drive extramural
    todas = list(MODALIDADES) + [""]
    dt_ = _base(at_drive, municipio, desde, hasta, modalidades=todas)                 # Drive cualquier modalidad
    llaves = ["regimen", "municipio", "codigo", "mes"]

    def suma(d, nombre):
        return d.groupby(llaves)["cantidad"].sum().rename(nombre) if len(d) else pd.Series(name=nombre, dtype=float)

    fact_eet = set(e["factura"].astype(str).str.upper())
    misma = dt_[dt_["factura"].astype(str).str.upper().isin(fact_eet)]
    cups = pd.concat([suma(e, "eventos_json_eet"), suma(dx, "eventos_drive_extramural"),
                      suma(misma, "eventos_drive_mismas_facturas")], axis=1).fillna(0).reset_index()
    if len(cups):
        cups["diferencia_eet_vs_drive_extramural"] = cups["eventos_json_eet"] - cups["eventos_drive_extramural"]
        cups = cups.sort_values(llaves)
    else:
        cups = pd.DataFrame(columns=[*llaves, "eventos_json_eet", "eventos_drive_extramural",
                                     "eventos_drive_mismas_facturas", "diferencia_eet_vs_drive_extramural"])

    def por_factura(d):
        if not len(d):
            return pd.DataFrame(columns=["factura", "municipio", "mes", "eventos", "modalidades"])
        g = d.assign(factura=d["factura"].astype(str).str.upper()).groupby("factura")
        return g.agg(municipio=("municipio", "first"), mes=("mes", "min"), eventos=("cantidad", "sum"),
                     modalidades=("modalidad", lambda s: ", ".join(sorted({x or "sin dato" for x in s})))).reset_index()

    fe, fd_todas, fd_ext = por_factura(e), por_factura(dt_), por_factura(dx)
    f = fe.merge(fd_todas[["factura", "eventos", "modalidades"]].rename(
        columns={"eventos": "eventos_drive", "modalidades": "modalidad_en_drive"}), on="factura", how="left")
    f["estado"] = f["eventos_drive"].map(lambda v: "NO ESTÁ EN DRIVE" if pd.isna(v) else "EN DRIVE")
    f.loc[(f["estado"] == "EN DRIVE") & (f["eventos_drive"] != f["eventos"]), "estado"] = "EN DRIVE CON OTRA CANTIDAD"
    f.loc[f["estado"].str.startswith("EN DRIVE") & ~f["modalidad_en_drive"].fillna("").str.contains("02|03|04"), "estado"] = \
        "EN DRIVE COMO INTRAMURAL U OTRA MODALIDAD"
    solo_drive = fd_ext[~fd_ext["factura"].isin(set(fe["factura"]))].assign(estado="EXTRAMURAL EN DRIVE, NO ESTÁ EN LOS JSON EET")
    facturas = pd.concat([f.rename(columns={"eventos": "eventos_json_eet"}),
                          solo_drive.rename(columns={"eventos": "eventos_drive", "modalidades": "modalidad_en_drive"})],
                         ignore_index=True)
    cuenta = facturas["estado"].value_counts().to_dict() if len(facturas) else {}
    return {"cups": cups.reset_index(drop=True), "facturas": facturas,
            "resumen": {"municipio": municipio or "TODOS", "facturas_json_eet": int(len(fe)),
                        "eventos_json_eet": float(e["cantidad"].sum()), "eventos_drive_extramural": float(dx["cantidad"].sum()),
                        "eventos_drive_mismas_facturas": float(misma["cantidad"].sum()), "por_estado": cuenta}}


def calcular_y_guardar(at: pd.DataFrame, **kw) -> dict:
    """Calcula, exporta el Excel y deja el resultado como el último de la pestaña. Devuelve ``calc`` con «excel»."""
    calc = calcular(at, **{k: v for k, v in kw.items() if k != "comparacion"})
    if kw.get("comparacion") is not None:
        calc["comparacion"] = kw["comparacion"]
    mun = re.sub(r"[^A-Z0-9]+", "_", calc["municipio"]).strip("_")
    ruta = exportar(calc, carpeta_eet() / f"EET_NUEVA_EPS_{mun}_{dt.datetime.now():%Y%m%d_%H%M}.xlsx")
    _guardar_json("ultimo.json", {**resumen_json(calc), "excel": ruta.name})
    calc["excel"] = ruta
    return calc


def diagnostico(at: pd.DataFrame) -> list[str]:
    """Por qué se cuentan (o no) las atenciones: EPS, modalidad, tipo de usuario, meses y municipio de residencia."""
    if at.empty:
        return ["No hay atenciones en los JSON leídos."]

    def top(serie, n=8):
        v = serie.fillna("").replace("", "(vacío)").value_counts().head(n)
        return ", ".join(f"{k}: {c:,}".replace(",", ".") for k, c in v.items())

    eps = es_nueva_eps(at)
    sin_fev = (at["nombre_entidad"].fillna("") == "") & (at["cod_entidad"].fillna("") == "")
    meses = pd.to_datetime(at["fecha"], errors="coerce").dt.strftime("%Y-%m").dropna()
    mod = at["modalidad"].fillna("").map(lambda m: f"{m} {MODALIDADES.get(m, '')}".strip() if m else "")
    residencia = (at["municipio_residencia"].map(lambda x: DANE.get(str(x)[-5:], x))
                  if "municipio_residencia" in at else pd.Series(dtype=str))
    return [
        f"EPS: Nueva EPS {int(eps.sum()):,} · sin XML de la factura {int(sin_fev.sum()):,} · otra EPS "
        f"{int((~eps & ~sin_fev).sum()):,}".replace(",", "."),
        f"Modalidad: {top(mod)}",
        f"Tipo de usuario: {top(at['tipo_usuario'])}",
        f"Meses: {meses.min() if len(meses) else '—'} a {meses.max() if len(meses) else '—'} ({len(meses):,} con fecha)"
        .replace(",", "."),
        f"Municipio de residencia (DANE): {top(residencia)}",
    ]


def resumen_json(calc: dict) -> dict:
    """Lo que muestra la pestaña (sin el detalle de pacientes)."""
    tablas = {}
    for k, t in calc["tablas"].items():
        t2 = t.copy()
        tablas[k] = json.loads(t2.to_json(orient="records", force_ascii=False))
    comp = calc.get("comparacion")
    if comp:
        comp = {"resumen": comp["resumen"],
                "cups": json.loads(comp["cups"].to_json(orient="records", force_ascii=False)),
                "facturas": json.loads(comp["facturas"].to_json(orient="records", force_ascii=False))}
    return {"meses": calc["meses"], "resumen": calc["resumen"], "tablas": tablas, "municipio": calc.get("municipio", "TODOS"),
            "comparacion": comp,
            "sedes_sin_municipio": calc["sedes_sin_municipio"], "modalidades": calc["modalidades"],
            "por_modalidad": calc["por_modalidad"], "generado": dt.datetime.now().isoformat(timespec="seconds")}


__all__ = ["DANE", "EXTRAMURALES", "MODALIDADES", "VARIOS", "atenciones_cargadas", "calcular", "comparar",
           "diagnostico", "eliminar_modelo", "exportar",
           "filtrar_eet", "guardar_modelo", "json_cargados", "leer_modelo", "mes_de", "modelos", "quitar_json",
           "resumen_json"]
