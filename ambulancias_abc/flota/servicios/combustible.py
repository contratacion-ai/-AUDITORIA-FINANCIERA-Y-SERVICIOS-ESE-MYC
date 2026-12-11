"""Registro mensual de combustible: carga, paso de las ambulancias al costeo y tablero.

Cada carga reemplaza los tanqueos de las (sede, mes) que trae el archivo, de modo
que recargar el mes corregido actualiza sin duplicar. Los tanqueos de ambulancias
se copian como Consumo de combustible (uno por tanqueo, con odómetro) y, en el
costeo, reemplazan al combustible «repartido» del informe mensual de costos de
esa ambulancia y mes. Plantas, guadañas, vehículos y demás equipos quedan como
gasto de la sede: no entran al costo de la flota.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import Decimal
from statistics import median

from django.db import transaction
from django.utils import timezone

from ..importacion import hallazgo
from ..importacion import combustible as fmt
from ..models import Ambulancia, Consumo, LoteImportacion, Sede, TanqueoCombustible
from .comunes import ResolutorCatalogos, guardar_hallazgos, parametros
from .referencia import resolver_placa, resolver_sede

DOC_REGISTRO = "Registro combustible"


def precios_referencia(pars=None) -> dict[str, float]:
    pars = pars or parametros()
    return {fmt.ACPM: float(pars["precio_acpm"]), fmt.CORRIENTE: float(pars["precio_gasolina"]),
            fmt.EXTRA: float(pars["precio_gasolina"]), fmt.UREA: float(pars["precio_urea_litro"])}


def formato_xlsx(filas: int | None = None) -> bytes:
    sedes = list(Sede.objects.filter(activa=True).order_by("nombre").values_list("nombre", flat=True))
    placas = list(Ambulancia.objects.order_by("placa").values_list("placa", flat=True))
    return fmt.generar_formato(sedes, placas, precios_referencia(), filas=filas or fmt.FILAS)


def _combustible_por_precio(vpg: float, medianas: dict[str, float]) -> str | None:
    if not medianas:
        return None
    return min(medianas, key=lambda c: abs(vpg / medianas[c] - 1))


def _orden_tanqueo(f) -> tuple:
    """Orden de los tanqueos de un equipo: fecha, hora de registro y odómetro."""
    return (f["fecha"], f["registrado"] is not None, f["registrado"], f["odometro"] or 0)


def rendimiento(tanqueos: list) -> tuple[float | None, float | None, int]:
    """(km, km por galón, lecturas descartadas) de tanqueos (fecha, registrado, odometro, galones) de un equipo.

    Usa solo los odómetros en secuencia creíble; los galones son los tanqueados después de la
    primera lectura válida hasta la última (con o sin odómetro), que son los que movieron esos km.
    """
    lista = sorted(({"fecha": t[0], "registrado": t[1], "odometro": t[2], "galones": t[3]} for t in tanqueos),
                   key=_orden_tanqueo)
    lect = [t["odometro"] for t in lista]
    validos = fmt.odometros_validos(lect)
    descartados = sum(1 for v in lect if v) - len(validos)
    if len(validos) < 2:
        return None, None, descartados
    km = lect[validos[-1]] - lect[validos[0]]
    galones = sum(t["galones"] for t in lista[validos[0] + 1: validos[-1] + 1])
    return km, (km / galones if km and galones else None), descartados


def _sincronizar_consumos(pares: set[tuple[int, dt.date]], lote, usuario):
    """Rehace los Consumo de combustible del registro para cada (ambulancia, mes)."""
    for amb_id, mes in pares:
        Consumo.objects.filter(ambulancia_id=amb_id, mes=mes, tipo__in=[Consumo.COMBUSTIBLE, Consumo.LUBRICANTE],
                               documento_soporte__startswith=DOC_REGISTRO).delete()
        for t in TanqueoCombustible.objects.filter(ambulancia_id=amb_id, mes=mes):
            urea = t.combustible == fmt.UREA
            Consumo.objects.create(
                ambulancia_id=amb_id, fecha=t.fecha, tipo=Consumo.LUBRICANTE if urea else Consumo.COMBUSTIBLE,
                descripcion=(f"Urea (ARLA 32) · {t.estacion} · soporte {t.soporte}" if urea else
                             f"Tanqueo {t.combustible or ''} · {t.estacion} · soporte {t.soporte}").strip()[:200],
                cantidad=t.galones, unidad="L" if urea else "gal", valor=t.valor, odometro=None if urea else t.odometro,
                documento_soporte=f"{DOC_REGISTRO} T{t.pk}", proveedor=t.estacion[:120], lote=lote,
                creado_por=usuario, actualizado_por=usuario,
            )


def importar_combustible(archivo, usuario=None, nombre="registro_combustible.xlsx") -> LoteImportacion:
    datos = fmt.leer_combustible(archivo, nombre)
    fuente = nombre[:150]
    lote = LoteImportacion.objects.create(tipo="COMBUSTIBLE", archivo=nombre[:250], usuario=usuario)
    hallazgos = list(datos["hallazgos"])
    res = ResolutorCatalogos()
    pars = parametros()
    ref = precios_referencia(pars)
    filas, no_sede, notas_sede = [], defaultdict(int), set()
    for r in datos["registros"]:
        sede, nota = resolver_sede(res, r["sede_texto"])
        if sede is None:
            no_sede[r["sede_texto"] or "(vacío)"] += 1
            continue
        if nota:
            notas_sede.add(nota)
        amb = None
        if r["placa"] or r["tipo_equipo"] == fmt.AMBULANCIA:
            amb, _ = resolver_placa(res, r["placa"] or r["equipo"])
            if amb is not None:
                r["tipo_equipo"] = fmt.AMBULANCIA
            elif (r["placa"] or "") in fmt.OTROS_VEHICULOS:
                r["tipo_equipo"] = fmt.OTROS_VEHICULOS[r["placa"]]
            elif r["tipo_equipo"] == fmt.AMBULANCIA:
                hallazgos.append(hallazgo(fuente, f"{r['hoja']}!fila {r['fila']}", "FALTANTE",
                                          f"Tanqueo de ambulancia con placa «{r['equipo']}» que no está en la flota: queda como "
                                          "otro equipo de la sede y no entra al costo de la flota", "MEDIA"))
                r["tipo_equipo"] = "OTRO"
        if amb is not None and r["odometro"] is None and r["combustible"] != fmt.UREA:
            hallazgos.append(hallazgo(fuente, f"{r['hoja']}!fila {r['fila']}", "FALTANTE",
                                      f"Tanqueo de {amb.placa} del {r['fecha']:%d/%m/%Y} sin odómetro: no sirve para el rendimiento (km/galón)", "BAJA"))
        filas.append({**r, "sede": sede, "ambulancia": amb})

    # precio por galón: frente al parámetro de la herramienta y coherencia combustible/precio
    por_comb = defaultdict(list)
    for f in filas:
        if f["combustible"] and f["combustible"] != fmt.UREA:
            por_comb[(f["sede"].pk, f["combustible"])].append(f["valor"] / f["galones"])
    # combustible no indicado: se toma el de precio parecido en la misma sede (o gasolina para guadañas)
    inferidos = defaultdict(list)
    for f in filas:
        if f["combustible"]:
            continue
        medianas = {c: median(v) for (s, c), v in por_comb.items() if s == f["sede"].pk}
        vpg = f["valor"] / f["galones"]
        cercano = _combustible_por_precio(vpg, medianas)
        if cercano and abs(vpg / medianas[cercano] - 1) <= 0.05:
            f["combustible"] = cercano
        elif f["tipo_equipo"] in ("GUADAÑA", "MOTOCICLETA"):
            f["combustible"] = fmt.CORRIENTE
        if f["combustible"]:
            inferidos[(f["sede"].nombre, f["combustible"])].append(f"{f['hoja']}!{f['fila']}")
    for (sede, comb), ubic in inferidos.items():
        hallazgos.append(hallazgo(fuente, sede, "SUPUESTO",
                                  f"{len(ubic)} tanqueos sin tipo de combustible se tomaron como {comb} por su precio por galón "
                                  f"o por el equipo ({', '.join(ubic[:6])}). El formato pide el combustible en cada fila.", "BAJA"))
    por_comb = defaultdict(list)
    for f in filas:
        if f["combustible"]:
            por_comb[(f["sede"].pk, f["combustible"])].append(f["valor"] / f["galones"])
    for (sede_id, comb), vpgs in por_comb.items():
        m = median(vpgs)
        if ref.get(comb) and abs(m / ref[comb] - 1) > fmt.TOLERANCIA_PRECIO:
            sede = next(f["sede"] for f in filas if f["sede"].pk == sede_id)
            hallazgos.append(hallazgo(fuente, sede.nombre, "INCONSISTENCIA",
                                      f"{sede.nombre} paga {comb} a ${m:,.0f} por {'litro' if comb == fmt.UREA else 'galón'}; la herramienta usa ${ref[comb]:,.0f} "
                                      f"({m / ref[comb] - 1:+.0%}). Actualice el precio del contrato de la sede.", "MEDIA"))
    for sede_id in {f["sede"].pk for f in filas}:
        medianas = {c: median(v) for (s, c), v in por_comb.items() if s == sede_id and c != fmt.UREA}
        if len(medianas) < 2:
            continue
        for f in filas:
            if f["sede"].pk != sede_id or not f["combustible"] or f["combustible"] == fmt.UREA:
                continue
            vpg = f["valor"] / f["galones"]
            parecido = _combustible_por_precio(vpg, medianas)
            if parecido != f["combustible"] and abs(vpg / medianas[f["combustible"]] - 1) > 0.05:
                hallazgos.append(hallazgo(fuente, f"{f['hoja']}!fila {f['fila']}", "INCONSISTENCIA",
                                          f"{f['equipo']} ({f['combustible']}) del {f['fecha']:%d/%m/%Y}: {f['galones']:g} galones a "
                                          f"${vpg:,.0f} por galón, que es el precio de {parecido} en la sede. Revise el tipo de "
                                          "equipo o de combustible en la factura.", "MEDIA"))
    for f in filas:
        if not f["combustible"]:
            hallazgos.append(hallazgo(fuente, f"{f['hoja']}!fila {f['fila']}", "FALTANTE",
                                      f"{f['equipo']}: no se indica el tipo de combustible", "BAJA"))
        if f["registrado"] and timezone.is_naive(f["registrado"]):
            f["registrado"] = timezone.make_aware(f["registrado"])
    for texto, n in no_sede.items():
        hallazgos.append(hallazgo(fuente, "registro", "FALTANTE", f"Hospital «{texto}» no reconocido: {n} tanqueos sin cargar", "ALTA"))
    # odómetros fuera de secuencia (dígito de más o de menos): no sirven para los km por galón
    por_amb = defaultdict(list)
    for f in filas:
        if f["ambulancia"] and f["combustible"] != fmt.UREA:
            por_amb[(f["ambulancia"].placa, f["fecha"].replace(day=1))].append(f)
    for (placa, _), lista in sorted(por_amb.items()):
        lista.sort(key=_orden_tanqueo)
        lect = [f["odometro"] for f in lista]
        validos = set(fmt.odometros_validos(lect))
        for i, f in enumerate(lista):
            if f["odometro"] and i not in validos:
                hallazgos.append(hallazgo(fuente, f"{f['hoja']}!fila {f['fila']}", "INCONSISTENCIA",
                                          f"Odómetro de {placa} del {f['fecha']:%d/%m/%Y} ({int(f['odometro']):,}) no sigue la "
                                          f"secuencia de los demás tanqueos del mes: posible error de digitación. No se usa "
                                          "para los km por galón.", "MEDIA"))

    grupos = {(f["sede"].pk, f["fecha"].replace(day=1)) for f in filas}
    with transaction.atomic():
        previos = TanqueoCombustible.objects.none()
        afectados = set()
        for sede_id, mes in grupos:
            previos = TanqueoCombustible.objects.filter(sede_id=sede_id, mes=mes)
            afectados |= {(a, mes) for a in previos.exclude(ambulancia=None).values_list("ambulancia_id", flat=True)}
            n_previos = previos.count()
            previos.delete()
            lote.actualizados += n_previos
        creados = TanqueoCombustible.objects.bulk_create([
            TanqueoCombustible(
                sede=f["sede"], fecha=f["fecha"], mes=f["fecha"].replace(day=1), tipo_equipo=f["tipo_equipo"],
                equipo=f["equipo"] or f["tipo_equipo"], ambulancia=f["ambulancia"], combustible=f["combustible"] or "",
                galones=Decimal(str(round(f["galones"], 3))), valor=Decimal(str(round(f["valor"], 2))), estacion=f["estacion"],
                odometro=int(f["odometro"]) if f["odometro"] else None,
                horometro=Decimal(str(round(f["horometro"], 1))) if f["horometro"] else None,
                soporte=f["soporte"], observaciones=f["observaciones"], registrado=f["registrado"], lote=lote,
            ) for f in filas
        ])
        afectados |= {(t.ambulancia_id, t.mes) for t in creados if t.ambulancia_id}
        _sincronizar_consumos(afectados, lote, usuario)

    meses = sorted({m for _, m in grupos})
    sedes = sorted({f["sede"].nombre for f in filas})
    urea = [f for f in filas if f["combustible"] == fmt.UREA]
    comb = [f for f in filas if f["combustible"] != fmt.UREA]
    amb = [f for f in comb if f["ambulancia"]]
    otros = [f for f in comb if not f["ambulancia"]]
    lote.nuevos = len(filas)
    lote.actualizados = min(lote.actualizados, len(filas))
    lote.omitidos = sum(no_sede.values())
    lote.mes = meses[0] if len(meses) == 1 else None
    lote.detalle = {"meses": [f"{m:%Y-%m}" for m in meses], "sedes": sedes, "hojas": datos["hojas"],
                    "ambulancias": len(amb), "otros_equipos": len(otros), "urea": len(urea), "notas_sede": sorted(notas_sede)}
    lote.hallazgos = guardar_hallazgos(hallazgos, lote)
    periodo = f"{meses[0]:%m/%Y} a {meses[-1]:%m/%Y}" if len(meses) > 1 else (f"{meses[0]:%m/%Y}" if meses else "sin meses")
    lote.resumen = (f"Registro de combustible {periodo}: {len(comb)} tanqueos de {len(sedes)} sedes "
                    f"({sum(f['galones'] for f in comb):,.1f} galones, ${sum(f['valor'] for f in comb):,.0f}). "
                    f"Ambulancias: {len(amb)} tanqueos (${sum(f['valor'] for f in amb):,.0f}), pasan al costo de cada ambulancia. "
                    f"Otros equipos: {len(otros)} tanqueos (${sum(f['valor'] for f in otros):,.0f}), gasto de la sede.")
    if urea:
        lote.resumen += (f" Urea (ARLA 32): {len(urea)} compras, {sum(f['galones'] for f in urea):,.1f} litros "
                         f"(${sum(f['valor'] for f in urea):,.0f}); la de ambulancias va a lubricantes y fluidos.")
    lote.save()
    return lote


def tablero_combustible(desde: dt.date, hasta: dt.date, sede_codigo: str | None = None) -> dict:
    qs = TanqueoCombustible.objects.filter(mes__gte=desde, mes__lte=hasta).select_related("sede", "ambulancia")
    if sede_codigo:
        qs = qs.filter(sede__codigo=sede_codigo)
    ref = precios_referencia()
    tanqueos = list(qs)
    total = {"galones": 0.0, "valor": 0.0, "n": 0}
    urea = {"litros": 0.0, "valor": 0.0, "n": 0, "amb_valor": 0.0}
    por_tipo = defaultdict(lambda: {"galones": 0.0, "valor": 0.0, "n": 0})
    por_sede = defaultdict(lambda: {"amb_galones": 0.0, "amb_valor": 0.0, "otros_galones": 0.0, "otros_valor": 0.0, "n": 0})
    por_mes = defaultdict(lambda: {"amb_valor": 0.0, "otros_valor": 0.0, "galones": 0.0})
    precios = defaultdict(list)
    por_equipo = defaultdict(lambda: {"galones": 0.0, "valor": 0.0, "n": 0, "odo": []})
    for t in tanqueos:
        g, v = float(t.galones), float(t.valor)
        if t.combustible == fmt.UREA:
            urea["litros"] += g
            urea["valor"] += v
            urea["n"] += 1
            urea["amb_valor"] += v if t.ambulancia_id else 0
            precios[(t.sede.nombre, t.combustible)].append(v / g)
            continue
        total["galones"] += g
        total["valor"] += v
        total["n"] += 1
        d = por_tipo[t.tipo_equipo]
        d["galones"] += g
        d["valor"] += v
        d["n"] += 1
        s = por_sede[t.sede.nombre]
        clave = "amb" if t.ambulancia_id else "otros"
        s[f"{clave}_galones"] += g
        s[f"{clave}_valor"] += v
        s["n"] += 1
        por_mes[t.mes][f"{clave}_valor"] += v
        por_mes[t.mes]["galones"] += g
        if t.combustible:
            precios[(t.sede.nombre, t.combustible)].append(v / g)
        e = por_equipo[(t.sede.nombre, t.tipo_equipo, t.ambulancia.placa if t.ambulancia_id else t.equipo)]
        e["galones"] += g
        e["valor"] += v
        e["n"] += 1
        e["odo"].append((t.fecha, t.registrado, t.odometro, g))
    for d in por_tipo.values():
        d["pct"] = d["valor"] / total["valor"] * 100 if total["valor"] else None
        d["valor_galon"] = d["valor"] / d["galones"] if d["galones"] else None
    equipos = []
    for (sede, tipo, equipo), e in por_equipo.items():
        km, ren, descartados = rendimiento(e.pop("odo"))
        equipos.append({"sede": sede, "tipo": tipo, "equipo": equipo, **e,
                        "km": km, "rendimiento": ren, "odo_descartados": descartados})
    equipos.sort(key=lambda x: -x["valor"])
    tabla_precios = [{"sede": s, "combustible": c, "n": len(v), "pagado": median(v), "minimo": min(v), "maximo": max(v),
                      "referencia": ref.get(c), "diferencia": (median(v) / ref[c] - 1) * 100 if ref.get(c) else None}
                     for (s, c), v in sorted(precios.items())]
    otros_valor = sum(s["otros_valor"] for s in por_sede.values())
    return {
        "total": total, "otros_valor": otros_valor, "urea": urea,
        "pct_otros": otros_valor / total["valor"] * 100 if total["valor"] else None,
        "por_tipo": sorted(({"tipo": k, **v} for k, v in por_tipo.items()), key=lambda x: -x["valor"]),
        "por_sede": [{"sede": k, **v, "valor": v["amb_valor"] + v["otros_valor"]} for k, v in sorted(por_sede.items())],
        "por_mes": [{"mes": k, **v, "valor": v["amb_valor"] + v["otros_valor"]} for k, v in sorted(por_mes.items())],
        "precios": tabla_precios, "equipos": equipos, "tanqueos": tanqueos,
    }
