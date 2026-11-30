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

## Ensayo de backup cifrado y restauración

Se añade `scripts/encrypted_backup_restore_probe.py`, limitado al guard de CI local de la prueba de restauración previa. Emplea [age](https://github.com/FiloSottile/age) con clave pública generada para la prueba; solo escribe en el directorio de backup el archivo autenticado `.age` (0600). La identidad privada se crea en otro directorio temporal privado y no se imprime. El dump custom y la salida descifrada se mantienen en memoria de procesos durante este ensayo sintético; no hay fichero de dump en claro. La comprobación de tamaño se aplica después de capturar salida, no es un límite duro de memoria. No garantiza ausencia de swap, core dumps o rastros forenses.

La restauración espera salida correcta de age antes de pasar **ningún** byte a pg_restore; rechaza alteración del último byte, truncamiento y clave incorrecta, comprueba que la base nueva permanece sin las tablas objetivo y restaura la copia válida para cotejar la gestoría, pertenencia, informe y eventos ficticios. El script no sobrescribe una base ya existente y elimina la base creada y fixtures en la limpieza normal. No es un programa operativo de backups, no almacena claves de recuperación permanentes y no valida la procedencia de un archivo cifrado por un tercero que conozca la clave pública. Cualquier futuro proceso real necesita autenticación del origen/manifiesto, gestión de claves y repositorio de copias autorizado, límites de memoria y almacenamiento, protección de swap, aislamiento y recuperación tras crash. Las dependencias age de CI no están fijadas a una versión/digest; H02 sigue pendiente. 


La CI existente verifica pg_dump/pg_restore de datos ficticios. El formato custom y permisos 0600 **no son cifrado**. Antes de clientes: aprobar arquitectura y plazos, cifrar copias y gestionar claves separadas con rotación/recuperación, restringir operadores y probar restauración en entorno aislado que no tenga conexiones a usuarios. Debe reconciliarse la restauración con las supresiones y bloqueos posteriores al backup (evidencia controlada fuera de la copia que se restaura), probar que no reaparecen datos a la API y verificar caducidad de copias/WAL. No se ha implementado aún ese registro externo ni un backup cifrado operativo. El nuevo ensayo cifrado solo demuestra el mecanismo con datos ficticios.

## Evidencia de borrado sellada fuera del backup

El nuevo módulo `scripts/deletion_evidence.py` serializa un único evento ficticio con versión, contador exacto y SHA-256 del archivo de backup cifrado. El ensayo lo cifra con age y escribe el registro en un directorio diferente del backup, con permisos 0700/0600, creación exclusiva sin seguir symlinks, fsync de archivo y directorio. Un checkpoint HMAC-SHA256 sobre backup y registro cifrado se guarda en otro directorio de confianza; la clave aleatoria de 32 bytes se conserva en el directorio de claves, separado de los dos archivos. Se descarta la tupla en memoria y se vuelven a abrir los archivos; se verifica HMAC, se descifra completamente y se valida la representación canónica y el alcance antes de conciliar. Los tests rechazan truncamiento, alteración, otro backup, clave incorrecta, contador erróneo, permisos inseguros, symlink y ausencia del archivo.

Esto **no es un ledger de producción**: los archivos se eliminan al terminar CI, los directorios comparten usuario y host, el checkpoint no es un anclaje externo inmutable, no hay secuencia histórica global ni sincronización atómica entre borrado y evidencia. Si un operador restaura conjuntamente una versión anterior válida del registro y su checkpoint, no se detecta necesariamente; si pierde la clave, el registro o la referencia independiente, debe bloquear la reapertura. Para un entorno real se requiere outbox transaccional, destino durable separado con confirmación y reconciliación, control de claves y checkpoint protegido contra rollback, políticas de caducidad y recuperación tras crash. No se ha implementado dicha infraestructura, ni se afirma que el ensayo cubra la totalidad de las supresiones.

## Entrega reintentable de la evidencia (ensayo transaccional)

`delete_analysis` ya guarda el borrado y su evento de auditoría en una única transacción PostgreSQL. Se reutiliza esa fila comprometida como fuente, sin modificar la API ni añadir migraciones. `scripts/deletion_delivery.py` ensaya un destino SQLite separado del snapshot, con clave primaria (SHA-256 del backup, ID de evento), cifrado age y HMAC ligado al ID. Usa transacción BEGIN IMMEDIATE, synchronous FULL y comprobación de la evidencia previa al reintentar. No elimina ni marca como entregada la fila PostgreSQL. El ensayo real simula un fallo del destino, vuelve a leer el mismo evento de PostgreSQL, entrega y reintenta sin duplicar; los tests SQLite simulan interrupción antes del commit y pérdida de confirmación después del commit, además de conflicto y alteración de registro. No se repite el borrado de origen. Se conserva el checkpoint separado del ensayo anterior.

Esto sigue siendo un ensayo de un evento, no un outbox de producción: el destino está en un directorio temporal del mismo host, el ID de evento no identifica globalmente la fuente, y el origen existente tiene FK CASCADE al borrar la organización. No hay un dispatcher persistente, confirmación externa, protección de pérdida simultánea de fuente/destino ni cobertura de todos los borrados. No se ensaya SIGKILL real ni fallo físico de disco. Para operar se exige un registro de salida transaccional protegido de purgas/cascadas, identidad estable de fuente, envío reintentable con confirmación durable externa, observabilidad, control de backlog, continuidad y pruebas de recuperación. No modificar la política de supresión ni exponer datos reales.

## Ensayo de conciliación de un borrado posterior al backup

La prueba cifrada crea un informe ficticio adicional y un control en otra gestoría. Después de guardar el backup, utiliza el borrado normal de la aplicación contra la base de origen ficticia y recupera su evento real de auditoría. Conserva la tupla mínima fuera del snapshot que se restaura, ahora en evidencia cifrada de laboratorio, descrita abajo. Comprueba que la copia antigua contiene el informe borrado. En la nueva base de restauración, todavía sin servicio web conectado, verifica el evento contra el alcance esperado, la identidad de la base y del informe, y ejecuta la supresión y la reproducción del evento en una transacción. Repite dos veces la conciliación y verifica que el informe eliminado no reaparece, que los otros dos informes permanecen y que el evento no se duplica. Las pruebas unitarias comprueban alcance incorrecto, base distinta y rollback ante fallo de auditoría.

**Alcance deliberadamente limitado:** un borrado de informe, IDs de una misma base ficticia, restauración exclusiva sin tráfico, evidencia cifrada en directorios temporales de la misma ejecución CI. No es un ledger externo persistente, firmado o completo, no autoriza purgar producción ni resuelve pérdida de la fuente, restauraciones parciales, borrados de cuentas, excepciones/bloqueos legales, eventos concurrentes o IDs reutilizados. La deduplicación por tupla supone ejecución exclusiva; no es una garantía concurrente. Se requiere un registro externo protegido y reconciliación verificable de todos los cambios pertinentes, con procedencia, cobertura temporal, política de retención, gestión de identidades y aprobación antes de volver a exponer una base restaurada. La prueba no verifica API ni eliminación física de copias antiguas.

También faltan roles responsable/encargado y acuerdos, registro de actividades, derechos y procedimiento de incidentes, análisis de riesgos y EIPD si procede, y revisión especializada. Este ensayo no cierra AUD-B04.
