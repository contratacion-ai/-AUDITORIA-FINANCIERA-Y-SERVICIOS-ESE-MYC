"""Formato RYC-FO-015 «Plantilla de referencia y contrarreferencia».

* ``generar_formato``: versión 003 del formato, lista para diligenciar mes a
  mes. Mantiene la forma en que el proceso lo diligencia hoy (fecha y hora en
  columnas separadas, firmas) y agrega listas desplegables, validación de
  fechas y horas, tipo de documento, sexo, destino por municipio, estado,
  cálculo de tiempos, indicador de oportunidad y medición por EPS.
* ``leer_referencia``: lee las versiones 003 y 002 y también la 001 que usa
  hoy el proceso (una hoja por mes o una sola hoja), ubicando las columnas por
  su nombre y tolerando lo que se digita a mano: horas como «14+30», «2:30 PM»
  o «1430»; fechas como texto, con «//» o con el año mal escrito; el tipo de
  documento dentro de la cédula («TI:1234»); la edad como «10 AÑOS» u «8 MESES».

Protección de datos (Ley 1581 de 2012): el nombre del paciente y las firmas
nunca se leen; el número de documento solo se usa para calcular su hash con
sal, igual que en la facturación y los RIPS.
"""

from __future__ import annotations

import datetime as dt
import io
import re
from collections import Counter
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import hallazgo, normalizar
from .facturacion_his import hash_documento

CODIGO, VERSION, NIT = "RYC-FO-015", "003", "900.304.131 - 8"
TITULO = "PLANTILLA DE REFERENCIA Y CONTRARREFERENCIA DE LA ESE MORENO Y CLAVIJO"
LOGO = Path(__file__).resolve().parent.parent / "static" / "flota" / "logo_ese.png"
FILAS = 600  # filas preparadas por archivo (un mes de un hospital, o el consolidado)
FILA_ENC = 7

TIPOS_REGISTRO = ["REFERENCIA", "CONTRARREFERENCIA"]
TIPOS_DOCUMENTO = ["CC", "TI", "RC", "CE", "PA", "PE", "PT", "CN", "MS", "AS", "SC", "CD", "DE"]
UNIDADES_EDAD = ["AÑOS", "MESES", "DÍAS"]
SEXOS = ["F", "M", "I"]
REGIMENES = ["CONTRIBUTIVO", "SUBSIDIADO", "ESPECIAL O EXCEPCIÓN", "POBLACIÓN NO AFILIADA", "PARTICULAR", "SOAT / ADRES"]
TIPOS_TRASLADO = ["TAB", "TAM", "AÉREO", "FLUVIAL", "OTRO"]
SI_NO = ["SI", "NO"]
ESTADOS = ["TRASLADADO", "PENDIENTE DE ACEPTACIÓN", "RECHAZADO POR IPS DESTINO", "CANCELADO", "FALLECIDO ANTES DEL TRASLADO",
           "TRASLADO POR OTRO MEDIO"]
ESPECIALIDADES = [
    "MEDICINA INTERNA", "PEDIATRÍA", "GINECOOBSTETRICIA", "CIRUGÍA GENERAL", "ORTOPEDIA Y TRAUMATOLOGÍA", "NEUROLOGÍA",
    "NEUROCIRUGÍA", "CIRUGÍA PLÁSTICA", "CARDIOLOGÍA", "PSIQUIATRÍA", "UROLOGÍA", "OFTALMOLOGÍA", "OTORRINOLARINGOLOGÍA",
    "URGENCIAS", "UCI ADULTOS", "UCI PEDIÁTRICA", "UCI NEONATAL", "UNIDAD DE QUEMADOS", "IMAGENOLOGÍA / APOYO DIAGNÓSTICO", "OTRA",
]
# EPS y pagadores que aparecen en los registros de referencia de la ESE (2026)
EPS_FRECUENTES = ["NUEVA EPS", "SANITAS", "COOSALUD", "CAPRESOCA", "UAESA", "FOMAG (FIDUPREVISORA)", "SOAT", "ADRES",
                  "FAMISANAR", "SALUD TOTAL", "FUERZAS MILITARES", "POLICÍA NACIONAL", "PARTICULAR"]
# IPS destino frecuentes -> municipio (para identificar el recorrido del manual tarifario)
IPS_DESTINO = {
    "HOSPITAL DEL SARARE (SARAVENA)": "SARAVENA",
    "HOSPITAL SAN VICENTE DE ARAUCA (ARAUCA)": "ARAUCA",
    "HOSPITAL SAN ANTONIO DE TAME (TAME)": "TAME",
    "HOSPITAL REGIONAL DE LA ORINOQUÍA (YOPAL)": "YOPAL",
    "HOSPITAL UNIVERSITARIO ERASMO MEOZ (CÚCUTA)": "CUCUTA",
    "HOSPITAL SAN FRANCISCO DE FORTUL (FORTUL)": "FORTUL",
    "HOSPITAL SAN LORENZO DE ARAUQUITA (ARAUQUITA)": "ARAUQUITA",
    "HOSPITAL SAN JUAN DE DIOS (PUERTO RONDÓN)": "PUERTO RONDON",
    "HOSPITAL SAN JOSÉ (CRAVO NORTE)": "CRAVO NORTE",
    "OTRA IPS": "",
}

# Palabras del nombre de la IPS destino -> municipio (cómo lo escribe referencia: «HOSPITAL DEL SARARE», «HSVA»...)
DESTINOS_IPS = [
    (("SARARE", "SARERE"), "SARAVENA"),
    (("SAN VICENTE", "HSVA", "HOSPITAL DEPARTAMENTAL DE ARAUCA"), "ARAUCA"),
    (("ORINOQUIA", "HORO"), "YOPAL"),
    (("ERASMO MEOZ", "HUEM"), "CUCUTA"),
    (("SAN ANTONIO DE TAME", "HSAT"), "TAME"),
    (("SAN FRANCISCO DE FORTUL", "HSFF"), "FORTUL"),
    (("SAN LORENZO", "HSLA"), "ARAUQUITA"),
    (("SAN JUAN DE DIOS", "HSJD"), "PUERTO RONDON"),
    (("SAN JOSE DE CRAVO",), "CRAVO NORTE"),
]
# Municipio -> nombre de la IPS destino de la lista (para mostrar un solo nombre por hospital)
MUNICIPIO_A_IPS = {m: nombre for nombre, m in IPS_DESTINO.items() if m}
# Municipios destino con un solo hospital (confirmado por la ESE): si solo se escribe el municipio, es ese hospital
MUNICIPIOS_UN_HOSPITAL = {"SARAVENA", "ARAUCA"}

# Especialidad escrita a mano -> especialidad de la lista (la palabra que aparece primero manda:
# «MEDICINA INTERNA + CIRUGIA» -> MEDICINA INTERNA)
ESPECIALIDADES_CLAVE = [
    (("GINECO", "GINECOLOGO", "OBSTET", "OBSTRET"), "GINECOOBSTETRICIA"),
    (("ORTOP", "TRAUMATOLOG"), "ORTOPEDIA Y TRAUMATOLOGÍA"),
    (("NEUROCIRUG",), "NEUROCIRUGÍA"),
    (("NEUROLOG", "NEURLOG"), "NEUROLOGÍA"),
    (("PEDI", "PEDITRIA", "PEDIETRIA"), "PEDIATRÍA"),
    (("MEDICINA INTERNA", "MEDICIINA INTERNA", "MEDICINA INTERA", "INTERNISTA"), "MEDICINA INTERNA"),
    (("CIRUGIA MAXILOFACIAL", "MAXILOFACIAL"), "CIRUGÍA MAXILOFACIAL"),
    (("CIRUGIA PLASTICA", "PLASTICA"), "CIRUGÍA PLÁSTICA"),
    (("CIRUGIA", "CIRUJANO"), "CIRUGÍA GENERAL"),
    (("UCI", "CUIDADO INTENSIVO", "CUIDADOS INTENSIVOS"), "UCI ADULTOS"),
    (("PSIQ", "PSQUI", "PSICOLOG"), "PSIQUIATRÍA"),
    (("UROLOG",), "UROLOGÍA"),
    (("OFTALMOL", "OFTAMOL"), "OFTALMOLOGÍA"),
    (("OTORRINO",), "OTORRINOLARINGOLOGÍA"),
    (("CARDIOLOG",), "CARDIOLOGÍA"),
    (("GASTRO",), "GASTROENTEROLOGÍA"),
    (("QUEMADO",), "UNIDAD DE QUEMADOS"),
    (("IMAGEN", "TAC", "RESONANCIA", "ECOGRAF", "RAYOS X"), "IMAGENOLOGÍA / APOYO DIAGNÓSTICO"),
    (("URGENCIA",), "URGENCIAS"),
    (("MEDICINA GENERAL", "MEDICO GENERAL"), "MEDICINA GENERAL"),
    (("SIN INF", "SIN DATO"), "SIN INFORMACIÓN"),
    (("APH", "PREHOSPITALARIA"), "APH"),
]

# Grupos de diagnóstico aproximados (por código CIE-10 o por palabras del texto). La primera regla que aplica manda.
GRUPOS_DIAGNOSTICO = [
    ("Atención prehospitalaria (APH, sin diagnóstico)", (), ("APH",)),
    ("Obstétrico y ginecológico", ("O",), ("PARTO", "EMBARAZO", "GESTACION", "ABORTO", "AMENAZA DE", "SEMANAS", "PREECLAMPSIA",
                                           "PRECLAMSIA", "ECLAMPSIA", "PUERPER", "HEMORRAGIA UTERINA", "HEMORRAGIA VAGINAL", "POSPARTO",
                                           "SANGRADO VAGINAL", "OBSTETRIC")),
    ("Trauma, fracturas y heridas", ("S", "T0", "T1"), ("FRACTURA", "TRAUMA", "HERIDA", "CONTUSION", "LUXACION", "ESGUINCE",
                                                         "AMPUTACION", "TENDON", "POLITRAUM", "ACCIDENTE", "LESION TRAUMATICA",
                                                         "EPIFISIS", "DIAFISIS", "LACERACION", "LIGAMENTO", "RUPTURA", "TRAUATIM",
                                                         "TRAUMATIMO")),
    ("Quemaduras, intoxicaciones y mordeduras", ("T2", "T3", "T4", "T5", "T6"),
     ("QUEMADURA", "INTOXIC", "ENVENEN", "MORDEDURA", "OFIDIC", "ACCIDENTE OFIDICO", "ALACRAN", "PICADURA", "HERBICIDA",
      "TOXIC", "ORGANOFOSFOR")),
    ("Neurológico", ("G", "I6"), ("CEFALEA", "CONVULS", "EPILEP", "INTRACRANEAL", "CEREBROVASCULAR", "ACV", "PARALISIS",
                                   "HEMIPARESIA", "ISQUEMICO TRANSITORIO", "MENINGITIS", "ENCEFAL")),
    ("Cardiovascular", ("I",), ("INFARTO", "MIOCARDIO", "ANGINA", "PRECORDIAL", "CARDIACA", "HIPERTENSI", "HIPERTENCI",
                                "ARRITMIA", "TORACICO", "CORONARI", "TROMBOSIS", "TAQUICARDIA", "BRADICARDIA", "BRADCARDIA",
                                "FIBRILACION", "BLOQUEO", "SUPRAVENTRICULAR", "ICC", "SINCOPE", "SICOPE")),
    ("Abdomen agudo y digestivo", ("K", "R10"), ("ABDOMINAL", "APENDICITIS", "COLECIST", "COLELITIASIS", "COLESTASIS",
                                                  "OBSTRUCCION", "HERNIA", "PERITONITIS", "PANCREATITIS",
                                                  "HEMORRAGIA DIGESTIVA", "GASTRO", "APENDI", "AENDICITIS", "VESICULA",
                                                  "BILIAR", "COLANGITIS", "HEMORROID")),
    ("Respiratorio", ("J",), ("NEUMONIA", "ASMA", "EPOC", "BRONQUI", "RESPIRATORI", "DISNEA", "INSUFICIENCIA RESPIRATORIA",
                              "PLEURAL")),
    ("Urinario y renal", ("N",), ("URINARI", "IVU", "RENAL", "PIELONEFR", "LITIASIS", "HEMATURIA", "ESCROTO", "TESTICUL",
                                  "NEFRITIC")),
    ("Infeccioso y tropical", ("A", "B"), ("DENGUE", "MALARIA", "PALUDISMO", "LEPTOSPIROSIS", "SEPSIS", "CELULITIS",
                                          "FIEBRE", "INFECCION", "FECCION", "ABSCESO", "TUBERCULOSIS", "VIH", "OSTEOM", "OTITIS")),
    ("Oftalmológico", ("H0", "H1", "H2", "H3", "H4", "H5"), ("GLAUCOMA", "CORNEA", "PARPADO", "OCULAR", "OJO")),
    ("Salud mental", ("F",), ("PSICOS", "PSIQUI", "DEPRESI", "SUICID", "AGITACION", "ANSIEDAD", "ESQUIZOFREN", "BIPOLAR")),
    ("Nutricional y metabólico", ("E",), ("DESNUTRICION", "DESHIDRATACION", "DIABET", "HIPOGLICEMIA", "HIPERGLICEMIA",
                                          "CETOACIDOSIS")),
    ("Neonatal y perinatal", ("P",), ("NEONAT", "RECIEN NACIDO", "ICTERICIA", "PREMATURO")),
    ("Síntomas generales (malestar, mareo, fatiga)", ("R",), ("MALESTAR", "MAREO", "FATIGA", "DESVANECIMIENTO", "COLAPSO")),
]


def normalizar_especialidad(v) -> str:
    t = normalizar(v)
    if not t:
        return ""
    mejor = None
    for claves, nombre in ESPECIALIDADES_CLAVE:
        for k in claves:
            pos = t.find(k)
            if pos >= 0 and (mejor is None or pos < mejor[0]):
                mejor = (pos, nombre)
    if mejor:
        return mejor[1]
    return "NO RECONOCIDA" if re.search(r"\d", t) else t[:80]


def extraer_cie10(texto) -> str:
    """Código CIE-10 al inicio del diagnóstico («K359 APENDICITIS…» -> K359)."""
    m = re.match(r"\s*([A-Z]\d{2}[0-9X]?)\b", normalizar(texto))
    return m.group(1) if m else ""


def grupo_diagnostico(cie10: str, texto: str) -> str:
    """Grupo clínico aproximado: por el código CIE-10 si lo hay, si no por palabras del texto."""
    codigo = (cie10 or extraer_cie10(texto) or "").upper()
    t = normalizar(texto)
    if codigo:
        for nombre, prefijos, _ in GRUPOS_DIAGNOSTICO:
            if prefijos and codigo.startswith(prefijos):
                return nombre
    palabras_texto = set(re.findall(r"[A-Z]+", t))
    for nombre, _, palabras in GRUPOS_DIAGNOSTICO:
        if any((p in palabras_texto) if len(p) <= 3 else (p in t) for p in palabras):
            return nombre
    return "Otros y sin clasificar" if t else "Sin diagnóstico"


def ips_destino_canonica(texto: str, municipio: str = "") -> str:
    """Un solo nombre por hospital destino («HOSPITAL SARARE», «SARERE» -> HOSPITAL DEL SARARE (SARAVENA)).
    Si solo se escribió el municipio: en Saravena y Arauca hay un solo hospital (Hospital del Sarare y Hospital
    San Vicente), así que es ese; en otros municipios queda «IPS NO ESPECIFICADA (municipio)»."""
    t = normalizar(texto)
    compacto = re.sub(r"[^A-Z]", "", t)
    for nombre in IPS_DESTINO:
        if t and t == normalizar(nombre):
            return nombre
    for claves, m in DESTINOS_IPS:
        if any(k in t or (" " not in k and len(k) <= 5 and compacto == k) for k in claves):
            return MUNICIPIO_A_IPS.get(m, f"IPS DE {m}")
    if municipio and (not t or t == normalizar(municipio) or normalizar(municipio) in t):
        m = normalizar(municipio)
        if m in MUNICIPIOS_UN_HOSPITAL and m in MUNICIPIO_A_IPS:
            return MUNICIPIO_A_IPS[m]
        return f"IPS NO ESPECIFICADA ({m})"
    return t[:150] or "SIN DESTINO"


# (clave, encabezado, ancho, tipo, obligatorio, ayuda)
COLUMNAS = [
    ("tipo_registro", "TIPO DE REGISTRO", 17, "lista", True, "REFERENCIA (remisión que sale) o CONTRARREFERENCIA (paciente que regresa)."),
    ("sede", "IPS QUE REPORTA (HOSPITAL QUE REMITE)", 30, "lista", True, "Hospital o centro de salud de la ESE desde donde sale el paciente (lista)."),
    ("fecha_reporte", "FECHA DE REPORTE DE REMISIÓN", 12, "fecha", True, "dd/mm/aaaa"),
    ("hora_reporte", "HORA DE REPORTE DE REMISIÓN", 10, "hora", True, "hh:mm en 24 horas, con dos puntos: 14:30 (no 14+30 ni 2:30 PM)."),
    ("eps", "EPS", 18, "lista_libre", True, "EPS o pagador (lista). Escriba NUEVA EPS completo, no N/EPS."),
    ("regimen", "RÉGIMEN", 16, "lista", False, "Régimen de afiliación."),
    ("nombre", "NOMBRE DEL PACIENTE", 28, "texto", True, "Para el registro de referencia; la herramienta de costeo no lo lee."),
    ("tipo_documento", "TIPO DE DOCUMENTO", 11, "lista", True, "CC, TI, RC, CE, PT, CN, MS... en su propia columna (no dentro del número)."),
    ("documento", "NÚMERO DE DOCUMENTO", 16, "texto", True, "Solo números, sin puntos, espacios ni letras. Con él se cruza la remisión con la facturación (la herramienta lo guarda cifrado)."),
    ("edad", "EDAD", 7, "entero", True, "Solo el número (p. ej. 10). La unidad va en la columna siguiente."),
    ("unidad_edad", "UNIDAD DE LA EDAD", 10, "lista", True, "AÑOS, MESES o DÍAS."),
    ("sexo", "SEXO", 7, "lista", True, "F, M o I (indeterminado)."),
    ("especialidad", "ESPECIALIDAD REQUERIDA", 22, "lista_libre", True, "Especialidad o servicio que se solicita (lista)."),
    ("cie10", "DIAGNÓSTICO CIE-10 (CÓDIGO)", 12, "cie10", False, "Código CIE-10 de 3 o 4 caracteres, p. ej. O800, S069, J189."),
    ("diagnostico", "DIAGNÓSTICO", 28, "texto", True, "Descripción del diagnóstico."),
    ("tipo_traslado", "TIPO DE TRASLADO", 11, "lista", True, "TAB (básico), TAM (medicalizado), AÉREO, FLUVIAL u OTRO."),
    ("acompanamiento", "ACOMPAÑAMIENTO MÉDICO", 13, "lista", True, "SI o NO."),
    ("hora_llamada", "HORA DE LLAMADA AL EQUIPO DE REFERENCIA", 11, "hora", True, "hh:mm (24 horas)."),
    ("hora_llegada_equipo", "HORA DE LLEGADA DEL EQUIPO DE REFERENCIA", 11, "hora", True, "hh:mm (24 horas)."),
    ("placa", "No. DE PLACA DE LA AMBULANCIA", 12, "lista", True, "Placa de la ambulancia de la ESE (lista, sin guion). NO APLICA si el traslado fue aéreo, de otra IPS o por otro medio."),
    ("ips_destino", "IPS DESTINO", 30, "lista_libre", True, "IPS que recibe (lista; si no está, escríbala)."),
    ("municipio_destino", "MUNICIPIO O VEREDA DESTINO", 18, "lista_libre", True, "Municipio de la IPS destino (lista del manual tarifario). Con él se identifica el recorrido y su tarifa."),
    ("fecha_aceptacion", "FECHA DE ACEPTACIÓN", 12, "fecha", True, "dd/mm/aaaa. Cuando la IPS destino acepta al paciente."),
    ("hora_aceptacion", "HORA DE ACEPTACIÓN", 10, "hora", True, "hh:mm (24 horas)."),
    ("fecha_salida", "FECHA DE SALIDA DE REMISIÓN", 12, "fecha", True, "dd/mm/aaaa. Salida de la ambulancia con el paciente."),
    ("hora_salida", "HORA DE SALIDA DE REMISIÓN", 10, "hora", True, "hh:mm (24 horas)."),
    ("fecha_llegada", "FECHA DE LLEGADA AL HOSPITAL DESTINO", 12, "fecha", False, "dd/mm/aaaa. Vacía = mismo día de la salida."),
    ("hora_llegada", "HORA DE LLEGADA AL HOSPITAL DESTINO", 10, "hora", True, "hh:mm (24 horas)."),
    ("km", "KM RECORRIDOS (IDA Y VUELTA)", 11, "decimal", False, "Odómetro final − inicial, si se registra."),
    ("autorizacion", "NÚMERO DE AUTORIZACIÓN", 16, "texto", False, "Autorización de la EPS para el traslado."),
    ("factura", "No. DE FACTURA O INGRESO", 16, "texto", False, "Factura (p. ej. FHJD12345) o número de ingreso del HIS, si se conoce."),
    ("estado", "ESTADO DE LA REMISIÓN", 22, "lista", True, "TRASLADADO, PENDIENTE, RECHAZADO, CANCELADO..."),
    ("medico", "FIRMA Y NOMBRE DEL MÉDICO", 22, "texto", True, "Médico que remite."),
    ("auxiliar", "FIRMA Y NOMBRE DEL AUX. DE ENFERMERÍA", 22, "texto", True, "Auxiliar que acompaña."),
    ("responsable", "FIRMA DE JEFE RESPONSABLE DEL TURNO", 22, "texto", True, "Jefe de enfermería del turno."),
    ("observaciones", "OBSERVACIONES", 30, "texto", False, "Novedades del traslado."),
    ("espera_h", "ESPERA HASTA ACEPTACIÓN (HORAS)", 12, "calculo", False, "Se calcula sola: aceptación − reporte."),
    ("respuesta_min", "RESPUESTA DEL EQUIPO (MINUTOS)", 12, "calculo", False, "Se calcula sola: llegada del equipo − llamada."),
    ("duracion_h", "DURACIÓN DEL TRASLADO (HORAS)", 12, "calculo", False, "Se calcula sola: llegada al destino − salida."),
    ("mes_clave", "MES (AAAAMM)", 9, "calculo", False, "Se calcula solo; lo usan las hojas de indicadores y MEDICIÓN POR EPS."),
]
COL = {c[0]: i + 1 for i, c in enumerate(COLUMNAS)}

GRIS = PatternFill("solid", fgColor="EDEDED")
VERDE = PatternFill("solid", fgColor="1E7B34")
VERDE_CLARO = PatternFill("solid", fgColor="E8F3EA")
AMARILLO = PatternFill("solid", fgColor="FFF4CC")
ROJO_CLARO = PatternFill("solid", fgColor="F8D7DA")
FINO = Side(style="thin", color="9E9E9E")
BORDE = Border(left=FINO, right=FINO, top=FINO, bottom=FINO)
CENTRO = Alignment(horizontal="center", vertical="center", wrap_text=True)


# ---------------------------------------------------------------------------
# Generación del formato v002
# ---------------------------------------------------------------------------


def _encabezado(ws, titulo: str, ultima_col: int, logo: bool, codigo: str = None, version: str = None,
                fecha: str = "noviembre de 2026"):
    """Bloque de logo y NIT, título y bloque de código/versión. En hojas anchas
    (REGISTRO) el título y el código quedan junto al logo, visibles en pantalla."""
    n_logo = 3 if ultima_col >= 8 else 1  # columnas del bloque del logo
    if ultima_col > 12:
        fin_titulo, col_cod, fin_cod = n_logo + 7, n_logo + 8, n_logo + 9
    else:
        fin_titulo, col_cod, fin_cod = ultima_col - 1, ultima_col, ultima_col
    ini = get_column_letter(n_logo + 1)
    fin = get_column_letter(fin_titulo)
    ws.merge_cells(f"A1:{get_column_letter(n_logo)}4")
    ws["A1"] = f"NIT: {NIT}"
    ws["A1"].alignment = Alignment(horizontal="left", vertical="bottom")
    ws["A1"].font = Font(size=8, bold=True)
    ws.merge_cells(f"{ini}1:{fin}2")
    ws[f"{ini}1"] = "SISTEMA INTEGRADO DE GESTIÓN"
    ws.merge_cells(f"{ini}3:{fin}4")
    ws[f"{ini}3"] = titulo
    for celda, es_titulo in ((f"{ini}1", False), (f"{ini}3", True)):
        ws[celda].alignment = CENTRO
        ws[celda].font = Font(bold=True, size=12 if es_titulo else 11, color="1E7B34" if es_titulo else "000000")
    for fila, texto in ((1, f"CÓDIGO: {codigo or CODIGO}"), (2, f"VERSIÓN: {version or VERSION}"), (3, f"FECHA: {fecha}"),
                        (4, "PÁGINA: 1 DE 1")):
        if fin_cod > col_cod:
            ws.merge_cells(start_row=fila, start_column=col_cod, end_row=fila, end_column=fin_cod)
        c = ws.cell(fila, col_cod, texto)
        c.font = Font(size=9, bold=True)
        c.alignment = Alignment(horizontal="left", vertical="center")
        for j in range(col_cod, fin_cod + 1):
            ws.cell(fila, j).border = BORDE
    for fila in range(1, 5):
        ws.row_dimensions[fila].height = 18
    if logo and LOGO.exists():
        try:
            from openpyxl.drawing.image import Image

            img = Image(str(LOGO))  # requiere Pillow; sin él el formato sale sin logo
        except ImportError:
            img = None
        if img is not None:
            img.width, img.height = 210, 57
            ws.add_image(img, "A1")
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_setup.orientation = "landscape"


def _titulo_tabla(ws, fila, texto, ultima_col):
    ws.merge_cells(start_row=fila, start_column=1, end_row=fila, end_column=ultima_col)
    c = ws.cell(fila, 1, texto)
    c.font = Font(bold=True, color="FFFFFF", size=11)
    c.fill = VERDE
    c.alignment = Alignment(horizontal="left" if ultima_col > 12 else "center", vertical="center", wrap_text=False)


def _encabezados_tabla(ws, fila, textos):
    for j, t in enumerate(textos, start=1):
        c = ws.cell(fila, j, t)
        c.font = Font(bold=True, size=9)
        c.fill = VERDE_CLARO
        c.alignment = CENTRO
        c.border = BORDE
    ws.row_dimensions[fila].height = 45


def _grupos_dx_formula() -> list[tuple[str, str, list[tuple[str, str]]]]:
    """(grupo, códigos, criterios ±) de cada grupo de diagnóstico con prefijos CIE-10. Respeta el orden de
    GRUPOS_DIAGNOSTICO: un prefijo más específico de un grupo anterior (I6 en Neurológico) se resta del general (I)."""
    salida, anteriores = [], []
    for nombre, prefijos, _ in GRUPOS_DIAGNOSTICO:
        if not prefijos:
            continue
        crit = [("+", f'"{p}*"') for p in prefijos]
        crit += [("-", f'"{q}*"') for q in anteriores if any(q.startswith(p) and q != p for p in prefijos)]
        codigos = ", ".join(p + "…" for p in prefijos)
        if any(s == "-" for s, _ in crit):
            codigos += " (sin " + ", ".join(c.strip('"*') for s, c in crit if s == "-") + ")"
        salida.append((nombre, codigos, crit))
        anteriores += list(prefijos)
    return salida


def _tabla_indicador(ws, rg, campo: str, etiquetas: list[str], filas: list[dict], columnas: list[tuple], fila0: int):
    """Tabla de indicador con fórmulas sobre la hoja REGISTRO.

    filas: {"etiquetas": [...], "crit": [(±, criterio)] | None, "tipo": "item"|"otras"|"total"}
    columnas: (encabezado, tipo, arg, formato). tipo "n" (conteo; arg = condiciones extra), "pct" (arg = índice
    de la columna de conteo), "avg" (arg = (campo a promediar, condiciones))."""
    n_lab = len(etiquetas)
    _encabezados_tabla(ws, fila0, etiquetas + [c[0] for c in columnas])
    prim = fila0 + 1
    tot = prim + len(filas) - 1
    otras = [prim + i for i, f in enumerate(filas) if f["tipo"] == "otras"]
    items = [prim + i for i, f in enumerate(filas) if f["tipo"] == "item"]
    for i, f in enumerate(filas):
        r = prim + i
        for j, v in enumerate(f["etiquetas"], start=1):
            ws.cell(r, j, v)
        for k, (enc, tipo, arg, fmt) in enumerate(columnas):
            j = n_lab + 1 + k
            letra = get_column_letter(j)
            valor = None
            if tipo == "n":
                if f["tipo"] == "total":
                    valor = f"=COUNTIFS({arg[1:]})"
                elif f["tipo"] == "otras":
                    resta = "-".join(f"{letra}{x}" for x in items + [o for o in otras if o != r])
                    valor = f"=MAX(0,{letra}{tot}-{resta})"
                else:
                    partes = [f"{s if n or s == '-' else ''}COUNTIFS({rg(campo)},{c}{arg})" for n, (s, c) in enumerate(f["crit"])]
                    valor = "=" + "".join(partes)
            elif tipo == "pct":
                col_n = get_column_letter(n_lab + 1 + arg)
                valor = f'=IFERROR({col_n}{r}/{col_n}${tot},"")'
            elif tipo == "avg":
                campo_avg, conds = arg
                if f["tipo"] == "total":
                    valor = f'=IFERROR(AVERAGEIFS({rg(campo_avg)}{conds}),"")'
                elif f["tipo"] == "item" and len(f["crit"]) == 1:
                    valor = f'=IFERROR(AVERAGEIFS({rg(campo_avg)},{rg(campo)},{f["crit"][0][1]}{conds}),"")'
            c = ws.cell(r, j, valor)
            if fmt:
                c.number_format = fmt
        for j in range(1, n_lab + len(columnas) + 1):
            c = ws.cell(r, j)
            c.border = BORDE
            if f["tipo"] == "total":
                c.font = Font(bold=True)
                c.fill = VERDE_CLARO
            elif f["tipo"] == "otras":
                c.font = Font(italic=True)
    # barra de datos en el conteo del mes para ver de un vistazo los más frecuentes
    from openpyxl.formatting.rule import DataBarRule

    col_mes = get_column_letter(n_lab + 1)
    ws.conditional_formatting.add(f"{col_mes}{prim}:{col_mes}{tot - 1}",
                                  DataBarRule(start_type="num", start_value=0, end_type="max", color="63BE7B"))
    return tot


def _selector_mes(ws, ultima_col: int, titulo: str):
    _titulo_tabla(ws, 6, titulo, ultima_col)
    ws["A7"] = "MES A MEDIR (AAAAMM):"
    ws["A7"].font = Font(bold=True)
    hoy = dt.date.today()
    ws["B7"] = hoy.year * 100 + hoy.month
    ws["B7"].fill = AMARILLO
    ws["B7"].font = Font(bold=True)
    ws["C7"] = "Escriba el mes en la celda amarilla (p. ej. 202610). Las columnas «del año» suman enero a diciembre de ese año."
    ws["C7"].font = Font(italic=True, size=9)


def _condiciones(rg):
    mes = f",{rg('mes_clave')},$B$7"
    ano = (f',{rg("mes_clave")},">="&(INT($B$7/100)*100+1),{rg("mes_clave")},"<="&(INT($B$7/100)*100+12)')
    return mes, ano


def _indicador_especialidad(ws, rg, logo):
    _encabezado(ws, "INDICADOR: REMISIONES POR ESPECIALIDAD REQUERIDA", 9, logo)
    _selector_mes(ws, 9, "¿QUÉ ESPECIALIDADES SE ESTÁN REMITIENDO? (se calcula con la hoja REGISTRO)")
    mes, ano = _condiciones(rg)
    filas = [{"etiquetas": [e], "crit": [("+", f"$A{9 + i}")], "tipo": "item"} for i, e in enumerate(ESPECIALIDADES)]
    filas += [{"etiquetas": ["SIN DILIGENCIAR"], "crit": [("+", '""')], "tipo": "item"},
              {"etiquetas": ["OTRAS (escritas fuera de la lista)"], "crit": None, "tipo": "otras"},
              {"etiquetas": ["TOTAL"], "crit": None, "tipo": "total"}]
    columnas = [
        ("REMISIONES DEL MES", "n", mes, "0"),
        ("% DEL MES", "pct", 0, "0.0%"),
        ("TRASLADADAS (MES)", "n", mes + f',{rg("estado")},"TRASLADADO"', "0"),
        ("CON ACOMPAÑAMIENTO MÉDICO (MES)", "n", mes + f',{rg("acompanamiento")},"SI"', "0"),
        ("TAM – MEDICALIZADO (MES)", "n", mes + f',{rg("tipo_traslado")},"TAM"', "0"),
        ("ESPERA PROMEDIO HASTA ACEPTACIÓN (HORAS, MES)", "avg", ("espera_h", mes), "0.0"),
        ("REMISIONES DEL AÑO", "n", ano, "0"),
        ("% DEL AÑO", "pct", 6, "0.0%"),
    ]
    tot = _tabla_indicador(ws, rg, "especialidad", ["ESPECIALIDAD REQUERIDA"], filas, columnas, 8)
    _nota(ws, tot + 2, [
        "Lectura: la especialidad con más remisiones indica dónde la ESE depende más de la red externa; compárela "
        "con la oferta de especialistas propios o por telemedicina.",
        "«SIN DILIGENCIAR» y «OTRAS» deben tender a cero: use la lista desplegable de la hoja REGISTRO.",
    ])
    ws.column_dimensions["A"].width = 36
    for col in "BCDEFGHI":
        ws.column_dimensions[col].width = 15


def _indicador_diagnostico(ws, rg, logo):
    _encabezado(ws, "INDICADOR: REMISIONES POR GRUPO DE DIAGNÓSTICO (CIE-10)", 9, logo)
    _selector_mes(ws, 9, "¿POR QUÉ DIAGNÓSTICOS SE REMITE? (según el código CIE-10 de la hoja REGISTRO)")
    mes, ano = _condiciones(rg)
    filas = [{"etiquetas": [g, cod], "crit": crit, "tipo": "item"} for g, cod, crit in _grupos_dx_formula()]
    filas += [{"etiquetas": ["SIN CÓDIGO CIE-10", "(columna vacía)"], "crit": [("+", '""')], "tipo": "item"},
              {"etiquetas": ["OTROS CAPÍTULOS CIE-10", "resto de códigos"], "crit": None, "tipo": "otras"},
              {"etiquetas": ["TOTAL", ""], "crit": None, "tipo": "total"}]
    columnas = [
        ("REMISIONES DEL MES", "n", mes, "0"),
        ("% DEL MES", "pct", 0, "0.0%"),
        ("TRASLADADAS (MES)", "n", mes + f',{rg("estado")},"TRASLADADO"', "0"),
        ("CON ACOMPAÑAMIENTO MÉDICO (MES)", "n", mes + f',{rg("acompanamiento")},"SI"', "0"),
        ("REMISIONES DEL AÑO", "n", ano, "0"),
        ("% DEL AÑO", "pct", 4, "0.0%"),
    ]
    tot = _tabla_indicador(ws, rg, "cie10", ["GRUPO DE DIAGNÓSTICO", "CÓDIGOS CIE-10"], filas, columnas, 8)
    sin = tot - 2
    r = tot + 2
    _titulo_tabla(ws, r, "CALIDAD DEL REGISTRO DEL DIAGNÓSTICO", 8)
    ws.cell(r + 1, 1, "% de remisiones del mes con código CIE-10").font = Font(bold=True)
    c = ws.cell(r + 1, 3, f'=IFERROR(1-C{sin}/C{tot},"")')
    c.number_format = "0.0%"
    ws.cell(r + 2, 1, "Meta institucional").font = Font(bold=True)
    meta = ws.cell(r + 2, 3, 0.9)
    meta.number_format = "0%"
    meta.fill = AMARILLO
    ws.cell(r + 3, 1, "Resultado").font = Font(bold=True)
    ws.cell(r + 3, 3, f'=IF(C{r + 1}="","",IF(C{r + 1}>=C{r + 2},"CUMPLE","NO CUMPLE"))').font = Font(bold=True)
    for k in range(r + 1, r + 4):
        for j in (1, 2, 3):
            ws.cell(k, j).border = BORDE
    ws.conditional_formatting.add(f"C{r + 3}", FormulaRule(formula=[f'C{r + 3}="NO CUMPLE"'], fill=ROJO_CLARO))
    _nota(ws, r + 5, [
        "Los grupos se cuentan por el código CIE-10 (columna «DIAGNÓSTICO CIE-10 (CÓDIGO)»): O80 cuenta en Obstétrico, "
        "S82 en Trauma. Sin código, la remisión queda en «SIN CÓDIGO CIE-10» aunque el texto del diagnóstico esté escrito.",
        "La herramienta de costeo agrupa además por las palabras del diagnóstico, así que allí el resultado puede ser más completo.",
    ])
    ws.column_dimensions["A"].width = 40
    ws.column_dimensions["B"].width = 22
    for col in "CDEFGH":
        ws.column_dimensions[col].width = 15


def _indicador_ips(ws, rg, logo):
    _encabezado(ws, "INDICADOR: REMISIONES POR IPS DESTINO", 10, logo)
    _selector_mes(ws, 10, "¿A QUÉ HOSPITALES SE REMITE Y CÓMO RESPONDEN? (se calcula con la hoja REGISTRO)")
    mes, ano = _condiciones(rg)
    filas = [{"etiquetas": [e], "crit": [("+", f"$A{9 + i}")], "tipo": "item"} for i, e in enumerate(IPS_DESTINO)]
    filas += [{"etiquetas": ["SIN DILIGENCIAR"], "crit": [("+", '""')], "tipo": "item"},
              {"etiquetas": ["OTRAS (escritas fuera de la lista)"], "crit": None, "tipo": "otras"},
              {"etiquetas": ["TOTAL"], "crit": None, "tipo": "total"}]
    columnas = [
        ("REMISIONES DEL MES", "n", mes, "0"),
        ("% DEL MES", "pct", 0, "0.0%"),
        ("TRASLADADAS (MES)", "n", mes + f',{rg("estado")},"TRASLADADO"', "0"),
        ("RECHAZADAS POR LA IPS (MES)", "n", mes + f',{rg("estado")},"RECHAZADO POR IPS DESTINO"', "0"),
        ("ESPERA PROMEDIO HASTA ACEPTACIÓN (HORAS, MES)", "avg", ("espera_h", mes), "0.0"),
        ("DURACIÓN PROMEDIO DEL TRASLADO (HORAS, MES)", "avg", ("duracion_h", mes), "0.0"),
        ("REMISIONES DEL AÑO", "n", ano, "0"),
        ("% DEL AÑO", "pct", 6, "0.0%"),
        ("% RECHAZO (MES)", "pct_rechazo", None, "0.0%"),
    ]
    # % de rechazo = rechazadas / remisiones de la misma IPS (no sobre el total)
    cols = [c if c[1] != "pct_rechazo" else (c[0], "skip", None, c[3]) for c in columnas]
    tot = _tabla_indicador(ws, rg, "ips_destino", ["IPS DESTINO"], filas, cols, 8)
    for r in range(9, tot + 1):
        c = ws.cell(r, 10, f'=IFERROR(E{r}/B{r},"")')
        c.number_format = "0.0%"
    ws.conditional_formatting.add(f"J9:J{tot}", FormulaRule(formula=["AND(ISNUMBER(J9),J9>0.1)"], fill=AMARILLO))
    _nota(ws, tot + 2, [
        "La espera hasta la aceptación mide la respuesta de cada IPS de la red; el % de rechazo en amarillo supera el 10 %.",
        "El Hospital del Sarare es el único de Saravena y el San Vicente el único de Arauca: si solo se conoce el municipio, "
        "elija ese hospital.",
    ])
    ws.column_dimensions["A"].width = 44
    for col in "BCDEFGHIJ":
        ws.column_dimensions[col].width = 15


def _nota(ws, fila, textos):
    for k, t in enumerate(textos):
        c = ws.cell(fila + k, 1, t)
        c.font = Font(italic=True, size=9)
        c.alignment = Alignment(wrap_text=False)


def generar_formato(sedes: list[str], placas: list[str], destinos: list[str], eps: list[str] | None = None,
                    logo: bool = True) -> bytes:
    """Libro .xlsx del formato RYC-FO-015 versión 003."""
    wb = Workbook()
    reg = wb.active
    reg.title = "REGISTRO"
    instr = wb.create_sheet("INSTRUCCIONES")
    ind = wb.create_sheet("INDICADOR")
    med = wb.create_sheet("MEDICION POR EPS")
    ind_esp = wb.create_sheet("IND ESPECIALIDAD")
    ind_dx = wb.create_sheet("IND DIAGNOSTICO")
    ind_ips = wb.create_sheet("IND IPS DESTINO")
    ctrl = wb.create_sheet("CONTROL DE CAMBIOS")
    lis = wb.create_sheet("LISTAS")

    # --- Listas (hoja oculta) ---
    listas = {
        "tipo_registro": TIPOS_REGISTRO, "sede": sedes, "eps": eps or EPS_FRECUENTES, "regimen": REGIMENES,
        "tipo_documento": TIPOS_DOCUMENTO, "unidad_edad": UNIDADES_EDAD, "sexo": SEXOS, "especialidad": ESPECIALIDADES,
        "tipo_traslado": TIPOS_TRASLADO, "acompanamiento": SI_NO, "placa": list(placas) + ["NO APLICA"],
        "ips_destino": list(IPS_DESTINO), "municipio_destino": destinos, "estado": ESTADOS,
    }
    rangos = {}
    for j, (clave, valores) in enumerate(listas.items(), start=1):
        lis.cell(1, j, clave).font = Font(bold=True)
        for i, v in enumerate(valores, start=2):
            lis.cell(i, j, v)
        letra = get_column_letter(j)
        rangos[clave] = f"LISTAS!${letra}$2:${letra}${max(2, len(valores) + 1)}"
    lis.sheet_state = "hidden"

    # --- REGISTRO ---
    n = len(COLUMNAS)
    _encabezado(reg, TITULO, n, logo)
    _titulo_tabla(reg, 6, "PACIENTES REMITIDOS Y CONTRARREFERIDOS – un registro por paciente y traslado", n)
    _encabezados_tabla(reg, FILA_ENC, [c[1] for c in COLUMNAS])
    reg.row_dimensions[FILA_ENC].height = 62
    ultima = FILA_ENC + FILAS
    for clave, enc, ancho, tipo, oblig, ayuda in COLUMNAS:
        j = COL[clave]
        letra = get_column_letter(j)
        reg.column_dimensions[letra].width = ancho
        enc_c = reg.cell(FILA_ENC, j)
        if oblig:
            enc_c.value = f"{enc} *"
        if tipo == "calculo":
            enc_c.fill = GRIS
        rango = f"{letra}{FILA_ENC + 1}:{letra}{ultima}"
        dv = None
        if tipo in ("lista", "lista_libre"):
            dv = DataValidation(type="list", formula1=f"={rangos[clave]}", allow_blank=True,
                                errorStyle="stop" if tipo == "lista" else "information",
                                error="Elija un valor de la lista." if tipo == "lista" else "El valor no está en la lista; verifíquelo.",
                                errorTitle="Valor no válido")
        elif tipo == "fecha":
            dv = DataValidation(type="date", operator="between", formula1="DATE(2025,1,1)", formula2="DATE(2035,12,31)",
                                allow_blank=True, error="Escriba la fecha así: 15/11/2026 (día/mes/año, año de 4 cifras)",
                                errorTitle="Fecha no válida")
        elif tipo == "hora":
            dv = DataValidation(type="time", operator="between", formula1="TIME(0,0,0)", formula2="TIME(23,59,59)",
                                allow_blank=True, error="Escriba la hora así: 14:30 (24 horas, con dos puntos). No use 14+30 ni 2:30 PM.",
                                errorTitle="Hora no válida")
        elif tipo == "entero":
            dv = DataValidation(type="whole", operator="between", formula1="0", formula2="120", allow_blank=True,
                                error="Edad entre 0 y 120", errorTitle="Edad no válida")
        elif tipo == "decimal":
            dv = DataValidation(type="decimal", operator="between", formula1="0", formula2="3000", allow_blank=True,
                                error="Km entre 0 y 3.000", errorTitle="Km no válido")
        elif tipo == "cie10":
            dv = DataValidation(type="textLength", operator="between", formula1="3", formula2="4", allow_blank=True,
                                error="Código CIE-10 de 3 o 4 caracteres (p. ej. O800)", errorTitle="CIE-10 no válido")
        if dv is not None:
            dv.promptTitle = enc[:32]
            dv.prompt = ayuda[:250]
            dv.showInputMessage = True
            reg.add_data_validation(dv)
            dv.add(rango)
        for i in range(FILA_ENC + 1, ultima + 1):
            c = reg.cell(i, j)
            c.border = BORDE
            c.alignment = Alignment(vertical="center", wrap_text=tipo == "texto")
            if tipo == "fecha":
                c.number_format = "dd/mm/yyyy"
            elif tipo == "hora":
                c.number_format = "hh:mm"
            elif tipo in ("documento", "texto"):
                c.number_format = "@"
            if tipo == "calculo":
                c.fill = GRIS
    # documento como texto (conserva ceros a la izquierda)
    L = {k: get_column_letter(v) for k, v in COL.items()}
    for i in range(FILA_ENC + 1, ultima + 1):
        reg.cell(i, COL["documento"]).number_format = "@"
        f, h = (lambda k: f"{L[k]}{i}"), (lambda k: f"{L[k]}{i}")
        reg.cell(i, COL["espera_h"]).value = (
            f'=IF(AND(ISNUMBER({f("fecha_reporte")}),ISNUMBER({f("fecha_aceptacion")})),'
            f'ROUND(({f("fecha_aceptacion")}+{h("hora_aceptacion")}-{f("fecha_reporte")}-{h("hora_reporte")})*24,1),"")')
        # llamada y llegada del equipo solo tienen hora: si pasa la medianoche, MOD la cuenta
        reg.cell(i, COL["respuesta_min"]).value = (
            f'=IF(AND(ISNUMBER({h("hora_llamada")}),ISNUMBER({h("hora_llegada_equipo")})),'
            f'ROUND(MOD({h("hora_llegada_equipo")}-{h("hora_llamada")},1)*1440,0),"")')
        reg.cell(i, COL["duracion_h"]).value = (
            f'=IF(AND(ISNUMBER({h("hora_salida")}),ISNUMBER({h("hora_llegada")})),IF(ISNUMBER({f("fecha_llegada")}),'
            f'ROUND(({f("fecha_llegada")}+{h("hora_llegada")}-{f("fecha_salida")}-{h("hora_salida")})*24,1),'
            f'ROUND(MOD({h("hora_llegada")}-{h("hora_salida")},1)*24,1)),"")')
        reg.cell(i, COL["mes_clave"]).value = (
            f'=IF(ISNUMBER({f("fecha_reporte")}),YEAR({f("fecha_reporte")})*100+MONTH({f("fecha_reporte")}),"")')
    # Alertas visuales: tiempos negativos u horas fuera de orden
    L = {k: get_column_letter(v) for k, v in COL.items()}
    for clave in ("espera_h", "respuesta_min", "duracion_h"):
        letra = L[clave]
        reg.conditional_formatting.add(f"{letra}{FILA_ENC + 1}:{letra}{ultima}",
                                       FormulaRule(formula=[f'AND(ISNUMBER({letra}{FILA_ENC + 1}),{letra}{FILA_ENC + 1}<0)'], fill=ROJO_CLARO))
    reg.conditional_formatting.add(
        f"{L['espera_h']}{FILA_ENC + 1}:{L['espera_h']}{ultima}",
        FormulaRule(formula=[f'AND(ISNUMBER({L["espera_h"]}{FILA_ENC + 1}),{L["espera_h"]}{FILA_ENC + 1}>24)'], fill=AMARILLO))
    reg.freeze_panes = reg.cell(FILA_ENC + 1, COL["tipo_documento"])
    reg.auto_filter.ref = f"A{FILA_ENC}:{get_column_letter(n)}{ultima}"
    reg.sheet_view.zoomScale = 90
    reg.print_title_rows = f"{FILA_ENC}:{FILA_ENC}"
    reg.print_area = f"A1:{get_column_letter(n)}{FILA_ENC + 60}"

    # --- INSTRUCCIONES ---
    _encabezado(instr, "INSTRUCCIONES DE DILIGENCIAMIENTO – FORMATO DE REFERENCIA Y CONTRARREFERENCIA", 5, logo)
    instr.column_dimensions["A"].width = 6
    instr.column_dimensions["B"].width = 42
    instr.column_dimensions["C"].width = 14
    instr.column_dimensions["D"].width = 80
    instr.column_dimensions["E"].width = 24
    pasos = [
        "Diligencie la hoja REGISTRO: una fila por paciente y traslado. Las columnas con * son obligatorias.",
        "Use las listas desplegables. Fechas: 15/11/2026 (día/mes/año). Horas: 14:30 (24 horas, con dos puntos; no 14+30 "
        "ni 2:30 PM). Tipo de documento y número en columnas separadas; la edad solo con el número y la unidad al lado.",
        "Las columnas grises (tiempos y mes) se calculan solas; no las escriba. Una celda roja indica horas fuera de orden; "
        "amarilla, espera de más de 24 horas para la aceptación. Las hojas IND ESPECIALIDAD, IND DIAGNOSTICO e IND IPS DESTINO "
        "se llenan solas: escriba el mes (AAAAMM) en su celda amarilla.",
        "Entregue un archivo por mes (de un hospital o consolidado de la ESE) a más tardar el día 5 del mes siguiente. "
        "Nombre sugerido: RYC-FO-015_<HOSPITAL o ESE>_<AAAA-MM>.xlsx",
        "El archivo se carga en la herramienta de Costeo ABC de ambulancias (Cargas del mes › Referencia y contrarreferencia): "
        "allí se cruza cada remisión con la facturación para asignar la ambulancia y el recorrido a cada traslado y detectar "
        "traslados realizados que no se facturaron.",
        "Datos personales (Ley 1581 de 2012): el archivo contiene información de pacientes. Envíelo solo por canales "
        "institucionales. La herramienta no guarda el nombre del paciente y guarda el documento cifrado.",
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
    instr.sheet_view.showGridLines = False

    # --- INDICADOR (oportunidad) ---
    _encabezado(ind, "INDICADOR: SEGUIMIENTO Y REVISIÓN DE TIEMPOS DE LOS PACIENTES REMITIDOS", 9, logo)
    _titulo_tabla(ind, 6, "OPORTUNIDAD DE LA REMISIÓN POR MES (se calcula con la hoja REGISTRO)", 9)
    ind["A7"] = "AÑO:"
    ind["A7"].font = Font(bold=True)
    ind["B7"] = dt.date.today().year
    ind["B7"].fill = AMARILLO
    _encabezados_tabla(ind, 8, ["MES", "CLAVE", "REMISIONES", "TRASLADADAS", "ESPERA PROMEDIO HASTA ACEPTACIÓN (HORAS)",
                                "ESPERA PROMEDIO (DÍAS)", "ESPERA MÁXIMA (HORAS)", "% ACEPTADAS EN ≤ 24 H",
                                "RESPUESTA PROMEDIO DEL EQUIPO (MIN)"])
    rg = lambda clave: f"REGISTRO!${L[clave]}${FILA_ENC + 1}:${L[clave]}${ultima}"  # noqa: E731
    meses = ["ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO", "JULIO", "AGOSTO", "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE"]
    for k, mes in enumerate(meses, start=1):
        r = 8 + k
        ind.cell(r, 1, mes)
        ind.cell(r, 2, f"=$B$7*100+{k}")
        ind.cell(r, 3, f'=COUNTIFS({rg("mes_clave")},B{r},{rg("tipo_registro")},"REFERENCIA")')
        ind.cell(r, 4, f'=COUNTIFS({rg("mes_clave")},B{r},{rg("estado")},"TRASLADADO")')
        ind.cell(r, 5, f'=IFERROR(AVERAGEIFS({rg("espera_h")},{rg("mes_clave")},B{r}),"")')
        ind.cell(r, 6, f'=IF(E{r}="","",ROUND(E{r}/24,2))')
        ind.cell(r, 7, f'=IF(COUNTIFS({rg("mes_clave")},B{r},{rg("espera_h")},">=0")=0,"",'
                       f'IFERROR(_xlfn.MAXIFS({rg("espera_h")},{rg("mes_clave")},B{r}),""))')
        ind.cell(r, 8, f'=IFERROR(COUNTIFS({rg("mes_clave")},B{r},{rg("espera_h")},"<=24")/COUNTIFS({rg("mes_clave")},B{r},{rg("espera_h")},">=0"),"")')
        ind.cell(r, 9, f'=IFERROR(AVERAGEIFS({rg("respuesta_min")},{rg("mes_clave")},B{r}),"")')
        for j in range(1, 10):
            c = ind.cell(r, j)
            c.border = BORDE
            if j in (5, 7, 9):
                c.number_format = "0.0"
            if j == 8:
                c.number_format = "0%"
    r = 21
    ind.cell(r, 1, "TOTAL AÑO").font = Font(bold=True)
    ind.cell(r, 3, "=SUM(C9:C20)")
    ind.cell(r, 4, "=SUM(D9:D20)")
    ind.cell(r, 5, f'=IFERROR(AVERAGEIFS({rg("espera_h")},{rg("mes_clave")},">="&($B$7*100+1),{rg("mes_clave")},"<="&($B$7*100+12)),"")')
    ind.cell(r, 5).number_format = "0.0"
    ind.cell(23, 1, "Meta institucional de oportunidad (horas):").font = Font(bold=True)
    ind.cell(23, 5, 24).fill = AMARILLO
    ind.column_dimensions["A"].width = 16
    ind.column_dimensions["B"].width = 9
    for col in "CDEFGHI":
        ind.column_dimensions[col].width = 17

    # --- MEDICIÓN POR EPS ---
    _encabezado(med, "MEDICIÓN POR EPS Y POR HOSPITAL", 8, logo)
    _titulo_tabla(med, 6, "REMISIONES POR EPS Y TIPO DE TRASLADO (hoja REGISTRO; escriba en amarillo el mes a medir)", 8)
    med["A7"] = "MES (AAAAMM):"
    med["A7"].font = Font(bold=True)
    med["B7"] = dt.date.today().year * 100 + dt.date.today().month
    med["B7"].fill = AMARILLO
    tipos = ["TAB", "TAM", "AÉREO", "FLUVIAL", "OTRO"]
    _encabezados_tabla(med, 8, ["EPS", "TOTAL DE REMISIONES"] + tipos + ["CON ACOMPAÑAMIENTO MÉDICO"])
    lista_eps = (eps or EPS_FRECUENTES) + [""] * 6
    for k, nombre in enumerate(lista_eps, start=9):
        med.cell(k, 1, nombre or None).fill = AMARILLO if not nombre else PatternFill()
        med.cell(k, 2, f'=IF(A{k}="","",COUNTIFS({rg("eps")},A{k},{rg("mes_clave")},$B$7))')
        for j, t in enumerate(tipos, start=3):
            med.cell(k, j, f'=IF(A{k}="","",COUNTIFS({rg("eps")},$A{k},{rg("tipo_traslado")},"{t}",{rg("mes_clave")},$B$7))')
        med.cell(k, 8, f'=IF(A{k}="","",COUNTIFS({rg("eps")},$A{k},{rg("acompanamiento")},"SI",{rg("mes_clave")},$B$7))')
        for j in range(1, 9):
            med.cell(k, j).border = BORDE
    tot = 9 + len(lista_eps)
    med.cell(tot, 1, "TOTAL").font = Font(bold=True)
    for j in range(2, 9):
        letra = get_column_letter(j)
        med.cell(tot, j, f"=SUM({letra}9:{letra}{tot - 1})").font = Font(bold=True)
    fila_h = tot + 2
    _titulo_tabla(med, fila_h, "REMISIONES POR HOSPITAL QUE REMITE (mismo mes)", 8)
    _encabezados_tabla(med, fila_h + 1, ["HOSPITAL", "TOTAL DE REMISIONES"] + tipos + ["CON ACOMPAÑAMIENTO MÉDICO"])
    for k, nombre in enumerate(sedes, start=fila_h + 2):
        med.cell(k, 1, nombre)
        med.cell(k, 2, f'=COUNTIFS({rg("sede")},A{k},{rg("mes_clave")},$B$7)')
        for j, t in enumerate(tipos, start=3):
            med.cell(k, j, f'=COUNTIFS({rg("sede")},$A{k},{rg("tipo_traslado")},"{t}",{rg("mes_clave")},$B$7)')
        med.cell(k, 8, f'=COUNTIFS({rg("sede")},$A{k},{rg("acompanamiento")},"SI",{rg("mes_clave")},$B$7)')
        for j in range(1, 9):
            med.cell(k, j).border = BORDE
    med.column_dimensions["A"].width = 40
    for col in "BCDEFGH":
        med.column_dimensions[col].width = 14

    # --- INDICADORES DE ESPECIALIDAD, DIAGNÓSTICO E IPS DESTINO ---
    _indicador_especialidad(ind_esp, rg, logo)
    _indicador_diagnostico(ind_dx, rg, logo)
    _indicador_ips(ind_ips, rg, logo)

    # --- CONTROL DE CAMBIOS ---
    _encabezado(ctrl, TITULO, 6, logo)
    _titulo_tabla(ctrl, 7, "APROBACIÓN Y CONTROL DE CAMBIOS DEL DOCUMENTO", 6)
    _encabezados_tabla(ctrl, 8, ["", "", "ELABORÓ", "REVISÓ", "", "APROBÓ"])
    for k, t in enumerate(["FIRMA:", "NOMBRE:", "CARGO:", "FECHA:"], start=9):
        ctrl.cell(k, 2, t).font = Font(bold=True)
        for j in range(2, 7):
            ctrl.cell(k, j).border = BORDE
        ctrl.row_dimensions[k].height = 24
    _encabezados_tabla(ctrl, 14, ["", "VERSIÓN", "FECHA", "DESCRIPCIÓN DEL CAMBIO", "", ""])
    ctrl.merge_cells("D14:F14")
    cambios = [
        (1, "06 de marzo de 2023", "Emisión del documento."),
        (2, "noviembre de 2026",
         "Hoja INSTRUCCIONES; listas desplegables (hospital, EPS, tipo de documento, sexo, especialidad, tipo de traslado, placa, "
         "municipio destino, estado); fechas con hora validadas en todas las etapas; nuevos campos: tipo de registro "
         "(referencia/contrarreferencia), régimen, CIE-10, IPS y municipio destino, km, autorización, factura o ingreso y estado; "
         "cálculo automático de espera, respuesta y duración; INDICADOR mensual y MEDICIÓN POR EPS y por hospital con fórmulas; "
         "formato cargable en la herramienta de costeo ABC de ambulancias."),
        (3, "diciembre de 2026",
         "Ajustes con los registros reales de enero a octubre de 2026: fecha y hora en columnas separadas (como se diligencia), "
         "firmas del médico, auxiliar y jefe del turno; tipo de documento separado del número; edad con su unidad; lista de "
         "IPS destino con su municipio; validación que rechaza horas como 14+30 y fechas con año mal escrito; listas de EPS "
         "y especialidades con los valores que más se usan. Hojas de indicadores por especialidad requerida, grupo de "
         "diagnóstico CIE-10 (con meta de diligenciamiento del código) e IPS destino (aceptación, rechazo y duración)."),
    ]
    for k, (v, f, d) in enumerate(cambios, start=15):
        ctrl.cell(k, 2, v).alignment = CENTRO
        ctrl.cell(k, 3, f)
        ctrl.merge_cells(start_row=k, start_column=4, end_row=k, end_column=6)
        ctrl.cell(k, 4, d).alignment = Alignment(wrap_text=True, vertical="top")
        ctrl.row_dimensions[k].height = 20 if v == 1 else (92 if v == 2 else 120)
        for j in range(2, 7):
            ctrl.cell(k, j).border = BORDE
    for col, w in zip("ABCDEF", (3, 12, 30, 30, 30, 30)):
        ctrl.column_dimensions[col].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Lectura (v003, v002 y v001)
# ---------------------------------------------------------------------------

MESES = {"ENERO": 1, "FEBRERO": 2, "MARZO": 3, "ABRIL": 4, "MAYO": 5, "JUNIO": 6, "JULIO": 7, "AGOSTO": 8,
         "SEPTIEMBRE": 9, "SETIEMBRE": 9, "OCTUBRE": 10, "NOVIEMBRE": 11, "DICIEMBRE": 12}
ETAPAS = ("reporte", "llamada", "llegada_equipo", "aceptacion", "salida", "llegada")
TIPO_DOC_PREFIJO = {"C": "CC", "CC": "CC", "T": "TI", "TI": "TI", "R": "RC", "RC": "RC", "CN": "CN", "PT": "PT", "CE": "CE",
                    "MS": "MS", "AS": "AS", "PA": "PA", "PE": "PE", "SC": "SC", "CD": "CD", "DE": "DE", "VEN": "VEN"}
PALABRAS_HORA = {"AM", "PM", "A", "M", "P", "H", "HRS", "HORAS"}


def _etapa(t: str) -> str | None:
    if "REPORTE" in t:
        return "reporte"
    if "LLAMADA" in t:
        return "llamada"
    if "LLEGADA" in t and "EQUIPO" in t:
        return "llegada_equipo"
    if "ACEPTACION" in t:
        return "aceptacion"
    if "SALIDA" in t:
        return "salida"
    if "LLEGADA" in t:
        return "llegada"
    return None


def clave_columna(texto) -> str | None:
    """Clave interna de una columna a partir de su encabezado (cualquier versión)."""
    t = normalizar(texto).rstrip(" *").strip()
    if not t:
        return None
    if t.startswith("FECHA Y HORA"):
        e = _etapa(t)
        return f"{e}_fh" if e else None
    if t.startswith(("FECHA", "HORA")):
        e = _etapa(t)
        return f"{e}_{'f' if t.startswith('FECHA') else 'h'}" if e else None
    reglas = [
        (("TIPO DE REGISTRO",), "tipo_registro"), (("IPS QUE REPORTA", "HOSPITAL QUE REMITE"), "sede"),
        (("EPS",), "eps"), (("REGIMEN",), "regimen"), (("NOMBRE DEL PACIENTE",), "nombre"),
        (("TIPO DE DOCUMENTO", "TIPO DOCUMENTO"), "tipo_documento"),
        (("NUMERO DE DOCUMENTO", "CEDULA", "DOCUMENTO", "NUMERO"), "documento"),
        (("UNIDAD",), "unidad_edad"), (("EDAD",), "edad"), (("SEXO",), "sexo"), (("ESPECIALIDAD",), "especialidad"),
        (("DIAGNOSTICO CIE", "CIE-10", "CIE10"), "cie10"), (("DIAGNOSTICO",), "diagnostico"),
        (("TIPO TRASLADO", "TIPO DE TRASLADO"), "tipo_traslado"), (("ACOMPANAMIENTO",), "acompanamiento"),
        (("NO DE PLACA", "NO. DE PLACA", "PLACA"), "placa"), (("IPS DESTINO",), "ips_destino"),
        (("MUNICIPIO", "VEREDA DESTINO"), "municipio_destino"), (("DESTINO",), "destino"),
        (("KM",), "km"), (("NUMERO DE AUTORIZACION", "AUTORIZACION"), "autorizacion"),
        (("NO. DE FACTURA", "FACTURA"), "factura"), (("ESTADO",), "estado"), (("OBSERVACIONES",), "observaciones"),
        (("FIRMA DE JEFE", "RESPONSABLE"), "responsable"),
        (("FIRMA Y NOMBRE DEL MEDICO",), "medico"), (("FIRMA Y NOMBRE DEL AUX",), "auxiliar"),
        (("ESPERA", "RESPUESTA DEL EQUIPO", "DURACION", "MES (AAAAMM)"), "calculo"),
    ]
    for prefijos, clave in reglas:
        if any(t.startswith(p) for p in prefijos):
            return clave
    return None


def _encontrar_encabezado(ws):
    """(fila, {clave: índice}) de la tabla de remisiones de la hoja, o (None, None)."""
    for r, fila in enumerate(ws.iter_rows(min_row=1, max_row=20, values_only=True), start=1):
        claves = {}
        for j, v in enumerate(fila):
            if isinstance(v, str):
                k = clave_columna(v)
                if k:
                    claves.setdefault(k, j)
        if "placa" in claves and ("documento" in claves or "tipo_traslado" in claves):
            claves.setdefault("tipo_traslado", None)
            return r, claves
    return None, None


def fecha_flexible(v) -> dt.date | None:
    """Fecha de una celda: fecha de Excel, número de serie o texto (dd/mm/aaaa, con «//», año de 5 cifras...)."""
    if isinstance(v, dt.datetime):
        return v.date() if v.year > 1901 else None
    if isinstance(v, dt.date):
        return v
    if isinstance(v, (int, float)) and 36000 < v < 60000:  # número de serie de Excel (2000-2064)
        return (dt.datetime(1899, 12, 30) + dt.timedelta(days=float(v))).date()
    if not isinstance(v, str):
        return None
    s = re.sub(r"[/\-.(]+", "/", v.strip())
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2,5})", s) or re.fullmatch(r"(\d{1,2})/(\d{2})(\d{4})", s)
    if not m:
        return None
    d, mes, a = int(m.group(1)), int(m.group(2)), m.group(3)
    if len(a) == 5 and a.startswith("20"):
        a = a[:4]
    elif len(a) == 3:
        return None
    a = int(a) + (2000 if len(a) == 2 else 0)
    try:
        return dt.date(a, mes, d)
    except ValueError:
        return None


def hora_flexible(v) -> dt.time | None:
    """Hora de una celda: hora de Excel, fracción de día o texto («14+30», «14.30», «1430», «2:30 PM», «2:30 a.m.»)."""
    if isinstance(v, dt.datetime):
        return v.time()
    if isinstance(v, dt.time):
        return v
    if isinstance(v, float) and 0 <= v < 1:
        minutos = round(v * 1440) % 1440
        return dt.time(minutos // 60, minutos % 60)
    if isinstance(v, (int, float)) and 0 <= v < 2400 and int(v) % 100 < 60:
        return dt.time(int(v) // 100, int(v) % 100) if v >= 100 else (dt.time(int(v), 0) if v < 24 else None)
    if not isinstance(v, str):
        return None
    s = normalizar(v).replace(".", "").replace(" ", "")
    s = s.replace("AM", "A").replace("PM", "P")
    m = re.fullmatch(r"(\d{1,2})[:+;,/H-]?(\d{2})?(?:HRS|HORAS|H)?([AP])?M?", s) or re.fullmatch(r"(\d{1,2})(\d{2})([AP])?", s)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "P" and h < 12:
        h += 12
    elif ap == "A" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    return dt.time(h, mi)


def edad_flexible(v) -> tuple[int | None, str]:
    if isinstance(v, (int, float)) and 0 <= v < 130:
        return int(v), "AÑOS"
    if not isinstance(v, str):
        return None, ""
    s = normalizar(v)
    s = re.sub(r"^O\b", "0", s)
    m = re.match(r"(\d{1,3})\s*([A-Z]*)", s)
    if not m:
        return None, ""
    n, u = int(m.group(1)), m.group(2)
    unidad = "MESES" if u.startswith("MES") else ("DÍAS" if u.startswith("DIA") else "AÑOS")
    return (n, unidad) if n < 130 else (None, "")


def documento_flexible(v) -> tuple[str, str]:
    """(tipo, número) a partir de la cédula, que puede traer el tipo delante («TI:1234», «CC 1.234»)."""
    if v is None:
        return "", ""
    if isinstance(v, float):
        v = int(v) if v.is_integer() else v
    if isinstance(v, int):
        return "", str(v)
    s = normalizar(v)
    m = re.match(r"^([A-Z]{1,3})[\s:.\-]*(.+)$", s)
    tipo, resto = ("", s)
    if m and not s[:1].isdigit():
        tipo, resto = TIPO_DOC_PREFIJO.get(m.group(1), m.group(1)), m.group(2)
    numero = re.sub(r"[^0-9A-Z]", "", resto)
    return tipo, numero


def normalizar_eps(v) -> str:
    s = normalizar(v)
    compacto = re.sub(r"[^A-Z]", "", s)
    if compacto in ("NEPS", "NUEVAEPS", "NUEVA"):
        return "NUEVA EPS"
    if compacto.startswith(("FIDUPREV", "FOMAG", "MAGISTERIO")):
        return "FOMAG (FIDUPREVISORA)"
    if compacto.startswith("SANITAS"):
        return "SANITAS"
    if compacto.startswith("POLICIA"):
        return "POLICÍA NACIONAL"
    return s[:80]


def normalizar_tipo_traslado(v) -> str:
    s = normalizar(v).replace(" ", "")
    if not s:
        return ""
    if s in ("TAB", "TAM", "OTRO", "FLUVIAL"):
        return s
    if "AERE" in s:
        return "AÉREO"
    if "BAS" in s:
        return "TAB"
    if s.startswith("M") or "MEDIC" in s:
        return "TAM"
    return s[:15]


def leer_referencia(archivo, nombre: str, sal: str) -> dict:
    """{"registros": [...], "hallazgos": [...], "version", "hojas"}. Lee todas las hojas con la tabla de remisiones."""
    wb = load_workbook(archivo, data_only=True, read_only=False)
    salida = {"registros": [], "hallazgos": [], "version": None, "hoja": None, "hojas": [], "filas_vacias": 0}
    tablas = []
    for hoja in wb.worksheets:
        r_enc, col = _encontrar_encabezado(hoja)
        if col:
            tablas.append((hoja, r_enc, col))
    if not tablas:
        salida["hallazgos"].append(hallazgo(nombre, "libro", "ENCABEZADO",
                                            "No se encontró la tabla de remisiones (columnas PLACA, CÉDULA o DOCUMENTO, TIPO DE TRASLADO)", "ALTA"))
        return salida
    col0 = tablas[0][2]
    salida["version"] = "003" if "reporte_f" in col0 and "ips_destino" in col0 else ("002" if "reporte_fh" in col0 else "001")
    salida["hoja"] = tablas[0][0].title
    salida["hojas"] = [t[0].title for t in tablas]

    crudos = []
    for ws, r_enc, col in tablas:
        mes_hoja = MESES.get(normalizar(ws.title))

        def val(fila, clave, col=col):
            j = col.get(clave)
            return fila[j] if j is not None and j < len(fila) else None

        vacias_seguidas = 0
        for r, fila in enumerate(ws.iter_rows(min_row=r_enc + 1, values_only=True), start=r_enc + 1):
            doc_raw = val(fila, "documento")
            fechas = {e: fecha_flexible(val(fila, f"{e}_f")) or fecha_flexible(val(fila, f"{e}_fh")) for e in ETAPAS}
            if doc_raw in (None, "") and not any(fechas.values()) and val(fila, "nombre") in (None, ""):
                salida["filas_vacias"] += 1
                vacias_seguidas += 1
                if vacias_seguidas >= 300:  # fin de la tabla (hay hojas con una celda suelta en la fila 1.046.925)
                    break
                continue
            vacias_seguidas = 0
            crudos.append((ws, r, fila, val, fechas, mes_hoja))

    # Año dominante de los reportes: corrige años mal digitados (2025 o 2029 en un archivo de 2026)
    anios = Counter(f["reporte"].year for *_, f, _ in crudos if f["reporte"])
    anio = anios.most_common(1)[0][0] if anios else None
    for ws, r, fila, val, fechas, mes_hoja in crudos:
        ubic = f"{ws.title}!fila {r}"
        alertas = []
        horas = {e: hora_flexible(val(fila, f"{e}_h")) for e in ETAPAS}
        for e in ETAPAS:
            fh = val(fila, f"{e}_fh")
            if isinstance(fh, dt.datetime) and horas[e] is None and fh.time() != dt.time():
                horas[e] = fh.time()
            crudo_h = val(fila, f"{e}_h")
            if crudo_h not in (None, "") and horas[e] is None:
                texto = normalizar(crudo_h)
                if re.search(r"[A-Z]{3,}", texto) and not set(texto.split()) <= PALABRAS_HORA:
                    alertas.append(f"texto en la columna de hora de {e.replace('_', ' ')} (¿fila desplazada?)")
                else:
                    alertas.append(f"hora de {e.replace('_', ' ')} no reconocida")
        # fecha de reporte: la de la fila, o la de aceptación/salida si falta
        rep = fechas["reporte"]
        if rep is None:
            rep = fechas["aceptacion"] or fechas["salida"]
            if rep is None:
                salida["hallazgos"].append(hallazgo(nombre, ubic, "FALTANTE", "Remisión sin fecha de reporte válida; no se carga", "ALTA"))
                continue
            alertas.append("fecha de reporte no válida: se tomó la de aceptación o salida")
        if mes_hoja and rep.month != mes_hoja:
            # la de aceptación o salida cae en el mes de la hoja: el reporte se digitó mal
            for e in ("aceptacion", "salida"):
                f = fechas[e]
                if f and f.month == mes_hoja and (anio is None or abs(f.year - anio) <= 1):
                    alertas.append(f"fecha de reporte {rep:%d/%m/%Y} fuera del mes de la hoja: se tomó la de {e}")
                    rep = f.replace(year=anio) if anio else f
                    break
        if mes_hoja and rep.month != mes_hoja and rep.day == mes_hoja and rep.month <= 12:
            try:
                rep = rep.replace(month=rep.day, day=rep.month)  # día y mes invertidos (3/5 por 5/3)
                alertas.append("día y mes de la fecha de reporte invertidos: se corrigió con el mes de la hoja")
            except ValueError:
                pass
        if anio and rep.year != anio and (mes_hoja is None or rep.month == mes_hoja):
            alertas.append(f"año {rep.year} corregido a {anio}")
            rep = rep.replace(year=anio)
        if mes_hoja and rep.month != mes_hoja:
            alertas.append(f"fecha de {rep:%m/%Y} en la hoja {ws.title.strip()}")
        for e in ("aceptacion", "salida", "llegada"):
            f = fechas[e]
            if f and abs((f - rep).days) > 45:
                try:
                    corregida = f.replace(year=rep.year)
                except ValueError:
                    corregida = None
                if corregida and abs((corregida - rep).days) <= 45:
                    alertas.append(f"año de la fecha de {e} corregido ({f.year} → {rep.year})")
                    fechas[e] = corregida
                else:
                    alertas.append(f"fecha de {e} ({f:%d/%m/%Y}) lejos del reporte: no se usa")
                    fechas[e] = None
        reporte = dt.datetime.combine(rep, horas["reporte"] or dt.time())

        def etapa(e, anterior):
            """Fecha y hora de la etapa: su fecha (o la de la etapa anterior) con su hora; si la hora
            retrocede y la fecha no se escribió, se asume el día siguiente."""
            h = horas[e]
            if h is None:
                return None
            base = fechas[e] or (anterior.date() if anterior else rep)
            d = dt.datetime.combine(base, h)
            if anterior and d < anterior:
                if fechas[e] is None:
                    d += dt.timedelta(days=1)
                    alertas.append(f"{e.replace('_', ' ')}: hora menor que la anterior, se tomó el día siguiente")
                else:
                    alertas.append(f"hora de {e.replace('_', ' ')} anterior a la de {'reporte' if e == 'aceptacion' else 'la etapa anterior'}"
                                   f" ({d:%d/%m %H:%M} < {anterior:%d/%m %H:%M})")
            return d

        aceptacion = etapa("aceptacion", reporte)
        salida_t = etapa("salida", aceptacion or reporte)
        llegada = etapa("llegada", salida_t)
        # La llamada al equipo de referencia puede ser antes o después del reporte: solo se mide la
        # respuesta del equipo (llegada − llamada), que puede pasar la medianoche.
        llamada = llegada_eq = None
        if horas["llamada"]:
            llamada = dt.datetime.combine(fechas["llamada"] or rep, horas["llamada"])
        if horas["llegada_equipo"]:
            llegada_eq = dt.datetime.combine(fechas["llegada_equipo"] or (llamada or reporte).date(), horas["llegada_equipo"])
            if llamada and llegada_eq < llamada:
                llegada_eq += dt.timedelta(days=1)
            if llamada and (llegada_eq - llamada) > dt.timedelta(hours=12):
                alertas.append("respuesta del equipo de más de 12 horas: revise las horas de llamada y llegada")

        tipo_doc_col = normalizar(val(fila, "tipo_documento"))[:5]
        tipo_pref, numero = documento_flexible(val(fila, "documento"))
        tipo_doc = tipo_doc_col or tipo_pref
        edad, unidad = edad_flexible(val(fila, "edad"))
        if val(fila, "edad") not in (None, "") and edad is None:
            alertas.append("edad no reconocida (¿fila desplazada?)")
        unidad = normalizar(val(fila, "unidad_edad"))[:10] or unidad
        tipo_inferido = ""
        if not tipo_doc and numero:
            if unidad in ("MESES", "DIAS", "DÍAS") or (edad is not None and edad < 7):
                tipo_inferido = "RC"
            elif edad is not None and edad < 18:
                tipo_inferido = "TI"
            else:
                tipo_inferido = "CC"
        principal = tipo_doc or tipo_inferido
        hashes = []
        if numero:
            for t in [principal] + [x for x in TIPOS_DOCUMENTO + ["", "VEN"] if x != principal]:
                hashes.append((t, hash_documento(t, numero, sal)))
        km = val(fila, "km")
        try:
            km = float(km) if km not in (None, "") else None
        except (TypeError, ValueError):
            km = None
        destino = _texto_celda(val(fila, "destino"), 150)
        salida["registros"].append({
            "fila": r, "hoja": ws.title, "ubicacion": ubic,
            "tipo_registro": normalizar(val(fila, "tipo_registro")) or "REFERENCIA",
            "sede_texto": _texto_celda(val(fila, "sede"), 150),
            "eps": normalizar_eps(val(fila, "eps")),
            "regimen": normalizar(val(fila, "regimen"))[:40],
            "tipo_documento": principal, "tipo_documento_inferido": not tipo_doc and bool(tipo_inferido),
            "documento_hash": hashes[0][1] if hashes else "", "documento_hashes": hashes,
            "edad": edad, "unidad_edad": unidad if edad is not None else "",
            "sexo": normalizar(val(fila, "sexo"))[:1],
            "especialidad": normalizar_especialidad(val(fila, "especialidad")),
            "cie10": re.sub(r"[^A-Z0-9]", "", normalizar(val(fila, "cie10")))[:6] or extraer_cie10(val(fila, "diagnostico")),
            "diagnostico": _texto_celda(val(fila, "diagnostico"), 200),
            "tipo_traslado": normalizar_tipo_traslado(val(fila, "tipo_traslado")),
            "acompanamiento": normalizar(val(fila, "acompanamiento")) in ("SI", "S", "X", "1", "TRUE"),
            "placa": re.sub(r"[^A-Z0-9]", "", normalizar(val(fila, "placa")))[:10],
            "ips_destino": _texto_celda(val(fila, "ips_destino"), 150) or destino,
            "municipio_destino": normalizar(val(fila, "municipio_destino"))[:80], "destino_texto": destino,
            "fecha_reporte": reporte, "fecha_llamada": llamada, "fecha_llegada_equipo": llegada_eq,
            "fecha_aceptacion": aceptacion, "fecha_salida": salida_t, "fecha_llegada": llegada,
            "km": km, "autorizacion": _texto_celda(val(fila, "autorizacion"), 60),
            "factura": _texto_celda(val(fila, "factura"), 30).upper(),
            "estado": normalizar(val(fila, "estado"))[:40] or ("TRASLADADO" if salida_t else ""),
            "observaciones": _texto_celda(val(fila, "observaciones"), 500),
            "responsable": "",  # las firmas no se guardan
            "alertas": alertas,
        })
    return salida


def _texto_celda(v, largo=120):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()[:largo]
