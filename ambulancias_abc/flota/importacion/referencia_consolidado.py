"""Lectura del consolidado de referencia (informe trimestral o mensual en Excel).

Es el informe que arma el proceso de referencia con el número de remisiones de
cada hospital por mes, en hojas separadas:

| Hoja (por el nombre) | Dimensión | Categorías |
|---|---|---|
| ESPECIALIDAD | ESPECIALIDAD | especialidad a la que se remite |
| DESTINO | DESTINO | hospital destino (San Vicente, Sarare, otro) |
| ... ACOMPAÑA... | ACOMPANAMIENTO | con médico / básico |
| EPS | EPS | EPS o pagador |
| PLACAS / VEHÍCULO | PLACA | ambulancia (placa) |
| COMPARATIVO | FUENTE | remisiones según el formato RYC-FO-015, los sistemas de información y 360 |

Cada hoja trae bloques por hospital: el nombre del hospital en la columna
«SEDE» (solo en la primera fila del bloque), la categoría en la columna
siguiente, un número por mes y una fila TOTAL. La lectura:

* toma los meses del encabezado (primera aparición de cada nombre de mes; las
  columnas «TOTAL Trimestre» y las tablas resumen de la derecha se ignoran);
* deja de leer la hoja cuando aparece una segunda tabla (otra fila «SEDE»);
* compara la suma de las categorías con la fila TOTAL del hospital;
* informa (y no suma) las filas que quedan después del TOTAL sin hospital;
* descarta los meses de un hospital que vienen todos en cero o vacíos (meses
  aún no reportados, como noviembre y diciembre en el informe de octubre).

Solo trae conteos: no hay datos de pacientes.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict

from openpyxl import load_workbook

from . import hallazgo, normalizar
from .referencia import ips_destino_canonica, normalizar_eps, normalizar_especialidad

MESES = {"ENERO": 1, "FEBRERO": 2, "MARZO": 3, "ABRIL": 4, "MAYO": 5, "JUNIO": 6, "JULIO": 7, "AGOSTO": 8,
         "SEPTIEMBRE": 9, "SETIEMBRE": 9, "OCTUBRE": 10, "NOVIEMBRE": 11, "DICIEMBRE": 12}

FUENTE, ESPECIALIDAD, DESTINO, ACOMPANAMIENTO, EPS, PLACA = "FUENTE", "ESPECIALIDAD", "DESTINO", "ACOMPANAMIENTO", "EPS", "PLACA"
DIMENSIONES = {
    ESPECIALIDAD: "Especialidad", DESTINO: "Hospital destino", ACOMPANAMIENTO: "Acompañamiento",
    EPS: "EPS", PLACA: "Ambulancia (placa)", FUENTE: "Fuente del conteo",
}
CON_MEDICO, BASICO = "CON MÉDICO", "BÁSICO"
OTRA_PLACA = "OTRA / APOYO"


def dimension_hoja(titulo: str) -> str | None:
    t = normalizar(titulo)
    if "ESPECIALIDAD" in t:
        return ESPECIALIDAD
    if "DESTINO" in t or "DESTTINO" in t:
        return DESTINO
    if "ACOMPA" in t or "MEDICO" in t:
        return ACOMPANAMIENTO
    if re.search(r"\bEPS\b", t) or "ASEGURADOR" in t or "PAGADOR" in t:
        return EPS
    if "PLACA" in t or "VEHICULO" in t or "AMBULANCIA" in t:
        return PLACA
    if "COMPARATIVO" in t or "CPMPARATIVO" in t or "COMPARATIV" in t:
        return FUENTE
    return None


def categoria(dimension: str, texto) -> str:
    """Nombre normalizado de la categoría (las variantes de un mismo valor se suman)."""
    t = normalizar(texto)
    compacto = re.sub(r"[^A-Z0-9]", "", t)
    if not t:
        return ""
    if compacto in ("OTRA", "OTRO", "OTRAS", "OTROS"):
        return {DESTINO: "OTRA IPS", PLACA: OTRA_PLACA}.get(dimension, "OTRA")
    if dimension == ESPECIALIDAD:
        return normalizar_especialidad(t)
    if dimension == DESTINO:
        return ips_destino_canonica(t)
    if dimension == ACOMPANAMIENTO:
        if compacto.startswith("MEDIC"):
            return CON_MEDICO
        if compacto.startswith("BASIC"):
            return BASICO
        return t[:80]
    if dimension == EPS:
        return normalizar_eps(t)
    if dimension == PLACA:
        if re.fullmatch(r"[A-Z]{3}\d{3}", compacto):
            return compacto
        return OTRA_PLACA  # «apoyos», «otro»: traslados en vehículos de apoyo o de otra sede
    if dimension == FUENTE:
        if "RYC" in compacto or "FORMATO" in compacto:
            return "FORMATO RYC-FO-015"
        if "SISTEMA" in compacto:
            return "SISTEMAS DE INFORMACIÓN"
        return t[:80]
    return t[:80]


def _mes(texto) -> int | None:
    if isinstance(texto, str):
        return MESES.get(normalizar(texto).strip())
    return None


def _numero(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        t = v.strip().replace(".", "").replace(",", "")
        if t.isdigit():
            return int(t)
    return None


def anio_por_defecto(nombre: str, mes: int, hoy: dt.date | None = None) -> int:
    """El año del nombre del archivo (…_2026.xlsx); si no lo trae, el año actual, o el anterior
    cuando el mes aún no ha llegado (un informe de octubre cargado en enero es del año pasado)."""
    m = re.search(r"(20\d\d)", nombre or "")
    if m:
        return int(m.group(1))
    hoy = hoy or dt.date.today()
    return hoy.year if mes <= hoy.month else hoy.year - 1


def _bloques(ws, nombre, dimension, hallazgos):
    """Filas (sede_texto, categoría_texto, {mes: valor}, fila) y totales reportados de una hoja por hospital."""
    filas = list(ws.iter_rows(values_only=True))
    meses_col, fila_meses = {}, None
    for r, fila in enumerate(filas[:15]):
        encontrados = {}
        for j, v in enumerate(fila):
            m = _mes(v)
            if m and m not in encontrados.values():
                encontrados[j] = m
        if len(encontrados) >= 3:
            meses_col, fila_meses = encontrados, r
            break
    if not meses_col:
        hallazgos.append(hallazgo(nombre, ws.title, "ENCABEZADO", "Hoja sin fila de meses (Julio, Agosto…); no se leyó", "MEDIA"))
        return [], []
    col_sede, fila_enc = None, fila_meses
    for r, fila in enumerate(filas[:15]):
        for j, v in enumerate(fila):
            if isinstance(v, str) and normalizar(v) == "SEDE" and j < min(meses_col):
                col_sede, fila_enc = j, max(r, fila_meses)
                break
        if col_sede is not None:
            break
    if col_sede is None:
        col_sede = max(0, min(meses_col) - 2)
    col_cat = col_sede + 1
    salida, totales = [], []
    sede, cerrado = None, False
    for r in range(fila_enc + 1, len(filas)):
        fila = filas[r]
        txt_sede = fila[col_sede] if col_sede < len(fila) else None
        txt_cat = fila[col_cat] if col_cat < len(fila) else None
        if isinstance(txt_sede, str) and normalizar(txt_sede) == "SEDE":
            break  # segunda tabla (resumen repetido): no se lee
        if isinstance(txt_sede, str) and txt_sede.strip():
            sede, cerrado = txt_sede.strip(), False
        valores = {}
        for j, m in meses_col.items():
            v = fila[j] if j < len(fila) else None
            n = _numero(v)
            if n is not None:
                valores[m] = n
            elif isinstance(v, str) and v.strip():
                valores[m] = None  # «S/D»: sin dato
        if not isinstance(txt_cat, str) or not txt_cat.strip():
            continue
        if normalizar(txt_cat).startswith("TOTAL"):
            if sede and not cerrado:
                totales.append((sede, valores, r + 1))
            cerrado = True
            continue
        if sede is None or cerrado:
            if any(v for v in valores.values()):
                hallazgos.append(hallazgo(
                    nombre, f"{ws.title}!fila {r + 1}", "INCONSISTENCIA",
                    f"«{txt_cat.strip()}» está después del TOTAL de {sede or 'ningún hospital'} y fuera del bloque: no se sumó "
                    f"({', '.join(f'{k}: {v}' for k, v in valores.items() if v)})", "MEDIA"))
            continue
        salida.append((sede, txt_cat.strip(), valores, r + 1))
    return salida, totales


def _comparativo(ws, nombre, hallazgos):
    """Hoja con meses arriba y una columna por fuente (Formato, Sistemas, 360) bajo cada mes."""
    filas = list(ws.iter_rows(values_only=True))
    fila_meses = None
    for r, fila in enumerate(filas[:10]):
        if sum(1 for v in fila if _mes(v)) >= 2:
            fila_meses = r
            break
    if fila_meses is None or fila_meses + 1 >= len(filas):
        hallazgos.append(hallazgo(nombre, ws.title, "ENCABEZADO", "Comparativo sin fila de meses; no se leyó", "BAJA"))
        return []
    cab_meses, cab_fuentes = filas[fila_meses], filas[fila_meses + 1]
    columnas, mes_actual = {}, None
    for j in range(max(len(cab_meses), len(cab_fuentes))):
        m = _mes(cab_meses[j]) if j < len(cab_meses) else None
        if m:
            mes_actual = m
        f = cab_fuentes[j] if j < len(cab_fuentes) else None
        if mes_actual and f not in (None, ""):
            columnas[j] = (mes_actual, str(f).strip())
    salida = []
    for r in range(fila_meses + 2, len(filas)):
        fila = filas[r]
        sede = fila[0] if fila else None
        if not isinstance(sede, str) or not sede.strip():
            continue
        por_mes = defaultdict(dict)
        for j, (m, f) in columnas.items():
            n = _numero(fila[j]) if j < len(fila) else None
            if n is not None:
                por_mes[m][f] = n
        for m, fuentes in por_mes.items():
            salida.append((sede.strip(), m, fuentes, r + 1))
    return salida


def leer_consolidado(archivo, nombre: str, anio: int | None = None) -> dict:
    """{"registros": [{sede_texto, mes, dimension, categoria, reportado, cantidad, ubicacion}], "hallazgos", "hojas",
    "totales": [{sede_texto, mes, dimension, total, ubicacion}]}"""
    wb = load_workbook(archivo, data_only=True, read_only=False)
    hallazgos, registros, totales, hojas = [], [], [], []
    acumulado = {}  # (sede, mes, dim, categoría) -> registro (las variantes de una categoría se suman)
    for ws in wb.worksheets:
        dim = dimension_hoja(ws.title)
        if dim is None:
            continue
        hojas.append((ws.title, dim))
        if dim == FUENTE:
            for sede, m, fuentes, fila in _comparativo(ws, nombre, hallazgos):
                for f, n in fuentes.items():
                    cat = categoria(FUENTE, f)
                    registros.append({"sede_texto": sede, "mes": m, "dimension": FUENTE, "categoria": cat, "reportado": f,
                                      "cantidad": int(n), "ubicacion": f"{ws.title}!fila {fila}"})
            continue
        filas, tot = _bloques(ws, nombre, dim, hallazgos)
        # meses sin reportar de cada hospital: todo en cero o vacío
        suma = defaultdict(float)
        for sede, _, valores, _ in filas:
            for m, v in valores.items():
                suma[(sede, m)] += v or 0
        for sede, texto, valores, fila in filas:
            cat = categoria(dim, texto)
            for m, v in valores.items():
                if not suma[(sede, m)]:
                    continue
                if v is None:
                    hallazgos.append(hallazgo(nombre, f"{ws.title}!fila {fila}", "FALTANTE",
                                              f"{sede} · {texto} · mes {m}: celda con texto en vez de número (sin dato)", "BAJA"))
                    continue
                k = (sede, m, dim, cat)
                if k in acumulado:
                    acumulado[k]["cantidad"] += int(v)
                    if texto not in acumulado[k]["reportado"]:
                        acumulado[k]["reportado"] += f" + {texto}"
                else:
                    acumulado[k] = {"sede_texto": sede, "mes": m, "dimension": dim, "categoria": cat, "reportado": texto,
                                    "cantidad": int(v), "ubicacion": f"{ws.title}!fila {fila}"}
        for sede, valores, fila in tot:
            for m, v in valores.items():
                if v is not None and suma[(sede, m)]:
                    totales.append({"sede_texto": sede, "mes": m, "dimension": dim, "total": int(v),
                                    "ubicacion": f"{ws.title}!fila {fila}"})
    registros += list(acumulado.values())
    if not hojas:
        hallazgos.append(hallazgo(nombre, "libro", "ENCABEZADO",
                                  "No se encontraron hojas del consolidado (ESPECIALIDAD, DESTINO, ACOMPAÑAMIENTO, EPS, PLACAS)", "ALTA"))
    # año de cada mes
    for r in registros + totales:
        a = anio or anio_por_defecto(nombre, r["mes"])
        r["mes"] = dt.date(a, r["mes"], 1)
    # TOTAL del informe frente a la suma de las categorías
    sumas = defaultdict(int)
    for r in registros:
        if r["dimension"] != FUENTE:
            sumas[(r["sede_texto"], r["mes"], r["dimension"])] += r["cantidad"]
    for t in totales:
        s = sumas.get((t["sede_texto"], t["mes"], t["dimension"]), 0)
        if s != t["total"]:
            hallazgos.append(hallazgo(
                nombre, t["ubicacion"], "INCONSISTENCIA",
                f"{t['sede_texto']} {t['mes']:%m/%Y} ({DIMENSIONES[t['dimension']]}): la fila TOTAL dice {t['total']} y la suma "
                f"de las categorías da {s}", "MEDIA"))
    return {"registros": registros, "totales": totales, "hallazgos": hallazgos, "hojas": hojas}


def es_consolidado(wb) -> bool:
    """Libro con al menos dos hojas del consolidado (especialidad, destino, acompañamiento, EPS, placas)."""
    dims = {dimension_hoja(ws.title) for ws in wb.worksheets} - {None, FUENTE}
    return len(dims) >= 2
