import datetime as dt
from decimal import Decimal

from django import forms

from .models import Ambulancia, CodigoTraslado, Consumo, Sede, TarifaRuta, Traslado


class VersionForm(forms.ModelForm):
    """Incluye la versión leída para el bloqueo optimista."""

    version_leida = forms.IntegerField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["version_leida"].initial = self.instance.version
        for f in self.fields.values():
            if not isinstance(f.widget, (forms.CheckboxInput, forms.HiddenInput)):
                f.widget.attrs.setdefault("class", "campo")


class TrasladoForm(VersionForm):
    km_recorridos = forms.DecimalField(
        required=False,
        min_value=0,
        label="Km recorridos (ida y vuelta)",
        help_text="Déjelo vacío para calcularlo con la ruta o la cantidad facturada",
    )

    class Meta:
        model = Traslado
        fields = [
            "fecha_servicio", "sede", "ambulancia", "ruta", "codigo_cups", "descripcion", "cantidad",
            "valor_unitario", "valor_facturado", "km_recorridos", "ambito", "unidad_funcional", "contrato",
            "eps_nombre", "numero_factura", "nro_ingreso", "autorizacion",
        ]
        widgets = {"fecha_servicio": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["ambulancia"].queryset = Ambulancia.objects.exclude(estado=Ambulancia.FUERA).select_related("sede")
        self.fields["ruta"].queryset = TarifaRuta.objects.filter(activa=True)
        self.fields["codigo_cups"].widget = forms.Select(
            choices=[(c.codigo, f"{c.codigo} - {c.descripcion[:60]}") for c in CodigoTraslado.objects.filter(activo=True)],
            attrs={"class": "campo"},
        )
        self.fields["ambito"].help_text = "Ámbito RIPS: Urgencias, Hospitalario, Ambulatorio, ..."

    def clean(self):
        datos = super().clean()
        amb = datos.get("ambulancia")
        if amb and datos.get("sede") and amb.sede_id != datos["sede"].pk:
            self.add_error("ambulancia", f"La ambulancia {amb} pertenece a {amb.sede}; cambie la sede o la placa.")
        return datos


class AsignarAmbulanciaForm(forms.Form):
    ambulancia = forms.ModelChoiceField(queryset=Ambulancia.objects.exclude(estado=Ambulancia.FUERA), required=False)
    traslados = forms.CharField(widget=forms.HiddenInput)


class ConsumoForm(VersionForm):
    class Meta:
        model = Consumo
        fields = [
            "ambulancia", "fecha", "tipo", "descripcion", "cantidad", "unidad", "valor", "meses_prorrateo", "odometro",
            "documento_soporte", "proveedor",
        ]
        widgets = {"fecha": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def clean(self):
        datos = super().clean()
        if datos.get("tipo") == Consumo.COMBUSTIBLE and not datos.get("unidad"):
            datos["unidad"] = "gal"
        if datos.get("valor") is not None and datos["valor"] < Decimal(0):
            self.add_error("valor", "El valor no puede ser negativo")
        return datos


class ImportarForm(forms.Form):
    TIPOS = [
        ("facturacion", "Facturación de traslados del HIS (.xlsx)"),
        ("rips", "RIPS JSON (Res. 2275 de 2023)"),
        ("consumos", "Consumos por ambulancia (.csv)"),
        ("tarifas", "Manual tarifario - Anexo 3 Traslados (.xlsx)"),
        ("ceco", "COSTOS AMBULANCIAS - centro de costos (.xlsx)"),
    ]
    tipo = forms.ChoiceField(choices=TIPOS)
    archivo = forms.FileField()
    vigencia = forms.IntegerField(initial=2026, required=False, help_text="Solo para tarifas")


class CampoMes(forms.DateField):
    """Mes en formato AAAA-MM (input type=month)."""

    widget = forms.DateInput(attrs={"type": "month", "class": "campo"}, format="%Y-%m")
    input_formats = ["%Y-%m", "%Y-%m-%d"]

    def to_python(self, value):
        fecha = super().to_python(value)
        return fecha.replace(day=1) if fecha else fecha


class ArchivosMultiples(forms.ClearableFileInput):
    allow_multiple_selected = True


class CampoArchivos(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", ArchivosMultiples())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        if isinstance(data, (list, tuple)):
            return [super(CampoArchivos, self).clean(d, initial) for d in data]
        return [super().clean(data, initial)]


def _mes_anterior():
    hoy = dt.date.today().replace(day=1)
    return (hoy - dt.timedelta(days=1)).replace(day=1)


class CargaFacturacionForm(forms.Form):
    mes = CampoMes(label="Mes de la facturación", initial=_mes_anterior)
    sede = forms.ModelChoiceField(
        Sede.objects.filter(activa=True), required=False, label="Hospital",
        empty_label="Todos los hospitales del archivo",
        help_text="Si elige un hospital, solo se cargan sus líneas",
    )
    archivo = forms.FileField(label="Reporte de facturación de traslados (.xlsx)", widget=forms.ClearableFileInput())


class CargaRipsForm(forms.Form):
    mes = CampoMes(
        label="Mes de los RIPS", required=False,
        help_text="Déjelo vacío para cargar varios meses o un consolidado: cada línea queda en el mes de su fecha de servicio.",
    )
    sede = forms.ModelChoiceField(
        Sede.objects.filter(activa=True), label="Hospital", required=False,
        empty_label="Detectar en el archivo (prefijo de factura o código de prestador)",
        help_text="Déjelo en «Detectar» para un consolidado de varios hospitales.",
    )
    archivos = CampoArchivos(
        label="Archivos RIPS",
        help_text="ZIP (con carpetas por mes, p. ej. «08. Agosto», o ZIP dentro de ZIP), JSON (Res. 2275 de 2023) o "
        "archivos planos AF/AT/AP (Res. 3374 de 2000). Puede seleccionar varios. Los XML de factura electrónica se ignoran.",
    )


class CargaCostosMensualesForm(forms.Form):
    archivo = forms.FileField(
        label="Informe de costos por ambulancia y mes (.xlsx)",
        widget=forms.ClearableFileInput(),
        help_text="Libro del parque automotor: una hoja por sede (Placa, Mes, Mantenimiento ($), Viajes, Km estimados, "
        "Galones esperados, Combustible asignado ($)) y la hoja Resumen.",
    )
    modo_mantenimiento = forms.ChoiceField(
        label="Mantenimiento en el costeo",
        choices=[
            ("REAL", "Valor real de cada mes (un mes en 0 queda sin mantenimiento)"),
            ("PROMEDIO", "Promedio mensual de los meses cargados (reparte reparaciones grandes)"),
        ],
        initial="REAL", widget=forms.RadioSelect,
    )


class CargaUniversalForm(forms.Form):
    archivos = CampoArchivos(
        label="Archivos",
        help_text="Cualquier archivo o varios a la vez: Excel (.xlsx, .xls), CSV, JSON, TXT o ZIP (con carpetas, Excel y RIPS "
        "mezclados). La aplicación reconoce cada uno por su contenido.",
    )
    mes = CampoMes(label="Mes (opcional)", required=False,
                   help_text="Solo para facturación o RIPS de un mes; vacío = se toma de las fechas de cada archivo.")
    sede = forms.ModelChoiceField(Sede.objects.filter(activa=True), label="Hospital (opcional)", required=False,
                                  empty_label="Detectar en cada archivo")
    vigencia = forms.IntegerField(label="Vigencia del manual tarifario", required=False, min_value=2020, max_value=2040,
                                  help_text="Solo si carga el Anexo 3 de tarifas; vacío = año actual.")


class CargaConsolidadoReferenciaForm(forms.Form):
    archivo = forms.FileField(
        label="Consolidado de referencia (.xlsx)",
        help_text="Informe trimestral o mensual con hojas ESPECIALIDAD, DESTINO, acompañamiento, EPS, PLACAS y comparativo "
                  "(conteos por hospital y mes, sin datos de pacientes).",
    )
    anio = forms.IntegerField(
        label="Año de los meses", required=False, min_value=2020, max_value=2100,
        help_text="Vacío: el año del nombre del archivo o, si no lo trae, el año en curso (el anterior para meses que aún no llegan).",
    )


class CargaCombustibleForm(forms.Form):
    archivo = forms.FileField(
        label="Registro de combustible (.xlsx)",
        help_text="Formato de registro mensual de combustible, o la exportación del formulario de Google de combustible "
                  "(una fila por tanqueo). Puede traer uno o varios meses y sedes.",
    )


class CargaReferenciaForm(forms.Form):
    archivo = forms.FileField(
        label="Formato RYC-FO-015 de referencia y contrarreferencia (.xlsx)",
        widget=forms.ClearableFileInput(),
        help_text="Versión 003 (descargada de esta pantalla), 002 o la 001 que usa hoy el proceso (una hoja por mes o una sola). Un mes de un hospital o el consolidado.",
    )
    sede = forms.ModelChoiceField(
        Sede.objects.filter(activa=True), label="Hospital", required=False,
        empty_label="Tomarlo de cada fila (columna «Hospital que remite»)",
        help_text="Elíjalo si el archivo es de un solo hospital y la columna viene vacía o con otro nombre.",
    )


class CargaConsumosForm(forms.Form):
    archivo = forms.FileField(label="Archivo (.xlsx o .csv)", widget=forms.ClearableFileInput())
