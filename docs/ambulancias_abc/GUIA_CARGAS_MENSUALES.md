# Guía de cargas mensuales

Menú **Cargas del mes**. Todas las cargas se pueden repetir: volver a cargar el mismo archivo actualiza los registros, no los duplica. La tabla *Estado de las cargas por hospital* muestra, por mes, cuántas líneas de facturación, cargas de RIPS, APH y consumos hay.

> **Cargar cualquier archivo**: el primer botón de *Cargas del mes* acepta cualquier archivo o varios a la vez (Excel .xlsx o .xls, CSV, JSON, TXT o ZIP con carpetas y archivos mezclados) y reconoce por el contenido qué carga es cada uno: RIPS, JSON de intercambio de la aplicación de RIPS, facturación, referencia, mantenimiento y combustible, consumos, tarifas o centro de costos. Muestra qué se reconoció y el resultado de cada archivo. Detalle del JSON de intercambio en [INTEGRACION.md](INTEGRACION.md).

## 1. Facturación del mes por ámbito

Botón **Cargar facturación del mes**.

| Campo | Uso |
|---|---|
| Mes | Mes que se está cargando. Las líneas con fecha de servicio de otro mes se cargan igual (quedan en su mes real) y se informa cuántas son. |
| Hospital | Opcional. Si se elige, solo se cargan las líneas de ese hospital (útil cuando cada hospital envía su propio archivo). |
| Archivo | Reporte del HIS "TRASLADOS FACTURACION POR AMBITO" (.xlsx). |

Al terminar se abre **Facturación por ámbito**: mes × hospital × ámbito × unidad funcional × servicio (traslado/APH), con líneas, traslados con recorrido, km, valor, líneas sin número de factura y líneas conciliadas con RIPS. Botón *Descargar Excel*.

## 2. RIPS: un mes, varios meses o consolidado por hospital

Botón **Cargar RIPS**. Mes y hospital son **opcionales**:

| Caso | Mes | Hospital |
|---|---|---|
| RIPS de un mes de un hospital | el mes | el hospital |
| ZIP del hospital con todo el año (carpetas `01. Enero`, `02. Febrero`…) | vacío | el hospital o «Detectar» |
| Consolidado de varios hospitales (p. ej. descarga de Salud360) | vacío | «Detectar» |

Archivos aceptados (uno o varios a la vez):

- **ZIP**, con carpetas por mes y ZIP dentro de ZIP. Comprimir es lo recomendado para archivos grandes (hasta 1 GB descomprimido por cargue).
- **JSON** de la Resolución 2275 de 2023 (una factura o una lista de facturas).
- **Archivos planos** de la Resolución 3374 de 2000: `AF` (facturas), `AT` (otros servicios) y `AP` (procedimientos). `US`, `AC`, `AH`, `AM`, `AU`, `CT` no se leen.
- Los XML de factura electrónica y otros archivos dentro del ZIP se ignoran.

**Mes de cada línea**: el de su fecha de servicio (en `AT`, que no trae fecha, el inicio del periodo de la factura del `AF` de la misma carpeta). Si la carpeta dice otro mes, se anota en la observación (servicio de agosto enviado en la carpeta de septiembre).

**Hospital de cada línea** (si no se eligió): 1) código de prestador registrado en la sede; 2) **prefijo del número de factura**: FHSA Tame, FHSL Arauquita, FHJD Puerto Rondón, FHSF Fortul, FHSR La Esmeralda, FHCN Cravo Norte, FCSJ Puerto Jordán, FCSP Panamá (editables en *Administración › Sedes › Prefijos de factura*; también se aprenden de la facturación HIS cargada). El primer cargue de cada hospital registra su código de prestador si la sede no lo tiene.

La aplicación **extrae solo los traslados y las atenciones prehospitalarias (APH)**:

| Regla (en este orden) | Resultado |
|---|---|
| Código registrado en *Administración › Códigos de traslado* | Su categoría (TRASLADO o APH) |
| Nombre del servicio con "PREHOSPITALARIA" o que empieza por "APH", o autorización "APH" | APH |
| Nombre del servicio con "TRASLADO" o "AMBULANCIA" | TRASLADO |
| Archivo AT con tipo de servicio 2 (traslados) | TRASLADO |

Para que un código de APH se reconozca siempre, regístrelo en *Códigos de traslado* con categoría **APH**.

Cada línea extraída se busca en la facturación del HIS:
1. misma factura, código y valor (y documento del paciente, cifrado): **conciliada**, no se duplica;
2. misma factura y código con **otro valor**: conciliada **con diferencia**; se guarda el valor RIPS;
3. sin equivalente: se crea como **solo en RIPS**, con la ruta inferida por km cuando aplica.

Controles de calidad del cargue (pantalla *Calidad* y resultado del cargue):
- **Facturas repetidas** en más de una carpeta o archivo: sus líneas se toman una sola vez.
- **Líneas incompletas** (p. ej. `AP` con 14 campos en vez de 15, número de factura sin consecutivo): un hallazgo por archivo con el número de las líneas.
- **Periodos de factura inconsistentes** (inicio más de un año antes de la expedición).
- Líneas sin hospital reconocido, fuera del mes cargado o de otro prestador.

Cargar dos veces el mismo archivo no duplica ni vuelve a conciliar. La pantalla de resultado muestra el detalle por hospital y mes de servicio y el botón **Descargar traslados y APH (Excel)**. El menú **RIPS** lista todas las cargas (las de varios meses muestran el rango).

## 2b. Auditoría RIPS vs facturación

Menú **Auditoría RIPS**. Filtros: desde, hasta, hospital y servicio (traslados/APH). Para cada hospital y mes:

| Situación | Significado |
|---|---|
| Coinciden | Facturado en el HIS y reportado en RIPS con el mismo valor |
| Valor distinto | Está en ambos con otro valor (se muestra la diferencia RIPS − HIS) |
| Facturado, falta en RIPS | El hospital tiene RIPS de ese mes cargados y la línea no aparece |
| En RIPS, falta en facturación | Reportado en RIPS sin línea en la facturación HIS del mes |
| Prefactura sin número | Facturado sin número de factura: todavía no puede estar en RIPS |
| RIPS no cargado / facturación no cargada | Falta el otro archivo: no se cuenta como diferencia |

Un hospital y mes se consideran con RIPS cargados cuando sus facturas declaran ese mes (inicio o fin del periodo del `AF`, o fecha de servicio en JSON) y son al menos `rips_min_facturas_mes` (parámetro, 5 por defecto).

La pantalla trae el estado por mes (*Cuadra*, *Con diferencias*, *Sin RIPS cargado*, *Sin facturación HIS cargada*), la tabla **por recorrido** y la lista de líneas con diferencia (con enlace para corregir cada traslado). **Descargar auditoría (Excel)** trae las tres hojas completas.

## 2c. Mantenimiento y combustible: informe mensual del parque automotor

Botón **Cargar informe mensual de mantenimiento y combustible** (en *Cargas del mes*, en las tablas de Combustible y Mantenimiento y en *Costos reales por ambulancia*). Se sube el libro «Costos por ambulancia y mes» con:

- una **hoja por sede** con una fila por ambulancia y mes: Placa, Vehículo, Combustible, Rend. esperado, Mes, Mantenimiento ($), Viajes, Km estimados, Galones esperados, Combustible asignado ($), Observación (las columnas se reconocen por su nombre);
- la hoja **Resumen** con el combustible real de toda la flota y su reparto.

| Dato del libro | Dónde queda | Efecto en el costeo ABC |
|---|---|---|
| Mantenimiento ($) del mes | Consumo *Mantenimiento* de la ambulancia y mes | Reemplaza el estándar del estudio en ese mes. Un **0** es un mes sin mantenimiento (también reemplaza) |
| Combustible asignado ($) | Consumo *Combustible* (galones = valor ÷ precio del contrato) | Reemplaza el estándar del mes |
| «Pendiente» o «—» en combustible | No se registra | Ese mes sigue con el estándar del estudio |
| Viajes, km estimados, galones esperados | Actividad mensual de la ambulancia | Costo real por km y por viaje |
| Hoja Resumen | Combustible de la flota por mes (real, esperado, factor, reparto, periodo del reporte) | Informativo |

**Opción de mantenimiento**: *valor real de cada mes* (por defecto) o *promedio mensual de los meses cargados*, que reparte en partes iguales las reparaciones grandes de un solo mes.

Controles: el combustible asignado de las hojas debe sumar lo que dice el Resumen y el mantenimiento por mes también; placas repetidas en un mes; placas que no existen; ambulancias nuevas que el informe ubica en otra sede (se mueven a esa sede) y ambulancias en servicio en una sede distinta (solo se informa); factor real ÷ esperado mayor que 2. Volver a cargar el libro (o una versión corregida) actualiza los valores, no los duplica.

Pantalla **Costos reales por ambulancia** (*Consumos › Costos reales por ambulancia*): por mes (mantenimiento, combustible, viajes, km, combustible real de la flota y factor), por ambulancia (totales, mantenimiento promedio mensual frente al del estudio y **costo real por km** frente al del estudio) y matrices por ambulancia y mes. Botón *Descargar (Excel)*.

## 2d. Referencia y contrarreferencia (formato RYC-FO-015)

**Formato versión 003** (botón *Descargar formato RYC-FO-015 v003* en *Cargas del mes* o en *Referencia*; copia en `RYC-FO-015_v003_Referencia_y_contrarreferencia.xlsx`; se genera con los hospitales, las placas y los destinos vigentes en la aplicación). Se ajustó con los registros reales de enero a octubre de 2026:

| Como se diligencia hoy (001) | Versión 003 |
|---|---|
| Fecha y hora en columnas separadas | Se mantiene, pero validadas: la hora se escribe 14:30 (Excel rechaza «14+30» o «2:30 PM» y explica cómo escribirla); la fecha 15/11/2026 |
| El tipo de documento dentro de la cédula («TI:1234») o ausente | Tipo de documento en su columna y número solo con dígitos |
| Edad «10 AÑOS», «8 MESES» | Edad (número) y unidad (lista) |
| IPS que reporta escrita a mano (siglas y errores) | Lista de hospitales de la ESE |
| EPS con variantes (N/EPS, N.EPS, NEPS…) | Lista con los pagadores que más se usan |
| Tipo de traslado «BASICO», «MEDICALZADA»… | Lista TAB / TAM / aéreo / fluvial / otro |
| Placa con guion, espacios o letras cambiadas | Lista de placas de la flota |
| Destino como nombre del hospital | IPS destino (lista con su municipio) + municipio o vereda (lista del manual tarifario) |
| Sin hora de llegada al destino | Fecha y hora de llegada al hospital destino (duración del traslado) |
| Firmas de médico, auxiliar y jefe | Se mantienen (la aplicación no las lee) |
| — | Estado, acompañamiento médico, km, autorización y factura; tiempos calculados con alertas de color; INDICADOR, MEDICIÓN POR EPS e indicadores por especialidad requerida, grupo de diagnóstico CIE-10 e IPS destino automáticos; instrucciones; control de cambios versión 003 |

**Definición de los tiempos** (para que el indicador sea confiable): *reporte* = cuando el médico decide y solicita la remisión; *aceptación* = cuando la IPS destino acepta (siempre después del reporte); *llamada y llegada del equipo de referencia* = respuesta del equipo; *salida* = la ambulancia sale con el paciente; *llegada* = el paciente llega a la IPS destino.

**Carga mensual** (*Cargar referencia y contrarreferencia del mes* o *Cargar cualquier archivo*): se aceptan las versiones 003 y 002 y la 001 tal como se diligencia hoy, con **una hoja por mes** (libro anual ENERO…DICIEMBRE) o una sola hoja. La aplicación tolera y corrige lo que se digita a mano, y anota cada corrección: horas «14+30», «14.30», «1430», «2:30 PM»; fechas como texto, con «//», año de 5 cifras o mal escrito (2025, 2029, 2002 → año del archivo), día y mes invertidos; tipo de documento dentro de la cédula; edad en texto; IPS que reporta con siglas o errores (HSJD, «HOSPIAL SAN FRANCISCO»…); EPS con variantes (N/EPS → NUEVA EPS); placas con guion, cero en vez de O o letras cambiadas (OXY013 → OYX013); destino como nombre de hospital (HOSPITAL DEL SARARE → Saravena, SAN VICENTE/HSVA → Arauca). Sin tipo de documento, el cruce con la facturación prueba todos los tipos. Las filas vacías se saltan y la lectura se detiene tras 300 filas vacías seguidas. El nombre del paciente y las firmas no se leen; el documento se guarda cifrado.

Cada remisión trasladada se cruza con la facturación del mismo hospital: por número de factura o autorización si se registraron, o por el mismo paciente con fecha de servicio entre el día anterior al reporte y tres días después de la salida. A las líneas facturadas encontradas (tarifa básica + km) se les asigna **la placa de la ambulancia y el recorrido** de la remisión, si no los tenían; así el costeo ABC deja de repartir esos traslados entre las ambulancias de la sede.

Tablero **Referencia**: remisiones por mes y hospital, por EPS, por destino y por ambulancia; **por hospital destino** (un solo nombre por hospital aunque se escriba distinto: «HOSPITAL SARARE», «SARERE» → Hospital del Sarare (Saravena); si solo se escribió el municipio, en Saravena y Arauca se asigna su único hospital (Hospital del Sarare, Hospital San Vicente) y en otros municipios aparece como «IPS no especificada (municipio)»); **por especialidad** a la que se remite (variantes unificadas: «PEDIETRIA» → Pediatría); **especialidad × hospital destino**; **por grupo de diagnóstico** (por el código CIE-10 si se registra o, si no, por palabras del diagnóstico: trauma y fracturas, obstétrico, abdomen agudo, cardiovascular, respiratorio, infeccioso…; es una agrupación aproximada y el texto original se conserva) y **diagnósticos más frecuentes**; oportunidad (espera hasta aceptación, % en ≤ 24 h, respuesta del equipo, duración del traslado); **trasladadas en ambulancia de la ESE sin facturar** (con la tarifa del recorrido) y **facturado sin registro de referencia**; registros con alertas. Botón *Descargar tablero (Excel)*.

## 2e. Traslados con médico por sede (reporte de referencia)

El consolidado mensual de referencia «N° remisiones según acompañamiento médico» (con médico / básico por sede) está cargado de julio a octubre de 2026 (Pampurí septiembre sin dato). Se ve en **Parámetros › Traslados con médico por sede** y en el tablero **Referencia** (frente a las remisiones cargadas del formato). Con él se calcula el **% de traslados con médico** de cada sede (parámetros `pct_con_medico_<sede>`), que pondera la tripulación del costo por recorrido: el médico solo viaja en ese % de traslados; en los demás van auxiliar y conductor.

Para agregar un mes o corregir uno: *Parámetros › Agregar o corregir meses* (Administración › Remisiones según acompañamiento médico). Al guardar se recalculan los porcentajes. Una celda sin dato se deja vacía (no en 0).

## 2f. Consolidado de referencia (informe trimestral o mensual)

*Cargas › Cargar consolidado de referencia* (o *Cargar cualquier archivo*, que lo reconoce solo). Es el informe en Excel que arma referencia con el **número de remisiones por hospital y mes**, una hoja por tema:

| Hoja | Qué se toma |
|---|---|
| ESPECIALIDAD | remisiones por especialidad (variantes unificadas: «GINECOLOGIA» y «GINECO OBSTETICIA» → Ginecoobstetricia; «NEURLOGIA» → Neurología) |
| DESTINO | por hospital destino (San Vicente / HSVA → Hospital San Vicente de Arauca; Sarare → Hospital del Sarare) |
| Tipo acompañante | con médico / básico: **actualiza «Traslados con médico por sede» y recalcula el % con médico** que usa el costeo |
| EPS | por EPS o pagador |
| PLACAS | por ambulancia (la placa se reconoce aunque venga como «OEU-845» o «KSM 545»; «apoyos» y «otra» quedan como *Otra / apoyo*) |
| Comparativo | total del mes según el formato RYC-FO-015, los sistemas de información y 360 |

Reglas de lectura: los meses se toman del encabezado (las columnas «TOTAL Trimestre» y las tablas resumen de la derecha no se leen); la segunda tabla repetida de una hoja no se lee; los meses de un hospital que vienen todos en cero (noviembre y diciembre aún sin reportar) no se cargan; las filas que quedan después del TOTAL de un hospital no se suman y se informan; la suma de cada hospital se compara con su fila TOTAL. El año sale del nombre del archivo (…2026.xlsx) o se escribe al cargar. Volver a cargar el informe, o cargar el del trimestre siguiente, **reemplaza los meses que trae** y deja los demás.

El consolidado de julio a octubre de 2026 (III_TRIMESTRE.xlsx) ya viene cargado con la instalación.

Pantalla **Referencia › Consolidado por hospital y mes**: (1) **¿Cuadran las cifras?**: total de remisiones de cada hospital y mes según cada hoja y cada fuente, frente a los registros del formato cargados, con la diferencia; (2) **uso de las ambulancias**: remisiones por ambulancia al mes por sede y por placa; (3) una tabla por especialidad, destino, acompañamiento, EPS y placa, por mes y por hospital. Botón *Descargar (Excel)*.

## 2g. Registro mensual de combustible (ambulancias, vehículos y equipos)

*Combustible por sede y equipo › Descargar el formato* entrega el **Registro mensual de combustible v001** (código por asignar por Calidad). Cada sede registra **todas** sus facturas o vales de combustible, una fila por tanqueo: ambulancias, vehículos administrativos, motos, plantas eléctricas, guadañas, bombas y otros equipos.

| Hoja | Para qué sirve |
|---|---|
| REGISTRO | fecha (año de 4 cifras, validada), hospital, estación, tipo de equipo, placa o identificación, combustible, galones, valor total, odómetro (vehículos) u horómetro (plantas), N° de factura y enlace del soporte. *Valor por galón* y *CONTROL* se calculan solos: CONTROL se pone en rojo si faltan datos obligatorios, si falta el odómetro de un vehículo o si el valor por galón difiere más de 10 % del precio de referencia |
| RESUMEN DEL MES | en qué se gasta el combustible: por tipo de equipo y por hospital, separando ambulancias de otros equipos (escriba el mes AAAAMM en la celda amarilla) |
| RENDIMIENTO AMBULANCIAS | km por galón de cada ambulancia con el odómetro de sus tanqueos |
| PRECIOS DE REFERENCIA | precio por galón contra el que se revisa cada tanqueo (sale con el de la herramienta; actualícelo con el del contrato de la sede) |
| CONTROL DE CAMBIOS | versión y aprobación de Calidad |

Entrega: un archivo por sede y mes (o consolidado de la ESE) a la Subgerencia Administrativa a más tardar el día 5 del mes siguiente, con nombre `COMBUSTIBLE_<HOSPITAL o ESE>_<AAAA-MM>.xlsx`.

*Cargas › Cargar registro de combustible* (o *Cargar cualquier archivo*, que lo reconoce solo) lee el formato y también **la exportación del formulario de Google** que usan hoy las sedes. La carga:

* **Ambulancias**: cada tanqueo pasa como consumo de combustible de la ambulancia, con su odómetro. En ese mes **reemplaza al combustible repartido del informe mensual de costos** (2c), porque es el dato real con factura; no se suman los dos.
* **Otros equipos** (plantas, guadañas, vehículos administrativos, bombas): quedan como gasto de la sede y **no entran al costo de la flota** ni a los traslados.
* **Vehículos que no son ambulancias**: OKZ363 (administrativo), OZC866 y OFT036 (carga de bodega), OKZ369, OLM784 y OLM789 (unidades móviles de odontología de Tame, Arauquita y Fortul) se reconocen por la placa y se clasifican solos.
* **Urea (ARLA 32)**: fila aparte con el combustible «UREA (ARLA 32) – LITROS» y los **litros** en la columna de galones. No suma galones ni entra al km por galón; la de ambulancias pasa al costo de la ambulancia como *lubricantes y fluidos*. Su precio de referencia es el parámetro `precio_urea_litro` ($8.400 por litro).
* **Odómetros**: los que no siguen la secuencia del mes (un dígito de más o de menos) se descartan para el km por galón y quedan como hallazgo.
* Revisa: fechas con el año mal escrito (p. ej. `8/11/0026` del formulario, se leen como 2026), registros hechos más de 15 días después de la factura, tanqueos repetidos, combustible no indicado (se toma el de precio parecido en la sede), un equipo de gasolina pagado a precio de ACPM (o al revés) y el precio pagado frente al de la herramienta.
* Volver a cargar un mes de una sede lo reemplaza (no duplica).

El tablero *Combustible por sede y equipo* muestra en qué se gasta, el precio pagado por galón frente al de la herramienta y el rendimiento de cada equipo, con descarga a Excel.

Si se sigue usando el formulario de Google, conviene ajustarlo así: pregunta de fecha de tipo «Fecha»; preguntas obligatorias de **tipo de equipo** (lista), **placa o identificación**, **tipo de combustible** (lista), **odómetro u horómetro** y **número de factura**; y la de galones como número.

## 3. Tablas de consumos

Menú **Consumos** (o los botones naranjas de *Cargas del mes*). Una pestaña por tabla:

| Tabla | Tipos que agrupa | Recurso ABC |
|---|---|---|
| Combustible | Combustible | Combustible (reemplaza el estándar del estudio en el mes) |
| Mantenimiento | Mantenimiento, lubricantes, llantas | Mantenimiento (reemplaza el estándar) |
| Personal | Nómina de la tripulación | Tripulación (reemplaza el estándar) |
| Seguros e impuestos | SOAT, pólizas, impuesto vehicular, revisión técnico-mecánica | Otros (se suma; por número de traslados) |
| Imprevistos | Imprevistos | Otros (se suma) |
| Insumos | Insumos y dispositivos médicos | Insumos (se suma) |

En cada tabla:
- **Registrar**: un registro con fecha, placa, valor, cantidad, odómetro, soporte y proveedor.
- **Descargar plantilla Excel** y **Cargar (Excel o CSV)**: las filas sin columna `tipo` toman el tipo de la tabla. Columnas: `placa, fecha, tipo, descripcion, cantidad, unidad, valor, meses_prorrateo, odometro, documento_soporte, proveedor`. En `tipo` se aceptan sinónimos: PERSONAL, NOMINA, SEGUROS, IMPUESTOS, SOAT, IMPREVISTO, ACPM, GASOLINA.
- **Meses de prorrateo**: para pagos que cubren varios meses (SOAT anual = 12), el valor se reparte en partes iguales desde el mes de la fecha.
- Matriz **ambulancia × mes** con total, cantidad y comparación con el estándar del informe técnico (combustible, mantenimiento y personal). En combustible, si hay lecturas de odómetro, se calcula el km/gal real.
- **Descargar tabla (Excel)** con la matriz y el detalle.

## 4. Recorridos por sede y rentabilidad

Menú **Recorridos por sede**. Filtros: periodo, sede, servicio (traslados, APH o ambos) y método de costeo.

- **Resumen por sede**: ambulancias, traslados, km, facturado, costo ABC asignado, margen y rentabilidad, costo de la flota de la sede, capacidad no utilizada y resultado incluyendo la capacidad ociosa.
- **Por cada sede**, todos sus recorridos del Anexo 3: km, tarifa 2026, **costo estándar** (viaje de ida y vuelta, promedio de las ambulancias de la sede y rango entre la más barata y la más cara), margen y rentabilidad estándar, y lo **real del periodo**: traslados, facturado, costo ABC, margen y rentabilidad.
- Una fila adicional agrupa lo que no corresponde a una ruta del anexo: km no encontrados, traslados con tarifa básica y APH.
- **Descargar Excel** con el resumen y el detalle.
