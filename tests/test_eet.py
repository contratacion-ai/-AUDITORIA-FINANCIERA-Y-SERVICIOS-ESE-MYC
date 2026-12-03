"""EET Nueva EPS: atenciones extramurales por CUPS y mes frente al modelo de la propuesta."""

from __future__ import annotations

import json
import time
import zipfile

import openpyxl
import pandas as pd
import pytest

from rips_auditoria import drive, eet

from .test_json_cargue import _fev_xml


def _json(numero, usuarios):
    return {"numDocumentoIdObligado": "900034131", "numFactura": numero, "tipoNota": None, "numNota": None,
            "usuarios": usuarios}


def _usuario(doc, tipo_usuario, servicios):
    return {"tipoDocumentoIdentificacion": "CC", "numDocumentoIdentificacion": doc, "tipoUsuario": tipo_usuario,
            "fechaNacimiento": "1980-01-01", "codZonaTerritorialResidencia": "01", "servicios": servicios}


def _consulta(cod, fecha, modalidad, valor=30000):
    return {"codPrestador": "817940020603", "fechaInicioAtencion": f"{fecha} 08:00", "codConsulta": cod,
            "modalidadGrupoServicioTecSal": modalidad, "vrServicio": valor}


def _factura(raiz, hospital, mes, numero, usuarios, eps=("NUEVA EMPRESA PROMOTORA DE SALUD S.A.", "900156264")):
    d = raiz / hospital / mes / "JSON" / numero
    d.mkdir(parents=True)
    (d / f"{numero}.json").write_text(json.dumps(_json(numero, usuarios)), encoding="utf-8")
    (d / f"{numero}.xml").write_bytes(_fev_xml(numero, eps[0], eps[1], 30000))


@pytest.fixture
def modelo_xlsx(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "FORTUL CONTRIBUTIVO "
    ws.append(["CODIGOCUP", "DESCRIPCIONCUP", "GRUPO", "RUTA", "EVENTOS", "VALOR UNITARIO", "TOTALES"])
    ws.append([890201, "CONSULTA DE PRIMERA VEZ POR MEDICINA GENERAL(5313)", "MEDICINA GENERAL", "MULTIRUTA", 24, 43513.3, "=F2*E2"])
    ws.append([890205, "CONSULTA DE PRIMERA VEZ POR ENFERMERIA(5318)", "APOYO TERAPEUTICO", "MULTIRUTA", 12, 37426.2, "=F3*E3"])
    ws.append(["TOTALES", None, None, None, None, None, "=SUM(G2:G3)"])
    ruta = tmp_path / "PROPUESTA_MUNICIPIO_DE_FORTUL_CONTRIBUTIVO_-_NUEVA_EPS.xlsx"
    wb.save(ruta)
    return ruta


def _docx(ruta, municipios):
    """Acta mínima: régimen, plazo y por municipio el nombre, la tabla ITEM/VALORES y la de CUPS."""
    def p(t):
        return f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>"

    def tabla(filas):
        return "<w:tbl>" + "".join("<w:tr>" + "".join(f"<w:tc>{p(c)}</w:tc>" for c in f) + "</w:tr>" for f in filas) + "</w:tbl>"

    cuerpo = p("Régimen:") + p("Subsidiado") + p("Plazo pactado para la duración del contrato en meses") + p("12 meses")
    for mun, pob, eq, total, filas in municipios:
        cuerpo += p(mun) + tabla([["ITEM", "VALORES"], ["Población", pob], ["TIPO DE POBLACIÓN", "Concentración alta"],
                                  ["NUMERO DE EQUIPOS BASICOS", eq], ["TOTAL DE LOS EAE", total]])
        cuerpo += tabla([["CodigoCUP", "DescripcionCUP", "Grupo", "Ruta", "eventos", "Valor Extramural"], *filas])
    xml = f'<?xml version="1.0"?><w:document xmlns:w="w"><w:body>{cuerpo}</w:body></w:document>'
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr("word/document.xml", xml)
    return ruta


def test_lee_el_acta_y_la_propuesta(tmp_path, modelo_xlsx):
    acta = _docx(tmp_path / "ACTA_EET.docx", [
        ("ARAUQUITA", "27.732", "4", "99.709.574", [["890201", "CONSULTA MEDICINA GENERAL", "MEDICINA GENERAL", "MULTIRUTA",
                                                     "529", "$ 16.851.750"]]),
        ("TAME", "25.134", "4", "96.023.343", [["890201", "CONSULTA MEDICINA GENERAL", "MEDICINA GENERAL", "MULTIRUTA",
                                                "500", "$ 15.000.000"]])])
    df, metas = eet.leer_modelo(acta)
    assert [(m["municipio"], m["poblacion"], m["equipos"], m["valor_eae"]) for m in metas] == [
        ("ARAUQUITA", 27732, 4, 99709574), ("TAME", 25134, 4, 96023343)]
    a = df.set_index(["municipio", "codigo"]).loc[("ARAUQUITA", "890201")]
    assert a["regimen"] == "SUBSIDIADO" and a["eventos"] == 529 and round(a["valor_unitario"]) == 31856
    df2, metas2 = eet.leer_modelo(modelo_xlsx)
    assert set(df2["codigo"]) == {"890201", "890205"} and metas2[0]["regimen"] == "CONTRIBUTIVO"
    assert metas2[0]["municipio"] == "FORTUL"
    with pytest.raises(ValueError):
        eet.leer_modelo(tmp_path / "x.pdf")


def test_frecuencias_extramurales_por_regimen_municipio_y_mes(tmp_path, modelo_xlsx):
    raiz = tmp_path / "Rips TXT y JSON 2026"
    s = "Hospital San Francisco"  # Fortul
    _factura(raiz, s, "01. Enero", "FHSF1", [
        _usuario("1", "01", {"consultas": [_consulta("890201", "2026-01-10", "04"), _consulta("890201", "2026-01-20", "04")]}),
        _usuario("2", "02", {"consultas": [_consulta("890205", "2026-01-11", "03")]}),
        _usuario("3", "04", {"consultas": [_consulta("890201", "2026-01-12", "04")]}),   # subsidiado
        _usuario("4", "01", {"consultas": [_consulta("890201", "2026-01-12", "01")]}),   # intramural: no cuenta
        _usuario("5", "01", {"consultas": [_consulta("906249", "2026-01-12", "04")]}),   # fuera de la propuesta
    ])
    _factura(raiz, s, "02. Febrero", "FHSF2", [
        _usuario("1", "01", {"consultas": [_consulta("890201", "2026-02-03", "02")]})])
    _factura(raiz, s, "02. Febrero", "FHSF3", [  # otra EPS: no cuenta
        _usuario("9", "04", {"consultas": [_consulta("890201", "2026-02-03", "04")]})], eps=("SANITAS EPS", "800251440"))
    drive.guardar_configuracion({"modo": "local", "carpeta_local": str(raiz)})
    eet.guardar_modelo(modelo_xlsx)
    calc = eet.calcular(drive.atenciones_drive())
    assert calc["meses"] == ["2026-01", "2026-02"]
    t = calc["tablas"]["CONTRIBUTIVO · FORTUL"].set_index("codigo")
    assert t.loc["890201", ["2026-01", "2026-02"]].tolist() == [2, 1] and t.loc["890201", "pacientes_unicos"] == 1
    assert t.loc["890205", "2026-01"] == 1 and t.loc["906249", "grupo"] == "FUERA DE LA PROPUESTA"
    # eventos mensuales: meta del período = 24 eventos × 2 meses = 48; ejecutado 3 -> 6,25 %
    assert t.loc["890201", "meta_periodo"] == 48 and t.loc["890201", "cumplimiento_pct"] == 6.25
    assert t.loc["890201", "eventos_proyectados_12m"] == 18
    assert round(t.loc["890201", "valor_ejecutado_tarifa"]) == round(3 * 43513.3)
    sub = calc["tablas"]["SUBSIDIADO · FORTUL"].set_index("codigo")
    assert sub.loc["890201", "total_ejecutado"] == 1  # sin modelo subsidiado cargado: igual se cuenta
    r = {x["clave"]: x for x in calc["resumen"]}
    assert r["CONTRIBUTIVO · FORTUL"]["pacientes_unicos"] == 3 and r["CONTRIBUTIVO · FORTUL"]["codigos_fuera_propuesta"] == 1
    ruta = eet.exportar(calc, tmp_path / "EET.xlsx")
    wb = openpyxl.load_workbook(ruta)
    assert {"Resumen EET", "CONTRIBUTIVO FORTUL", "SUBSIDIADO FORTUL", "Atenciones EET"} <= set(wb.sheetnames)
    ws = wb["CONTRIBUTIVO FORTUL"]
    enc = [c.value for c in ws[3]]
    assert enc[:7] == ["CODIGOCUP", "DESCRIPCIONCUP", "GRUPO", "RUTA", "EVENTOS MES (PROPUESTA)", "VALOR UNITARIO",
                       "TOTALES MES (PROPUESTA)"]
    assert "2026-01" in enc and "% CUMPLIMIENTO" in enc and "EVENTOS PROYECTADOS 12 MESES" in enc
    assert len(pd.read_excel(ruta, sheet_name="Atenciones EET")) == 6  # 5 contributivo + 1 subsidiado extramurales


def test_pestana_eet_en_el_tablero(tmp_path, modelo_xlsx, monkeypatch):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from rips_auditoria.web import servidor

    monkeypatch.setenv("AUDITORIA_ESE_DIR", "/no/existe")
    raiz = tmp_path / "Rips"
    _factura(raiz, "Hospital San Francisco", "03. Marzo", "FHSF9", [
        _usuario("1", "01", {"consultas": [_consulta("890201", "2026-03-10", "04")]})])
    drive.guardar_configuracion({"modo": "local", "carpeta_local": str(raiz)})
    c = TestClient(servidor.app, client=("127.0.0.1", 50000))
    r = c.post("/api/eet/modelos", files={"archivo": (modelo_xlsx.name, modelo_xlsx.read_bytes())})
    assert r.status_code == 200 and r.json()["municipios"][0]["municipio"] == "FORTUL"
    assert c.post("/api/eet/modelos", files={"archivo": ("x.txt", b"hola")}).status_code == 400
    tid = c.post("/api/eet/calcular", json={"modalidades": ["02", "03", "04"]}).json()["id"]
    for _ in range(200):
        t = c.get(f"/api/cargues/{tid}").json()
        if t["estado"] in ("terminado", "error"):
            break
        time.sleep(0.1)
    assert t["estado"] == "terminado", t["error"]
    e = c.get("/api/eet/estado").json()
    assert e["resultado"]["resumen"][0]["atenciones"] == 1 and e["municipios"][0]["codigos"] == 2
    assert c.get("/api/eet/excel").status_code == 200
    assert c.delete("/api/eet/modelos", params={"regimen": "CONTRIBUTIVO", "municipio": "FORTUL"}).json() == {"ok": True}


def test_por_municipio(tmp_path, modelo_xlsx):
    raiz = tmp_path / "Rips"
    _factura(raiz, "Hospital San Francisco", "01. Enero", "FHSF1", [
        _usuario("1", "01", {"consultas": [_consulta("890201", "2026-01-10", "04")]})])
    _factura(raiz, "Hospital San Lorenzo", "01. Enero", "FHSL1", [
        _usuario("2", "04", {"consultas": [_consulta("890201", "2026-01-11", "04")]})])
    drive.guardar_configuracion({"modo": "local", "carpeta_local": str(raiz)})
    eet.guardar_modelo(modelo_xlsx)
    at = drive.atenciones_drive()
    todos = eet.calcular(at)
    assert {r["municipio"] for r in todos["resumen"]} == {"FORTUL", "ARAUQUITA"}
    arauquita = eet.calcular(at, municipio="Arauquita")
    assert [r["clave"] for r in arauquita["resumen"]] == ["SUBSIDIADO · ARAUQUITA"] and arauquita["municipio"] == "ARAUQUITA"
    fortul = eet.calcular(at, municipio="FORTUL")
    assert [r["clave"] for r in fortul["resumen"]] == ["CONTRIBUTIVO · FORTUL"]
    assert "Municipio: FORTUL" in str(openpyxl.load_workbook(eet.exportar(fortul, tmp_path / "f.xlsx"))["Resumen EET"]["A2"].value)


def test_json_de_los_eet_cargados_y_comparacion_con_drive(tmp_path, modelo_xlsx, monkeypatch):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from rips_auditoria.web import servidor

    assert [eet.mes_de(x) for x in ("2026-01", "01/01/2026", "30/09/2026", "1/2026", "x")] == [
        "2026-01", "2026-01", "2026-09", "2026-01", None]
    monkeypatch.setenv("AUDITORIA_ESE_DIR", "/no/existe")
    # Drive: la factura E1 quedó como intramural (01), E2 no está, D9 es extramural y no vino en los JSON EET
    raiz = tmp_path / "Rips"
    _factura(raiz, "Hospital San Francisco", "01. Enero", "E1", [
        _usuario("1", "04", {"consultas": [_consulta("890201", "2026-01-10", "01")]})])
    _factura(raiz, "Hospital San Francisco", "01. Enero", "D9", [
        _usuario("7", "04", {"consultas": [_consulta("890205", "2026-01-12", "04")]})])
    drive.guardar_configuracion({"modo": "local", "carpeta_local": str(raiz)})
    # JSON de los EET (sin XML: se toman como de Nueva EPS; modalidad 01 igual cuenta porque son EET)
    e1 = json.dumps(_json("E1", [_usuario("1", "04", {"consultas": [_consulta("890201", "2026-01-10", "01")]})]))
    e2 = json.dumps(_json("E2", [_usuario("2", "04", {"consultas": [_consulta("890201", "2026-02-03", "04")]})]))
    c = TestClient(servidor.app, client=("127.0.0.1", 50000))
    assert c.post("/api/eet/json", data={"municipio": ""}, files=[("archivos", ("E1.json", e1.encode()))]).status_code == 400
    r = c.post("/api/eet/json", data={"municipio": "FORTUL"},
               files=[("archivos", ("EET/E1.json", e1.encode())), ("archivos", ("EET/E2.json", e2.encode())),
                      ("archivos", ("nota.pdf", b"%PDF"))])
    assert r.json()["guardados"] == 2 and r.json()["ignorados"] == 1
    assert c.get("/api/eet/estado").json()["json_cargados"] == [{"municipio": "FORTUL", "json": 2, "xml": 0, "zip": 0}]

    def correr(cuerpo):
        tid = c.post("/api/eet/calcular", json=cuerpo).json()["id"]
        for _ in range(200):
            t = c.get(f"/api/cargues/{tid}").json()
            if t["estado"] in ("terminado", "error"):
                return t
            time.sleep(0.1)

    t = correr({"fuente": "cargados", "desde": "01/01/2026", "hasta": "28/02/2026"})
    assert t["estado"] == "terminado", t["error"]
    res = c.get("/api/eet/estado").json()["resultado"]
    assert res["resumen"][0]["clave"] == "SUBSIDIADO · FORTUL" and res["resumen"][0]["atenciones"] == 2
    t = correr({"fuente": "comparar", "municipio": "FORTUL"})
    assert t["estado"] == "terminado", t["error"]
    cmp = c.get("/api/eet/estado").json()["resultado"]["comparacion"]
    estados = {f["factura"]: f["estado"] for f in cmp["facturas"]}
    assert estados == {"E1": "EN DRIVE COMO INTRAMURAL U OTRA MODALIDAD", "E2": "NO ESTÁ EN DRIVE",
                       "D9": "EXTRAMURAL EN DRIVE, NO ESTÁ EN LOS JSON EET"}
    assert cmp["resumen"]["eventos_json_eet"] == 2 and cmp["resumen"]["eventos_drive_extramural"] == 1
    xl = c.get("/api/eet/excel")
    assert xl.status_code == 200
    ruta = tmp_path / "c.xlsx"
    ruta.write_bytes(xl.content)
    assert {"Comparación CUPS EET-Drive", "Comparación facturas"} <= set(openpyxl.load_workbook(ruta).sheetnames)
    assert c.delete("/api/eet/json", params={"municipio": "FORTUL"}).json()["json_cargados"] == []


def test_json_unificado_de_varios_municipios(tmp_path, monkeypatch):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from rips_auditoria.web import servidor

    monkeypatch.setenv("AUDITORIA_ESE_DIR", "/no/existe")

    def usuario(doc, dane, cod):
        u = _usuario(doc, "04", {"consultas": [_consulta(cod, "2026-03-05", "01")]})
        u["codMunicipioResidencia"] = dane
        return u

    unificado = {"facturas": [_json("U1", [usuario("1", "81065", "890201"), usuario("2", "81794", "890201")]),
                              _json("U2", [usuario("3", "81300", "890205"), usuario("4", "99999", "890201")])]}
    c = TestClient(servidor.app, client=("127.0.0.1", 50000))
    r = c.post("/api/eet/json", data={"municipio": "VARIOS"},
               files=[("archivos", ("RIPS_UNIFICADO_FINAL.json", json.dumps(unificado).encode()))])
    assert r.status_code == 200 and r.json()["json_cargados"][0]["municipio"] == "VARIOS"
    calc = eet.calcular(eet.atenciones_cargadas(), todas_son_eet=True)
    por = {x["clave"]: x["atenciones"] for x in calc["resumen"]}
    assert por == {"SUBSIDIADO · ARAUQUITA": 1, "SUBSIDIADO · TAME": 1, "SUBSIDIADO · FORTUL": 1,
                   "SUBSIDIADO · SIN MUNICIPIO": 1}
    assert [x["clave"] for x in eet.calcular(eet.atenciones_cargadas(), todas_son_eet=True, municipio="TAME")["resumen"]] == [
        "SUBSIDIADO · TAME"]


def test_json_cargados_sin_xml_son_de_nueva_eps_y_diagnostico(tmp_path):
    from rips_auditoria import nota_tecnica

    ruta = tmp_path / "u.json"
    ruta.write_text(json.dumps([_json("X1", [_usuario("1", "04", {"consultas": [
        _consulta("890201", "2025-11-05", "04"), _consulta("890201", "2025-11-06", "01")]})])]))
    at = nota_tecnica.atenciones_json([ruta], "VARIOS")
    # casilla «todas son EET» desmarcada: sin XML igual es Nueva EPS; sólo se filtra la modalidad
    assert len(eet.calcular(at, sin_fev_es_nueva_eps=True)["atenciones"]) == 1
    assert len(eet.calcular(at, todas_son_eet=True)["atenciones"]) == 2
    assert len(eet.calcular(at)["atenciones"]) == 0  # Drive: sin XML no se sabe la EPS
    texto = " | ".join(eet.diagnostico(at))
    assert "sin XML de la factura 2" in texto and "04 Extramural jornada de salud: 1" in texto and "2025-11 a 2025-11" in texto


def test_sincronizar_actualiza_notas_eet_y_descargas(tmp_path, modelo_xlsx, monkeypatch):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from rips_auditoria import aplicativo, nota_tecnica
    from rips_auditoria.web import servidor

    monkeypatch.setenv("AUDITORIA_ESE_DIR", "/no/existe")
    monkeypatch.setattr(aplicativo, "enviar_meses", lambda a, cfg=None, aviso=None: [])
    monkeypatch.setattr(aplicativo, "resumen_cruce", lambda cfg=None: [])
    raiz = tmp_path / "Rips"
    _factura(raiz, "Hospital San Francisco", "01. Enero", "FHSF1", [
        _usuario("1", "01", {"consultas": [_consulta("890201", "2026-01-10", "04")]})])
    drive.guardar_configuracion({"modo": "local", "carpeta_local": str(raiz), "enviar_aplicativo": False})
    nota = tmp_path / "NUEVA_EPS.xlsx"
    pd.DataFrame({"CodigoCUP": ["890201"], "DescripcionCUP": ["CONSULTA"]}).to_excel(nota, index=False)
    nota_tecnica.guardar_nota(nota, "NUEVA EPS")
    eet.guardar_modelo(modelo_xlsx)
    c = TestClient(servidor.app, client=("127.0.0.1", 50000))
    firma = c.get("/api/tablero/firma").json()["firma"]
    tid = c.post("/api/drive/sincronizar", json={}).json()["id"]
    for _ in range(300):
        t = c.get(f"/api/cargues/{tid}").json()
        if t["estado"] in ("terminado", "error"):
            break
        time.sleep(0.1)
    assert t["estado"] == "terminado", t["error"]
    assert [n["eps"] for n in t["resultado"]["notas_tecnicas"]] == ["NUEVA EPS"]
    assert any(a.startswith("NOTA_TECNICA/") for a in t["resultado"]["archivos"])
    assert c.get("/api/eet/estado").json()["resultado"]["resumen"][0]["atenciones"] == 1  # EET recalculado
    assert c.get("/api/tablero/firma").json()["firma"] != firma  # el tablero ve el cambio
    d = c.get("/api/resultados").json()
    assert d["carpetas"][0]["carpeta"] == "Frecuencias EET Nueva EPS"
    nota_ruta = next(a for x in d["carpetas"] for a in x["archivos"] if "NOTA_TECNICA/NOTA_TECNICA" in a)
    assert c.get("/api/resultados/archivo", params={"ruta": nota_ruta}).status_code == 200
    assert c.get("/api/resultados/archivo", params={"ruta": "../../etc/passwd"}).status_code == 404
