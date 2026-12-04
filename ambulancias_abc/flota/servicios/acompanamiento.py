"""Traslados con médico por sede (reporte de referencia «N° remisiones según
acompañamiento médico»).

Con los meses registrados se calcula, por sede, el % de traslados que van con
médico y se guarda como parámetro editable ``pct_con_medico_<sede>``. El costo
por recorrido (método ESTANDAR) usa ese % para la tripulación: el médico solo
viaja en esa fracción de los traslados; en los demás van auxiliar y conductor.

    tripulación/hora de la sede = % con médico × valor hora equipo completo
                                  + (1 − % con médico) × valor hora sin médico
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path

from ..models import Parametro, RemisionesAcompanamiento, Sede

ARCHIVO = Path(__file__).resolve().parent.parent / "datos_iniciales" / "remisiones_acompanamiento_2026.json"
PREFIJO = "pct_con_medico_"


def cargar_iniciales() -> int:
    """Carga el reporte de julio a octubre de 2026 (no cambia meses ya registrados o editados)."""
    datos = json.loads(ARCHIVO.read_text(encoding="utf-8"))
    nuevos = 0
    for codigo, v in datos["sedes"].items():
        sede = Sede.objects.filter(codigo=codigo).first()
        if sede is None:
            continue
        for i, mes in enumerate(datos["meses"]):
            _, creado = RemisionesAcompanamiento.objects.get_or_create(
                sede=sede, mes=dt.date.fromisoformat(f"{mes}-01"),
                defaults={"con_medico": v["medico"][i], "basico": v["basico"][i], "fuente": datos["fuente"],
                          "observacion": datos.get("notas", {}).get(f"{codigo}|{mes}", "")},
            )
            nuevos += creado
    if nuevos:
        recalcular_parametros()
    return nuevos


def resumen_por_sede() -> list[dict]:
    """Por sede: meses con dato, remisiones con médico, básicas, total y % con médico."""
    filas = {}
    for r in RemisionesAcompanamiento.objects.select_related("sede").order_by("sede__nombre", "mes"):
        f = filas.setdefault(r.sede.codigo, {"sede": r.sede, "meses": [], "con_medico": 0, "basico": 0})
        f["meses"].append(r)
        if r.total:
            f["con_medico"] += r.con_medico or 0
            f["basico"] += r.basico or 0
    salida = []
    for f in filas.values():
        f["total"] = f["con_medico"] + f["basico"]
        f["pct_medico"] = f["con_medico"] / f["total"] * 100 if f["total"] else None
        f["meses_con_dato"] = sum(1 for r in f["meses"] if r.total)
        salida.append(f)
    return salida


def recalcular_parametros() -> list[Parametro]:
    """Guarda el % con médico de cada sede (y el de la ESE) como parámetro."""
    resumen = resumen_por_sede()
    if not resumen:
        return []
    meses = sorted({r.mes for f in resumen for r in f["meses"] if r.total})
    periodo = f"{meses[0]:%m/%Y} a {meses[-1]:%m/%Y}" if meses else ""
    guardados = []
    for f in resumen:
        if f["pct_medico"] is None:
            continue
        p, _ = Parametro.objects.update_or_create(
            clave=f"{PREFIJO}{f['sede'].codigo}",
            defaults={"valor": Decimal(str(round(f["pct_medico"] / 100, 4))), "unidad": "fracción",
                      "descripcion": f"Traslados con médico en {f['sede'].nombre}: {f['con_medico']} de {f['total']} "
                                     f"({f['meses_con_dato']} meses). Pondera el costo de la tripulación por recorrido",
                      "fuente": f"Referencia: remisiones según acompañamiento médico, {periodo}", "es_supuesto": False},
        )
        guardados.append(p)
    con = sum(f["con_medico"] for f in resumen)
    tot = sum(f["total"] for f in resumen)
    if tot:
        p, _ = Parametro.objects.update_or_create(
            clave=f"{PREFIJO}ese",
            defaults={"valor": Decimal(str(round(con / tot, 4))), "unidad": "fracción",
                      "descripcion": f"Traslados con médico en la ESE: {con} de {tot}. Se usa en las sedes sin dato propio",
                      "fuente": f"Referencia: remisiones según acompañamiento médico, {periodo}", "es_supuesto": False},
        )
        guardados.append(p)
    return guardados


def pct_con_medico(pars: dict, sede_codigo: str) -> float | None:
    v = pars.get(f"{PREFIJO}{sede_codigo}", pars.get(f"{PREFIJO}ese"))
    return float(v) if v is not None else None
