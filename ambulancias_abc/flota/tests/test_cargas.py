import datetime as dt
import io
import json
import zipfile
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from flota.importacion.rips import APH, TRASLADO, clasificar, leer_rips_archivos
from flota.models import Ambulancia, CodigoTraslado, Consumo, LoteImportacion, Sede, Traslado
from flota.servicios import importar
from flota.servicios.costeo import calcular_mes, facturacion_por_ambito, recorridos_por_sede, tabla_consumos
from flota.servicios.datos_iniciales import cargar

from .utiles import fila_his, xlsx_his

SEP = dt.date(2026, 9, 1)
CATALOGO = {"601T01": TRASLADO, "601T02": TRASLADO, "S31307": TRASLADO}

AF = "500000000101,ESE MORENO Y CLAVIJO,NI,900034131,FR100,15/09/2026,01/09/2026,30/09/2026,EPS037,NUEVA EPS,C1,,,0,0,0,5000000\n"
AT = (
    "FR100,500000000101,CC,1000001,AUT1,2,601T02,TRASLADO ASISTENCIAL BASICO TERRESTRE SECUNDARIO,101,17000,1717000\n"
    "FR100,500000000101,CC,1000002,APH,2,999X01,ATENCION PREHOSPITALARIA,1,350000,350000\n"
    "FR100,500000000101,CC,1000003,AUT3,2,888Z01,SERVICIO SIN NOMBRE CONOCIDO,1,100000,100000\n"
    "FR100,500000000101,CC,1000004,AUT4,1,MAT001,GUANTES,10,1000,10000\n"
)
AP = (
    "FR100,500000000101,CC,1000005,20/09/2026,AUT5,601T01,3,1,1,R509,,,,459300\n"
    "FR100,500000000101,CC,1000006,21/10/2026,AUT6,601T01,2,1,1,R509,,,,459300\n"
    "FR100,500000000101,CC,1000007,21/09/2026,AUT7,890201,1,1,1,R509,,,,40000\n"
)


def zip_rips():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("AF000001.txt", AF)
        z.writestr("AT000001.txt", AT.encode("latin-1"))
        z.writestr("AP000001.txt", AP)
        z.writestr("US000001.txt", "CC,1000001,EPS037,2,APELLIDO,,NOMBRE,,30,1,M,81,794,U\n")
    return buf.getvalue()


class ClasificacionRipsTests(TestCase):
    def test_reglas(self):
        self.assertEqual(clasificar("601T02", catalogo=CATALOGO)[0], TRASLADO)
        self.assertEqual(clasificar("X1", "ATENCIÓN PREHOSPITALARIA BÁSICA")[0], APH)
        self.assertEqual(clasificar("X1", "", "APH")[0], APH)
        self.assertEqual(clasificar("X1", "TRASLADO EN AMBULANCIA")[0], TRASLADO)
        self.assertEqual(clasificar("X1", "OTRO", tipo_servicio="2")[0], TRASLADO)
        self.assertIsNone(clasificar("890201", "CONSULTA")[0])

    def test_lee_zip_de_archivos_planos(self):
        r = leer_rips_archivos([("rips_sep.zip", zip_rips())], "sal", CATALOGO)
        self.assertEqual(r["facturas"], 1)
        self.assertEqual(r["lineas_revisadas"], 7)
        cats = sorted((x["codigo_cups"], x["categoria"]) for x in r["registros"])
        self.assertEqual(cats, [("601T01", TRASLADO), ("601T01", TRASLADO), ("601T02", TRASLADO), ("888Z01", TRASLADO), ("999X01", APH)])
        at = next(x for x in r["registros"] if x["codigo_cups"] == "601T02")
        self.assertEqual(at["fecha_servicio"], SEP)  # AT no trae fecha: inicio del periodo del AF
        self.assertIn("fecha tomada del periodo", at["observaciones"][0])
        ap = next(x for x in r["registros"] if x["codigo_cups"] == "601T01" and x["fecha_servicio"].month == 9)
        self.assertEqual(ap["ambito"], "Urgencias")
        self.assertNotIn("1000001", json.dumps([x["documento_hash"] for x in r["registros"]]))


class BaseDatos(TestCase):
    @classmethod
    def setUpTestData(cls):
        cargar()
        cls.tame = Sede.objects.get(codigo="tame")
        cls.tame.codigo_prestador = "500000000101"
        cls.tame.save()


class CargaRipsTests(BaseDatos):
    def test_carga_por_mes_y_hospital(self):
        lote = importar.importar_rips([("rips_sep.zip", zip_rips())], nombre="rips_sep.zip", mes=SEP, sede=self.tame)
        self.assertEqual(lote.nuevos, 5)
        self.assertEqual((lote.mes, lote.sede), (SEP, self.tame))
        self.assertEqual(lote.detalle["aph"]["lineas"], 1)
        self.assertEqual(lote.detalle["traslados"]["lineas"], 4)
        self.assertEqual(lote.detalle["fuera_del_mes"], 1)
        aph = Traslado.objects.get(categoria=APH)
        self.assertEqual((aph.sede, aph.lote_rips), (self.tame, lote))
        ruta = Traslado.objects.get(codigo_cups="601T02").ruta
        self.assertEqual((ruta.origen, ruta.destino), ("TAME", "SARAVENA"))
        # Recargar no duplica
        lote2 = importar.importar_rips([("rips_sep.zip", zip_rips())], nombre="rips_sep.zip", mes=SEP, sede=self.tame)
        self.assertEqual(lote2.nuevos, 0)
        self.assertEqual(Traslado.objects.count(), 5)

    def test_concilia_con_facturacion_his(self):
        importar.importar_facturacion(xlsx_his([fila_his("HOSPITAL SAN ANTONIO", "601T02", 101, 17000, 77, "FR100")]), nombre="f.xlsx")
        lote = importar.importar_rips([("rips_sep.zip", zip_rips())], nombre="rips_sep.zip", mes=SEP, sede=self.tame)
        self.assertEqual(lote.actualizados, 1)
        his = Traslado.objects.get(origen_registro=Traslado.HIS)
        self.assertTrue(his.conciliado_rips)
        self.assertEqual(his.lote_rips, lote)
        self.assertEqual(Traslado.objects.filter(codigo_cups="601T02").count(), 1)

    def test_codigo_aph_en_catalogo(self):
        CodigoTraslado.objects.create(codigo="888Z01", descripcion="APH avanzada", modalidad=CodigoTraslado.BASE, categoria=APH)
        importar.importar_rips([("rips_sep.zip", zip_rips())], nombre="rips_sep.zip", mes=SEP, sede=self.tame)
        self.assertEqual(Traslado.objects.filter(categoria=APH).count(), 2)


class ConsumosTests(BaseDatos):
    def _xlsx(self, filas, encabezado=("placa", "fecha", "descripcion", "cantidad", "unidad", "valor", "meses_prorrateo", "documento_soporte")):
        wb = Workbook()
        ws = wb.active
        ws.append(list(encabezado))
        for f in filas:
            ws.append(f)
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return buf

    def test_carga_excel_con_tipo_de_la_tabla_y_prorrateo(self):
        arch = self._xlsx([["OEU846", dt.datetime(2026, 3, 15), "SOAT 2026", 1, "und", 1200000, 12, "POL-1"]])
        lote = importar.importar_consumos(arch, nombre="seguros.xlsx", tipo_forzado=Consumo.SEGUROS_IMPUESTOS)
        self.assertEqual(lote.nuevos, 1)
        c = Consumo.objects.get()
        self.assertEqual((c.tipo, c.meses_prorrateo), (Consumo.SEGUROS_IMPUESTOS, 12))
        r = calcular_mes(SEP)
        self.assertAlmostEqual(r.ambulancias["OEU846"]["pool_otros"], 100000)
        self.assertEqual(calcular_mes(dt.date(2027, 3, 1)).ambulancias["OEU846"]["pool_otros"], 0)
        t = tabla_consumos("seguros", dt.date(2026, 2, 1), dt.date(2026, 4, 1))
        self.assertEqual(t["filas"][0]["valores"], [0.0, 100000.0, 100000.0])

    def test_sinonimos_de_tipo(self):
        arch = self._xlsx([["OKZ365", "2026-09-30", "Nómina", 1, "mes", 13754000, 1, "N-9", "PERSONAL"]],
                          ("placa", "fecha", "descripcion", "cantidad", "unidad", "valor", "meses_prorrateo", "documento_soporte", "tipo"))
        importar.importar_consumos(arch, nombre="personal.xlsx")
        self.assertEqual(Consumo.objects.get().tipo, Consumo.TRIPULACION)
        self.assertEqual(calcular_mes(SEP).fuente_pool["OKZ365"]["tripulacion"], "REAL")


class RecorridosSedeTests(BaseDatos):
    def test_totales_cuadran_con_facturacion(self):
        filas = [
            fila_his("HOSPITAL SAN ANTONIO", "601T02", 101, 17000, 1, "A1"),
            fila_his("HOSPITAL SAN ANTONIO", "601T02", 194, 17000, 2, "A2"),
            fila_his("HOSPITAL SAN ANTONIO", "601T02", 71, 17000, 3, "A3"),  # sin ruta en el anexo
            fila_his("HOSPITAL SAN FRANCISCO", "601T02", 45, 17000, 4, "B1"),
        ]
        importar.importar_facturacion(xlsx_his(filas), nombre="f.xlsx", mes=SEP)
        datos = recorridos_por_sede(SEP, SEP)
        total = sum(b["total"]["facturado"] for b in datos)
        self.assertAlmostEqual(total, (101 + 194 + 71 + 45) * 17000, delta=0.01)
        tame = next(b for b in datos if b["sede"].codigo == "tame")
        saravena = next(f for f in tame["filas"] if f["ruta"].destino == "SARAVENA")
        self.assertAlmostEqual(saravena["traslados"], 1, places=9)
        self.assertEqual(saravena["tarifa"], 1717000)
        self.assertGreater(saravena["costo_estandar"], 0)
        self.assertEqual(tame["otras"]["facturado"], 71 * 17000)
        self.assertEqual(tame["n_ambulancias"], 4)
        costo_total = sum(b["total"]["costo_real"] for b in datos)
        self.assertAlmostEqual(costo_total, calcular_mes(SEP).total_asignado, delta=1)

    def test_facturacion_por_ambito(self):
        importar.importar_facturacion(xlsx_his([fila_his("HOSPITAL SAN ANTONIO", "601T02", 101, 17000, 1, "A1", unidad="HOSPITALIZACIÓN")]), nombre="f.xlsx")
        filas = facturacion_por_ambito(SEP, SEP)
        self.assertEqual(filas[0]["unidad_funcional"], "HOSPITALIZACIÓN")
        self.assertEqual(filas[0]["facturado"], Decimal("1717000"))


class VistasCargasTests(BaseDatos):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "", "Clave-Prueba-1"))

    def test_boton_cargar_facturacion_por_hospital(self):
        filas = [fila_his("HOSPITAL SAN ANTONIO", "601T02", 101, 17000, 1, "A1"), fila_his("HOSPITAL SAN FRANCISCO", "601T02", 45, 17000, 2, "B1")]
        arch = SimpleUploadedFile("fact.xlsx", xlsx_his(filas).getvalue())
        r = self.client.post(reverse("flota:cargar_facturacion"), {"mes": "2026-09", "sede": self.tame.pk, "archivo": arch})
        self.assertEqual(r.status_code, 302)
        self.assertIn("facturacion", r["Location"])
        self.assertEqual(Traslado.objects.count(), 1)
        lote = LoteImportacion.objects.get(tipo="FACTURACION_HIS")
        self.assertEqual((lote.mes, lote.sede, lote.omitidos), (SEP, self.tame, 1))

    def test_boton_cargar_rips_varios_archivos(self):
        r = self.client.post(reverse("flota:cargar_rips"), {
            "mes": "2026-09", "sede": self.tame.pk,
            "archivos": [SimpleUploadedFile("AF1.txt", AF.encode()), SimpleUploadedFile("AT1.txt", AT.encode()), SimpleUploadedFile("AP1.txt", AP.encode())],
        })
        lote = LoteImportacion.objects.get(tipo="RIPS")
        self.assertRedirects(r, reverse("flota:rips_detalle", args=[lote.pk]))
        self.assertEqual(lote.nuevos, 5)
        r = self.client.get(reverse("flota:rips_detalle", args=[lote.pk]), {"formato": "xlsx"})
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual(ws.max_row, 6)
        self.assertContains(self.client.get(reverse("flota:rips_detalle", args=[lote.pk]), {"categoria": "APH"}), "PREHOSPITALARIA")

    def test_paginas_y_descargas(self):
        importar.importar_facturacion(xlsx_his([fila_his("HOSPITAL SAN ANTONIO", "601T02", 101, 17000, 1, "A1")]), nombre="f.xlsx")
        for nombre, args, params in [
            ("flota:cargas", [], {}), ("flota:cargar_facturacion", [], {}), ("flota:cargar_rips", [], {}),
            ("flota:rips_cargas", [], {}), ("flota:recorridos_sede", [], {"desde": "2026-09", "hasta": "2026-09"}),
            ("flota:facturacion_ambito", [], {"desde": "2026-09", "hasta": "2026-09"}),
            ("flota:dashboard", [], {"categoria": "APH"}),
        ] + [("flota:consumos_tabla", [k], {}) for k in Consumo.TABLAS]:
            self.assertEqual(self.client.get(reverse(nombre, args=args), params).status_code, 200, nombre)
        for nombre, args in [("flota:recorridos_sede", []), ("flota:facturacion_ambito", []), ("flota:consumos_tabla", ["combustible"])]:
            r = self.client.get(reverse(nombre, args=args), {"desde": "2026-09", "hasta": "2026-09", "formato": "xlsx"})
            self.assertEqual(r["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", nombre)
        r = self.client.get(reverse("flota:plantilla_consumos_tabla", args=["seguros"]))
        fila = [c.value for c in load_workbook(io.BytesIO(r.content)).active[2]]
        self.assertEqual(fila[2], Consumo.SEGUROS_IMPUESTOS)

    def test_boton_cargar_tabla_combustible(self):
        wb = Workbook()
        ws = wb.active
        ws.append(["placa", "fecha", "cantidad", "valor", "odometro", "documento_soporte"])
        ws.append(["OEU846", "2026-09-02", 10, 236500, 1000, "V1"])
        ws.append(["OEU846", "2026-09-20", 20, 473000, 1250, "V2"])
        buf = io.BytesIO()
        wb.save(buf)
        r = self.client.post(reverse("flota:cargar_consumos", args=["combustible"]), {"archivo": SimpleUploadedFile("comb.xlsx", buf.getvalue())})
        self.assertRedirects(r, reverse("flota:consumos_tabla", args=["combustible"]))
        self.assertEqual(Consumo.objects.filter(tipo=Consumo.COMBUSTIBLE, unidad="gal").count(), 2)
        t = tabla_consumos("combustible", SEP, SEP, "OEU846")
        self.assertEqual(t["filas"][0]["km_odometro"], 250)
        self.assertAlmostEqual(t["filas"][0]["rendimiento"], 12.5)
        self.assertEqual(Ambulancia.objects.get(placa="OEU846").consumos.count(), 2)


# ---------------------------------------------------------------------------
# RIPS de varios meses / consolidados y auditoría RIPS vs facturación
# ---------------------------------------------------------------------------

PREST_PR = "815910020605"


def _af(factura, inicio, fin):
    return f"{PREST_PR},ESE,NI,900034131,{factura},{fin},{inicio},{fin},EPS037,NUEVA EPS,C1,,,0,0,0,1000000\n"


def _ap(factura, doc, fecha, codigo, valor):
    return f"{factura},{PREST_PR},CC,{doc},{fecha},AUT,{codigo},3,1,1,R509,,,,{valor}\n"


def zip_hospital_varios_meses():
    """ZIP del hospital con carpetas por mes, una factura repetida en dos carpetas,
    una línea AP incompleta, un ZIP anidado con JSON de otro hospital y un XML."""
    ene = "Hospital Juan de Dios /01. Enero/"
    feb = "Hospital Juan de Dios /02. Febrero/"
    interno = io.BytesIO()
    with zipfile.ZipFile(interno, "w") as z:
        z.writestr("FHSL900/FHSL900.json", json.dumps({
            "numFactura": "FHSL900",
            "usuarios": [{"tipoDocumentoIdentificacion": "CC", "numDocumentoIdentificacion": "77",
                          "servicios": {"otrosServicios": [{"codTecnologiaSalud": "601T01", "cantidadOS": 1, "vrUnitOS": 459300,
                                                            "vrServicio": 459300, "fechaSuministroTecnologia": "2026-02-03 08:00",
                                                            "consecutivo": 1, "codPrestador": "810650020602"}]}}],
        }))
        z.writestr("FHSL900/FHSL900.xml", "<Invoice/>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(ene + "AF000001.txt", _af("FHJD100", "01/01/2026", "31/01/2026") + _af("FHJD101", "01/01/2026", "31/01/2026"))
        z.writestr(ene + "AP000001.txt",
                   _ap("FHJD100", "1", "10/01/2026", "601T02", "1700000") + _ap("FHJD101", "2", "20/01/2026", "601T01", "459300")
                   + "FHJD,812200020604,CC,9,07/01/2026,,907009,1,1,Z000,,,,0\n")  # 14 campos
        z.writestr(feb + "AF000002.txt", _af("FHJD101", "01/01/2026", "31/01/2026") + _af("FHJD200", "01/02/2026", "28/02/2026"))
        z.writestr(feb + "AP000002.txt",
                   _ap("FHJD101", "2", "20/01/2026", "601T01", "459300") + _ap("FHJD200", "3", "05/02/2026", "601T02", "3400000"))
        z.writestr("otros/consolidado.zip", interno.getvalue())
    return buf.getvalue()


class RipsVariosMesesTests(BaseDatos):
    def test_lector_meses_carpetas_repetidas_y_zip_anidado(self):
        from flota.importacion.rips import mes_de_carpeta, prefijo_factura

        self.assertEqual(mes_de_carpeta("x.zip/Hospital Juan de Dios /08. Agosto/AP1.txt"), 8)
        self.assertEqual(prefijo_factura("FHJD15037"), "FHJD")
        r = leer_rips_archivos([("hospital.zip", zip_hospital_varios_meses())], "sal", CATALOGO)
        self.assertEqual(sorted((x["numero_factura"], x["fecha_servicio"].month) for x in r["registros"]),
                         [("FHJD100", 1), ("FHJD101", 1), ("FHJD200", 2), ("FHSL900", 2)])
        self.assertEqual(r["lineas_repetidas"], 1)
        self.assertEqual(r["facturas_repetidas"], 1)
        self.assertEqual(r["ignorados"], 1)  # el XML
        incompletas = [h for h in r["hallazgos"] if "14 campos" in h["descripcion"]]
        self.assertEqual(len(incompletas), 1)
        self.assertEqual(r["cobertura"][("FHJD", PREST_PR, "2026-01")], 2)

    def _his(self, factura, fecha, codigo, cantidad, valor, doc):
        from flota.importacion.facturacion_his import hash_documento
        from django.conf import settings

        pr = Sede.objects.get(codigo="pto-rondon")
        return Traslado.objects.create(
            llave_externa=f"HIS|{factura}|{fecha}|{codigo}|{doc}", origen_registro=Traslado.HIS, sede=pr, fecha_servicio=fecha,
            codigo_cups=codigo, cantidad=cantidad, valor_facturado=valor, numero_factura=factura,
            documento_hash=hash_documento("CC", doc, settings.SAL_DOCUMENTO) if doc else "",
        )

    def test_carga_consolidada_detecta_hospital_y_mes_y_audita(self):
        from flota.models import Parametro
        from flota.servicios.auditoria_rips import auditoria_rips

        Parametro.objects.update_or_create(clave="rips_min_facturas_mes", defaults={"valor": 1})

        self._his("FHJD100", dt.date(2026, 1, 10), "601T02", 100, Decimal("1700000"), "1")   # coincide
        self._his("FHJD200", dt.date(2026, 2, 5), "601T02", 200, Decimal("3300000"), "3")    # valor distinto (RIPS 3.400.000)
        self._his("FHJD300", dt.date(2026, 2, 9), "601T01", 1, Decimal("459300"), "4")       # falta en RIPS
        self._his("", dt.date(2026, 2, 11), "601T01", 1, Decimal("459300"), "5")             # prefactura sin número
        lote = importar.importar_rips([("hospital.zip", zip_hospital_varios_meses())], nombre="hospital.zip")
        self.assertIsNone(lote.mes)
        self.assertIsNone(lote.sede)  # dos hospitales: Puerto Rondón (FHJD) y Arauquita (FHSL)
        self.assertEqual(lote.detalle["meses"], ["2026-01", "2026-02"])
        self.assertEqual((lote.actualizados, lote.nuevos), (2, 2))
        self.assertEqual(lote.detalle["con_diferencia_valor"], 1)
        self.assertEqual(Traslado.objects.get(numero_factura="FHSL900").sede.codigo, "arauquita")
        self.assertEqual(Sede.objects.get(codigo="pto-rondon").codigo_prestador, PREST_PR)
        self.assertEqual(Traslado.objects.get(numero_factura="FHJD200").valor_rips, Decimal("3400000"))
        # Recargar no duplica ni vuelve a conciliar
        lote2 = importar.importar_rips([("hospital.zip", zip_hospital_varios_meses())], nombre="hospital.zip")
        self.assertEqual((lote2.nuevos, lote2.actualizados), (0, 0))
        self.assertEqual(Traslado.objects.filter(numero_factura="FHJD101").count(), 1)

        a = auditoria_rips(dt.date(2026, 1, 1), dt.date(2026, 2, 1), "pto-rondon")
        t = a["total"]
        self.assertEqual((t["ambos"], t["diferencia"], t["solo_his"], t["solo_rips"], t["sin_factura"]), (1, 1, 1, 1, 1))
        self.assertAlmostEqual(t["dif_valor"], 100000)
        feb = next(d for d in a["por_mes"] if d["mes"].month == 2)
        self.assertEqual(feb["estado"], "Con diferencias")
        self.assertTrue(feb["cubierto"])
        self.assertEqual(a["n_detalle"], 3)

    def test_mes_sin_rips_cargado_no_es_diferencia(self):
        from flota.servicios.auditoria_rips import auditoria_rips

        self._his("FHJD900", dt.date(2026, 5, 2), "601T01", 1, Decimal("459300"), "8")
        a = auditoria_rips(dt.date(2026, 5, 1), dt.date(2026, 5, 1))
        self.assertEqual((a["total"]["solo_his"], a["total"]["rips_no_cargado"]), (0, 1))
        self.assertEqual(a["por_mes"][0]["estado"], "Sin RIPS cargado")


class AuditoriaRipsVistaTests(BaseDatos):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("aud", "", "Clave-Prueba-1"))

    def test_cargar_consolidado_sin_mes_ni_hospital_y_ver_auditoria(self):
        r = self.client.post(reverse("flota:cargar_rips"), {
            "mes": "", "sede": "",
            "archivos": [SimpleUploadedFile("hospital.zip", zip_hospital_varios_meses(), content_type="application/zip")],
        })
        lote = LoteImportacion.objects.get(tipo="RIPS")
        self.assertRedirects(r, reverse("flota:rips_detalle", args=[lote.pk]))
        self.assertContains(self.client.get(reverse("flota:rips_detalle", args=[lote.pk])), "2026-01 a 2026-02")
        self.assertContains(self.client.get(reverse("flota:rips_cargas")), "Varios hospitales")
        p = self.client.get(reverse("flota:auditoria_rips"), {"desde": "2026-01", "hasta": "2026-02"})
        self.assertContains(p, "Mes a mes por hospital")
        self.assertContains(p, "Hospital San Juan de Dios de Puerto Rondón")
        x = self.client.get(reverse("flota:auditoria_rips"), {"desde": "2026-01", "hasta": "2026-02", "formato": "xlsx"})
        wb = load_workbook(io.BytesIO(x.content))
        self.assertEqual(wb.sheetnames, ["Por mes y hospital", "Por recorrido", "Diferencias"])


# ---------------------------------------------------------------------------
# Informe mensual de mantenimiento y combustible del parque automotor
# ---------------------------------------------------------------------------

ENC_SEDE = ["N°", "Placa", "Vehículo", "Combustible", "Rend. esperado (km/gal)", "Mes", "Mantenimiento ($)", "Viajes",
            "Km estimados", "Galones esperados", "Combustible asignado ($)", "Observación"]


def libro_costos_mensuales(asignado_agosto=5003363):
    wb = Workbook()
    r = wb.active
    r.title = "Resumen"
    r["A4"] = "COSTOS DE OPERACIÓN DE LAS AMBULANCIAS – ENERO A OCTUBRE DE 2026"
    r.append([])
    r.append([])
    r.append(["CÓMO SE REPARTE EL COMBUSTIBLE REAL"])
    r.append(["Mes", "Combustible real reportado – toda la flota ($)", "Consumo esperado – toda la flota ($)",
              "Factor real ÷ esperado", "Asignado a las ambulancias ($)", "Asignado a los demás vehículos ($)", "% ambulancias", "Observación"])
    r.append(["Agosto", 6000000, 1700000, 3.51, asignado_agosto, 996637, 0.83, "Esperado solo del 19 al 31"])
    r.append([])
    r.append(["RESUMEN POR MES – AMBULANCIAS"])
    r.append(["Mes", "Mantenimiento ambulancias ($)", "Combustible real – toda la flota ($)", "Combustible asignado a las ambulancias ($)",
              "Mantenimiento + combustible ambulancias ($)", "Viajes", "Km estimados", "Galones esperados", "Período del reporte de combustible real"])
    r.append(["Julio", 0, 5500000, "—", "—", "sin registro", "sin registro", "sin registro", "Mes completo"])
    r.append(["Agosto", 10229746, 6000000, asignado_agosto, None, 14, 3322, 77.1, "Mes completo"])
    r.append(["Octubre", 265576, "Sin reporte", "Pendiente", "—", 31, 6417, 172.5, "Sin reporte de combustible"])
    t = wb.create_sheet("Tame")
    t["A4"] = "COSTOS DE OPERACIÓN DE LAS AMBULANCIAS – SEDE TAME"
    for _ in range(3):
        t.append([])
    t.append(ENC_SEDE)
    t.append([2, "LXS630", "Ambulancia TAB – Chevrolet Nhr 2023", "ACPM", None, "Julio", 0, "sin registro", "sin registro", "sin registro", "—", None])
    t.append([None, "LXS630", "Ambulancia TAB – Chevrolet Nhr 2023", "ACPM", 43.1, "Agosto", 10229746, 14, 3322, 77.1, 5003363, "Viajes desde el 19/08"])
    t.append([None, None, None, None, None, "TOTAL SEDE", "=SUM(G9:G10)"])
    a = wb.create_sheet("Arauquita")
    a["A4"] = "COSTOS DE OPERACIÓN DE LAS AMBULANCIAS – SEDE ARAUQUITA"
    for _ in range(3):
        a.append([])
    a.append(ENC_SEDE)
    a.append([1, "KSM549", "Ambulancia TAB – Ford Ranger 2027", "ACPM", 37.2, "Octubre", 265576, 31, 6417, 172.5, "Pendiente",
              "Ambulancia nueva; Incluye OT de CDMA pendientes de certificar"])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


class CostosMensualesTests(BaseDatos):
    def test_lector(self):
        from flota.importacion.costos_mensuales import leer_costos_mensuales

        d = leer_costos_mensuales(libro_costos_mensuales(), "costos.xlsx")
        self.assertEqual(d["anio"], 2026)
        self.assertEqual(len(d["filas"]), 3)
        ago = next(f for f in d["filas"] if f["mes"] == 8)
        self.assertEqual((ago["mantenimiento"], ago["viajes"], ago["km"], ago["combustible"]), (10229746, 14, 3322, 5003363))
        jul = next(f for f in d["filas"] if f["mes"] == 7)
        self.assertEqual((jul["mantenimiento"], jul["viajes"], jul["combustible"]), (0, None, None))
        oct_ = next(f for f in d["filas"] if f["mes"] == 10)
        self.assertEqual(oct_["combustible_estado"], "Pendiente")
        self.assertEqual(d["flota"][8]["real_flota"], 6000000)
        self.assertEqual(d["flota"][7]["periodo_reporte"], "Mes completo")
        self.assertFalse([h for h in d["hallazgos"] if h["tipo"] == "INCONSISTENCIA"])
        # El Resumen no cuadra con las hojas: se informa
        d2 = leer_costos_mensuales(libro_costos_mensuales(asignado_agosto=9999999), "costos.xlsx")
        self.assertTrue(any("Combustible asignado" in h["descripcion"] for h in d2["hallazgos"]))

    def test_carga_consumos_reales_actividad_y_costeo(self):
        from flota.models import ActividadMensual, Ambulancia, CombustibleFlotaMes

        lote = importar.importar_costos_mensuales(libro_costos_mensuales(), nombre="costos.xlsx")
        ago, jul, oct_ = dt.date(2026, 8, 1), dt.date(2026, 7, 1), dt.date(2026, 10, 1)
        mant = Consumo.objects.get(ambulancia__placa="LXS630", mes=ago, tipo=Consumo.MANTENIMIENTO)
        self.assertEqual(mant.valor, Decimal("10229746"))
        cero = Consumo.objects.get(ambulancia__placa="LXS630", mes=jul, tipo=Consumo.MANTENIMIENTO)
        self.assertEqual(cero.valor, 0)  # mes sin mantenimiento: dato real, reemplaza el estándar
        comb = Consumo.objects.get(ambulancia__placa="LXS630", mes=ago, tipo=Consumo.COMBUSTIBLE)
        self.assertEqual(comb.valor, Decimal("5003363"))
        self.assertAlmostEqual(float(comb.cantidad), 5003363 / 18500, places=2)  # galones a precio de ACPM
        self.assertFalse(Consumo.objects.filter(mes=oct_, tipo=Consumo.COMBUSTIBLE).exists())  # pendiente
        act = ActividadMensual.objects.get(ambulancia__placa="LXS630", mes=ago)
        self.assertEqual((act.viajes, act.km_estimados), (14, Decimal("3322.0")))
        self.assertTrue(ActividadMensual.objects.get(ambulancia__placa="KSM549", mes=oct_).combustible_pendiente)
        self.assertEqual(CombustibleFlotaMes.objects.get(mes=ago).real_flota, Decimal("6000000"))
        self.assertEqual(Ambulancia.objects.get(placa="KSM549").sede.codigo, "arauquita")  # nueva: toma la sede del informe
        self.assertIn("pendientes de certificar", Consumo.objects.get(ambulancia__placa="KSM549", tipo=Consumo.MANTENIMIENTO).descripcion)

        r = calcular_mes(ago)
        self.assertEqual(r.fuente_pool["LXS630"]["mantenimiento"], "REAL")
        self.assertAlmostEqual(r.ambulancias["LXS630"]["pool_mantenimiento"], 10229746, places=2)
        self.assertAlmostEqual(r.ambulancias["LXS630"]["pool_combustible"], 5003363, places=2)
        self.assertEqual(calcular_mes(jul).fuente_pool["LXS630"]["mantenimiento"], "REAL")

        # Recargar actualiza, no duplica
        n = Consumo.objects.count()
        lote2 = importar.importar_costos_mensuales(libro_costos_mensuales(), nombre="costos.xlsx")
        self.assertEqual((lote2.nuevos, Consumo.objects.count()), (0, n))
        self.assertEqual(lote.detalle["mantenimiento_total"], 10229746 + 265576)

    def test_modo_promedio(self):
        importar.importar_costos_mensuales(libro_costos_mensuales(), nombre="costos.xlsx", modo_mantenimiento="PROMEDIO")
        valores = set(Consumo.objects.filter(ambulancia__placa="LXS630", tipo=Consumo.MANTENIMIENTO).values_list("valor", flat=True))
        self.assertEqual(valores, {Decimal("5114873.00")})  # (0 + 10.229.746) / 2

    def test_pantallas(self):
        self.client.force_login(User.objects.create_superuser("cm", "", "Clave-Prueba-1"))
        r = self.client.post(reverse("flota:cargar_costos_mensuales"), {
            "archivo": SimpleUploadedFile("costos.xlsx", libro_costos_mensuales().getvalue()), "modo_mantenimiento": "REAL",
        })
        self.assertRedirects(r, reverse("flota:costos_reales") + "?desde=2026-07&hasta=2026-10")
        p = self.client.get(reverse("flota:costos_reales"), {"desde": "2026-07", "hasta": "2026-10"})
        self.assertContains(p, "LXS630")
        self.assertEqual(p.context["filas"][0]["total"]["km"], 3322)
        lxs = next(f for f in p.context["filas"] if f["ambulancia"].placa == "LXS630")
        self.assertAlmostEqual(lxs["total"]["costo_km_real"], (10229746 + 5003363) / 3322)
        x = self.client.get(reverse("flota:costos_reales"), {"desde": "2026-07", "hasta": "2026-10", "formato": "xlsx"})
        self.assertEqual(load_workbook(io.BytesIO(x.content)).sheetnames, ["Por ambulancia", "Por ambulancia y mes", "Combustible flota"])
        self.assertContains(self.client.get(reverse("flota:cargas")), "Cargar informe mensual de mantenimiento y combustible")
        self.assertContains(self.client.get(reverse("flota:consumos_tabla", args=["combustible"])), "Cargar informe mensual")


# ---------------------------------------------------------------------------
# Referencia y contrarreferencia (RYC-FO-015)
# ---------------------------------------------------------------------------


def libro_referencia_v2(filas):
    """Formato v003 generado por la aplicación con filas diligenciadas (dict clave -> valor).
    Las claves fecha_* con fecha y hora se reparten en las columnas de fecha y de hora."""
    from flota.importacion.referencia import COL, FILA_ENC
    from flota.servicios.referencia import formato_vacio

    partir = {"fecha_reporte": ("fecha_reporte", "hora_reporte"), "fecha_aceptacion": ("fecha_aceptacion", "hora_aceptacion"),
              "fecha_salida": ("fecha_salida", "hora_salida"), "fecha_llegada": ("fecha_llegada", "hora_llegada"),
              "fecha_llamada": (None, "hora_llamada"), "fecha_llegada_equipo": (None, "hora_llegada_equipo")}
    wb = load_workbook(io.BytesIO(formato_vacio()))
    ws = wb["REGISTRO"]
    for i, f in enumerate(filas, start=FILA_ENC + 1):
        for clave, valor in f.items():
            if clave in partir and isinstance(valor, dt.datetime):
                col_f, col_h = partir[clave]
                if col_f:
                    ws.cell(i, COL[col_f], valor.date())
                ws.cell(i, COL[col_h], valor.time())
            else:
                ws.cell(i, COL[clave], valor)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def fila_ref(**kw):
    base = {
        "tipo_registro": "REFERENCIA", "sede": "Hospital San Antonio de Tame", "fecha_reporte": dt.datetime(2026, 9, 10, 8, 0),
        "eps": "NUEVA EPS", "nombre": "PACIENTE DE PRUEBA", "tipo_documento": "CC", "documento": "1000001", "edad": 45,
        "unidad_edad": "AÑOS", "sexo": "F", "especialidad": "MEDICINA INTERNA", "cie10": "J189", "tipo_traslado": "TAB",
        "acompanamiento": "NO", "fecha_llamada": dt.datetime(2026, 9, 10, 9, 0), "fecha_llegada_equipo": dt.datetime(2026, 9, 10, 9, 20),
        "placa": "OEU846", "ips_destino": "HOSPITAL REGIONAL", "municipio_destino": "SARAVENA",
        "fecha_aceptacion": dt.datetime(2026, 9, 10, 14, 0), "fecha_salida": dt.datetime(2026, 9, 10, 15, 0),
        "fecha_llegada": dt.datetime(2026, 9, 10, 19, 0), "estado": "TRASLADADO", "responsable": "JEFE DE TURNO",
    }
    base.update(kw)
    return base


class ReferenciaTests(BaseDatos):
    def _his(self, documento, fecha, codigo="601T02", cantidad=101, valor=1717000, factura="FHSA1"):
        from django.conf import settings

        from flota.importacion.facturacion_his import hash_documento

        return Traslado.objects.create(
            llave_externa=f"HIS|{factura}|{fecha}|{codigo}|{documento}", origen_registro=Traslado.HIS, sede=self.tame,
            fecha_servicio=fecha, codigo_cups=codigo, cantidad=cantidad, valor_facturado=valor, numero_factura=factura,
            documento_hash=hash_documento("CC", documento, settings.SAL_DOCUMENTO),
        )

    def test_formato_v002(self):
        from flota.importacion.referencia import COL, COLUMNAS, FILA_ENC, leer_referencia
        from flota.servicios.referencia import formato_vacio

        wb = load_workbook(io.BytesIO(formato_vacio()))
        self.assertEqual(wb.sheetnames, ["REGISTRO", "INSTRUCCIONES", "INDICADOR", "MEDICION POR EPS", "IND ESPECIALIDAD",
                                         "IND DIAGNOSTICO", "IND IPS DESTINO", "CONTROL DE CAMBIOS", "LISTAS"])
        self.assertEqual(wb["LISTAS"].sheet_state, "hidden")
        # indicadores de especialidad, diagnóstico e IPS destino con fórmulas sobre REGISTRO
        esp = wb["IND ESPECIALIDAD"]
        self.assertEqual(esp["A9"].value, "MEDICINA INTERNA")
        self.assertTrue(esp["B9"].value.startswith("=COUNTIFS(REGISTRO!"))
        dx = {r[0].value: r[2].value for r in wb["IND DIAGNOSTICO"].iter_rows(min_row=9) if r[0].value}
        self.assertIn('"I*"', dx["Cardiovascular"])
        self.assertIn('-COUNTIFS(REGISTRO!', dx["Cardiovascular"])  # resta I6 (neurológico)
        ips = wb["IND IPS DESTINO"]
        self.assertEqual(ips["A9"].value, "HOSPITAL DEL SARARE (SARAVENA)")
        self.assertIn("RECHAZADO POR IPS DESTINO", ips["E9"].value)
        ws = wb["REGISTRO"]
        self.assertTrue(ws.cell(FILA_ENC, COL["placa"]).value.startswith("No. DE PLACA DE LA AMBULANCIA"))
        self.assertEqual(ws.cell(FILA_ENC + 1, COL["hora_salida"]).number_format, "hh:mm")
        self.assertTrue(str(ws.cell(FILA_ENC + 1, COL["espera_h"]).value).startswith("=IF("))
        self.assertGreaterEqual(len(ws.data_validations.dataValidation), 20)
        placas = [c.value for c in wb["LISTAS"]["K"][1:] if c.value]
        self.assertIn("OEU846", placas)
        self.assertIn("NO APLICA", placas)
        self.assertEqual(len(COLUMNAS), ws.max_column)
        vacio = leer_referencia(io.BytesIO(formato_vacio()), "f.xlsx", "sal")
        self.assertEqual((vacio["version"], vacio["registros"]), ("003", []))

    def test_carga_cruza_con_facturacion_y_asigna_placa_y_ruta(self):
        from flota.models import Remision
        from flota.servicios.referencia import importar_referencia, tablero_referencia

        his = self._his("1000001", dt.date(2026, 9, 10))
        km = self._his("1000001", dt.date(2026, 9, 10), codigo="601T01", cantidad=1, valor=459300)
        filas = [
            fila_ref(),
            fila_ref(documento="2000002", fecha_reporte=dt.datetime(2026, 9, 12, 22, 0), municipio_destino="SARAVENA",
                     fecha_aceptacion=dt.datetime(2026, 9, 14, 2, 0), fecha_salida=dt.datetime(2026, 9, 14, 3, 0),
                     fecha_llegada=dt.datetime(2026, 9, 14, 2, 30)),  # sin facturar; llegada antes de la salida
            fila_ref(documento="3000003", tipo_traslado="AÉREO", placa="NO APLICA", municipio_destino="", ips_destino="BOGOTÁ",
                     eps="SANITAS"),
            fila_ref(documento="4000004", estado="RECHAZADO POR IPS DESTINO"),
        ]
        lote = importar_referencia(libro_referencia_v2(filas), nombre="RYC-FO-015_TAME_2026-09.xlsx")
        self.assertEqual((lote.nuevos, lote.detalle["version_formato"], lote.detalle["meses"]), (4, "003", ["2026-09"]))
        self.assertEqual(lote.sede, self.tame)
        his.refresh_from_db()
        km.refresh_from_db()
        self.assertEqual(his.ambulancia.placa, "OEU846")
        self.assertEqual(km.ambulancia.placa, "OEU846")
        self.assertEqual((his.ruta.origen, his.ruta.destino), ("TAME", "SARAVENA"))
        self.assertIn("RYC-FO-015", his.observaciones_calidad)
        r1 = Remision.objects.get(traslado=his)
        self.assertEqual((r1.lineas_facturadas, r1.espera_h, r1.respuesta_min, r1.duracion_h), (2, 6.0, 20.0, 4.0))
        self.assertNotIn("1000001", r1.documento_hash)
        alertada = Remision.objects.get(alertas__contains="anterior a la de la etapa anterior")
        self.assertIn("llegada", alertada.alertas)

        t = tablero_referencia(SEP, SEP)
        tot = t["total"]
        self.assertEqual((tot["total"], tot["trasladadas"], tot["TAB"], tot["AÉREO"], tot["conciliadas"], tot["sin_facturar"]),
                         (4, 3, 3, 1, 1, 1))
        self.assertEqual(tot["valor_sin_facturar"], float(his.ruta.tarifa))
        self.assertEqual(len(t["facturado_sin_remision"]), 0)
        self.assertEqual({d["eps"] for d in t["por_eps"]}, {"NUEVA EPS", "SANITAS"})

        # recargar no duplica
        lote2 = importar_referencia(libro_referencia_v2(filas), nombre="RYC-FO-015_TAME_2026-09.xlsx")
        self.assertEqual((lote2.nuevos, lote2.actualizados, Remision.objects.count()), (0, 4, 4))

    def test_facturado_sin_remision_y_mes_en_hora_colombia(self):
        from flota.models import Remision
        from flota.servicios.referencia import importar_referencia, tablero_referencia

        self._his("9999999", dt.date(2026, 9, 20), factura="FHSA9")
        # 30/09 a las 23:30 en Colombia es 01/10 en UTC: debe quedar en septiembre
        importar_referencia(libro_referencia_v2([fila_ref(fecha_reporte=dt.datetime(2026, 9, 30, 23, 30))]), nombre="r.xlsx")
        self.assertEqual(Remision.objects.get().mes, SEP)
        t = tablero_referencia(SEP, SEP)
        self.assertEqual([x["factura"] for x in t["facturado_sin_remision"]], ["FHSA9"])

    def test_formato_v001_actual(self):
        from flota.models import Remision
        from flota.servicios.referencia import importar_referencia

        wb = Workbook()
        ws = wb.active
        ws["A5"] = "PACIENTES REMITIDOS"
        ws.append(["FECHA DE REPORTE DE REMISION ", "HORA DE REPORTE DE REMISION  (D/M/A)", "EPS", "IPS QUE REPORTA ",
                   "NOMBRE DEL PACIENTE ", "TIPO DE DOCUMENTO ", "NUMERO ", "UNIDAD MEDIA EDAD", "EDAD", "SEXO",
                   "ESPECIALIDAD REQUERIDA", "DIAGNOSTICO", "TIPO TRASLADO ", "ACOMPAÑAMIENTO MEDICO",
                   "HORA DE LLAMADA AL EQUIPO DE REFERENCIA ", "HORA DE LLEGADA DEL EQUIPO DE REFERENCIA ",
                   "No DE PLACA DE LA AMBULANCIA", "DESTINO ", "HORA DE ACEPTACION ", "HORA DE SALIDA DE REMISION",
                   "HORA DE LLEGADA HOSPITAL DESTINO", "OBSERVACIONES ", "RESPONSABLE DEL TURNO"])
        ws.append([dt.datetime(2026, 9, 5), dt.time(22, 0), "COOSALUD", "HOSPITAL SAN ANTONIO", "X", "CC", 5000005, "AÑOS", 30, "M",
                   "ORTOPEDIA", "FRACTURA", "TAB", "NO", dt.time(22, 10), dt.time(22, 30), "OEU846", "HOSPITAL DE SARAVENA",
                   dt.time(23, 0), dt.time(1, 0), dt.time(5, 0), "", "ENFERMERA"])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        lote = importar_referencia(buf, nombre="v1.xlsx")
        self.assertEqual(lote.detalle["version_formato"], "001")
        r = Remision.objects.get()
        self.assertEqual((r.sede, r.ambulancia.placa, r.ruta.destino), (self.tame, "OEU846", "SARAVENA"))
        from django.utils import timezone

        self.assertEqual(timezone.localtime(r.fecha_salida).day, 6)  # salida a la 01:00 del día siguiente
        self.assertIn("día siguiente", r.alertas)

    def test_pantallas(self):
        self.client.force_login(User.objects.create_superuser("ref", "", "Clave-Prueba-1"))
        f = self.client.get(reverse("flota:formato_referencia"))
        self.assertEqual(load_workbook(io.BytesIO(f.content)).sheetnames[0], "REGISTRO")
        self.assertIn("RYC-FO-015", f["Content-Disposition"])
        r = self.client.post(reverse("flota:cargar_referencia"), {
            "archivo": SimpleUploadedFile("ref.xlsx", libro_referencia_v2([fila_ref()]).getvalue()), "sede": "",
        })
        self.assertRedirects(r, reverse("flota:referencia") + "?desde=2026-09&hasta=2026-09")
        p = self.client.get(reverse("flota:referencia"), {"desde": "2026-09", "hasta": "2026-09"})
        self.assertContains(p, "Por mes y hospital")
        self.assertContains(p, "NUEVA EPS")
        x = self.client.get(reverse("flota:referencia"), {"desde": "2026-09", "hasta": "2026-09", "formato": "xlsx"})
        self.assertEqual(load_workbook(io.BytesIO(x.content)).sheetnames,
                         ["Por mes y hospital", "Por EPS", "Por destino", "Por hospital destino", "Por especialidad",
                          "Por grupo de diagnóstico", "Diagnósticos frecuentes", "Especialidad x destino", "Remisiones",
                          "Facturado sin remisión"])
        self.assertContains(p, "Por especialidad a la que se remite")
        self.assertContains(p, "Por hospital destino")
        self.assertContains(self.client.get(reverse("flota:cargas")), "Cargar referencia y contrarreferencia del mes")


# ---------------------------------------------------------------------------
# JSON de intercambio desde la aplicación de RIPS y carga de cualquier archivo
# ---------------------------------------------------------------------------


def json_intercambio(**kw):
    t = {
        "numero_factura": "FR100", "fecha_servicio": "2026-09-20", "codigo_cups": "601T02", "descripcion": "TRASLADO SECUNDARIO",
        "cantidad": 101, "valor_unitario": 17000, "valor_facturado": 1717000, "sede_codigo": "tame", "tipo_documento": "CC",
        "numero_documento": "1000001", "placa": "OEU846", "municipio_destino": "SARAVENA", "km": 202, "categoria": "TRASLADO",
    }
    t.update(kw)
    return json.dumps({"formato": "costeo-abc-traslados", "version": "1.0", "origen": "app-rips", "traslados": [t]}).encode()


class IntercambioRipsTests(BaseDatos):
    def test_lector(self):
        r = leer_rips_archivos([("traslados.json", json_intercambio())], "sal", CATALOGO)
        x = r["registros"][0]
        self.assertEqual((x["placa"], x["municipio_destino"], x["sede_codigo"], x["km_reportado"]), ("OEU846", "SARAVENA", "tame", Decimal("202")))
        self.assertNotIn("1000001", x["documento_hash"])
        # también una lista simple de traslados
        lista = json.dumps([json.loads(json_intercambio())["traslados"][0]]).encode()
        self.assertEqual(len(leer_rips_archivos([("t.json", lista)], "sal", CATALOGO)["registros"]), 1)

    def test_crea_y_asigna_placa_ruta_y_km(self):
        lote = importar.importar_rips([("traslados.json", json_intercambio())], nombre="traslados.json")
        t = Traslado.objects.get()
        self.assertEqual((t.sede, t.ambulancia.placa, t.ruta.destino, t.km_recorridos), (self.tame, "OEU846", "SARAVENA", Decimal("202")))
        self.assertEqual((lote.nuevos, lote.detalle["placa_o_ruta_asignada"]), (1, 1))
        # reenviar no duplica
        lote2 = importar.importar_rips([("traslados.json", json_intercambio())], nombre="traslados.json")
        self.assertEqual((lote2.nuevos, Traslado.objects.count()), (0, 1))

    def test_completa_la_facturacion_his(self):
        importar.importar_facturacion(xlsx_his([fila_his("HOSPITAL SAN ANTONIO", "601T02", 101, 17000, 77, "FR100")]), nombre="f.xlsx")
        importar.importar_rips([("t.json", json_intercambio(placa="", municipio_destino=""))], nombre="t.json")
        his = Traslado.objects.get()
        self.assertTrue(his.conciliado_rips)
        self.assertIsNone(his.ambulancia)
        # la aplicación de RIPS reenvía el traslado ya con placa y destino: se completan sin duplicar
        importar.importar_rips([("t.json", json_intercambio())], nombre="t.json")
        his.refresh_from_db()
        self.assertEqual((Traslado.objects.count(), his.ambulancia.placa, his.ruta.destino), (1, "OEU846", "SARAVENA"))

    def test_api(self):
        from flota.api import crear_clave

        _, clave = crear_clave("rips", escritura=True)
        r = self.client.post(reverse("api:importar_rips"), json_intercambio(), content_type="application/json", HTTP_X_API_KEY=clave)
        self.assertEqual(r.json()["nuevos"], 1)


class CargaUniversalTests(BaseDatos):
    def _consumos_csv(self):
        return "placa;fecha;tipo;descripcion;cantidad;unidad;valor\nOEU846;2026-09-03;COMBUSTIBLE;Tanqueo;10;gal;236500\n".encode()

    def test_detecta_cada_tipo(self):
        from flota.servicios.carga_universal import (
            CECO, CONSUMOS, COSTOS_MENSUALES, FACTURACION, REFERENCIA, RIPS, TARIFAS, detectar,
        )

        tarifas = Workbook()
        tarifas.active.title = "TRASLADOS Anexo 3"
        tarifas.active.append(["ORIGEN", "DESTINO", "Km", 2026])
        b_tarifas = io.BytesIO()
        tarifas.save(b_tarifas)
        ceco = Workbook()
        ceco.active.append(["", "", "VR. PESOS MES"])
        b_ceco = io.BytesIO()
        ceco.save(b_ceco)
        casos = [
            ("rips.zip", zip_rips(), "ZIP"), ("traslados.json", json_intercambio(), RIPS),
            ("factura.json", json.dumps({"numFactura": "F1", "usuarios": []}).encode(), RIPS),
            ("AT000001.txt", AT.encode("latin-1"), RIPS),
            ("fact.xlsx", xlsx_his([fila_his("HOSPITAL SAN ANTONIO", "601T02", 101, 17000, 1)]).getvalue(), FACTURACION),
            ("costos.xlsx", libro_costos_mensuales().getvalue(), COSTOS_MENSUALES),
            ("ref.xlsx", libro_referencia_v2([fila_ref()]).getvalue(), REFERENCIA),
            ("consumos.csv", self._consumos_csv(), CONSUMOS), ("tarifas.xlsx", b_tarifas.getvalue(), TARIFAS),
            ("ceco.xlsx", b_ceco.getvalue(), CECO), ("sin_extension", libro_costos_mensuales().getvalue(), COSTOS_MENSUALES),
        ]
        for nombre, contenido, esperado in casos:
            self.assertEqual(detectar(nombre, contenido)[0], esperado, nombre)
        for nombre, contenido in [("FHSA1.xml", b"<Invoice/>"), ("acta.pdf", b"%PDF-1.4"), ("x.json", b'{"a": 1}'),
                                  ("raro.bin", b"\x00\x01\x02")]:
            tipo, motivo = detectar(nombre, contenido)
            self.assertIsNone(tipo, nombre)
            self.assertTrue(motivo, nombre)
        self.assertEqual(detectar("viejo.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100)[0], "XLS")

    def test_zip_mezclado_y_pantalla(self):
        from flota.models import Remision

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("septiembre/rips_tame.zip", zip_rips())
            z.writestr("septiembre/traslados_app_rips.json", json_intercambio(numero_factura="FR200", numero_documento="5"))
            z.writestr("septiembre/RYC-FO-015_TAME.xlsx", libro_referencia_v2([fila_ref()]).getvalue())
            z.writestr("septiembre/consumos.csv", self._consumos_csv())
            z.writestr("septiembre/FHSA1.xml", "<Invoice/>")
        self.client.force_login(User.objects.create_superuser("uni", "", "Clave-Prueba-1"))
        r = self.client.post(reverse("flota:cargar_universal"), {
            "archivos": [SimpleUploadedFile("todo_septiembre.zip", buf.getvalue()),
                         SimpleUploadedFile("acta.pdf", b"%PDF-1.4 ...")],
        })
        self.assertEqual(r.status_code, 200)
        tipos = {x.tipo for x in r.context["resultados"]}
        self.assertEqual(tipos, {"RIPS", "REFERENCIA", "CONSUMOS", None})
        errores = [x for x in r.context["resultados"] if x.error]
        self.assertEqual([x.archivo for x in errores], ["acta.pdf"])
        self.assertTrue(Traslado.objects.filter(numero_factura="FR200").exists())
        self.assertEqual(Remision.objects.count(), 1)
        self.assertEqual(Consumo.objects.filter(ambulancia__placa="OEU846").count(), 1)
        self.assertContains(r, "Resultado de la carga")
        self.assertContains(self.client.get(reverse("flota:cargas")), "Cargar cualquier archivo")

    def test_api_archivos(self):
        from flota.api import crear_clave

        _, clave = crear_clave("rips", escritura=True)
        r = self.client.post(reverse("api:importar_archivos"), {"archivo": [SimpleUploadedFile("t.json", json_intercambio())]},
                             HTTP_X_API_KEY=clave)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["resultados"][0]["tipo"], "RIPS")
        r2 = self.client.post(reverse("api:importar_archivos"), {"archivo": [SimpleUploadedFile("a.pdf", b"%PDF-1.4")]},
                              HTTP_X_API_KEY=clave)
        self.assertEqual(r2.status_code, 422)

    def test_formato_referencia_sin_pillow(self):
        from unittest import mock

        from flota.servicios.referencia import formato_vacio

        with mock.patch("openpyxl.drawing.image.PILImage", False):
            wb = load_workbook(io.BytesIO(formato_vacio()))
        self.assertEqual(wb.sheetnames[0], "REGISTRO")


class ReferenciaComoSeDiligenciaTests(BaseDatos):
    """Formato 001 tal como lo diligencia referencia: una hoja por mes, fecha y hora separadas,
    horas «14+30», tipo de documento dentro de la cédula, edad en texto y nombres con errores."""

    ENC = ["FECHA DE REPORTE DE REMISION", "HORA DE REPORTE DE REMISION ", "EPS", "IPS QUE REPORTA ", "NOMBRE DEL PACIENTE ",
           "CEDULA", "EDAD", "ESPECIALIDAD ", "DIAGNOSTICO", "TIPO TRASLADO (basica o medicalizada)",
           "HORA DE LLAMADA AL EQUIPO DE REFERENCIA", "HORA DE LLEGADA AL EQUIPO DE REFERENCIA", "No DE PLACA DE LA AMBULANCIA",
           "DESTINO ", "FECHA  DE ACEPTACION ", "HORA DE ACEPTACION ", "FECHA DE SALIDA DE REMISION", " HORA DE SALIDA DE REMISION",
           "FIRMA Y NOMBRE DEL MEDICO", "FIRMA Y NOMBRE DEL AUX DE ENFERMERIA", "OBSERVACIONES ", "FIRMA DE JEFE RESPONSABLE DEL TURNO"]

    def _libro(self, hojas):
        wb = Workbook()
        wb.remove(wb.active)
        for titulo, filas in hojas.items():
            ws = wb.create_sheet(titulo)
            ws["A5"] = "PACIENTES REMITIDOS"
            for j, t in enumerate(self.ENC, start=1):
                ws.cell(6, j, t)
            for i, f in enumerate(filas, start=7):
                for j, v in enumerate(f, start=1):
                    ws.cell(i, j, v)
            ws.cell(5000, 3, "x")  # celda suelta muy abajo
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return buf

    def test_variantes_reales(self):
        from django.utils import timezone

        from flota.importacion.referencia import documento_flexible, edad_flexible, fecha_flexible, hora_flexible, normalizar_eps
        from flota.models import Remision
        from flota.servicios.referencia import importar_referencia

        self.assertEqual(hora_flexible("14+30"), dt.time(14, 30))
        self.assertEqual(hora_flexible("9+05"), dt.time(9, 5))
        self.assertEqual(hora_flexible("2:30 PM"), dt.time(14, 30))
        self.assertEqual(hora_flexible("10:15 a.m."), dt.time(10, 15))
        self.assertEqual(hora_flexible("14.30"), dt.time(14, 30))
        self.assertEqual(hora_flexible("1430"), dt.time(14, 30))
        self.assertIsNone(hora_flexible("PEDRO PEREZ"))
        self.assertEqual(fecha_flexible("05//10/2026"), dt.date(2026, 10, 5))
        self.assertEqual(fecha_flexible("05/10/20266"), dt.date(2026, 10, 5))
        self.assertEqual(fecha_flexible("5/102026"), dt.date(2026, 10, 5))
        self.assertIsNone(fecha_flexible("#REF!"))
        self.assertEqual(documento_flexible("TI:1.234.567"), ("TI", "1234567"))
        self.assertEqual(documento_flexible("CC 98765"), ("CC", "98765"))
        self.assertEqual(documento_flexible(1234.0), ("", "1234"))
        self.assertEqual(edad_flexible("10 AÑOS"), (10, "AÑOS"))
        self.assertEqual(edad_flexible("8MESES"), (8, "MESES"))
        self.assertEqual(edad_flexible("3 DIAS DE VIDA"), (3, "DÍAS"))
        self.assertEqual(normalizar_eps("N/ EPS"), "NUEVA EPS")
        self.assertEqual(normalizar_eps("FIDUPREVIORA"), "FOMAG (FIDUPREVISORA)")

        octubre = [
            [dt.datetime(2026, 10, 5), "14+30", "N/EPS", "HOSPIAL SAN FRANCISCO DE FORTUL", "X", "TI:1234567", "10 AÑOS", "PEDIATRIA",
             "DX", "MEDICALZADA", "14+40", "15+00", "OKX 364", "HOSPITAL DEL SARARE", dt.datetime(2026, 10, 5), "15+10",
             dt.datetime(2026, 10, 5), "16+00", "MED", "AUX", "", "JEFE"],
            [dt.datetime(2025, 10, 6), dt.time(8, 0), "SANITAS", "HSJD", "Y", 99887766, 45, "MEDICINA INTERNA", "DX", "BASICO",
             dt.time(8, 5), dt.time(8, 30), "OYX-013", "H.S.V.A.", dt.datetime(2026, 10, 6), dt.time(7, 30),
             dt.datetime(2026, 10, 6), dt.time(9, 0), "MED", "AUX", "", "JEFE"],
        ]
        lote = importar_referencia(self._libro({"OCTUBRE": octubre, "NOVIEMBRE": []}), nombre="anual.xlsx")
        self.assertEqual((lote.nuevos, lote.detalle["version_formato"], lote.detalle["meses"]), (2, "001", ["2026-10"]))
        fortul = Remision.objects.get(sede__codigo="fortul")
        self.assertEqual((fortul.eps, fortul.tipo_traslado, fortul.ambulancia.placa, fortul.ruta.destino, fortul.tipo_documento),
                         ("NUEVA EPS", "TAM", "OKZ364", "SARAVENA", "TI"))
        self.assertEqual((fortul.edad, fortul.espera_h, fortul.respuesta_min), (10, 40 / 60, 20.0))
        self.assertEqual(timezone.localtime(fortul.fecha_salida).time(), dt.time(16, 0))
        rondon = Remision.objects.get(sede__codigo="pto-rondon")
        self.assertEqual((rondon.ruta.destino, rondon.mes, rondon.tipo_documento), ("ARAUCA", dt.date(2026, 10, 1), "CC"))
        self.assertIn("año 2025 corregido a 2026", rondon.alertas)
        self.assertIn("hora de aceptacion anterior a la de reporte", rondon.alertas)

    def test_cruce_sin_tipo_de_documento(self):
        """La cédula sin tipo se cruza con la facturación aunque allá esté como TI."""
        from django.conf import settings

        from flota.importacion.facturacion_his import hash_documento
        from flota.models import Remision
        from flota.servicios.referencia import importar_referencia

        his = Traslado.objects.create(
            llave_externa="HIS|X", origen_registro=Traslado.HIS, sede=Sede.objects.get(codigo="pto-rondon"),
            fecha_servicio=dt.date(2026, 10, 6), codigo_cups="601T02", cantidad=270, valor_facturado=4590000,
            numero_factura="FHJD1", documento_hash=hash_documento("TI", "55555", settings.SAL_DOCUMENTO),
        )
        fila = [dt.datetime(2026, 10, 6), dt.time(8, 0), "SANITAS", "HSJD", "Y", 55555, 30, "PEDIATRIA", "DX", "BASICO",
                None, None, "OLM-779", "HOSPITAL SAN VICENTE", dt.datetime(2026, 10, 6), dt.time(9, 0),
                dt.datetime(2026, 10, 6), dt.time(10, 0), "", "", "", ""]
        importar_referencia(self._libro({"OCTUBRE": [fila]}), nombre="r.xlsx")
        rem = Remision.objects.get()
        his.refresh_from_db()
        self.assertEqual((rem.traslado, rem.tipo_documento, his.ambulancia.placa, his.ruta.destino), (his, "TI", "OLM779", "ARAUCA"))


class EspecialidadDestinoDiagnosticoTests(BaseDatos):
    def test_normalizadores(self):
        from flota.importacion.referencia import extraer_cie10, grupo_diagnostico, ips_destino_canonica, normalizar_especialidad

        for escrito, esperado in [("PEDIETRIA", "PEDIATRÍA"), ("GINECOLOGI Y OBSTETRICIA", "GINECOOBSTETRICIA"),
                                  ("ORTOPRDIA", "ORTOPEDIA Y TRAUMATOLOGÍA"), ("MEDICINA INTERNA +CIRUGIA", "MEDICINA INTERNA"),
                                  ("CIRUGIA GENARAL", "CIRUGÍA GENERAL"), ("NEUROLOGIA PEDIATRICA", "NEUROLOGÍA"),
                                  ("PSQUIATRIA", "PSIQUIATRÍA"), ("70 AÑOS", "NO RECONOCIDA")]:
            self.assertEqual(normalizar_especialidad(escrito), esperado, escrito)
        self.assertEqual(ips_destino_canonica("HOSPITAL SARERE"), "HOSPITAL DEL SARARE (SARAVENA)")
        self.assertEqual(ips_destino_canonica("H.S.V.A."), "HOSPITAL SAN VICENTE DE ARAUCA (ARAUCA)")
        self.assertEqual(ips_destino_canonica("SARAVENA", "SARAVENA"), "HOSPITAL DEL SARARE (SARAVENA)")  # único hospital
        self.assertEqual(ips_destino_canonica("ARAUCA", "ARAUCA"), "HOSPITAL SAN VICENTE DE ARAUCA (ARAUCA)")
        self.assertEqual(ips_destino_canonica("CERRO ALTO/FORTUL", "FORTUL"), "IPS NO ESPECIFICADA (FORTUL)")
        self.assertEqual(ips_destino_canonica("CLINICA SAMEAR"), "CLINICA SAMEAR")
        self.assertEqual(extraer_cie10("K359 APENDICITIS AGUDA"), "K359")
        self.assertEqual(extraer_cie10("FRACTURA DE RADIO"), "")
        for texto, grupo in [("FRACTURA DE LA EPIFISIS INFERIOR DEL RADIO", "Trauma, fracturas y heridas"),
                             ("FALSO TRABAJO DE PARTO", "Obstétrico y ginecológico"), ("IVU", "Urinario y renal"),
                             ("DOLOR ABDOMINAL", "Abdomen agudo y digestivo"), ("NEUMONIA", "Respiratorio"),
                             ("INFARTO AGUDO DEL MIOCARDIO", "Cardiovascular"), ("APH", "Atención prehospitalaria (APH, sin diagnóstico)"),
                             ("ALGO RARO", "Otros y sin clasificar")]:
            self.assertEqual(grupo_diagnostico("", texto), grupo, texto)
        self.assertEqual(grupo_diagnostico("O800", "TEXTO"), "Obstétrico y ginecológico")

    def test_tablero(self):
        from flota.servicios.referencia import importar_referencia, tablero_referencia

        filas = [fila_ref(documento=str(i), especialidad=e, ips_destino=ips, municipio_destino=m, diagnostico=dx, cie10=cie,
                          fecha_reporte=dt.datetime(2026, 9, 10 + i, 8, 0))
                 for i, (e, ips, m, dx, cie) in enumerate([
                     ("PEDIATRÍA", "HOSPITAL DEL SARARE (SARAVENA)", "SARAVENA", "NEUMONIA", None),
                     ("PEDIATRÍA", "HOSPITAL DEL SARARE (SARAVENA)", "SARAVENA", "FRACTURA DE RADIO", None),
                     ("MEDICINA INTERNA", "HOSPITAL SAN VICENTE DE ARAUCA (ARAUCA)", "ARAUCA", "J189 NEUMONIA", None),
                 ])]
        importar_referencia(libro_referencia_v2(filas), nombre="r.xlsx")
        t = tablero_referencia(SEP, SEP)
        self.assertEqual([(d["especialidad"], d["total"]) for d in t["por_especialidad"]], [("PEDIATRÍA", 2), ("MEDICINA INTERNA", 1)])
        self.assertEqual(t["por_ips"][0]["ips"], "HOSPITAL DEL SARARE (SARAVENA)")
        self.assertEqual({d["grupo"]: d["total"] for d in t["por_grupo_dx"]}, {"Respiratorio": 2, "Trauma, fracturas y heridas": 1})
        self.assertIn({"diagnostico": "J189", "cie10": True}, [{k: d[k] for k in ("diagnostico", "cie10")} for d in t["top_diagnosticos"]])
        self.assertEqual(t["cruce"]["filas"][0]["valores"][0], 2)


class AcompanamientoMedicoTests(BaseDatos):
    def test_reporte_inicial_y_parametros(self):
        from flota.models import Parametro, RemisionesAcompanamiento

        self.assertEqual(RemisionesAcompanamiento.objects.count(), 28)  # 7 sedes × jul–oct
        pampuri_sep = RemisionesAcompanamiento.objects.get(sede__codigo="la-esmeralda", mes=dt.date(2026, 9, 1))
        self.assertIsNone(pampuri_sep.total)  # celda vacía del reporte: sin dato, no cero
        cravo = RemisionesAcompanamiento.objects.filter(sede__codigo="cravo-norte")
        self.assertEqual((sum(r.con_medico for r in cravo), sum(r.total for r in cravo)), (16, 63))
        self.assertEqual(Parametro.objects.get(clave="pct_con_medico_cravo-norte").valor, Decimal("0.2540"))
        self.assertEqual(Parametro.objects.get(clave="pct_con_medico_la-esmeralda").valor, Decimal("0.2500"))  # 33 de 132
        self.assertEqual(Parametro.objects.get(clave="pct_con_medico_ese").valor, Decimal("0.3000"))  # 606 de 2.020
        # Recargar los datos iniciales no cambia meses ya registrados (ni ediciones del usuario)
        r = RemisionesAcompanamiento.objects.get(sede__codigo="tame", mes=dt.date(2026, 7, 1))
        r.con_medico = 60
        r.save()
        cargar()
        r.refresh_from_db()
        self.assertEqual(r.con_medico, 60)

    def test_tripulacion_ponderada_en_el_costo_del_recorrido(self):
        from flota.servicios.comunes import parametros
        from flota.servicios.costeo import tasas_sede, tasas_vigentes

        pars = parametros()
        t = tasas_vigentes(pars)
        cravo = tasas_sede(t, pars, "cravo-norte")
        sin = 2754000 / 191 + 3500000 / 191
        self.assertAlmostEqual(cravo.tripulacion_hora, 0.254 * t.tripulacion_hora + 0.746 * sin, places=2)
        self.assertAlmostEqual(tasas_sede(t, pars, "panama").tripulacion_hora, 0.3 * t.tripulacion_hora + 0.7 * sin, places=2)

    def test_admin_recalcula_y_pantallas(self):
        from flota.models import Parametro

        self.client.force_login(User.objects.create_superuser("acm", "", "Clave-Prueba-1"))
        p = self.client.get(reverse("flota:parametros"))
        self.assertContains(p, "Traslados con médico por sede")
        self.assertContains(p, "sin dato")
        from flota.models import RemisionesAcompanamiento

        obj = RemisionesAcompanamiento.objects.get(sede__codigo="cravo-norte", mes=dt.date(2026, 10, 1))
        r = self.client.post(reverse("admin:flota_remisionesacompanamiento_change", args=[obj.pk]), {
            "sede": obj.sede_id, "mes": "2026-10-01", "con_medico": 13, "basico": 0, "fuente": "x", "observacion": "",
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Parametro.objects.get(clave="pct_con_medico_cravo-norte").valor, Decimal(str(round(27 / 63, 4))))
        ref = self.client.get(reverse("flota:referencia"), {"desde": "2026-07", "hasta": "2026-10"})
        self.assertContains(ref, "Reporte de referencia: remisiones con médico y básicas")


def xlsx_consolidado(meses=("Julio", "Agosto")) -> bytes:
    """Consolidado de referencia de prueba con la estructura del informe trimestral real."""
    wb = Workbook()
    comp = wb.active
    comp.title = "Cpmparativo"
    comp["B1"], comp["E1"] = meses[0], meses[1]
    for col, f in zip("BCDEFG", ["Formato RYC-FO-015", "Sistemas INF", "360"] * 2):
        comp[f"{col}2"] = f
    comp.append([])
    comp.append(["Jordan", 10, 9, 10, 8, 8, 8])

    esp = wb.create_sheet("ESPECIALIDAD")
    esp.append(["N° Remisiones según especialidad", None, *meses, "TOTAL Trimestre", "Noviembre"])
    esp.append([])
    esp.append(["SEDE", "ESPECIALIDAD", "N°", "N°", "N°", "N°"])
    esp.append(["JORDAN", "GINECOLOGIA", 3, 2, 5, 0])
    esp.append([None, "GINECO OBSTETICIA", 1, 0, 1, 0])   # se suma con GINECOLOGIA
    esp.append([None, "Medicina interna", 6, 6, 12, 0])
    esp.append([None, "TOTAL", 10, 9, 19, 0])             # julio cuadra; agosto dice 9 y suman 8
    esp.append([None, "APH", 0, 0, 0, 5])                 # fuera del bloque: se informa
    esp.append(["CRAVO N", "Pediatria", 2, 3, 5, 0])
    esp.append([None, "TOTAL", 2, 3, 5, 0])

    aco = wb.create_sheet("Tipo acompañante ")
    aco.append([None, "N° REMISIONES SEGÚN ACOMPAÑAMIENTO", None, *meses, "Octubre"])
    aco.append([None, "SEDE", "ACOMPAÑANTE"])
    aco.append([None, "JORDAN", "Medico", 4, 3])
    aco.append([None, None, "Basico", 6, 5])
    aco.append([None, None, "Total", 10, 8])
    aco.append([])
    aco.append([None, "Sede", "Sede", *meses])             # segunda tabla: no se lee
    aco.append([None, "Jordan", "Medico", 99, 99])

    pla = wb.create_sheet("PLACAS")
    pla.append(["N° Remisiones por vehiculo", None, *meses, "Septiembre"])
    pla.append(["SEDE", "PLACAS VEHICULO", "NUMERO", "NUMERO", "NUMERO"])
    pla.append(["JORDAN", "OKZ 367", 9, 8, 0])
    pla.append([None, "apoyos", 1, 0, 0])
    pla.append([None, "TOTAL", 10, 8, 0])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class ConsolidadoReferenciaTests(BaseDatos):
    def test_lectura_normaliza_y_valida(self):
        from flota.importacion.referencia_consolidado import leer_consolidado

        d = leer_consolidado(io.BytesIO(xlsx_consolidado()), "c.xlsx", 2026)
        reg = {(r["sede_texto"], r["mes"].month, r["dimension"], r["categoria"]): r["cantidad"] for r in d["registros"]}
        self.assertEqual(reg[("JORDAN", 7, "ESPECIALIDAD", "GINECOOBSTETRICIA")], 4)
        self.assertEqual(reg[("JORDAN", 7, "ACOMPANAMIENTO", "CON MÉDICO")], 4)  # no el 99 de la segunda tabla
        self.assertEqual(reg[("JORDAN", 8, "PLACA", "OKZ367")], 8)
        self.assertEqual(reg[("JORDAN", 7, "PLACA", "OTRA / APOYO")], 1)
        self.assertEqual(reg[("Jordan", 7, "FUENTE", "SISTEMAS DE INFORMACIÓN")], 9)
        self.assertNotIn(("JORDAN", 11, "ESPECIALIDAD", "APH"), reg)  # fila fuera del bloque y mes sin reportar
        self.assertFalse(any(k[1] == 9 for k in reg))  # septiembre de PLACAS todo en cero: no reportado
        textos = " ".join(h["descripcion"] for h in d["hallazgos"])
        self.assertIn("después del TOTAL", textos)
        self.assertIn("la fila TOTAL dice 9 y la suma de las categorías da 8", textos)

    def test_carga_actualiza_acompanamiento_y_es_idempotente(self):
        from flota.models import Parametro, RemisionesAcompanamiento, RemisionesConsolidado
        from flota.servicios.referencia_consolidado import importar_consolidado, tablero_consolidado

        antes = Parametro.objects.get(clave="pct_con_medico_pto-jordan").valor
        lote = importar_consolidado(io.BytesIO(xlsx_consolidado()), None, "consolidado_2026.xlsx")
        jul = RemisionesAcompanamiento.objects.get(sede__codigo="pto-jordan", mes=dt.date(2026, 7, 1))
        self.assertEqual((jul.con_medico, jul.basico), (4, 6))
        self.assertNotEqual(Parametro.objects.get(clave="pct_con_medico_pto-jordan").valor, antes)
        self.assertIn("pto-jordan|2026-07", lote.detalle["acompanamiento_actualizado"])
        okz = RemisionesConsolidado.objects.get(sede__codigo="pto-jordan", mes=dt.date(2026, 8, 1), dimension="PLACA", categoria="OKZ367")
        self.assertEqual(okz.ambulancia.placa, "OKZ367")
        n = RemisionesConsolidado.objects.filter(lote=lote).count()
        lote2 = importar_consolidado(io.BytesIO(xlsx_consolidado()), None, "consolidado_2026.xlsx")
        self.assertEqual((lote2.nuevos, lote2.actualizados), (0, 0))
        self.assertEqual(RemisionesConsolidado.objects.filter(mes__gte=dt.date(2026, 7, 1), mes__lte=dt.date(2026, 8, 1),
                                                          sede__codigo__in=["pto-jordan", "cravo-norte"]).exclude(lote=None).count(), n)
        t = tablero_consolidado(dt.date(2026, 7, 1), dt.date(2026, 8, 1), "pto-jordan")
        jul = next(c for c in t["coherencia"] if c["mes"] == dt.date(2026, 7, 1))
        self.assertEqual(jul["dims"][0], 10)  # especialidad
        self.assertEqual(jul["fuentes"], [10, 9, 10])
        self.assertTrue(t["uso"])

    def test_datos_iniciales_y_pantallas(self):
        from flota.models import RemisionesConsolidado
        from flota.servicios.carga_universal import REF_CONSOLIDADO, detectar

        # el consolidado real de julio a octubre de 2026 viene con la instalación
        self.assertGreater(RemisionesConsolidado.objects.count(), 800)
        cravo = sum(RemisionesConsolidado.objects.filter(sede__codigo="cravo-norte", dimension="PLACA").values_list("cantidad", flat=True))
        self.assertEqual(cravo, 63)
        self.assertEqual(detectar("x.xlsx", xlsx_consolidado())[0], REF_CONSOLIDADO)
        u = User.objects.create_superuser("adm_cons", "a@b.co", "x")
        self.client.force_login(u)
        r = self.client.get(reverse("flota:referencia_consolidado") + "?desde=2026-07&hasta=2026-10")
        self.assertContains(r, "Uso de las ambulancias")
        r = self.client.get(reverse("flota:referencia_consolidado") + "?desde=2026-07&hasta=2026-10&formato=xlsx")
        self.assertIn("Coherencia", load_workbook(io.BytesIO(r.content)).sheetnames)
        r = self.client.post(reverse("flota:cargar_referencia_consolidado"),
                             {"archivo": SimpleUploadedFile("c.xlsx", xlsx_consolidado()), "anio": 2026})
        self.assertEqual(r.status_code, 302)


class MesParcialRecorridosTests(BaseDatos):
    """El mes en curso con pocas líneas no se toma por defecto en recorridos por sede."""

    def _lineas(self, fecha, n):
        sede = Sede.objects.get(codigo="tame")
        for i in range(n):
            Traslado.objects.create(
                llave_externa=f"T|{fecha}|{i}", origen_registro=Traslado.HIS, sede=sede, fecha_servicio=fecha,
                codigo_cups="601T01", cantidad=1, valor_facturado=Decimal("100000"), numero_factura=f"F{fecha:%m}{i}",
            )

    def test_hasta_por_defecto_es_el_ultimo_mes_completo_y_avisa_el_parcial(self):
        from flota.views_cargas import _mes_ref, _meses_parciales

        self._lineas(dt.date(2026, 10, 5), 20)
        self._lineas(dt.date(2026, 11, 5), 20)
        self._lineas(dt.date(2026, 12, 2), 2)
        self.assertEqual(_mes_ref(), dt.date(2026, 11, 1))
        self.assertEqual([p["mes"] for p in _meses_parciales(dt.date(2026, 1, 1), dt.date(2026, 12, 1))], [dt.date(2026, 12, 1)])
        u = User.objects.create_superuser("admin_parcial", "a@a.co", "x")
        self.client.force_login(u)
        r = self.client.get(reverse("flota:recorridos_sede"))
        self.assertEqual(r.context["hasta"], dt.date(2026, 11, 1))
        r = self.client.get(reverse("flota:recorridos_sede"), {"desde": "2026-01", "hasta": "2026-12"})
        self.assertContains(r, "facturación parcial")


def xlsx_formulario_combustible():
    """Exportación del formulario de Google de combustible de «otros equipos» (forma real)."""
    wb = Workbook()
    ws = wb.active
    ws.append(["Marca temporal", "Fecha del registro", "HOSPITALES Y CENTROS DE SALUD\n", "ESTACION DE SERVICIO COMBUSTIBLE",
               "EQUIPO O MAQUINA", "CANTIDAD DE GALONES", "COMPROBANTE DE PAGO O FACTURA", "VALOR TOTAL"])
    ws.append([dt.datetime(2026, 10, 7, 10, 14), dt.datetime(2026, 10, 7), "SAN JUAN DE DIOS PTO RONDON", "ESTACION LA RESERVA",
               "PLANTA ELECTRICA GASOLINA ESTATICA", 60, "https://drive/1", 756000])
    ws.append([dt.datetime(2026, 10, 7, 10, 15), dt.datetime(2026, 10, 7), "SAN JUAN DE DIOS PTO RONDON", "ESTACION LA RESERVA",
               "PLANTA ELECTRICA DESEL", 20, "https://drive/2", 252000])
    ws.append([dt.datetime(2026, 11, 18, 10, 30), "8/11/0026", "SAN JUAN DE DIOS PTO RONDON", "ESTACION LA RESERVA",
               "PLANTA ELECTRICA DESEL", 20, "https://drive/3", 252000])
    ws.append([dt.datetime(2026, 11, 18, 10, 33), "10/11/0026", "SAN JUAN DE DIOS PTO RONDON", "ESTACION LA RESERVA",
               "PLANTA ELECTRICA GASOLINA ESTATICA", 8, "https://drive/4", 140400])
    ws.append([dt.datetime(2026, 11, 18, 10, 34), "29/10/0026", "SAN JUAN DE DIOS PTO RONDON", "ESTACION LA RESERVA",
               "GUADAÑA", 11, "https://drive/5", 193050])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class CombustibleTests(BaseDatos):
    def test_lee_formulario_google_y_corrige_fechas(self):
        from flota.importacion.combustible import ACPM, CORRIENTE, leer_combustible

        d = leer_combustible(io.BytesIO(xlsx_formulario_combustible()), "otros_combustible.xlsx")
        regs = d["registros"]
        self.assertEqual(len(regs), 5)
        self.assertEqual(regs[2]["fecha"], dt.date(2026, 11, 8))
        self.assertEqual(regs[4]["fecha"], dt.date(2026, 10, 29))
        self.assertEqual([r["tipo_equipo"] for r in regs][:2], ["PLANTA ELÉCTRICA", "PLANTA ELÉCTRICA"])
        self.assertEqual(regs[0]["combustible"], CORRIENTE)
        self.assertEqual(regs[1]["combustible"], ACPM)
        self.assertIsNone(regs[4]["combustible"])
        textos = " ".join(h["descripcion"] for h in d["hallazgos"])
        self.assertIn("0026", textos)
        self.assertIn("más de 15 días", textos)

    def test_importa_otros_equipos_fuera_de_la_flota_y_marca_precios(self):
        from flota.models import HallazgoCalidad, TanqueoCombustible
        from flota.servicios.carga_universal import COMBUSTIBLE, detectar
        from flota.servicios.combustible import importar_combustible, tablero_combustible

        contenido = xlsx_formulario_combustible()
        self.assertEqual(detectar("otros_combustible.xlsx", contenido)[0], COMBUSTIBLE)
        lote = importar_combustible(io.BytesIO(contenido), None, "otros_combustible.xlsx")
        self.assertEqual(TanqueoCombustible.objects.count(), 5)
        self.assertFalse(TanqueoCombustible.objects.exclude(ambulancia=None).exists())
        self.assertFalse(Consumo.objects.filter(documento_soporte__startswith="Registro combustible").exists())
        guadana = TanqueoCombustible.objects.get(tipo_equipo="GUADAÑA")
        self.assertEqual(guadana.combustible, "GASOLINA CORRIENTE")  # inferido
        desc = " ".join(HallazgoCalidad.objects.filter(lote=lote).values_list("descripcion", flat=True))
        self.assertIn("precio de ACPM", desc)  # planta «gasolina» pagada a precio de ACPM
        self.assertIn("la herramienta usa", desc)
        # recargar no duplica
        importar_combustible(io.BytesIO(contenido), None, "otros_combustible.xlsx")
        self.assertEqual(TanqueoCombustible.objects.count(), 5)
        d = tablero_combustible(dt.date(2026, 10, 1), dt.date(2026, 11, 1))
        self.assertAlmostEqual(d["total"]["valor"], 756000 + 252000 + 252000 + 140400 + 193050)
        self.assertEqual(d["pct_otros"], 100)

    def test_formato_ambulancias_pasan_al_costeo_y_reemplazan_el_informe(self):
        from flota.importacion.combustible import COL, FILA_ENC
        from flota.servicios.combustible import formato_xlsx, importar_combustible
        from flota.servicios.costeo import consumos_del_mes
        from flota.models import HallazgoCalidad

        contenido = formato_xlsx()
        wb = load_workbook(io.BytesIO(contenido))
        self.assertEqual(wb.sheetnames[:6], ["REGISTRO", "INSTRUCCIONES", "RESUMEN DEL MES", "RENDIMIENTO AMBULANCIAS",
                                             "PRECIOS DE REFERENCIA", "CONTROL DE CAMBIOS"])
        amb = Ambulancia.objects.filter(sede__codigo="tame").first()
        mes = dt.date(2026, 11, 1)
        Consumo.objects.create(ambulancia=amb, fecha=mes, tipo=Consumo.COMBUSTIBLE, cantidad=Decimal(50), unidad="gal",
                               valor=Decimal("1000000"), documento_soporte="Informe costos 2026-11")
        self.assertAlmostEqual(consumos_del_mes(mes, amb.placa)[amb.placa]["combustible"], 1000000)
        ws = wb["REGISTRO"]
        filas = [(dt.date(2026, 11, 3), amb.sede.nombre, "EDS TAME", "AMBULANCIA", amb.placa, "ACPM (DIÉSEL)", 20, 370000, 1000, "FE-1"),
                 (dt.date(2026, 11, 12), amb.sede.nombre, "EDS TAME", "AMBULANCIA", amb.placa, "ACPM (DIÉSEL)", 25, 462500, 1500, "FE-2"),
                 (dt.date(2026, 11, 5), amb.sede.nombre, "EDS TAME", "PLANTA ELÉCTRICA", "PLANTA URGENCIAS", "ACPM (DIÉSEL)", 60, 756000, None, "FE-3")]
        for i, f in enumerate(filas, start=FILA_ENC + 1):
            for clave, v in zip(("fecha", "sede", "estacion", "tipo_equipo", "equipo", "combustible", "galones", "valor", "odometro", "soporte"), f):
                ws.cell(i, COL[clave], v)
        # Excel guarda los resultados de las hojas de resumen: no deben leerse como tanqueos
        for c, v in enumerate((amb.placa, amb.sede.nombre, 2, 45, 832500, 1000, 1500, 20), start=1):
            wb["RENDIMIENTO AMBULANCIAS"].cell(10, c, v)
        buf = io.BytesIO()
        wb.save(buf)
        lote = importar_combustible(io.BytesIO(buf.getvalue()), None, "COMBUSTIBLE_TAME_2026-11.xlsx")
        self.assertEqual(lote.detalle["hojas"], ["REGISTRO"])
        self.assertFalse(HallazgoCalidad.objects.filter(lote=lote, descripcion__contains="omitida").exists())
        self.assertEqual(lote.detalle["ambulancias"], 2)
        self.assertEqual(lote.detalle["otros_equipos"], 1)
        # el combustible real del registro reemplaza al repartido del informe; la planta no entra
        self.assertAlmostEqual(consumos_del_mes(mes, amb.placa)[amb.placa]["combustible"], 370000 + 462500)
        self.assertEqual(Consumo.objects.filter(ambulancia=amb, documento_soporte__startswith="Registro combustible").count(), 2)

    def test_urea_en_litros_y_vehiculos_que_no_son_ambulancias(self):
        from flota.importacion.combustible import COL, FILA_ENC, UREA, tipo_combustible
        from flota.servicios.combustible import formato_xlsx, importar_combustible, tablero_combustible
        from flota.models import HallazgoCalidad, TanqueoCombustible

        self.assertEqual(tipo_combustible("UREA"), UREA)
        self.assertEqual(tipo_combustible("Acpm 100.001 Urea 30.024"), "ACPM (DIÉSEL)")
        amb = Ambulancia.objects.filter(sede__codigo="tame").first()
        wb = load_workbook(io.BytesIO(formato_xlsx()))
        ws = wb["REGISTRO"]
        filas = [(dt.date(2026, 11, 3), "ACPM (DIÉSEL)", amb.placa, "AMBULANCIA", 20, 223000, 1000),
                 (dt.date(2026, 11, 9), "ACPM (DIÉSEL)", amb.placa, "AMBULANCIA", 20, 223000, 1400),
                 (dt.date(2026, 11, 9), UREA, amb.placa, "AMBULANCIA", 14.5, 75400, None),  # litros
                 (dt.date(2026, 11, 4), "ACPM (DIÉSEL)", "OLM789", "AMBULANCIA", 15, 167250, 5000)]
        for i, f in enumerate(filas, start=FILA_ENC + 1):
            for clave, v in zip(("fecha", "combustible", "equipo", "tipo_equipo", "galones", "valor", "odometro"), f):
                ws.cell(i, COL[clave], v)
            ws.cell(i, COL["sede"], amb.sede.nombre)
            ws.cell(i, COL["soporte"], f"FE-{i}")
        buf = io.BytesIO()
        wb.save(buf)
        lote = importar_combustible(io.BytesIO(buf.getvalue()), None, "COMBUSTIBLE_TAME_2026-11.xlsx")
        self.assertEqual((lote.detalle["ambulancias"], lote.detalle["otros_equipos"], lote.detalle["urea"]), (2, 1, 1))
        self.assertIn("Urea (ARLA 32): 1 compras, 14.5 litros", lote.resumen)
        # placa del catálogo: unidad móvil odontológica, sin hallazgo de «placa que no está en la flota»
        self.assertEqual(TanqueoCombustible.objects.get(equipo="OLM789").tipo_equipo, "UNIDAD MÓVIL ODONTOLÓGICA")
        desc = " ".join(HallazgoCalidad.objects.filter(lote=lote).values_list("descripcion", flat=True))
        self.assertNotIn("no está en la flota", desc)
        self.assertIn("UREA (ARLA 32) – LITROS a $5,200 por litro", desc)  # frente a $8.400 de referencia
        self.assertNotIn("sin odómetro", desc)
        # la urea va a lubricantes (litros) y no cambia el combustible ni los km por galón
        urea = Consumo.objects.get(ambulancia=amb, tipo=Consumo.LUBRICANTE)
        self.assertEqual((urea.unidad, urea.valor, urea.odometro), ("L", Decimal("75400.00"), None))
        self.assertEqual(Consumo.objects.filter(ambulancia=amb, tipo=Consumo.COMBUSTIBLE).count(), 2)
        d = tablero_combustible(dt.date(2026, 11, 1), dt.date(2026, 11, 1))
        self.assertAlmostEqual(d["total"]["galones"], 55)
        self.assertAlmostEqual(d["urea"]["litros"], 14.5)
        e = next(e for e in d["equipos"] if e["equipo"] == amb.placa)
        self.assertAlmostEqual(e["rendimiento"], 400 / 20)
        # recargar no duplica la urea
        importar_combustible(io.BytesIO(buf.getvalue()), None, "COMBUSTIBLE_TAME_2026-11.xlsx")
        self.assertEqual(Consumo.objects.filter(ambulancia=amb, tipo=Consumo.LUBRICANTE).count(), 1)

    def test_odometros_mal_digitados_se_descartan(self):
        from flota.importacion.combustible import odometros_validos
        from flota.servicios.combustible import rendimiento

        # casos reales: dígito de más (2404219), lectura en cero o vieja (10, 84800), dígito de menos (1442)
        lect = [242081, 242294, 2404219, 242535, 242725]
        self.assertEqual(odometros_validos(lect), [0, 1, 3, 4])
        self.assertEqual(odometros_validos([287798, 10, 288169, 84800, None, 288541]), [0, 2, 5])
        self.assertEqual(odometros_validos([3761, 3923, 72244, 76485, 4265]), [0, 1, 4])
        self.assertEqual(odometros_validos([None, None]), [])
        d = dt.date(2026, 11, 1)
        km, ren, desc = rendimiento([(d, None, 10000, 20), (d + dt.timedelta(1), None, 100000, 10),
                                     (d + dt.timedelta(2), None, None, 10), (d + dt.timedelta(3), None, 10400, 10)])
        self.assertEqual((km, desc), (400, 1))
        self.assertAlmostEqual(ren, 400 / 30)  # galones tanqueados después de la primera lectura, con o sin odómetro

    def test_vistas(self):
        u = User.objects.create_superuser("admin_comb", "a@a.co", "x")
        self.client.force_login(u)
        from flota.servicios.combustible import importar_combustible

        importar_combustible(io.BytesIO(xlsx_formulario_combustible()), u, "otros_combustible.xlsx")
        for nombre, params in (("flota:combustible", {}), ("flota:combustible", {"formato": "xlsx"}),
                               ("flota:cargar_combustible", {}), ("flota:formato_combustible", {})):
            r = self.client.get(reverse(nombre), params)
            self.assertEqual(r.status_code, 200, nombre)
        r = self.client.get(reverse("flota:combustible"), {"desde": "2026-10", "hasta": "2026-11"})
        self.assertContains(r, "Planta Eléctrica")
