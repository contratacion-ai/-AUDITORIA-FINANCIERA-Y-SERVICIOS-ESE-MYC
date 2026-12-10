from django.contrib import admin, messages

from .models import (
    ActividadMensual,
    Ambulancia,
    ClaveAPI,
    CodigoTraslado,
    CombustibleFlotaMes,
    HallazgoCalidad,
    LoteImportacion,
    Parametro,
    TanqueoCombustible,
    PartidaCostoIndirecto,
    PerfilCostoEstudio,
    RegistroAuditoria,
    Remision,
    RemisionesAcompanamiento,
    RemisionesConsolidado,
    Sede,
    TarifaRuta,
)
from .servicios.comunes import registrar


class AuditadoAdmin(admin.ModelAdmin):
    """Registra en la bitácora los cambios hechos desde el administrador."""

    def save_model(self, request, obj, form, change):
        if hasattr(obj, "version") and change:
            obj.version += 1
        super().save_model(request, obj, form, change)
        registrar(request.user, obj, "editar" if change else "crear", {c: str(form.cleaned_data.get(c)) for c in form.changed_data})


@admin.register(Sede)
class SedeAdmin(AuditadoAdmin):
    list_display = ("codigo", "nombre", "municipio", "origen_tarifa", "codigo_prestador", "prefijos_factura", "activa")


class PerfilInline(admin.TabularInline):
    model = PerfilCostoEstudio
    extra = 0


@admin.register(Ambulancia)
class AmbulanciaAdmin(AuditadoAdmin):
    list_display = ("placa", "sede", "tipo_combustible", "estado", "incluir_en_costeo", "excluida_promedios")
    list_filter = ("sede", "tipo_combustible", "estado", "incluir_en_costeo")
    search_fields = ("placa",)
    inlines = [PerfilInline]


@admin.register(Parametro)
class ParametroAdmin(AuditadoAdmin):
    list_display = ("clave", "valor", "unidad", "es_supuesto", "fuente")
    list_filter = ("es_supuesto",)
    readonly_fields = ("version",)


@admin.register(TarifaRuta)
class TarifaRutaAdmin(AuditadoAdmin):
    list_display = ("origen", "destino", "km", "tarifa", "vigencia", "ambito_geografico", "activa")
    list_filter = ("vigencia", "origen", "ambito_geografico", "activa")
    search_fields = ("origen", "destino", "codigo")


@admin.register(CodigoTraslado)
class CodigoTrasladoAdmin(AuditadoAdmin):
    list_display = ("codigo", "descripcion", "modalidad", "categoria", "activo")
    list_editable = ("categoria",)


@admin.register(PartidaCostoIndirecto)
class PartidaAdmin(AuditadoAdmin):
    list_display = ("categoria", "concepto", "valor_mensual", "incluir_en_abc", "fuente")
    list_editable = ("incluir_en_abc",)


@admin.register(HallazgoCalidad)
class HallazgoAdmin(admin.ModelAdmin):
    list_display = ("severidad", "fuente", "ubicacion", "tipo", "resuelto")
    list_filter = ("severidad", "tipo", "fuente", "resuelto")
    search_fields = ("descripcion", "ubicacion")


@admin.register(ActividadMensual)
class ActividadMensualAdmin(AuditadoAdmin):
    list_display = ("mes", "ambulancia", "viajes", "km_estimados", "galones_esperados", "combustible_pendiente")
    list_filter = ("mes", "ambulancia__sede")


@admin.register(CombustibleFlotaMes)
class CombustibleFlotaMesAdmin(AuditadoAdmin):
    list_display = ("mes", "real_flota", "esperado_flota", "factor", "asignado_ambulancias", "asignado_otros", "periodo_reporte")


@admin.register(RemisionesAcompanamiento)
class RemisionesAcompanamientoAdmin(AuditadoAdmin):
    """Reporte mensual de referencia: al guardar o borrar se recalcula el % con médico de cada sede."""

    list_display = ("sede", "mes", "con_medico", "basico", "total", "observacion")
    list_filter = ("sede", "mes")
    list_editable = ("con_medico", "basico")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        from .servicios.acompanamiento import recalcular_parametros

        recalcular_parametros()

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        from .servicios.acompanamiento import recalcular_parametros

        recalcular_parametros()

    def delete_queryset(self, request, queryset):
        super().delete_queryset(request, queryset)
        from .servicios.acompanamiento import recalcular_parametros

        recalcular_parametros()


@admin.register(TanqueoCombustible)
class TanqueoCombustibleAdmin(AuditadoAdmin):
    list_display = ("sede", "fecha", "tipo_equipo", "equipo", "combustible", "galones", "valor", "estacion", "soporte")
    list_filter = ("tipo_equipo", "combustible", "sede", "mes")
    search_fields = ("equipo", "soporte", "estacion")


@admin.register(RemisionesConsolidado)
class RemisionesConsolidadoAdmin(AuditadoAdmin):
    list_display = ("sede", "mes", "dimension", "categoria", "cantidad", "reportado_como", "fuente")
    list_filter = ("dimension", "sede", "mes")
    search_fields = ("categoria", "reportado_como")
    list_editable = ("cantidad",)


@admin.register(Remision)
class RemisionAdmin(AuditadoAdmin):
    list_display = ("fecha_reporte", "sede", "tipo_registro", "eps", "tipo_traslado", "ambulancia", "municipio_destino", "estado", "traslado")
    list_filter = ("mes", "sede", "tipo_traslado", "estado")
    search_fields = ("eps", "ips_destino", "municipio_destino", "factura", "autorizacion")
    exclude = ("documento_hash",)
    raw_id_fields = ("traslado",)


@admin.register(LoteImportacion)
class LoteAdmin(admin.ModelAdmin):
    list_display = ("fecha", "tipo", "archivo", "usuario", "nuevos", "actualizados", "omitidos", "hallazgos")
    list_filter = ("tipo",)


@admin.register(RegistroAuditoria)
class RegistroAdmin(admin.ModelAdmin):
    list_display = ("fecha", "usuario", "accion", "modelo", "objeto_id")
    list_filter = ("modelo", "accion")
    readonly_fields = [f.name for f in RegistroAuditoria._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ClaveAPI)
class ClaveAPIAdmin(admin.ModelAdmin):
    list_display = ("nombre", "prefijo", "puede_escribir", "activa", "creada", "ultimo_uso")
    readonly_fields = ("prefijo", "creada", "ultimo_uso")
    fields = ("nombre", "puede_escribir", "activa", "prefijo", "creada", "ultimo_uso")

    def save_model(self, request, obj, form, change):
        if change:
            return super().save_model(request, obj, form, change)
        from .api import crear_clave

        nuevo, clave = crear_clave(obj.nombre, obj.puede_escribir)
        obj.pk = nuevo.pk
        messages.warning(request, f"Clave de API para '{obj.nombre}' (cópiela ahora, no se volverá a mostrar): {clave}")
