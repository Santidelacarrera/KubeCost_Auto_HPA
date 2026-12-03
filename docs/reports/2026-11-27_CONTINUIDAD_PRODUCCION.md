# Continuidad de producción — 2026-11-27

Base `8283386dc6d9bced15c3cbeace53b1df67c4e7cd`, con cambios locales.
La madurez continúa en **Beta**. Esta revisión no declara producción desatendida.
El [resumen verificable](evidence/production-20261127/summary.json) identifica
las pruebas, imágenes, hashes, reintentos y límites de aceptación.

## Correcciones

- Redis incluido en producción requiere PVC retenido, AOF, fsync en cada escritura
  y `noeviction`. Usa una sola instancia con estrategia `Recreate`, probes y memoria
  reservada con margen para AOF. PostgreSQL no crea un PVC SQLite sin uso.
- La imagen oficial Redis Alpine actual tenía una vulnerabilidad HIGH corregible
  en OpenSSL (`CVE-2026-124709`). `deploy/redis/Dockerfile` fija la base por digest
  y actualiza sus paquetes. El perfil productivo selecciona esa imagen por versión;
  CI y publicación incorporan su escaneo y firma. No se publicó una release.
- El escaneo final incluye operador, motor y Redis con una base de vulnerabilidades
  actualizada el 27 de noviembre. El filtro exige cero HIGH/CRITICAL corregibles;
  no equivale a ausencia de toda vulnerabilidad ni a una evaluación independiente.
- Un token de servicio vacío, cuando tiene un tenant configurado en producción,
  provoca readiness 503. Health sigue disponible y la API rechaza la credencial.
- El verificador elimina configuración heredada de aplicación y usa kubeconfig
  vacío. Conserva únicamente las conexiones de prueba explícitas y las variables
  necesarias de herramientas; no hereda un destino remoto del perfil productivo.
- El comprobador Go/Python concede hasta 30 segundos al arranque y conserva el
  log del motor. Cada intento HTTP tiene timeout y exige un health 200.

## Evidencia y alcance

Los resultados completos y sus reintentos están en `.local-validation/` y en el
resumen enlazado. La suite cubre PostgreSQL y Redis reales, navegador, Go, Helm,
integración, evacuación Kind protegida por PDB, restauración y persistencia Compose.

El conjunto local resuelto tiene **17 checks aprobados y 256 pruebas Python**,
sin fallos, errores ni omisiones pendientes. El motor aporta 211 pruebas y
85,67 % de cobertura. La corrida original tuvo dos fallos del comprobador;
las repeticiones independientes de integración y perfil productivo los resuelven
sin sobrescribir la evidencia original. La prueba de cuota se repitió además
contra la imagen Redis corregida y el paquete RBAC/Helm pasó con el esquema final.

La prueba de Redis llena una cuota diaria, comprueba rechazo bajo presión de
memoria, envía SIGKILL y exige conservar contador, TTL y rechazo de la siguiente
petición. El perfil Helm también reinicia Redis sobre su PVC y comprueba su estado.

El ensayo adicional mata y reinicia el servidor PostgreSQL. Los motores tienen
reinicio automático; vuelve un solo escritor, conserva el registro, acepta la
credencial válida y sigue rechazando la revocada. Esto verifica recuperación sobre
el mismo volumen, no HA replicada ni un SLO de disponibilidad.

El perfil Kubernetes comprueba mTLS, Bearer, tenant, evaluación, caída de Redis,
cuota/TTL persistidos, reinicio del motor y rechazo/reparación de un token vacío.
El ensayo GKE usa únicamente recursos aislados del motor y Redis; no instala otro
operador ni modifica CRDs o workloads existentes. El resumen registra su resultado
y la limpieza del namespace, volúmenes y registro privado temporal.

GKE 1.36.4 completó una prueba de aceptación con esas mismas tres imágenes
en 145,83 segundos. Se eliminaron el namespace, sus dos volúmenes y el registro
privado; la configuración temporal de autenticación quedó vacía. El contexto
predeterminado sigue siendo `kubecost-lab`. La API Artifact Registry, habilitada
en la revisión anterior, continúa habilitada. Se retienen las imágenes locales
para revisión; no se publicó una release ni se desplegó producción.

## Reintentos preservados

La primera recuperación PostgreSQL consultaba los puertos publicados antes del
reinicio; Docker los había reasignado. El comprobador ahora vuelve a resolverlos.
La repetición pasó sin cambiar el mecanismo de recuperación del motor.

La integración inicial agotó la espera de cinco segundos de arranque. Se corrigió
la espera y captura de logs; el paquete y la suite completa de integración pasaron
en repeticiones separadas. El informe original fallido permanece intacto.
Al seleccionar la imagen Redis por versión, la primera prueba de render detectó
que el esquema aún prohibía su valor vacío; se corrigió el esquema y se repitió
el paquete RBAC/Helm. También se conservan los escaneos fallidos de Redis oficial.

El primer perfil Kind del día intentó abrir el túnel al nuevo pod antes de que
terminara `ContainerCreating`. El comprobador ahora espera el contenedor en
ejecución y su listener loopback, y dirige el túnel al pod deliberadamente no
ready. Esa corrección no debilita las aserciones de autenticación ni readiness.

## Límites pendientes

- CI autenticado de este contenido, protección de rama, publicación real, firmas
  y provenance del artefacto distribuido. No hay sesión GitHub autenticada.
- Aceptación independiente AKS, operador/evacuación actual en nube y soak prolongado.
  El inventario Azure consultado no contiene un AKS de destino.
- HA PostgreSQL, pérdida de volumen Redis y recuperación con los RPO/RTO exigidos;
  un escritor activo sigue siendo el límite del motor.
- Matriz completa del artefacto final, contrato semántico exhaustivo de API,
  proveedor de pagos sandbox, ahorro conciliado y aceptación de seguridad/legal.

Activar persistencia no migra contadores previos de un Redis efímero. AOF no
sustituye copias ni replicación; los PVC retenidos requieren gestión de capacidad,
costes y eliminación explícita. Ver [OPERATIONS](../OPERATIONS.md).
