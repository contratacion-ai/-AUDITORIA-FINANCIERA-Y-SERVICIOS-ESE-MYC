"""Consolidado de referencia (informe trimestral): carga, coherencia y tablero.

El informe trae, por hospital y mes, cuántas remisiones hubo por especialidad,
hospital destino, acompañamiento (con médico / básico), EPS y ambulancia, y un
comparativo del total según el formato RYC-FO-015, los sistemas de
información y 360. Al cargarlo:

* se reemplazan los conteos de cada hospital, mes y hoja que trae el archivo
  (volver a cargarlo o cargar uno corregido actualiza los datos);
* el acompañamiento actualiza «Traslados con médico por sede» y recalcula los
  parámetros ``pct_con_medico_<sede>`` que usa el costeo de recorridos;
* se informan las diferencias entre el TOTAL de cada hoja y entre hojas.
"""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from pathlib import Path

from django.db import transaction
from django.db.models import Count

from ..importacion import hallazgo
from ..importacion.referencia_consolidado import (ACOMPANAMIENTO, BASICO, CON_MEDICO, DIMENSIONES, FUENTE, OTRA_PLACA, PLACA,
                                                  leer_consolidado)
from ..models import Ambulancia, LoteImportacion, Remision, RemisionesAcompanamiento, RemisionesConsolidado, Sede
from .comunes import ResolutorCatalogos, guardar_hallazgos
from .referencia import resolver_placa, resolver_sede

ARCHIVO_INICIAL = Path(__file__).resolve().parent.parent / "datos_iniciales" / "remisiones_consolidado_2026.json"
ORDEN_DIM = ["ESPECIALIDAD", "DESTINO", "ACOMPANAMIENTO", "EPS", "PLACA"]
ORDEN_FUENTES = ["FORMATO RYC-FO-015", "SISTEMAS DE INFORMACIÓN", "360"]


def _guardar(filas: list[dict], lote, fuente: str) -> tuple[int, int, dict]:
    """Reemplaza los conteos de cada (sede, mes, dimensión) de ``filas``. -> (nuevos, actualizados, acompañamiento)."""
    grupos = defaultdict(list)
    for f in filas:
        grupos[(f["sede"].pk, f["mes"], f["dimension"])].append(f)
    nuevos = actualizados = 0
    for (sede_id, mes, dim), lista in grupos.items():
        previos = {r.categoria: r.cantidad for r in RemisionesConsolidado.objects.filter(sede_id=sede_id, mes=mes, dimension=dim)}
        RemisionesConsolidado.objects.filter(sede_id=sede_id, mes=mes, dimension=dim).delete()
        RemisionesConsolidado.objects.bulk_create([
            RemisionesConsolidado(sede_id=sede_id, mes=mes, dimension=dim, categoria=f["categoria"][:120],
                                  reportado_como=f.get("reportado", "")[:250], cantidad=f["cantidad"],
                                  ambulancia=f.get("ambulancia"), fuente=fuente[:200], lote=lote)
            for f in lista
        ])
        for f in lista:
            if f["categoria"] not in previos:
                nuevos += 1
            elif previos[f["categoria"]] != f["cantidad"]:
                actualizados += 1
    # acompañamiento -> % de traslados con médico (parámetros del costeo)
    cambios = {}
    for (sede_id, mes, dim), lista in grupos.items():
        if dim != ACOMPANAMIENTO:
            continue
        con = sum(f["cantidad"] for f in lista if f["categoria"] == CON_MEDICO)
        bas = sum(f["cantidad"] for f in lista if f["categoria"] == BASICO)
        obj, creado = RemisionesAcompanamiento.objects.get_or_create(sede_id=sede_id, mes=mes)
        antes = (obj.con_medico, obj.basico)
        if creado or antes != (con, bas):
            obj.con_medico, obj.basico, obj.fuente = con, bas, fuente[:200]
            obj.save()
            cambios[f"{obj.sede.codigo}|{mes:%Y-%m}"] = {"antes": None if creado else list(antes), "ahora": [con, bas]}
    if cambios:
        from .acompanamiento import recalcular_parametros

        recalcular_parametros()
    return nuevos, actualizados, cambios


def importar_consolidado(archivo, usuario=None, nombre="consolidado_referencia.xlsx", anio: int | None = None) -> LoteImportacion:
    datos = leer_consolidado(archivo, nombre, anio)
    lote = LoteImportacion.objects.create(tipo="REFERENCIA_CONSOLIDADO", archivo=nombre[:250], usuario=usuario)
    hallazgos = list(datos["hallazgos"])
    res = ResolutorCatalogos()
    fuente = nombre[:200]
    filas, no_sede, notas_placa = [], defaultdict(int), defaultdict(set)
    for r in datos["registros"]:
        sede, _ = resolver_sede(res, r["sede_texto"])
        if sede is None:
            no_sede[r["sede_texto"]] += 1
            continue
        f = {**r, "sede": sede}
        if r["dimension"] == PLACA and r["categoria"] != OTRA_PLACA:
            amb, nota = resolver_placa(res, r["categoria"])
            if amb is None:
                notas_placa[f"placa {r['categoria']} no está en la flota de la ESE; la reporta"].add(sede.nombre)
            else:
                f["ambulancia"], f["categoria"] = amb, amb.placa
                if amb.sede_id != sede.pk:
                    notas_placa[f"{amb.placa} (flota de {amb.sede.nombre}) aparece con remisiones de"].add(sede.nombre)
        filas.append(f)
    # dos textos que caen en la misma placa corregida: se suman
    unicas = {}
    for f in filas:
        k = (f["sede"].pk, f["mes"], f["dimension"], f["categoria"])
        if k in unicas:
            unicas[k]["cantidad"] += f["cantidad"]
            unicas[k]["reportado"] += f" + {f['reportado']}"
        else:
            unicas[k] = dict(f)
    filas = list(unicas.values())
    for texto, n in no_sede.items():
        hallazgos.append(hallazgo(fuente, "varias hojas", "FALTANTE", f"Hospital «{texto}» no reconocido: {n} conteos sin cargar", "ALTA"))
    for nota, sedes in notas_placa.items():
        hallazgos.append(hallazgo(fuente, "hoja PLACAS", "INCONSISTENCIA", f"{nota} {', '.join(sorted(sedes))}"[:400], "BAJA"))
    # coherencia entre hojas: mismo hospital y mes deberían sumar lo mismo
    totales = defaultdict(dict)
    for f in filas:
        if f["dimension"] != FUENTE:
            totales[(f["sede"], f["mes"])][f["dimension"]] = totales[(f["sede"], f["mes"])].get(f["dimension"], 0) + f["cantidad"]
    for (sede, mes), dims in sorted(totales.items(), key=lambda kv: (kv[0][0].nombre, kv[0][1])):
        if len(dims) > 1 and max(dims.values()) != min(dims.values()):
            detalle = ", ".join(f"{DIMENSIONES[d]} {v}" for d, v in sorted(dims.items(), key=lambda kv: ORDEN_DIM.index(kv[0])))
            hallazgos.append(hallazgo(fuente, f"{sede.nombre} {mes:%m/%Y}", "INCONSISTENCIA",
                                      f"Las hojas no suman lo mismo para {sede.nombre} en {mes:%m/%Y}: {detalle}"[:400],
                                      "MEDIA" if max(dims.values()) - min(dims.values()) > 0.1 * max(dims.values()) else "BAJA"))
    with transaction.atomic():
        nuevos, actualizados, cambios = _guardar(filas, lote, fuente)
    meses = sorted({f["mes"] for f in filas})
    sedes = sorted({f["sede"].nombre for f in filas})
    lote.nuevos, lote.actualizados = nuevos, actualizados
    lote.omitidos = sum(no_sede.values())
    lote.detalle = {"meses": [f"{m:%Y-%m}" for m in meses], "sedes": sedes, "hojas": [h for h, _ in datos["hojas"]],
                    "conteos": len(filas), "acompanamiento_actualizado": cambios}
    lote.mes = meses[0] if len(meses) == 1 else None
    lote.hallazgos = guardar_hallazgos(hallazgos, lote)
    periodo = f"{meses[0]:%m/%Y} a {meses[-1]:%m/%Y}" if meses else "sin meses"
    lote.resumen = (f"Consolidado de referencia {periodo}: {len(filas)} conteos de {len(sedes)} hospitales "
                    f"({', '.join(DIMENSIONES[d] for _, d in datos['hojas'])}). "
                    + (f"Acompañamiento médico actualizado en {len(cambios)} meses y % con médico recalculado."
                       if cambios else "El acompañamiento médico no cambió."))
    lote.save()
    return lote


def cargar_iniciales() -> int:
    """Consolidado de julio a octubre de 2026 que entregó referencia. Solo llena hospital, mes y hoja sin datos."""
    if not ARCHIVO_INICIAL.exists():
        return 0
    datos = json.loads(ARCHIVO_INICIAL.read_text(encoding="utf-8"))
    sedes = {s.codigo: s for s in Sede.objects.all()}
    placas = {a.placa: a for a in Ambulancia.objects.all()}
    existentes = set(RemisionesConsolidado.objects.values_list("sede__codigo", "mes", "dimension").distinct())
    nuevos = []
    for r in datos["conteos"]:
        mes = dt.date.fromisoformat(f"{r['mes']}-01")
        if r["sede"] not in sedes or (r["sede"], mes, r["dimension"]) in existentes:
            continue
        nuevos.append(RemisionesConsolidado(
            sede=sedes[r["sede"]], mes=mes, dimension=r["dimension"], categoria=r["categoria"], reportado_como=r["reportado"],
            cantidad=r["cantidad"], ambulancia=placas.get(r["categoria"]) if r["dimension"] == PLACA else None,
            fuente=datos["fuente"]))
    RemisionesConsolidado.objects.bulk_create(nuevos, ignore_conflicts=True)
    return len(nuevos)


# ---------------------------------------------------------------------------
# Tablero
# ---------------------------------------------------------------------------


def _meses(desde: dt.date, hasta: dt.date) -> list[dt.date]:
    salida, m = [], desde.replace(day=1)
    while m <= hasta:
        salida.append(m)
        m = (m.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return salida


def tablero_consolidado(desde: dt.date, hasta: dt.date, sede_codigo: str | None = None) -> dict:
    qs = RemisionesConsolidado.objects.filter(mes__gte=desde, mes__lte=hasta).select_related("sede", "ambulancia__sede")
    if sede_codigo:
        qs = qs.filter(sede__codigo=sede_codigo)
    filas = list(qs)
    meses = sorted({r.mes for r in filas}) or _meses(desde, hasta)
    sedes = sorted({r.sede for r in filas}, key=lambda s: s.nombre)

    # tablas por dimensión: categoría x mes y categoría x hospital
    dimensiones = []
    for dim in ORDEN_DIM:
        datos = [r for r in filas if r.dimension == dim]
        if not datos:
            continue
        por_mes, por_sede = defaultdict(lambda: defaultdict(int)), defaultdict(lambda: defaultdict(int))
        for r in datos:
            por_mes[r.categoria][r.mes] += r.cantidad
            por_sede[r.categoria][r.sede.codigo] += r.cantidad
        total = sum(r.cantidad for r in datos)
        sedes_dim = [s for s in sedes if any(r.sede_id == s.pk for r in datos)]
        tabla = []
        for cat in sorted(por_mes, key=lambda c: -sum(por_mes[c].values())):
            t = sum(por_mes[cat].values())
            tabla.append({"categoria": cat, "meses": [por_mes[cat].get(m) for m in meses], "total": t,
                          "pct": t / total * 100 if total else None, "promedio": t / len(meses) if meses else None,
                          "sedes": [por_sede[cat].get(s.codigo) for s in sedes_dim]})
        totales_mes = [sum(por_mes[c].get(m, 0) for c in por_mes) for m in meses]
        dimensiones.append({"clave": dim, "nombre": DIMENSIONES[dim], "filas": tabla, "total": total, "sedes": sedes_dim,
                            "totales_mes": totales_mes,
                            "totales_sede": [sum(por_sede[c].get(s.codigo, 0) for c in por_sede) for s in sedes_dim]})

    # coherencia: total de cada hoja, fuentes del comparativo, acompañamiento y formato cargado
    cargadas = defaultdict(int)
    rem = Remision.objects.filter(mes__gte=desde, mes__lte=hasta, tipo_registro="REFERENCIA")
    if sede_codigo:
        rem = rem.filter(sede__codigo=sede_codigo)
    for x in rem.values("sede_id", "mes").annotate(n=Count("id")):
        cargadas[(x["sede_id"], x["mes"])] = x["n"]
    celdas = defaultdict(lambda: {"dims": {}, "fuentes": {}})
    for r in filas:
        c = celdas[(r.sede, r.mes)]
        if r.dimension == FUENTE:
            c["fuentes"][r.categoria] = r.cantidad
        else:
            c["dims"][r.dimension] = c["dims"].get(r.dimension, 0) + r.cantidad
    coherencia = []
    for (sede, mes), c in sorted(celdas.items(), key=lambda kv: (kv[0][1], kv[0][0].nombre)):
        valores = [v for v in c["dims"].values()] + [v for v in c["fuentes"].values()]
        n_formato = cargadas.get((sede.pk, mes))
        coherencia.append({
            "sede": sede, "mes": mes, "dims": [c["dims"].get(d) for d in ORDEN_DIM],
            "fuentes": [c["fuentes"].get(f) for f in ORDEN_FUENTES], "cargadas": n_formato,
            "minimo": min(valores) if valores else None, "maximo": max(valores) if valores else None,
            "diferencia": (max(valores) - min(valores)) if valores else None,
            "dif_pct": (max(valores) - min(valores)) / max(valores) * 100 if valores and max(valores) else None,
        })

    # uso de la flota: remisiones por ambulancia
    placas = defaultdict(lambda: {"meses": defaultdict(int), "sedes": set()})
    for r in filas:
        if r.dimension != PLACA:
            continue
        p = placas[r.categoria]
        p["meses"][r.mes] += r.cantidad
        p["sedes"].add(r.sede.nombre)
        p["ambulancia"] = r.ambulancia
    uso = []
    for placa, p in placas.items():
        total = sum(p["meses"].values())
        n_meses = sum(1 for v in p["meses"].values() if v) or 1
        amb = p.get("ambulancia")
        uso.append({"placa": placa, "ambulancia": amb, "sede_flota": amb.sede.nombre if amb else "",
                    "sedes": ", ".join(sorted(p["sedes"])), "meses": [p["meses"].get(m) for m in meses], "total": total,
                    "promedio_mes": total / n_meses, "por_dia": total / n_meses / 30.4})
    uso.sort(key=lambda u: (u["placa"] == OTRA_PLACA, -u["promedio_mes"]))
    por_sede_uso = []
    for s in sedes:
        mias = [r for r in filas if r.dimension == PLACA and r.sede_id == s.pk]
        if not mias:
            continue
        total = sum(r.cantidad for r in mias)
        n_meses = len({r.mes for r in mias}) or 1
        ambs = {r.categoria for r in mias if r.categoria != OTRA_PLACA and r.cantidad}
        flota = Ambulancia.objects.filter(sede=s, incluir_en_costeo=True).exclude(estado=Ambulancia.FUERA).count()
        por_sede_uso.append({"sede": s, "remisiones_mes": total / n_meses, "ambulancias_usadas": len(ambs), "flota": flota,
                             "por_ambulancia_mes": total / n_meses / len(ambs) if ambs else None})
    return {"meses": meses, "sedes": sedes, "dimensiones": dimensiones, "coherencia": coherencia, "uso": uso,
            "uso_sede": por_sede_uso, "orden_dim": [DIMENSIONES[d] for d in ORDEN_DIM], "orden_fuentes": ORDEN_FUENTES,
            "hay_datos": bool(filas)}
