# AUD-B03 — Procesador PDF: persistencia entre documentos y límite de confianza

**Estado: mitigación parcial experimental. NO cerrado.** Solo se han utilizado documentos ficticios y marcadores inventados. No se han ejecutado exploits ni un pentest de PDFs y **no se autoriza** el tratamiento de documentos reales de clientes.

## Modelo de amenazas

Un PDF es una entrada completamente no fiable. Incluso un parser escrito en Python puede tener fallos de lógica, agotamiento de recursos, dependencias vulnerables o problemas al interpretar estructuras malformadas. El objetivo de aislamiento es que, **si el parser resulta comprometido**, no pueda:

1. Ver credenciales de la API/base de datos, acceder a una red externa ni abrir el socket del broker web.
2. Alterar el resultado de documentos futuros, modificar su propio servicio o colocar archivos persistentes tras acabar su trabajo.
3. Agotar indefinidamente memoria, CPU, procesos o disco, ni obtener privilegios del host.
4. Recuperar bytes de documentos anteriores del almacenamiento temporal del servicio.

En el diseño actual `split-pdf-services`, broker y parser son contenedores y UIDs distintos, no tienen Docker socket ni red, y la imagen es de raíz de solo lectura. Es positivo. **Pero el subprocess que interpreta el PDF comparte el UID 65533, los montajes y el directorio del socket Unix con el servicio parser.** `TRAMITIA_PARSER_ONE_SHOT=1` termina el servicio después de un documento completo, pero Docker **reinicia el mismo contenedor**, no crea un entorno desechable por documento. Sin escape del contenedor, un proceso comprometido que actúe con el UID del parser puede modificar su directorio de socket y dejar estado observable tras el reinicio. Esta es una posibilidad derivada de la configuración de permisos; **no se ha demostrado la explotación de pypdf**.

## Mitigación parcial de esta PR

- Quitar el montaje `tmpfs: /tmp` del **contenedor parser** en `deploy/split-pdf-services.compose.yml`. Como la raíz ya es de solo lectura, elimina una ruta de escritura innecesaria durante cada trabajo. **Docker elimina el contenido de tmpfs al detener/reiniciar el contenedor**, aunque las páginas pueden acabar en swap. La persistencia entre reinicios demostrada corresponde al bind mount del socket, no a tmpfs. [Documentación oficial de Docker](https://docs.docker.com/engine/storage/tmpfs/). El broker de confianza conserva sus propios recursos; **no** se le aplica este cambio.
- `tests/smoke_split_pdf_services.sh` ahora ejecuta una comprobación real *dentro* del contenedor UID 65533: escribir un marcador de prueba en `/tmp` debe fallar por permisos o filesystem de solo lectura. Conserva verificaciones de ausencia de red/credenciales/Docker y parsing ficticio correcto.
- La misma prueba coloca **deliberadamente un marcador inocuo** en el directorio compartido `/run/tramitia-parser`, procesa un PDF ficticio, verifica que Docker reinicia el parser, y demuestra que el marcador **sigue presente** después. Después lo borra antes de la siguiente prueba. Esto es una evidencia **del riesgo todavía abierto**, no una prueba aprobatoria de aislamiento per-documento.
- `tests/test_parser_writable_surface.py` exige que el Compose parser mantenga raíz readonly, sin red/capacidades, y no vuelva a ofrecer un `tmpfs` /tmp escribible.

## Alternativa experimental: contenedor nuevo para cada PDF

El backend `container` ya existía y ejecuta una imagen de worker mínima con un contenedor nuevo por petición. Se refuerza su ciclo de vida: nombre aleatorio `tramitia-pdf-job-<uuid>`, etiqueta de clasificación, raíz de solo lectura, red deshabilitada, sin bind mounts ni credenciales, límites de memoria/PIDs/CPU, `--rm` y limpieza de ese nombre mediante `docker rm --force` seguida de una consulta exacta al daemon local. Si no se puede confirmar la eliminación, la petición falla con HTTP 503; no se ejecuta una limpieza global de Docker. El tiempo de limpieza añade hasta cinco segundos al presupuesto ordinario y puede sobrepasar el plazo del cliente de socket. La etiqueta no es una credencial ni una frontera de seguridad.

Pruebas Docker sintéticas: dos contenedores con identidades distintas, un marcador ficticio de scratch privado que no aparece en el siguiente, un worker de prueba que espera y cuya ejecución se observa antes de cancelar, comprobación de ausencia tras timeout y nueva extracción ficticia. Las pruebas de unidad verifican el nombre exacto de limpieza y el rechazo si no se confirma su desaparición.

**No equivale a cerrar B03:** este backend usa el daemon Docker local desde el broker privilegiado, no desde FastAPI. El acceso a Docker equivale a autoridad administrativa; solo debe probarse con un daemon/host/VM de laboratorio separado, sin datos ni servicios de clientes, y con un broker fijo sin ejecución de comandos arbitrarios aportados por usuarios. La variante daemonless split conserva el riesgo de su bind mount y no adquiere este control automáticamente. Un SIGKILL del propio broker, caída del daemon, creación tardía de contenedor o error del host pueden impedir la limpieza: falta un supervisor independiente con presupuesto de vida por trabajo y política de cuarentena/alertas antes de admitir nuevas peticiones. La ausencia del nombre tras una consulta al daemon no demuestra borrado forense ni elimina riesgos del kernel. No se ha implementado microVM, probado una fuga ni validado un host administrado.

## Supervisor independiente de trabajos expirados (referencia de laboratorio)

`scripts/reap_pdf_jobs.py` consulta exclusivamente el daemon Unix local, exige etiqueta fija y nombre UUID, comprueba identidad y fecha de creación y elimina por ID completo únicamente los trabajos de al menos 60 segundos. Verifica ausencia tras cada eliminación. No utiliza prune ni borra servicios por nombre parcial. Los errores generan salida no cero sin imprimir contenido PDF, variables de entorno ni diagnósticos del daemon. La prueba Docker crea un worker ficticio, mata su lanzador con SIGKILL y comprueba su eliminación por un proceso independiente, dejando intacto otro contenedor con nombre ajeno; se adelanta el reloj de política solo en la prueba, sin cambiar el reloj del host.

Las unidades de referencia `tramitia-pdf-reaper.service` y `tramitia-pdf-reaper.timer` permiten activar la comprobación cada 10 segundos después de la ejecución anterior. **No se han instalado**. Requieren revisión, código raíz de confianza, cuenta de broker con acceso administrativo Docker y host/VM exclusivamente de laboratorio. Un operador debe verificar el timer activo, registrar alertas de fallo y comprobar recuperación tras caída/reinicio. No activar en un daemon compartido: etiquetas no son autorización. No hay un plazo absoluto garantizado si el daemon no responde, se acumulan trabajos, cambia el reloj o se detiene el timer. Falta bloqueo de admisión por salud del supervisor, alertas y validación real de systemd. La prueba simula pérdida del lanzador, no un SIGKILL del servicio broker completo.

## Límites y criterios pendientes para cerrar AUD-B03

El directorio de socket **sigue siendo un bind mount escribible y persistente** para UID 65533; el subprocess no tiene una identidad de filesystem distinta. Un reinicio del servicio no borra automáticamente archivos ni hace inmutable el socket. Además, `--read-only` y Docker sin red **no sustituyen** la evaluación de vulnerabilidades de kernel/runtime, imágenes/digests ni mitigaciones frente a DoS.

**Antes de permitir clientes reales** se requiere un rediseño auditado donde *cada PDF* se interprete en un entorno desechable (contenedor nuevo con filesystem efímero, microVM o confinamiento equivalente) con **identidad/montajes de autoridad distintos del servicio de socket**. Debe demostrarse que ningún estado escribible del parser sobrevive de un documento al siguiente, que la identidad del broker no puede ser suplantada y que los recursos/timeout se cancelan tras fallos. Acompañar pruebas hostiles sintéticas de reintento, cuelgues, PDF corrupto, concurrencia, limpieza postcrash, cobertura del aislamiento de memoria, y una revisión de seguridad independiente.

Hasta entonces, esta PR es solo una reducción pequeña de superficie y evidencia de un bloqueo real que hay que resolver. **No fusionar nada a `main` por considerarlo producción-seguro.** El perfil de laboratorio puede usar PDFs ficticios para seguir midiendo controles.
