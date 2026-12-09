# Calidad de los datos fuente y primeros resultados

La aplicación registra estos hallazgos al cargar los datos (pantalla *Calidad de datos*). Ninguno se corrige con cifras inventadas: se marca, se explica y se decide qué valor usar.

## Informe técnico (fuente principal)

| Ubicación | Hallazgo | Tratamiento |
|---|---|---|
| Anexo A | Reproducido: total/día por placa (±$1 por redondeo), promedio $866.077, flota $17.816.056/día (informe: $17.816.048), $534,5 M/mes, gasolina $962.261 y diésel $787.381/día. | Se usan los valores del Anexo A. |
| Tabla 3 | Rendimiento km/gal mínimo 8,4, máximo 24,3 y promedio 14,9 **no se reproducen** con el Anexo A (dan 7,4 / 50,4 en OKZ362 / 16,2): el combustible es de 27 días certificados y los km de 55 días. | Para asignar el combustible se usa el rendimiento implícito de cada placa (proporcional a km, no altera el reparto). Revisar con el autor. |
| Anexo A OKZ364 | $/hora 2.260.201 vs 2.472.560 recalculado (las horas están redondeadas a 0,2). | Unidad excluida de promedios, como indica el informe. |
| Figura 2 vs tabla 2 | Puerto Jordán: ×3,5 en la figura, 3,15 en la tabla. | Informativo. |
| Num. 2 | Ford Ranger KSM548-KSM552 sin historial. | Registradas como *nuevas sin historial*, sin costeo, en Tame/ACPM hasta confirmar. |

## ANEXOS DE TARIFAS 2026.xlsx, hoja *TRASLADOS Anexo 3*

| Ubicación | Hallazgo | Tratamiento |
|---|---|---|
| L10:O100 | 360 celdas `#REF!` (vigencias 2016-2019). | No se usan. Solo se usa la columna 2026 (P). |
| N8 | Encabezado desalineado: dice "VALOR DEL KILOMETRO $13.000" en la columna del año 2018, mientras P8 = 17.000. | Valor por km = P8 ($17.000). |
| Fila 7 | Sin columnas para 2014-2015 y 2020-2025. | La tarifa 2026 no se puede trazar contra la anterior. |
| A101 | La nota anuncia +30 km por el cierre del puente El Tigre hacia Saravena, pero las tarifas a Saravena siguen con los km originales. | **Severidad alta**: decidir si se ajusta la tarifa. |
| P98:P100 | Fórmula con referencia relativa (`=+C98*P8`). | Valores correctos; fórmula frágil. |
| U82 | Cálculo suelto `=261-288`. | Ignorado. |
| Fila 22, fila 46 | Valores históricos atípicos (2010 = 58.471; 532 $/km). | No afectan 2026. |

## COSTOS AMBULANCIAS.xlsx

| Ubicación | Hallazgo | Tratamiento |
|---|---|---|
| AMBULANCIAS!D9 | Duración del procedimiento vacía; "20 MIN" está como texto en F9. Todas las fórmulas de VALOR PROCEDIMIENTO dan 0. 20 minutos no representa un traslado (3,6 h/día en misión según el informe). | No se usa la duración. |
| AMBULANCIAS!F | Columna VR. PESOS HORA vacía. | No se usa. |
| AMBULANCIAS!G47 | "VR. ACTUAL" $87.450 (valor EPS) sin código CUPS. | Requiere validación; no se usa como tarifa. |
| AMBULANCIAS!I43, I45 | `#DIV/0!`. | No se usan. |
| AMBULANCIAS!E12:E14 | Personal del centro de costos $76,8 M/mes frente a $288,8 M de 21 tripulaciones; planta (E12) = 0. | Las partidas de personal **no** se suman al ABC (doble conteo). Las demás partidas ($21,7 M/mes) quedan como referencia y el administrador decide incluirlas. |
| TABLA TH!H20 | Tripulación/día por tabla TH (7 h × V/H, 191 h/mes) = $504.073 vs $458.467 del informe. | Se usa la del informe; la otra queda como parámetro de contraste. |
| TABLA TH!G17:G19 | 7 h/día por cargo, pero la ambulancia está disponible 24 h con una tripulación. | Si hay turnos, la tripulación estaría subestimada. |
| TABLA TH!C4:F12 | 36 celdas vinculadas a un libro externo no entregado. | Valores guardados, no recalculables. |
| Libro completo | No se encontraron celdas `[object Object]` en la versión recibida. | Informativo. |

## Facturación de traslados, septiembre 2026 (HIS)

617 líneas, $867.175.677. El archivo trae nombres, documentos, teléfonos y direcciones de pacientes: **no se versiona en el repositorio** y la aplicación no guarda esos campos.

| Hallazgo | Líneas |
|---|---|
| Tarifa básica (601T01) y cobro por km en el **mismo ingreso**: posible doble cobro | 102 (56 ingresos) |
| Posible línea duplicada (mismo ingreso, código, km, valor y fecha) | 2 |
| Sin número de factura (solo prefactura) | 54 |
| Fecha de servicio fuera de septiembre (hasta 09/10/2026) | 18 |
| Código con caracteres extra (`601T01.`, `601T01..`) | 6 |
| Valor facturado en cero | 1 |
| Km facturados sin ruta en el Anexo 3: Tame 71 km (54 líneas), Tame 103 km (3), Pto Rondón 147 km (2), Pto Jordán 90 km (1), Cravo Norte 50 km (1) | 61 |
| Sin placa de ambulancia ni destino (todo el archivo) | 617 |
| Columna AMBITO = "Urgencias" en todas las líneas; la apertura útil es UNIDAD FUNCIONAL | 617 |

## Modelo ABC corregido por la ESE (COSTOS AMBULANCIAS.xlsx, octubre 2026)

La versión corregida del libro reemplaza la anterior (hoja "AMBULANCIAS") por la hoja **MODELO COSTOS ABC PARAMETRO**. La aplicación la adopta como base del costeo:

| Corrección | Antes | Ahora | Celda |
|---|---|---|---|
| Tripulación por ambulancia/día | $458.467 (13.754.000 ÷ 30) | **$457.592,67**: médico 6,4 h, auxiliar 6,3 h y conductor 6,3 h × valor hora (salario ÷ 191 h) | TABLA DE VALOR TH MYC!G9 |
| Costos indirectos del centro de costos | Solo referencia | **Incluidos**: $21.717.958/mes ÷ 21 ambulancias ÷ 30 días = **$34.473 por ambulancia/día** (la primera versión del libro dividía entre 22: $32.906) | MODELO…!E43, F10, F43 |
| Gastos administrativos | No existían | **6,2 %** sobre el costo total | MODELO…!E44, G44 |
| Horas/día de OKZ364 | 0,2 | **0,333** | MODELO…!M27 |
| Anexo 3 de tarifas | `#REF!` en 2016-2019 y encabezados desalineados | Depurado: una columna 2026, mismas 90 rutas y tarifas | TRASLADOS Anexo 3 |
| Partidas de personal del centro de costos | $76,8 M/mes, no comparables con 21 tripulaciones | Retiradas: la tripulación se costea por la tabla TH | — |

Resultado para OEU846: (700.215 + 294.137 + 457.593 + 34.473) × 1,062 = **$1.578.576/día** (antes $1.452.819), igual a la celda G45 del modelo. Las pruebas automáticas verifican este valor.

Observaciones sobre el modelo (pantalla *Calidad de datos*):

| Ubicación | Observación | Tratamiento |
|---|---|---|
| MODELO…!F10 | La primera versión repartía los indirectos entre 22 ambulancias aunque el informe costea 21. **Corregido** en la versión del 20/10/2026 (TOTAL AMBULANCIAS = 21): todo el centro de costos queda en la flota. | Parámetro `ambulancias_reparto_indirectos` = 21. Si el libro vuelve a traer otro número, se registra un hallazgo. |
| MODELO…!F44 | `=F43*E44+F43` suma la base al recargo, mientras G44 calcula solo el 6,2 %. | Se usa el 6,2 % sobre el total (como G44/G45). |
| TABLA TH | Cada cargo se costea por su jornada (6,3-6,4 h/día), pero la ambulancia está disponible 24 h con una tripulación. | Si hay turnos, la tripulación está subestimada. |
| MODELO…!G46 | La fila UTILIDAD está vacía. | No se aplica utilidad; el margen se calcula contra la tarifa. |

Los hallazgos de la versión anterior del libro (`#DIV/0!`, duración "20 MIN" en texto, VR. ACTUAL sin CUPS, personal del centro de costos) quedaron **resueltos** automáticamente al cargar la versión corregida.

## Resultados de septiembre 2026 con el modelo corregido (costos estándar, sin consumos reales)

| Indicador | Absorción real | Capacidad (TDABC) | Antes de la corrección (absorción real) |
|---|---|---|---|
| Facturación (fecha de servicio en septiembre) | $842,5 M | $842,5 M | $842,5 M |
| Costo total de la flota (21 ambulancias × 30 días) | **$590,1 M** | $590,1 M | $534,5 M |
| — de ello, indirectos del centro de costos | $21,7 M | | — |
| — de ello, gastos administrativos (6,2 %) | $34,5 M | | — |
| Costo asignado a 549 traslados (95.200 km) | $590,1 M | $394,4 M | $534,5 M |
| Capacidad no utilizada | $0 | $195,7 M | $0 |
| Margen sobre traslados | **$252,4 M (30,0 %)** | $448,1 M (53,2 %) | $308,1 M (36,6 %) |

- Costo promedio por ambulancia/día: **$955.456** (informe: $866.077); flota $19.669.968/día. Menor OYX016 ($618.462), mayor OEU846 ($1.578.576).
- Rentabilidad real por sede: Tame 53,1 %, Arauquita 36,8 %, Pto Rondón 35,2 %, Fortul 34,9 %, Pto Jordán 27,7 %, Panamá 15,2 %, La Esmeralda 4,0 %, **Cravo Norte −121,6 %**.
- Matriz ruta × ambulancia: con el costo por recorrido corregido (tasas de flota, ver abajo) **0 de 253** combinaciones pierden; la rentabilidad estándar va de 13,4 % (OYX018) a 45,9 % (OKZ362), promedio 30,0 %. Con el cálculo anterior eran 134 de 253.

### Desfase de mantenimiento y tripulación en el costo por recorrido (corregido)

El cálculo anterior repartía el costo **del día completo** de cada ambulancia entre los pocos km u horas que esa unidad anda por día. En las 9 unidades de baja utilización eso cargaba al recorrido su tiempo ocioso: todas sus rutas daban pérdida, y ninguna ruta de las otras 12.

| Ambulancia | h/día | km/día | Tripulación por hora (antes) | Mantenimiento por km (antes) |
|---|---|---|---|---|
| OKZ364 | 0,33 | 7,6 | $1.372.915 | $3.999 |
| OKZ367 | 0,5 | 17,5 | $915.185 | $10.660 |
| OYX018 | 1,1 | 39,4 | $415.993 | $14.873 |
| OEU846 (referencia) | 7,1 | 281,3 | $64.450 | $1.046 |

Ahora el costo del recorrido (método **ESTANDAR**, por defecto en la matriz y en el costo estándar de *Recorridos por sede*) usa tasas comunes a la flota:

| Recurso | Tasa | Origen |
|---|---|---|
| Tripulación | **$72.010/hora** del equipo (médico + auxiliar + conductor) | Salario ÷ 191 h de cada cargo, tabla TH (parámetro `tripulacion_valor_hora`) |
| Mantenimiento | **$1.603/km** | Σ mantenimiento/día ÷ Σ km/día de la flota (sin OKZ364) |
| Indirectos | **$9.563/hora** | Σ indirectos/día ÷ Σ horas/día de la flota |
| Horas del recorrido | km ÷ **34,6 km/h** | Velocidad efectiva de la flota (informe, num. 4.5) |
| Combustible | Rendimiento de cada ambulancia | Anexo A |

Ejemplo, Puerto Rondón → Arauca con OLM779 (540 km conducidos): tripulación $2.144.966 → $1.123.863; mantenimiento $1.044.909 → $865.377; costo $4.734.021 → $3.445.831 frente a una tarifa de $4.590.000 (margen 24,9 % en vez de −3,1 %).

La diferencia (columna *Sobrecosto por baja utilización*) **no desaparece**: es dinero que la ESE gasta en tener esas unidades disponibles. Se informa como capacidad no utilizada de la ambulancia, no como costo de la ruta. Por eso los resultados del mes (dashboard, rentabilidad por sede) siguen absorbiendo el 100 % del costo real; para separarlo use el método *Capacidad*. Los métodos anteriores siguen disponibles en el selector de la matriz.

Estas cifras usan el factor ida y vuelta = 2 (supuesto) y costos estándar; cambian al registrar consumos reales y asignar placas.


## RIPS del Hospital San Juan de Dios (Puerto Rondón), enero a septiembre de 2026

ZIP con carpetas por mes (archivos planos Res. 3374), cargado sin indicar mes ni hospital:

| Observación | Cantidad | Tratamiento |
|---|---|---|
| Facturas | 2.979 | Hospital reconocido por el prefijo FHJD; código de prestador 815910020605 registrado en la sede |
| Líneas AT/AP revisadas | 69.969 | Se extraen 305 traslados (601T01, 601T02, S31307) de diciembre 2025 a septiembre 2026; 0 APH |
| Facturas que aparecen en más de una carpeta | 77 | Entre otras, la carpeta «09. Septiembre» trae archivos con el número de envío de agosto (010982); las 4 líneas de traslado repetidas se toman una vez |
| Líneas AP con 14 campos | 971 | Número de factura sin consecutivo («FHJD») y prestador 812200020604; no se leen |
| Facturas con periodo inconsistente | 22 | Inicio más de un año antes de la expedición (p. ej. 2022 o 2024 en facturas de 2026); para la cobertura solo cuentan el mes inicial y el final |
| Carpetas 10, 11 y 12 | vacías | — |

Auditoría de septiembre de 2026 contra la facturación HIS cargada: 36 líneas facturadas y 34 en RIPS; **33 coinciden**, 1 facturada que no está en RIPS (FHJD15138, 601T02, $3.009.000), 1 en RIPS que no está en la facturación del mes (FHJD15216, misma ruta y valor, otro paciente) y 2 prefacturas sin número de factura. Los meses de diciembre 2025 a agosto 2026 quedan como *Sin facturación HIS cargada* hasta que se cargue la facturación de esos meses.

Descarga de Salud360 (7 facturas JSON + XML): 2 traslados de mayo de 2026, uno de Arauquita (FHSL) y uno de Fortul (FHSF), reconocidos por el prefijo de la factura; los XML se ignoran.


## Informe «Costos por ambulancia y mes 2026» (mantenimiento del parque automotor, 09/11/2026)

| Observación | Tratamiento |
|---|---|
| 215 filas ambulancia-mes de 8 sedes (26 ambulancias, enero a octubre). Mantenimiento total $1.406.627.370; cuadra mes a mes con la hoja Resumen | Cargado como consumo real de cada mes |
| Combustible asignado solo en agosto ($139.777.610) y septiembre ($119.357.687); cuadra con el Resumen. Octubre «Pendiente» del reporte | Agosto y septiembre reales; los demás meses siguen con el estándar del estudio |
| Factor real ÷ esperado de agosto = 3,51: el registro de viajes empieza el 19/08, pero el combustible real es del mes completo | Se informa; el reparto por vehículo es el del informe |
| Combustible real de la flota de enero cubre solo del 01 al 20; abril y mayo vienen en dos cortes | Se guarda el periodo del reporte en la tabla de combustible de la flota |
| Las 5 Ford Ranger nuevas (KSM548–KSM552) estaban todas en Tame; el informe las ubica en Cravo Norte, Arauquita, Puerto Rondón, Fortul y Tame | Se movieron a la sede del informe (son nuevas, sin historial) |
| El mantenimiento real es muy desigual por mes (junio $356,8 M, mayo $0) | Opción «promedio mensual» al cargar, si se prefiere repartirlo |
| Octubre incluye órdenes de trabajo de CDMA pendientes de certificar | Queda en la descripción del consumo |

Efecto en septiembre de 2026 (absorción real): el costo de la flota pasa de $590,1 M (estándar del estudio) a **$722,3 M** con el mantenimiento ($250,8 M) y el combustible ($119,4 M) reales; el margen sobre la facturación del mes baja de 30,0 % a 14,6 %.


## Referencia y contrarreferencia: registros de enero a octubre de 2026

Archivos entregados por referencia (formato 001): libro anual del Hospital San Juan de Dios de Puerto Rondón (hojas ENERO a DICIEMBRE, datos de enero a octubre) y libro de octubre con los registros de Fortul y de otros hospitales. Se cargaron **385 remisiones**: 260 del libro de Puerto Rondón (enero a octubre) y 125 del libro de octubre (119 Fortul, 4 Arauquita, 1 Tame, 1 La Esmeralda). 3 registros repetidos en el archivo de octubre se tomaron una vez.

**Resultados**

| Indicador | Valor |
|---|---|
| Tipo de traslado | 266 TAB (69 %) · 119 TAM (31 %) |
| Por EPS | Sanitas 183 · Nueva EPS 148 · SOAT 18 · UAESA 10 · FOMAG 8 · Capresoca 7 · otros 11 |
| Especialidad | Medicina interna 104 · ortopedia 57 · ginecología 53 · pediatría 51 · cirugía general 46 · urgencias 17 |
| Destino | Saravena (Hospital del Sarare) 296 · Arauca (Hospital San Vicente) 69 · locales en el mismo municipio 17 · Tame 1 |
| Ambulancias | OYX013 136 · OLM779 118 (Puerto Rondón) · OKZ364 46 · KSM551 44 · OJZ193 20 (Fortul, octubre) · otras 19 |
| Placa reconocida | 383 de 385 (2 con «TAME» en lugar de la placa) |
| Recorrido del manual identificado | 366 de 385; tarifa de los recorridos con ambulancia de la ESE: **$970,5 millones** (ene–oct), valor que debe aparecer en la facturación |
| Espera hasta la aceptación | mediana 1,2 h; promedio 12,8 h (sesgado por registros de hasta 29 días, posibles errores de fecha) |
| Respuesta del equipo de referencia | 95 min en promedio en Puerto Rondón frente a 5 min en Fortul: los dos hospitales anotan momentos distintos |

**A dónde se remite, a qué especialidad y por qué diagnóstico**

| Hospital destino | Remisiones | TAM | Especialidades más solicitadas | Espera promedio hasta aceptación |
|---|---|---|---|---|
| Hospital del Sarare (Saravena) | 296 | 98 | Medicina interna 87 · ortopedia 54 · ginecoobstetricia 45 · pediatría 43 · cirugía 41 | 15,7 h |
| Hospital San Vicente de Arauca | 69 | 20 | Medicina interna 24 · ginecoobstetricia 8 · pediatría 7 · cirugía 6 · neurocirugía 5 | 4,0 h |
| Locales en Fortul (Hospital San Francisco / vereda o barrio) | 18 | 0 | Urgencias | — |
| Hospital San Antonio de Tame | 1 | 0 | Imagenología | — |
| Clínica Samear | 1 | 1 | Psiquiatría | — |

En Saravena y Arauca hay un solo hospital de destino (confirmado por la ESE): las remisiones que solo registran el municipio se asignan al Hospital del Sarare y al Hospital San Vicente de Arauca.

| Especialidad | Remisiones | TAM | | Grupo de diagnóstico (aproximado) | Remisiones | TAM |
|---|---|---|---|---|---|---|
| Medicina interna | 111 | 41 | | Trauma, fracturas y heridas | 87 | 17 |
| Ortopedia y traumatología | 57 | 3 | | Abdomen agudo y digestivo | 52 | 6 |
| Ginecoobstetricia | 53 | 33 | | Obstétrico y ginecológico | 46 | 29 |
| Pediatría | 51 | 24 | | Cardiovascular | 30 | 21 |
| Cirugía general | 47 | 6 | | Infeccioso y tropical | 29 | 5 |
| Urgencias | 19 | 0 | | Respiratorio | 25 | 11 |
| Neurocirugía | 8 | 3 | | Urinario y renal | 20 | 1 |
| Otras (11 especialidades) | 39 | 9 | | Neurológico | 19 | 10 |
| | | | | APH sin diagnóstico | 13 | 0 |
| | | | | Otros grupos y sin clasificar | 64 | 19 |

- 5 especialidades concentran el 83 % de las remisiones; los traslados medicalizados (TAM) se concentran en ginecoobstetricia (62 %) y en lo cardiovascular (70 %).
- 131 remisiones (34 %) solo registran el municipio destino; como en Saravena y Arauca hay un solo hospital, se asignan a él. La v003 trae la lista de IPS destino.
- Neurocirugía y cirugía plástica se remiten sobre todo a Arauca (Hospital San Vicente); el resto de especialidades, al Hospital del Sarare.
- Solo 15 de 385 diagnósticos traen código CIE-10 (al inicio del texto); hay 290 textos distintos. La v003 tiene columna de código CIE-10.

**Calidad del registro (lo que corrige la versión 003)**

| Problema | Casos | Efecto |
|---|---|---|
| Hora de aceptación anterior a la de reporte | 124 (111 en Puerto Rondón = 42 %) | El indicador de oportunidad no es confiable: el «reporte» se anota después de la aceptación. La v003 define cada momento |
| Salida anterior a la aceptación | 37 | Fechas u horas mal digitadas |
| Sin hora de llegada al destino | 385 | No se puede medir la duración del traslado (columna nueva en la v003) |
| Sin tipo de documento | 283 | Se asume por la edad y el cruce prueba todos los tipos |
| Horas escritas «14+30» | casi todo el archivo de Fortul | Leídas; la v003 las valida |
| Año mal escrito (2025, 2029, 2002, 226) | 19 | Corregidos al año del archivo |
| IPS que reporta con siglas o errores | 205 (HSJD, «HOSPIAL SAN FRANCISCO»…) | Reconocidas; la v003 usa lista |
| Placas con guion, espacios, cero por O o letras cambiadas | 6 corregidas · 2 sin placa | La v003 usa lista |
| Filas con datos en columnas equivocadas | 3 | Marcadas para revisión |
| Acompañamiento médico | no se registra | Columna nueva en la v003 |

**Siguiente paso**: cargar la facturación del HIS de enero a octubre. Con ella, cada remisión se cruza con su traslado facturado (asigna la placa y el recorrido a lo facturado) y el tablero *Referencia* muestra los **traslados realizados sin facturar** y lo **facturado sin remisión**.

## Consolidado de referencia, julio a octubre de 2026 (III_TRIMESTRE.xlsx)

Informe con conteos por hospital y mes (sin datos de pacientes): 896 cifras de 8 hospitales en seis hojas (especialidad, destino, acompañamiento, EPS, placas y comparativo de fuentes). El acompañamiento médico coincide con el reporte ya cargado (no cambió el % con médico).

**Las hojas no suman lo mismo para el mismo hospital y mes** (15 de 28 combinaciones hospital-mes; diferencias de más del 10 % en 9):

| Hospital y mes | Especialidad | Destino | Acompañamiento | EPS | Placas |
|---|---|---|---|---|---|
| Arauquita jul | 111 | **225** | **224** | 111 | 111 |
| Arauquita ago | 104 | **133** | **133** | 104 | 104 |
| Fortul jul / ago / sep | 143 / 140 / 96 | **108 / 113 / 78** | **108 / 113 / 78** | 142 / 140 / 96 | 143 / 140 / 96 |
| Pampurí ago / sep | 42 / 53 | **33 / 34** | 42 / sin dato | 42 / 53 | 42 / 53 |
| Pampurí oct | 53 (TOTAL dice 58) | sin dato | 49 | **67** | 49 |
| Tame ago | 144 | 156 | 156 | 144 | 144 |

* En Arauquita (julio y agosto) las hojas de destino y acompañamiento casi duplican a las demás: el % con médico de Arauquita (22,5 %) se calcula sobre 224 remisiones en julio cuando las otras hojas dicen 111. Conviene que referencia confirme cuál es la cifra correcta.
* El comparativo de fuentes difiere: Tame septiembre 122 (formato) frente a 191 (sistemas de información) y 163 (360); Pampurí septiembre 42 / 59 / 45; en octubre, 360 reporta más que el formato en Arauquita (147 vs 110), Puerto Rondón (63 vs 29) y Cravo Norte (29 vs 13).
* Filas fuera de bloque: «APH» de Fortul (5 en octubre) quedó debajo del TOTAL; la hoja de acompañamiento trae una segunda tabla repetida y unos totales sueltos.
* Placas: OLM774 (Puerto Jordán) y OLM778 (Pampurí) no están en la flota de la herramienta; KSM545, KSM550, KSM551 y OLM788 aparecen remitiendo desde sedes distintas a la registrada en la flota (confirmar la sede actual de las Ford Ranger nuevas).

**Uso de la flota** (remisiones por ambulancia al mes, julio a octubre): Tame 27,7 · Arauquita 26,4 · Fortul 25,4 · Pampurí 23,1 · Puerto Jordán 19,0 · Puerto Rondón 9,8 · **Cravo Norte 3,9** (63 remisiones en 4 meses repartidas en 4 ambulancias). Confirma la causa de la pérdida de Cravo Norte: el costo fijo de cuatro ambulancias con tripulación se reparte en unas 16 remisiones al mes.

