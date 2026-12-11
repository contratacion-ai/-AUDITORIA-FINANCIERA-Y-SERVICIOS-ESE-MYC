"""Registro mensual de tanqueos de combustible (ambulancias y demás equipos).

* ``generar_formato``: libro para diligenciar mes a mes, una fila por tanqueo
  de cualquier equipo de la sede (ambulancias, vehículos, motos, plantas
  eléctricas, guadañas, bombas). Trae listas, validación de fechas y cifras,
  valor por galón calculado, alertas de control y resumen del mes por tipo de
  equipo, por hospital y rendimiento (km/galón) de cada ambulancia.
* ``leer_combustible``: lee ese formato y también la exportación del
  formulario de Google que usan hoy las sedes («Marca temporal», «Fecha del
  registro», «HOSPITALES Y CENTROS DE SALUD», «ESTACION DE SERVICIO
  COMBUSTIBLE», «EQUIPO O MAQUINA», «CANTIDAD DE GALONES», «COMPROBANTE DE
  PAGO O FACTURA», «VALOR TOTAL»). Las columnas se ubican por su nombre.

No se leen nombres de personas: del registro solo se toma el cargo.
"""

from __future__ import annotations

import datetime as dt
import io
import re
from collections import Counter

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import hallazgo, normalizar
from .referencia import (AMARILLO, BORDE, CENTRO, GRIS, ROJO_CLARO, _encabezado, _encabezados_tabla, _nota,
                         _titulo_tabla, fecha_flexible)

CODIGO, VERSION = "POR ASIGNAR (Calidad)", "001"
TITULO = "REGISTRO MENSUAL DE CONSUMO DE COMBUSTIBLE – AMBULANCIAS, VEHÍCULOS Y EQUIPOS"
FILAS = 1000  # filas preparadas: alcanza para el consolidado mensual de la ESE (~450 tanqueos)
FILA_ENC = 7

AMBULANCIA = "AMBULANCIA"
ADMINISTRATIVO, ODONTOLOGICA, CARGA = "VEHÍCULO ADMINISTRATIVO", "UNIDAD MÓVIL ODONTOLÓGICA", "VEHÍCULO DE CARGA (BODEGA)"
TIPOS_EQUIPO = [AMBULANCIA, ADMINISTRATIVO, ODONTOLOGICA, CARGA, "MOTOCICLETA", "PLANTA ELÉCTRICA", "GUADAÑA",
                "BOMBA DE AGUA", "OTRO"]
VEHICULOS = {AMBULANCIA, ADMINISTRATIVO, ODONTOLOGICA, CARGA, "MOTOCICLETA"}
# Vehículos de la ESE que no son ambulancias (confirmado por la Subgerencia, dic-2026): su combustible es
# gasto de la sede y no entra al costo de la flota.
OTROS_VEHICULOS = {
    "OKZ363": ADMINISTRATIVO,
    "OZC866": CARGA,         # camión de transporte de bodega
    "OFT036": CARGA,         # furgón de carga de bodega
    "OKZ369": ODONTOLOGICA,  # Tame
    "OLM784": ODONTOLOGICA,  # Arauquita
    "OLM789": ODONTOLOGICA,  # Fortul
}
ACPM, CORRIENTE, EXTRA = "ACPM (DIÉSEL)", "GASOLINA CORRIENTE", "GASOLINA EXTRA"
UREA = "UREA (ARLA 32) – LITROS"  # aditivo de los motores diésel: se compra por litro, no es combustible
COMBUSTIBLES = [ACPM, CORRIENTE, EXTRA, UREA]
TOLERANCIA_PRECIO = 0.10  # diferencia frente al precio de referencia que se marca en el formato

# clave, encabezado, ancho, tipo de celda, obligatorio, ayuda
COLUMNAS = [
    ("fecha", "FECHA DEL TANQUEO", 13, "fecha", True, "Fecha de la factura o del vale: 15/11/2026 (año de 4 cifras)."),
    ("sede", "HOSPITAL O CENTRO DE SALUD", 30, "lista", True, "Sede que paga el combustible."),
    ("estacion", "ESTACIÓN DE SERVICIO", 22, "texto", True, "Nombre de la estación donde se tanqueó."),
    ("tipo_equipo", "TIPO DE EQUIPO", 20, "lista", True, "Ambulancia, vehículo, moto, planta eléctrica, guadaña, bomba u otro."),
    ("equipo", "PLACA O IDENTIFICACIÓN DEL EQUIPO", 20, "lista_libre", True,
     "Placa del vehículo o ambulancia; para equipos, el nombre o número de inventario (p. ej. PLANTA ELÉCTRICA URGENCIAS)."),
    ("combustible", "COMBUSTIBLE", 18, "lista", True,
     "ACPM (diésel), gasolina corriente, gasolina extra o urea (ARLA 32). La urea va en fila aparte, en litros."),
    ("galones", "GALONES (UREA: LITROS)", 11, "galones", True,
     "Galones de la factura, con decimales (p. ej. 12,5). Si el combustible es urea, escriba los LITROS."),
    ("valor", "VALOR TOTAL ($)", 14, "pesos", True, "Valor total pagado, sin puntos ni signo $."),
    ("valor_galon", "VALOR POR GALÓN ($) (UREA: POR LITRO)", 13, "calculo", False, "Se calcula solo: valor total ÷ galones (urea: ÷ litros)."),
    ("odometro", "ODÓMETRO (KM)", 12, "km", False, "Obligatorio para ambulancias y vehículos: lectura del tablero al tanquear."),
    ("horometro", "HORÓMETRO (HORAS)", 12, "horas", False, "Para plantas eléctricas y equipos con horómetro."),
    ("soporte", "N° FACTURA O COMPROBANTE", 16, "texto", True, "Número de la factura electrónica o del vale."),
    ("enlace", "ENLACE O UBICACIÓN DEL SOPORTE", 24, "texto", False, "Enlace de la carpeta compartida o ubicación del archivo físico."),
    ("cargo", "CARGO DE QUIEN REGISTRA", 18, "texto", False, "Solo el cargo (conductor, almacenista...); no escriba nombres."),
    ("observaciones", "OBSERVACIONES", 26, "texto", False, "Novedades: tanqueo fuera de la estación habitual, falla del equipo, etc."),
    ("control", "CONTROL", 30, "calculo", False, "Se calcula solo: avisa precio fuera de referencia o datos faltantes."),
]
COL = {c[0]: i + 1 for i, c in enumerate(COLUMNAS)}

# Encabezados que se aceptan al leer (normalizados) -> clave. Primero los más específicos.
SINONIMOS = [
    ("MARCA TEMPORAL", "marca"),
    ("VALOR POR GALON", "valor_galon"),
    ("VALOR TOTAL", "valor"),
    ("PLACA O IDENTIFICACION", "equipo"),
    ("EQUIPO O MAQUINA", "equipo"),
    ("TIPO DE EQUIPO", "tipo_equipo"),
    ("ESTACION", "estacion"),
    ("GALONES", "galones"),
    ("CANTIDAD", "galones"),
    ("ODOMETRO", "odometro"),
    ("KILOMETRAJE", "odometro"),
    ("HOROMETRO", "horometro"),
    ("FACTURA", "soporte"),
    ("COMPROBANTE", "soporte"),
    ("ENLACE", "enlace"),
    ("CARGO", "cargo"),
    ("OBSERVACION", "observaciones"),
    ("FECHA", "fecha"),
    ("HOSPITAL", "sede"),
    ("CENTRO DE SALUD", "sede"),
    ("SEDE", "sede"),
    ("COMBUSTIBLE", "combustible"),
    ("PLACA", "equipo"),
    ("EQUIPO", "equipo"),
    ("VALOR", "valor"),
    ("CONTROL", "control"),
]
RE_PLACA = re.compile(r"\b([A-Z]{3})\s?-?\s?(\d{3})\b")


def clave_columna(texto) -> str | None:
    t = normalizar(texto)
    if not t:
        return None
    for patron, clave in SINONIMOS:
        if t.startswith(patron) or (len(patron) > 6 and patron in t):
            return clave
    return None


def tipo_equipo(texto: str, tipo_declarado: str = "") -> str:
    """Tipo de equipo normalizado a partir de la columna «tipo» o del nombre del equipo."""
    t = normalizar(f"{tipo_declarado} {texto}")
    if "AMBULANCIA" in t:
        return AMBULANCIA
    if "PLANTA" in t or "GENERADOR" in t:
        return "PLANTA ELÉCTRICA"
    if "GUADA" in t:
        return "GUADAÑA"
    if "MOTO" in t:
        return "MOTOCICLETA"
    if "BOMBA" in t or "MOTOBOMBA" in t:
        return "BOMBA DE AGUA"
    if "ODONTO" in t or "UNIDAD MOVIL" in t:
        return ODONTOLOGICA
    if "CAMION " in f"{t} " or "FURGON" in t or "CARGA" in t or "BODEGA" in t:
        return CARGA
    if "VEHICULO" in t or "CAMIONETA" in t or "CARRO" in t:
        return ADMINISTRATIVO
    for tipo in TIPOS_EQUIPO:
        if normalizar(tipo) == normalizar(tipo_declarado):
            return tipo
    if placa_de(texto) in OTROS_VEHICULOS:
        return OTROS_VEHICULOS[placa_de(texto)]
    if RE_PLACA.search(normalizar(texto)):
        return ADMINISTRATIVO  # placa que no se reconoce como ambulancia (la herramienta lo revisa)
    return "OTRO"


def tipo_combustible(texto: str) -> str | None:
    t = normalizar(texto)
    diesel = any(k in t for k in ("ACPM", "DIESEL", "DESEL", "DISEL", "BIODIESEL"))
    if any(k in t for k in ("UREA", "ARLA", "ADBLUE")) and not diesel:
        return UREA
    if diesel:
        return ACPM
    if "EXTRA" in t:
        return EXTRA
    if "GASOLINA" in t or "CORRIENTE" in t:
        return CORRIENTE
    return None


def placa_de(texto: str) -> str:
    m = RE_PLACA.search(normalizar(texto))
    return f"{m.group(1)}{m.group(2)}" if m else ""


def _numero(v) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = re.sub(r"[^\d,.\-]", "", v)
        if not s:
            return None
        if s.count(",") == 1 and s.count(".") == 0:
            s = s.replace(",", ".")
        elif s.count(".") > 1 or (s.count(".") == 1 and s.count(",") == 1 and s.index(".") < s.index(",")):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
        try:
            return float(s)
        except ValueError:
            return None
    return None


def fecha_tanqueo(v) -> tuple[dt.date | None, bool]:
    """(fecha, corregida). Acepta el año escrito con 2 cifras o como «0026» (formulario de Google)."""
    if isinstance(v, str):
        m = re.fullmatch(r"\s*(\d{1,2})[/\-.](\d{1,2})[/\-.]0{0,2}(\d{2})\s*", v)
        if m:
            try:
                return dt.date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))), True
            except ValueError:
                return None, False
    if isinstance(v, (dt.date, dt.datetime)):
        d = v.date() if isinstance(v, dt.datetime) else v
        if d.year < 100:
            return d.replace(year=2000 + d.year), True
        return (d, False) if d.year > 1901 else (None, False)
    f = fecha_flexible(v)
    if f and f.year < 100:
        return f.replace(year=2000 + f.year), True
    return f, False


MAX_KM_ENTRE_TANQUEOS = 1500   # más que esto entre dos tanqueos seguidos es un error de digitación
RENDIMIENTO_RAZONABLE = (4, 40)  # km por galón de una ambulancia; fuera de esto se revisan los odómetros


def odometros_validos(lecturas: list) -> list[int]:
    """Posiciones de las lecturas de odómetro que forman la secuencia creíble más larga.

    `lecturas` va en orden de tanqueo (None = sin odómetro). Una lectura es creíble frente a
    la anterior si no retrocede y no avanza más de MAX_KM_ENTRE_TANQUEOS por cada tanqueo
    entre ambas. Las que quedan por fuera (un dígito de más o de menos, una lectura vieja)
    son errores de digitación y no se usan para los km por galón.
    """
    pos = [i for i, v in enumerate(lecturas) if v]
    if not pos:
        return []
    largo, previo = [1] * len(pos), [-1] * len(pos)
    for b in range(len(pos)):
        for a in range(b):
            avance = lecturas[pos[b]] - lecturas[pos[a]]
            if 0 <= avance <= MAX_KM_ENTRE_TANQUEOS * (pos[b] - pos[a]) and largo[a] + 1 > largo[b]:
                largo[b], previo[b] = largo[a] + 1, a
    k = max(range(len(pos)), key=lambda j: (largo[j], -j))
    cadena = []
    while k >= 0:
        cadena.append(pos[k])
        k = previo[k]
    return cadena[::-1]


HOJAS_CALCULADAS = {"RESUMEN DEL MES", "RENDIMIENTO AMBULANCIAS", "PRECIOS DE REFERENCIA",
                    "INSTRUCCIONES", "CONTROL DE CAMBIOS", "LISTAS"}


def _encontrar_encabezado(ws):
    """Fila y columnas del encabezado de una hoja de tanqueos. Las hojas de resumen del propio
    formato tienen columnas parecidas (equipo, galones, valor) pero no son tanqueos."""
    if ws.title.strip().upper() in HOJAS_CALCULADAS:
        return None, None
    for r, fila in enumerate(ws.iter_rows(min_row=1, max_row=20, values_only=True), start=1):
        col = {}
        for j, v in enumerate(fila):
            k = clave_columna(v) if isinstance(v, str) else None
            if k and k not in col:
                col[k] = j
        if ("galones" in col and "valor" in col and ("equipo" in col or "tipo_equipo" in col)
                and ("fecha" in col or "marca" in col)):
            return r, col
    return None, None


def es_registro_combustible(wb) -> bool:
    return any(_encontrar_encabezado(ws)[0] for ws in wb.worksheets if ws.sheet_state == "visible")


def leer_combustible(archivo, nombre: str) -> dict:
    """{'registros': [...], 'hallazgos': [...], 'hojas': [...]} con un registro por tanqueo."""
    fuente = nombre[:150]
    wb = load_workbook(archivo, data_only=True)
    registros, hallazgos, hojas = [], [], []
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            continue
        fila_enc, col = _encontrar_encabezado(ws)
        if not fila_enc:
            continue
        hojas.append(ws.title)
        corregidas, tardios = [], []
        for i, fila in enumerate(ws.iter_rows(min_row=fila_enc + 1, values_only=True), start=fila_enc + 1):
            val = {k: (fila[j] if j < len(fila) else None) for k, j in col.items()}
            texto = {k: (str(v).strip() if v is not None else "") for k, v in val.items()}
            galones, valor = _numero(val.get("galones")), _numero(val.get("valor"))
            if not any(texto.get(k) for k in ("equipo", "tipo_equipo", "galones", "valor", "sede")):
                continue
            ubic = f"{ws.title}!fila {i}"
            fecha, corregida = fecha_tanqueo(val.get("fecha"))
            marca = val.get("marca") if isinstance(val.get("marca"), dt.datetime) else None
            if fecha is None and marca:
                fecha = marca.date()
                hallazgos.append(hallazgo(fuente, ubic, "SUPUESTO", "Sin fecha del tanqueo: se usa la fecha en que se registró", "BAJA"))
            if fecha is None:
                hallazgos.append(hallazgo(fuente, ubic, "FALTANTE", f"Fecha del tanqueo no válida ({texto.get('fecha') or 'vacía'}): fila omitida", "ALTA"))
                continue
            if not galones or galones <= 0 or not valor or valor <= 0:
                hallazgos.append(hallazgo(fuente, ubic, "FALTANTE",
                                          f"Tanqueo sin galones o sin valor (galones {texto.get('galones') or 'vacío'}, "
                                          f"valor {texto.get('valor') or 'vacío'}): fila omitida", "ALTA"))
                continue
            if corregida:
                corregidas.append((i, texto.get("fecha"), fecha))
            if marca and (marca.date() - fecha).days > 15:
                tardios.append((i, (marca.date() - fecha).days))
            equipo = texto.get("equipo", "")
            tipo = tipo_equipo(equipo, texto.get("tipo_equipo", ""))
            comb = tipo_combustible(texto.get("combustible", "")) or tipo_combustible(equipo)
            registros.append({
                "hoja": ws.title, "fila": i, "fecha": fecha, "sede_texto": texto.get("sede", ""),
                "estacion": texto.get("estacion", "")[:120], "tipo_equipo": tipo, "equipo": equipo[:120],
                "placa": placa_de(equipo), "combustible": comb, "galones": galones, "valor": valor,
                "odometro": _numero(val.get("odometro")), "horometro": _numero(val.get("horometro")),
                "soporte": texto.get("soporte", "")[:300], "enlace": texto.get("enlace", "")[:300],
                "cargo": texto.get("cargo", "")[:80], "observaciones": texto.get("observaciones", "")[:300],
                "registrado": marca,
            })
        if corregidas:
            ej = "; ".join(f"fila {i}: «{t}» → {f:%d/%m/%Y}" for i, t, f in corregidas[:5])
            hallazgos.append(hallazgo(fuente, f"{ws.title}", "SUPUESTO",
                                      f"{len(corregidas)} fechas escritas con el año incompleto (p. ej. 0026) se leyeron como "
                                      f"20xx ({ej}). Configure la pregunta de fecha del formulario como tipo «Fecha».", "BAJA"))
        if tardios:
            ej = ", ".join(f"fila {i} ({d} días)" for i, d in tardios[:6])
            hallazgos.append(hallazgo(fuente, f"{ws.title}", "INCONSISTENCIA",
                                      f"{len(tardios)} tanqueos registrados más de 15 días después de la fecha de la factura: {ej}", "BAJA"))
    # posibles duplicados: misma sede, fecha, equipo, galones y valor
    vistos = Counter((r["sede_texto"], r["fecha"], normalizar(r["equipo"]), r["galones"], r["valor"]) for r in registros)
    for (sede, fecha, equipo, gal, valor), n in vistos.items():
        if n > 1:
            hallazgos.append(hallazgo(fuente, f"{sede} {fecha:%d/%m/%Y}", "DUPLICADO",
                                      f"{n} tanqueos iguales de {equipo} el {fecha:%d/%m/%Y}: {gal:g} galones por ${valor:,.0f}. "
                                      "Verifique que no se registró dos veces.", "MEDIA"))
    return {"registros": registros, "hallazgos": hallazgos, "hojas": hojas}


# ---------------------------------------------------------------------------
# Formato para diligenciar
# ---------------------------------------------------------------------------


def generar_formato(sedes: list[str], placas: list[str], precios: dict[str, float], logo: bool = True,
                    filas: int = FILAS) -> bytes:
    """Libro .xlsx del registro mensual de combustible. ``precios``: combustible -> $/galón de referencia."""
    wb = Workbook()
    reg = wb.active
    reg.title = "REGISTRO"
    instr = wb.create_sheet("INSTRUCCIONES")
    res = wb.create_sheet("RESUMEN DEL MES")
    ren = wb.create_sheet("RENDIMIENTO AMBULANCIAS")
    pre = wb.create_sheet("PRECIOS DE REFERENCIA")
    ctrl = wb.create_sheet("CONTROL DE CAMBIOS")
    lis = wb.create_sheet("LISTAS")
    cab = {"codigo": CODIGO, "version": VERSION, "fecha": "diciembre de 2026"}

    listas = {"sede": sedes, "tipo_equipo": TIPOS_EQUIPO, "equipo": list(placas) + sorted(OTROS_VEHICULOS), "combustible": COMBUSTIBLES}
    rangos = {}
    for j, (clave, valores) in enumerate(listas.items(), start=1):
        lis.cell(1, j, clave).font = Font(bold=True)
        for i, v in enumerate(valores, start=2):
            lis.cell(i, j, v)
        letra = get_column_letter(j)
        rangos[clave] = f"LISTAS!${letra}$2:${letra}${max(2, len(valores) + 1)}"
    lis.sheet_state = "hidden"

    # --- PRECIOS DE REFERENCIA ---
    _encabezado(pre, "PRECIOS DE REFERENCIA DEL COMBUSTIBLE", 4, logo, **cab)
    _titulo_tabla(pre, 6, "PRECIO POR GALÓN (UREA: POR LITRO) CONTRA EL QUE SE REVISA CADA TANQUEO", 4)
    _encabezados_tabla(pre, 7, ["Combustible", "Precio por galón o litro ($)", "Tolerancia", "Fuente"])
    pre.row_dimensions[7].height = 30
    for k, comb in enumerate(COMBUSTIBLES, start=8):
        pre.cell(k, 1, comb)
        c = pre.cell(k, 2, round(float(precios.get(comb) or 0)))
        c.fill = AMARILLO
        c.number_format = "#,##0"
        pre.cell(k, 3, TOLERANCIA_PRECIO).number_format = "0%"
        pre.cell(k, 4, "Parámetro de la herramienta de costeo; actualícelo con el precio del contrato vigente de la sede")
        for j in range(1, 5):
            pre.cell(k, j).border = BORDE
    for letra, ancho in zip("ABCD", (22, 18, 12, 70)):
        pre.column_dimensions[letra].width = ancho
    _nota(pre, 9 + len(COMBUSTIBLES), ["Las celdas amarillas se pueden cambiar. Si una sede tiene un precio distinto por contrato, escríbalo aquí "
                    "antes de diligenciar el mes: la columna CONTROL del registro compara cada tanqueo contra este precio."])
    precio_ref = f"'PRECIOS DE REFERENCIA'!$A$8:$B${7 + len(COMBUSTIBLES)}"

    # --- REGISTRO ---
    n = len(COLUMNAS)
    _encabezado(reg, TITULO, n, logo, **cab)
    _titulo_tabla(reg, 6, "TANQUEOS DEL MES – una fila por factura o vale de combustible, de cualquier equipo de la sede", n)
    _encabezados_tabla(reg, FILA_ENC, [c[1] for c in COLUMNAS])
    reg.row_dimensions[FILA_ENC].height = 48
    ultima = FILA_ENC + filas
    for clave, enc, ancho, tipo, oblig, ayuda in COLUMNAS:
        j = COL[clave]
        letra = get_column_letter(j)
        reg.column_dimensions[letra].width = ancho
        if oblig:
            reg.cell(FILA_ENC, j).value = f"{enc} *"
        if tipo == "calculo":
            reg.cell(FILA_ENC, j).fill = GRIS
        dv = None
        if tipo in ("lista", "lista_libre"):
            dv = DataValidation(type="list", formula1=f"={rangos[clave]}", allow_blank=True,
                                errorStyle="stop" if tipo == "lista" else "information",
                                error="Elija un valor de la lista." if tipo == "lista" else
                                "No es una placa de la flota: si es otro equipo, escriba su nombre.",
                                errorTitle="Valor no válido")
        elif tipo == "fecha":
            dv = DataValidation(type="date", operator="between", formula1="DATE(2025,1,1)", formula2="DATE(2035,12,31)",
                                allow_blank=True, error="Escriba la fecha así: 15/11/2026 (año de 4 cifras)", errorTitle="Fecha no válida")
        elif tipo == "galones":
            dv = DataValidation(type="decimal", operator="between", formula1="0.1", formula2="2000", allow_blank=True,
                                error="Galones entre 0,1 y 2.000", errorTitle="Galones no válidos")
        elif tipo == "pesos":
            dv = DataValidation(type="whole", operator="between", formula1="1000", formula2="100000000", allow_blank=True,
                                error="Valor en pesos, sin puntos ni signo $", errorTitle="Valor no válido")
        elif tipo == "km":
            dv = DataValidation(type="whole", operator="between", formula1="0", formula2="2000000", allow_blank=True,
                                error="Lectura del odómetro en km, sin decimales", errorTitle="Odómetro no válido")
        elif tipo == "horas":
            dv = DataValidation(type="decimal", operator="between", formula1="0", formula2="200000", allow_blank=True,
                                error="Lectura del horómetro en horas", errorTitle="Horómetro no válido")
        if dv is not None:
            dv.promptTitle = enc[:32]
            dv.prompt = ayuda[:250]
            dv.showInputMessage = True
            reg.add_data_validation(dv)
            dv.add(f"{letra}{FILA_ENC + 1}:{letra}{ultima}")
        for i in range(FILA_ENC + 1, ultima + 1):
            c = reg.cell(i, j)
            c.border = BORDE
            c.alignment = Alignment(vertical="center", wrap_text=tipo == "texto")
            if tipo == "fecha":
                c.number_format = "dd/mm/yyyy"
            elif tipo == "pesos" or clave == "valor_galon":
                c.number_format = "#,##0"
            elif tipo == "galones":
                c.number_format = "#,##0.00"
            elif tipo == "km":
                c.number_format = "#,##0"
            elif tipo == "texto":
                c.number_format = "@"
            if tipo == "calculo":
                c.fill = GRIS
    L = {k: get_column_letter(v) for k, v in COL.items()}
    vehiculos = ",".join(f'{L["tipo_equipo"]}{{i}}="{t}"' for t in sorted(VEHICULOS))
    for i in range(FILA_ENC + 1, ultima + 1):
        c = lambda k: f"{L[k]}{i}"  # noqa: E731
        reg.cell(i, COL["valor_galon"]).value = f'=IF(AND(N({c("galones")})>0,N({c("valor")})>0),ROUND({c("valor")}/{c("galones")},0),"")'
        ref = f'IFERROR(VLOOKUP({c("combustible")},{precio_ref},2,FALSE),0)'
        reg.cell(i, COL["control"]).value = (
            f'=IF(COUNTA({c("fecha")},{c("equipo")},{c("galones")},{c("valor")})=0,"",TRIM('
            f'IF(OR({c("fecha")}="",{c("sede")}="",{c("tipo_equipo")}="",{c("equipo")}="",{c("combustible")}="",'
            f'{c("galones")}="",{c("valor")}="",{c("soporte")}=""),"FALTAN DATOS OBLIGATORIOS. ","")&'
            f'IF(AND(OR({vehiculos.format(i=i)}),{c("combustible")}<>"{UREA}",{c("odometro")}=""),"FALTA ODÓMETRO. ","")&'
            f'IF(AND(N({c("valor_galon")})>0,{ref}>0),IF(ABS({c("valor_galon")}/{ref}-1)>{TOLERANCIA_PRECIO},'
            f'"PRECIO "&TEXT({c("valor_galon")}/{ref}-1,"+0%;-0%")&" FRENTE A LA REFERENCIA. ",""),"")))')
    reg.conditional_formatting.add(f"{L['control']}{FILA_ENC + 1}:{L['control']}{ultima}",
                                   FormulaRule(formula=[f'LEN({L["control"]}{FILA_ENC + 1})>0'], fill=ROJO_CLARO))
    reg.freeze_panes = reg.cell(FILA_ENC + 1, COL["tipo_equipo"])
    reg.auto_filter.ref = f"A{FILA_ENC}:{get_column_letter(n)}{ultima}"
    reg.sheet_view.zoomScale = 90
    reg.print_title_rows = f"{FILA_ENC}:{FILA_ENC}"
    reg.print_area = f"A1:{get_column_letter(n)}{FILA_ENC + 60}"

    def rg(k):
        return f"REGISTRO!${L[k]}${FILA_ENC + 1}:${L[k]}${ultima}"

    def selector(ws, ultima_col, titulo):
        _titulo_tabla(ws, 6, titulo, ultima_col)
        ws["A7"] = "MES (AAAAMM):"
        ws["A7"].font = Font(bold=True)
        hoy = dt.date.today()
        ws["B7"] = hoy.year * 100 + hoy.month
        ws["B7"].fill = AMARILLO
        ws["B7"].font = Font(bold=True)
        ws["C7"] = "Escriba el mes en la celda amarilla (p. ej. 202611)."
        ws["C7"].font = Font(italic=True, size=9)
        ws["E7"] = "=DATE(INT($B$7/100),MOD($B$7,100),1)"
        ws["F7"] = "=EOMONTH($E$7,0)"
        for celda in ("E7", "F7"):
            ws[celda].number_format = "dd/mm/yyyy"
            ws[celda].font = Font(color="808080", size=8)

    mes = f',{rg("fecha")},">="&$E$7,{rg("fecha")},"<="&$F$7'
    sin_urea = f',{rg("combustible")},"<>{UREA}"'

    # --- RESUMEN DEL MES ---
    _encabezado(res, "RESUMEN DEL CONSUMO DE COMBUSTIBLE DEL MES", 7, logo, **cab)
    selector(res, 7, "¿EN QUÉ SE GASTA EL COMBUSTIBLE? (se calcula con la hoja REGISTRO)")
    _encabezados_tabla(res, 9, ["Tipo de equipo", "Tanqueos", "Galones", "Valor ($)", "Valor por galón ($)", "% del valor", "Galones por tanqueo"])
    f0 = 10
    for k, tipo in enumerate(TIPOS_EQUIPO):
        r = f0 + k
        cond = f'{mes},{rg("tipo_equipo")},$A{r}{sin_urea}'
        res.cell(r, 1, tipo)
        res.cell(r, 2, f"=COUNTIFS({cond[1:]})")
        res.cell(r, 3, f"=SUMIFS({rg('galones')}{cond})")
        res.cell(r, 4, f"=SUMIFS({rg('valor')}{cond})")
        res.cell(r, 5, f'=IF(C{r}>0,D{r}/C{r},"")')
        res.cell(r, 6, f'=IF($D${f0 + len(TIPOS_EQUIPO)}>0,D{r}/$D${f0 + len(TIPOS_EQUIPO)},"")')
        res.cell(r, 7, f'=IF(B{r}>0,C{r}/B{r},"")')
    tot = f0 + len(TIPOS_EQUIPO)
    res.cell(tot, 1, "TOTAL")
    for j, letra in ((2, "B"), (3, "C"), (4, "D")):
        res.cell(tot, j, f"=SUM({letra}{f0}:{letra}{tot - 1})")
    res.cell(tot, 5, f'=IF(C{tot}>0,D{tot}/C{tot},"")')
    res.cell(tot, 6, f'=IF(D{tot}>0,1,"")')
    res.cell(tot, 7, f'=IF(B{tot}>0,C{tot}/B{tot},"")')
    otros = tot + 1
    res.cell(otros, 1, "Combustible que NO es de ambulancias")
    res.cell(otros, 3, f"=C{tot}-C{f0}")
    res.cell(otros, 4, f"=D{tot}-D{f0}")
    res.cell(otros, 6, f'=IF(D{tot}>0,D{otros}/D{tot},"")')
    urea = otros + 1
    cu = f'{mes},{rg("combustible")},"{UREA}"'
    res.cell(urea, 1, "Urea (ARLA 32) – litros, aparte del combustible")
    res.cell(urea, 2, f"=COUNTIFS({cu[1:]})")
    res.cell(urea, 3, f"=SUMIFS({rg('galones')}{cu})")
    res.cell(urea, 4, f"=SUMIFS({rg('valor')}{cu})")
    res.cell(urea, 5, f'=IF(C{urea}>0,D{urea}/C{urea},"")')
    for r in range(f0, urea + 1):
        for j in range(1, 8):
            c = res.cell(r, j)
            c.border = BORDE
            c.number_format = {3: "#,##0.0", 4: "#,##0", 5: "#,##0", 6: "0.0%", 7: "#,##0.0"}.get(j, "General")
            if r >= tot:
                c.font = Font(bold=True)
    # por hospital
    fh = urea + 3
    _titulo_tabla(res, fh - 1, "POR HOSPITAL", 7)
    _encabezados_tabla(res, fh, ["Hospital o centro", "Tanqueos", "Galones ambulancias", "Valor ambulancias ($)",
                                 "Galones otros equipos", "Valor otros equipos ($)", "Valor total ($)"])
    for k, sede in enumerate(sedes):
        r = fh + 1 + k
        cs = f'{mes},{rg("sede")},$A{r}'
        amb = f'{cs},{rg("tipo_equipo")},"{AMBULANCIA}"'
        res.cell(r, 1, sede)
        res.cell(r, 2, f"=COUNTIFS({cs[1:]})")
        res.cell(r, 3, f"=SUMIFS({rg('galones')}{amb}{sin_urea})")
        res.cell(r, 4, f"=SUMIFS({rg('valor')}{amb})")
        res.cell(r, 5, f"=SUMIFS({rg('galones')}{cs}{sin_urea})-C{r}")
        res.cell(r, 6, f"=SUMIFS({rg('valor')}{cs})-D{r}")
        res.cell(r, 7, f"=D{r}+F{r}")
        for j in range(1, 8):
            res.cell(r, j).border = BORDE
            res.cell(r, j).number_format = {3: "#,##0.0", 5: "#,##0.0"}.get(j, "#,##0") if j > 1 else "General"
    fin = fh + len(sedes)
    _nota(res, fin + 2, [
        "Lo de ambulancias entra al costo ABC de cada ambulancia. Plantas eléctricas, guadañas, bombas y vehículos "
        "administrativos son gasto de la sede, no de la flota: la herramienta los muestra aparte y no los carga a los traslados.",
        "Valor por galón muy distinto al del contrato, o galones por tanqueo fuera de lo normal, son puntos a revisar con el soporte.",
        "La urea (ARLA 32) se registra en litros y no suma galones; su valor sí entra en el valor por hospital. La de "
        "ambulancias va al costo de cada ambulancia como lubricantes y fluidos.",
    ])
    res.column_dimensions["A"].width = 36
    for letra in "BCDEFG":
        res.column_dimensions[letra].width = 16

    # --- RENDIMIENTO AMBULANCIAS ---
    _encabezado(ren, "RENDIMIENTO DE COMBUSTIBLE POR AMBULANCIA", 8, logo, **cab)
    selector(ren, 7, "KM POR GALÓN DE CADA AMBULANCIA (con el odómetro de cada tanqueo)")
    _encabezados_tabla(ren, 9, ["Placa", "Tanqueos", "Galones", "Valor ($)", "Odómetro inicial", "Odómetro final", "Km por galón",
                                "Revisar"])
    bajo, alto = RENDIMIENTO_RAZONABLE
    for k, placa in enumerate(placas):
        r = 10 + k
        cp = f'{mes},{rg("equipo")},$A{r}{sin_urea}'
        ren.cell(r, 1, placa)
        ren.cell(r, 2, f"=COUNTIFS({cp[1:]})")
        ren.cell(r, 3, f"=SUMIFS({rg('galones')}{cp})")
        ren.cell(r, 4, f"=SUMIFS({rg('valor')}{cp})")
        # AGGREGATE (Excel 2010+) en lugar de MINIFS/MAXIFS, que no existen en Excel 2016
        filtro = (f'{rg("odometro")}/(({rg("equipo")}=$A{r})*({rg("fecha")}>=$E$7)*({rg("fecha")}<=$F$7)'
                  f'*({rg("odometro")}>0)*({rg("combustible")}<>"{UREA}"))')
        ren.cell(r, 5, f'=IF(B{r}>1,IFERROR(_xlfn.AGGREGATE(15,6,{filtro},1),""),"")')
        ren.cell(r, 6, f'=IF(B{r}>1,IFERROR(_xlfn.AGGREGATE(14,6,{filtro},1),""),"")')
        # el último tanqueo llena lo recorrido desde el anterior: se excluyen los galones del primero
        primero = (f'SUMIFS({rg("galones")}{cp},{rg("odometro")},E{r})')
        ren.cell(r, 7, f'=IF(AND(B{r}>1,N(F{r})>N(E{r})),ROUND((F{r}-E{r})/(C{r}-{primero}),1),"")')
        ren.cell(r, 8, f'=IF(N(G{r})=0,"",IF(OR(G{r}<{bajo},G{r}>{alto}),"ODÓMETRO MAL DIGITADO O TANQUEO SIN REGISTRAR",""))')
        ren.cell(r, 8).font = Font(bold=True, color="C00000")
        for j in range(1, 9):
            ren.cell(r, j).border = BORDE
            ren.cell(r, j).number_format = {3: "#,##0.0", 7: "0.0"}.get(j, "#,##0") if j > 1 else "General"
    _nota(ren, 11 + len(placas), [
        "Km por galón = (odómetro final − odómetro inicial) ÷ galones tanqueados después del primer tanqueo del mes.",
        "Necesita al menos dos tanqueos con odómetro en el mes. Un valor muy bajo frente a las demás ambulancias es un punto a revisar.",
        f"Fuera de {bajo} a {alto} km por galón casi siempre es un odómetro con un dígito de más o de menos: corríjalo en REGISTRO. "
        "La herramienta descarta esas lecturas al calcular y las informa como hallazgo.",
    ])
    ren.column_dimensions["A"].width = 14
    for letra in "BCDEFG":
        ren.column_dimensions[letra].width = 16
    ren.column_dimensions["H"].width = 30

    # --- INSTRUCCIONES ---
    _encabezado(instr, "INSTRUCCIONES – REGISTRO MENSUAL DE CONSUMO DE COMBUSTIBLE", 5, logo, **cab)
    instr.column_dimensions["A"].width = 6
    instr.column_dimensions["B"].width = 38
    instr.column_dimensions["C"].width = 14
    instr.column_dimensions["D"].width = 84
    pasos = [
        "Registre en la hoja REGISTRO cada factura o vale de combustible de la sede: ambulancias, vehículos, motos, plantas "
        "eléctricas, guadañas, bombas y otros equipos. Una fila por tanqueo. Las columnas con * son obligatorias.",
        "Fechas: 15/11/2026 (año de 4 cifras). Galones con decimales si los tiene. Valor total en pesos, sin puntos ni $. "
        "Para ambulancias y vehículos escriba el odómetro; para plantas eléctricas, el horómetro si lo tienen.",
        "Urea (ARLA 32): fila aparte, combustible «UREA (ARLA 32) – LITROS», con los LITROS en la columna de galones y su "
        "valor. Si la factura trae ACPM y urea juntos, haga dos filas. Vehículos que no son ambulancias: elija su tipo "
        "(administrativo, unidad móvil odontológica, vehículo de carga de bodega).",
        "Las columnas grises se calculan solas. CONTROL en rojo avisa datos obligatorios faltantes, odómetro faltante o un "
        "valor por galón más de 10 % distinto del precio de referencia (hoja PRECIOS DE REFERENCIA).",
        "Revise la hoja RESUMEN DEL MES (en qué se gasta el combustible) y RENDIMIENTO AMBULANCIAS (km por galón): escriba "
        "el mes en la celda amarilla.",
        "Entregue un archivo por mes y por sede (o consolidado de la ESE) a la Subgerencia Administrativa a más tardar el día 5 "
        "del mes siguiente. Nombre sugerido: COMBUSTIBLE_<HOSPITAL o ESE>_<AAAA-MM>.xlsx",
        "La Subgerencia lo carga en la herramienta de Costeo ABC de ambulancias (Cargas del mes › Registro de combustible). "
        "Lo de ambulancias pasa al costo real de cada ambulancia; lo de los demás equipos queda como gasto de la sede.",
    ]
    _titulo_tabla(instr, 6, "CÓMO DILIGENCIAR Y ENTREGAR EL FORMATO", 4)
    for i, p in enumerate(pasos, start=7):
        instr.cell(i, 1, i - 6).alignment = CENTRO
        instr.merge_cells(start_row=i, start_column=2, end_row=i, end_column=4)
        instr.cell(i, 2, p).alignment = Alignment(wrap_text=True, vertical="top")
        instr.row_dimensions[i].height = 32
    fila = 7 + len(pasos) + 1
    _titulo_tabla(instr, fila, "CAMPOS DE LA HOJA REGISTRO", 4)
    _encabezados_tabla(instr, fila + 1, ["N°", "Campo", "Obligatorio", "Cómo diligenciarlo"])
    instr.row_dimensions[fila + 1].height = 20
    for k, (clave, enc, ancho, tipo, oblig, ayuda) in enumerate(COLUMNAS, start=1):
        r = fila + 1 + k
        for j, v in enumerate([k, enc, "Sí" if oblig else ("Automático" if tipo == "calculo" else "No"), ayuda], start=1):
            c = instr.cell(r, j, v)
            c.border = BORDE
            c.alignment = Alignment(wrap_text=True, vertical="top")

    # --- CONTROL DE CAMBIOS ---
    _encabezado(ctrl, "CONTROL DE CAMBIOS", 4, logo, **cab)
    _encabezados_tabla(ctrl, 6, ["Versión", "Fecha", "Descripción del cambio", "Aprobó"])
    ctrl.cell(7, 1, VERSION)
    ctrl.cell(7, 2, "diciembre de 2026")
    ctrl.cell(7, 3, "Creación del formato. Reemplaza el formulario de combustible de «otros equipos» y lo amplía a "
                    "ambulancias y vehículos: tipo de equipo y de combustible, odómetro y horómetro, número de factura, "
                    "validación de fechas (evita años como 0026), valor por galón y alertas frente al precio de "
                    "referencia, resumen del mes y rendimiento por ambulancia. Incluye la urea (ARLA 32) en litros y los "
                    "tipos unidad móvil odontológica y vehículo de carga. Se carga en la herramienta de Costeo ABC.")
    ctrl.cell(7, 4, "Pendiente: Calidad / Subgerencia Administrativa")
    ctrl.row_dimensions[7].height = 90
    for j, ancho in zip("ABCD", (10, 18, 90, 30)):
        ctrl.column_dimensions[j].width = ancho
    for j in range(1, 5):
        ctrl.cell(7, j).alignment = Alignment(wrap_text=True, vertical="top")
        ctrl.cell(7, j).border = BORDE

    wb.active = 0
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
