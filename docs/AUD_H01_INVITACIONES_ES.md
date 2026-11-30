# AUD-H01 — primera mejora de autenticación: concurrencia de invitaciones

**Borrador de laboratorio. No habilita cuentas reales ni cierra AUD-H01.**

Las invitaciones ya son tokens aleatorios de un solo uso, digest SHA-256, 24 horas, limitación por IP y validación de gestoría/rol. La aceptación bloqueaba la fila de invitación, pero no la autoridad del invitador. Dos administradores también podían emitir simultáneamente invitaciones para el mismo correo y dejar ambas sin revocar.

La rama serializa emisión y aceptación de invitaciones con un bloqueo de la fila de organización (FOR NO KEY UPDATE). La aceptación obtiene primero el ámbito desde el digest, bloquea la organización y vuelve a comprobar la invitación. Conserva el bloqueo exclusivo de invitación y añade bloqueos compartidos sobre membresía y usuario del invitador; una revocación concurrente debe resolverse antes de decidir si aceptar. Comprueba caducidad con clock_timestamp después de obtener los bloqueos. La autorización se refiere a la transacción de aceptación: no invalida automáticamente una cuenta ya creada si el invitador pierde permisos más tarde.

Pruebas reales de PostgreSQL: dos gestores reemiten concurrentemente para un mismo correo, queda una sola invitación válida y se comprueba su uso único; se observa mediante pg_blocking_pids que la aceptación espera una revocación sin confirmar y después la rechaza sin crear cuenta. Se conservan las pruebas existentes de roles, caducidad y aislamiento.

Limitaciones: serialización por gestoría, posibles esperas/deadlocks bajo otras operaciones administrativas, sin medición de carga; clientes directos de BD que no sigan el protocolo no quedan sujetos a esta regla de aplicación. No se añade unicidad parcial, verificación de propiedad del correo, MFA, recuperación segura, gestión de sesiones ni entrega de correo. El token sigue siendo un bearer secret: poseerlo permite aceptar. Para verificar destinatario hace falta un canal de entrega independiente y confiable o un proveedor de identidad; no se presenta la mera introducción del correo como prueba de propiedad.

Siguiente decisión: diseñar verificación de invitación por correo y MFA (preferiblemente IdP/OIDC o autenticadores estándar), política de recuperación, revocación de sesiones y alertas. No usar credenciales reales, no fusionar/desplegar sin revisar.
