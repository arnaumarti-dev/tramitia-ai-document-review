# AUD-B04 — ensayo de conservación y supresión (solo laboratorio)

**No aprobado para datos reales.** No establece plazos jurídicos ni certifica cumplimiento. El RGPD, art. 5.1.e, exige limitar la conservación según la finalidad; los plazos, excepciones, bloqueos y responsables deben acordarse y documentarse antes de ejecutar purgas. Referencias: [RGPD oficial](https://eur-lex.europa.eu/eli/reg/2016/679/oj/spa) y [principios de la AEPD](https://www.aepd.es/derechos-y-deberes/cumple-tus-deberes/principios).

## Simulación de impacto

`scripts/retention_preview.py` requiere una gestoría y dos fechas explícitas, sin plazos predeterminados ni opción de borrar. La CLI requiere `TRAMITIA_RETENTION_PREVIEW=1` y la configuración explícita de PostgreSQL local de pruebas (`tramitia_test`, usuario `tramitia`, puerto 5432 y contraseña). El operador debe verificar que el contenido es ficticio; nombre y ubicación no garantizan esa clasificación.

Ejemplo exclusivamente sintético (ID inventado, sustituir por el de la gestoría de prueba):

```bash
TRAMITIA_RETENTION_PREVIEW=1 python -m scripts.retention_preview \
  --organization-id 42 --reports-before 2026-01-01 --audit-before 2025-01-01
```

La transacción PostgreSQL es READ ONLY, REPEATABLE READ, con límites de consulta y bloqueo y rollback final. Solo devuelve cantidades de informes anteriores al corte, informes sin fecha, informes con texto no nulo y eventos de acceso/borrado anteriores al corte. No devuelve nombres, texto, hashes, IDs individuales ni detalles SQL de error. Las fechas son límites exclusivos: registros justo en el corte no se cuentan. `analyses.created_at` es un timestamp sin zona; se compara su fecha/hora almacenada. Los eventos usan medianoche UTC. No se presupone que los timestamps históricos estén en UTC: se debe investigar la zona de origen antes de una política real. No se seleccionan registros sin organización, ni se cambian cuentas, invitaciones, contadores o backups. Los recuentos pueden cambiar y no autorizan la eliminación.

Las pruebas usan dos organizaciones ficticias, un registro justo en el corte, uno anterior y uno sin fecha, y comprueban que la sesión no permite DELETE y que las filas permanecen intactas. No se ha ejecutado esta herramienta contra una base de clientes.

## Decisiones que requieren aprobación

| Categoría | Decisión pendiente |
|---|---|
| Informes, nombres, hallazgos, hashes, texto legado | Finalidad, plazo, mínimos de datos, bloqueo y excepciones |
| Eventos de acceso y borrado | Plazo proporcional, acceso restringido y conservación de evidencia |
| Identidades, invitaciones, contadores, registros sin gestoría | Política separada, inventario y revisión de asignación |
| Exportaciones y logs | Destinatarios, copia local, acceso, rotación y eliminación |
| Backups y WAL | Cifrado, claves separadas, caducidad, acceso, recuperación y supresión |

No hay todavía ejecutor de purga, legal holds, registro de autorizaciones, tarea programada ni borrado automatizado. Una supresión de filas no demuestra desaparición física de WAL, snapshots, backups o copias descargadas.

## Ensayo de backup y restauración: puerta pendiente

La CI existente verifica pg_dump/pg_restore de datos ficticios. El formato custom y permisos 0600 **no son cifrado**. Antes de clientes: aprobar arquitectura y plazos, cifrar copias y gestionar claves separadas con rotación/recuperación, restringir operadores y probar restauración en entorno aislado que no tenga conexiones a usuarios. Debe reconciliarse la restauración con las supresiones y bloqueos posteriores al backup (evidencia controlada fuera de la copia que se restaura), probar que no reaparecen datos a la API y verificar caducidad de copias/WAL. No se ha implementado aún ese registro externo ni un backup cifrado operativo.

También faltan roles responsable/encargado y acuerdos, registro de actividades, derechos y procedimiento de incidentes, análisis de riesgos y EIPD si procede, y revisión especializada. Este ensayo no cierra AUD-B04.
