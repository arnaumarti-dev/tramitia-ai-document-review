# AUD-B04 — Preparación operativa de privacidad y protección de datos

**BORRADOR PARA REVISIÓN ESPECIALIZADA — 30/11/2026. Solo laboratorio.**
No es un contrato firmado, RAT definitivo, EIPD realizada, certificación ni permiso para tratar datos reales. No completar con datos de personas en este repositorio. Los campos pendientes deben mantenerse en un expediente privado de cumplimiento, con responsables designados y evidencias fechadas.

## 1. Alcance y responsabilidades propuestas

TramitIA extrae texto de PDFs y aplica reglas heurísticas para apoyar la revisión humana de solicitudes. No determina validez legal, elegibilidad ni firmas electrónicas. No utilizar el resultado como decisión automatizada sobre personas ni para denegar solicitudes. Antes de cambiar la finalidad, reevaluar riesgos y obligaciones.

| Actividad | Rol a validar | Decisión pendiente |
|---|---|---|
| Análisis de expedientes por instrucciones de la gestoría | Gestoría como responsable si fija fines y medios; TramitIA como encargado | Confirmar cada relación; algunas gestorías pueden ser encargadas de terceros, en cuyo caso TramitIA podría ser subencargado |
| Cuentas comerciales, facturación y contactos propios | TramitIA normalmente responsable de sus propios fines | Identidad jurídica, base jurídica, información y plazos propios |
| Operación, soporte, alojamiento, backups | Según finalidad e instrucciones documentadas | Proveedores, localización, accesos, subencargos y transferencias |

Designar contacto de privacidad, responsable técnico de incidentes y sustitutos; determinar necesidad de DPD conforme al art. 37 RGPD y normativa española. No afirmar que existe DPD o proveedor contratado. Validar base jurídica y, si hubiera categorías especiales, excepción aplicable del art. 9; no asumir consentimiento ni que un contrato comercial habilita todos los expedientes.

## 2. Borrador de ficha de encargo (art. 28 RGPD)

Completar y aprobar antes de abrir acceso a documentación real:

- Identidades jurídicas y contactos de las partes: PENDIENTE.
- Objeto, duración, finalidad, naturaleza, clases de datos y categorías de personas: revisión auxiliar de expedientes; inventario y límites PENDIENTES.
- Instrucciones documentadas, incluidas transferencias; aviso si parecen contrarias al RGPD. Prohibir usos propios incompatibles (p. ej. entrenamiento de modelos o marketing con expedientes).
- Personal autorizado, confidencialidad, control de accesos y medidas art. 32: anexar controles efectivamente desplegados y verificados; no prometer controles aún experimentales.
- Subencargados: listado, ubicación, autorización previa específica o general con aviso de cambios y posibilidad de oposición; obligaciones equivalentes, transferencias y garantías del capítulo V. No asumir que una región europea resuelve todos los accesos internacionales.
- Asistencia en derechos, seguridad, brechas, EIPD y consultas previas; contactos y SLA acordados.
- Finalización: devolución o supresión a elección del responsable, copias incluidas salvo obligación legal; tratamiento restringido de copias pendientes de caducidad; constancia verificable, no prometer borrado físico inmediato.
- Información para demostrar cumplimiento, auditorías e inspecciones; responsabilidades, procedimiento de cambios y firma autorizada.

Esta ficha es una lista de requisitos, no sustituye un contrato vinculante revisado.

## 3. Registro de actividades (RAT) e inventario

Crear fichas privadas distintas para actividades propias y categorías de tratamiento por cuenta de responsables. Aplicar art. 30.1 y 30.2 según rol; revisar la excepción de entidades pequeñas, que no es automática por tener menos de 250 personas.

| Flujo | Datos | Destino o superficie | Control/decisión pendiente |
|---|---|---|---|
| Entrada PDF | Identificadores y contenido potencialmente sensible | Proxy, multipart, parser y RAM/temporales | B02/B03, recorrido y limpieza en host real |
| Informe | Nombre de archivo, señales, resumen, hash, fecha, gestoría | PostgreSQL, JSON exportado | Minimización, plazos, acceso, precisión |
| Texto legado | Texto extraído histórico | PostgreSQL y backups antiguos | Inventario separado, titularidad, supresión autorizada |
| Cuentas | Email, hashes de credenciales, roles e invitaciones | BD, flujo de autenticación | Ciclo de vida y H01 |
| Auditoría y límites | IDs indirectos, claves/contadores, eventos | BD, logs operativos | H03, acceso, conservación |
| Copias y recuperación | Datos y metadatos de BD, WAL, evidencia de borrado | Repositorio y claves por definir | Backup cifrado operativo, restauración y caducidad |

Por ficha: registrar contacto del responsable/encargado y DPD si aplica, finalidades o categorías de operaciones según rol, personas y datos, destinatarios/subencargados, ubicaciones y transferencias con garantías, plazos y medidas generales. Identificar fuentes, base jurídica de actividades propias y evidencia de instrucciones. No publicar detalles de seguridad o datos personales en GitHub.

## 4. Conservación, derechos y supresión

No se fijan plazos arbitrarios. Aprobar por categoría: finalidad, inicio de cómputo, plazo, excepciones, bloqueo, responsable, método, prueba y efecto en copias. Ver [ensayo de conservación](AUD_B04_RETENTION_PREVIEW_ES.md). Las pruebas de cifrado y conciliación no son infraestructura operativa.

Flujo de solicitud:
1. Registrar recepción en canal privado, identificador de caso y fecha; evitar copiar documentos o solicitar identificaciones excesivas.
2. Verificar identidad y representación proporcionalmente; identificar responsable y gestoría. Si TramitIA es encargado, remitir sin dilación y asistir siguiendo instrucciones, sin responder por cuenta propia salvo autorización.
3. Identificar alcance (informes, datos de cuenta, logs, exportaciones, destinatarios, copias), derecho solicitado y restricciones; revisar acceso, rectificación, supresión, limitación, oposición, portabilidad y decisiones automatizadas cuando proceda.
4. Responsable decide y documenta base, excepciones y, cuando corresponda, bloqueo según normativa aplicable; no eliminar evidencia o datos sujetos a obligación de conservación sin revisión.
5. Operador autorizado ejecuta solo el alcance aprobado; verificar otras gestorías intactas. Registrar resultado, comunicar a destinatarios cuando proceda y documentar copias pendientes.
6. Responder en plazo: regla general de un mes desde recepción; posible ampliación de hasta dos meses adicionales por complejidad/número, comunicando motivo dentro del primer mes. No confundir plazos de respuesta con conservación.

**No existe todavía un flujo integral de derechos ni purga automática.** No usar el botón de borrado como prueba de supresión total. No ejecutar purgas en producción con scripts CI.

## 5. Incidentes de seguridad y brechas

Contacto, disponibilidad y canal seguro: PENDIENTES de asignar y probar. Registrar todas las brechas, efectos, hechos y medidas (art. 33.5 para responsable); distinguir incidentes técnicos de brechas de datos personales.

| Paso | Actuación |
|---|---|
| Detección | Crear caso con hora UTC de detección y de constancia; preservar evidencias mínimas en lugar restringido |
| Contención | Suspender nuevas cargas si hay riesgo, aislar servicio, limitar accesos, revocar sesiones/secretos afectados sin destruir evidencia |
| Escalado | Si encargado, avisar al responsable sin dilación indebida; entregar hechos conocidos y actualizaciones |
| Valoración | Responsable evalúa confidencialidad, integridad, disponibilidad, afectados, consecuencias y riesgo; documentar decisión |
| Notificación | Responsable notifica autoridad competente sin dilación indebida y, cuando sea posible, en 72 h desde constancia, salvo que sea improbable el riesgo; justificar retrasos |
| Comunicación | Si probable alto riesgo, comunicar a afectados sin dilación indebida salvo excepciones legales; información clara |
| Recuperación | Restaurar en aislamiento, reconciliar supresiones, revisar accesos y obtener aprobación antes de volver a servir datos |
| Cierre | Cronología, causas, medidas, riesgo residual, responsable, fecha y pruebas de no regresión |

Plantilla privada de notificación: naturaleza, categorías y cantidades aproximadas de personas/registros, contacto, consecuencias probables, medidas realizadas/propuestas y datos faltantes. Información escalonada si no está toda disponible. No enviar PDFs al canal de alertas. Las alertas locales de B03 no sustituyen notificación ni monitorización externa.

## 6. Evaluación de riesgos y EIPD

No declarar que no es necesaria una EIPD. Responsable evalúa art. 35 y listas AEPD antes de cada tratamiento: datos altamente personales, personas vulnerables, volumen, valoración, combinación de datos, tecnologías y efectos sobre acceso a prestaciones. Si es probable alto riesgo, realizar EIPD antes de tratar; si persiste alto riesgo sin mitigación suficiente, valorar consulta previa del art. 36.

| Riesgo para las personas | Controles propuestos / existentes parciales | Evidencia necesaria |
|---|---|---|
| Acceso entre gestorías | Filtros de tenant, autenticación, pruebas negativas | Revisar privilegios, H01/M02, pentest |
| Fuga o persistencia del PDF | B02/B03 | Host Linux, revisión independiente |
| Informe incorrecto afecta a solicitud | Avisos, revisión humana obligatoria | B01/H04, corpus y supervisión |
| Reaparición de datos eliminados | Ensayos de reconciliación | Registro externo durable y cobertura completa |
| Pérdida o secuestro de copias | Cifrado experimental | Custodia de claves, recuperación, simulacro |
| Uso para fines no autorizados | Instrucciones, minimización | Contratos, accesos, auditoría y revisión |

EIPD cuando proceda: descripción sistemática y fines, necesidad/proporcionalidad, riesgos para derechos/libertades, medidas y garantías, consulta al DPD si designado, riesgo residual y aprobación. Esta tabla no cuantifica probabilidad/impacto ni sustituye una EIPD. Revisar ante cambios.

## 7. Puerta de recuperación y pruebas operativas

Antes de una restauración real: autorización identificada, fuente y destino verificados, repositorio cifrado y claves separadas; validar procedencia e integridad antes de restaurar; destino aislado de tráfico; verificar esquema y tenants; reconciliar supresiones y bloqueos posteriores, usando fuente externa completa y protegida de rollback. Si faltan eventos, claves o evidencia, **no reabrir**. Verificar cuentas/sesiones y rotar secretos cuando corresponda. Acordar RPO/RTO, acceso, caducidad, destrucción y registrar ensayo.

| Simulacro pendiente en laboratorio | Criterio observable |
|---|---|
| Derecho de acceso de gestoría ficticia | Alcance autorizado; sin datos de otra |
| Supresión con excepción documentada | Decisión registrada; datos protegidos y controles intactos |
| Brecha simulada | Cronología, escalado y decisión de notificación documentados; sin enviar avisos reales |
| Restauración con registro faltante | Reapertura denegada; sin usuarios conectados |
| Pérdida de clave y recuperación | Procedimiento aprobado, recuperación autorizada y evidencia |
| Caída del host / destino externo | Backlog recuperable, entrega sin duplicados, alerta recibida |

No se han ejecutado estos simulacros operativos. Registrar fecha, entorno, commit, operador, resultado, limitaciones, acción correctiva y revalidación; no copiar datos en incidencias públicas.

## 8. Aprobaciones antes de un piloto real

- [ ] Identidad jurídica, roles, bases jurídicas y contactos aprobados.
- [ ] Encargo y subencargos firmados, información arts. 13/14 aplicable, registro de actividades y transferencias revisados.
- [ ] Política de conservación/supresión y derechos aprobada y probada.
- [ ] Riesgos y decisión EIPD documentados; EIPD/consulta previa si proceden.
- [ ] Incidentes, notificación, soporte y pruebas operativas con responsables designados.
- [ ] Backups cifrados reales, claves, registro de borrado externo durable y restauración probada.
- [ ] Bloqueantes B01–B04, controles altos exigidos en issue #10 y revisión técnica/jurídica independiente superados.

**Resultado actual: NO-GO para PDFs reales.** No marcar aprobaciones sin evidencia. No utilizar esta guía para asegurar a clientes cumplimiento RGPD.

## Referencias oficiales (consultadas 30/11/2026)

- [RGPD — EUR-Lex](https://eur-lex.europa.eu/legal-content/ES/ALL/?uri=CELEX%3A32016R0679), arts. 5, 6, 9, 12–22, 28, 30, 32–37 y capítulo V.
- [AEPD: contenido del contrato de encargo](https://www.aepd.es/preguntas-frecuentes/2-tus-obligaciones-como-responsable-del-tratamiento/8-responsable-y-encargado-del-tratamiento/FAQ-0238-cual-seria-el-contenido-del-contrato-de-encargo-de-tratamiento).
- [AEPD: registro de actividades](https://www.aepd.es/derechos-y-deberes/cumple-tus-deberes/medidas-de-cumplimiento/actividades-tratamiento).
- [AEPD: brechas](https://www.aepd.es/derechos-y-deberes/cumple-tus-deberes/medidas-de-cumplimiento/brechas-de-datos-personales-notificacion).
- [AEPD: EIPD y listas orientativas](https://www.aepd.es/derechos-y-deberes/cumple-tus-deberes/medidas-de-cumplimiento/realizacion-de-evaluaciones-de).
- [AEPD: consulta previa](https://www.aepd.es/derechos-y-deberes/cumple-tus-deberes/medidas-de-cumplimiento/consulta-previa).
