# Gate de Release Candidate

No etiquetar ni publicar una nueva versión candidata hasta cerrar los pendientes aplicables. Esta rama no despliega producción.

El 2026-11-30 se instaló el paquete Helm en Kubernetes 1.33.4 con un registro privado. En las tres revisiones se comprobó la imagen que ejecutaba cada pod. La actualización y la reversión conservaron los dos volúmenes, el registro del motor y la cuota de Redis. [Evidencia del chart en Kind AMD64](reports/evidence/packaged-chart-kind-20261130/summary.json)

Revisión del 2026-11-30. El chart ensayado conserva las imágenes por digest incluso si cambia una etiqueta. El registro local permitió comprobar cuatro firmas y el rechazo de una clave ajena. La prueba de PostgreSQL comprueba los eventos confirmados de dos clientes antes de reintentar las escrituras interrumpidas. [Resultados y límites del ensayo](reports/evidence/production-20261130/summary.json)

Revisión del 2026-11-29. El [ensayo de PostgreSQL replicado](reports/evidence/postgres-promotion-20261129/summary.json)
verifica la promoción explícita de una réplica física tras perder el primario y su volumen,
y la reconstrucción de una segunda copia síncrona. Los tiempos corresponden al laboratorio local.

Seguimiento del 2026-11-28. La [evidencia de recuperación y publicación](reports/evidence/recovery-release-20261128/summary.json)
registra la pérdida completa de un volumen Redis desechable, restauración SQLite
con SHA-256 y verificación de las tres imágenes locales. El ensayo de publicación
comprueba el chart empaquetado y las referencias de imagen del perfil de producción.

Revisión del 2026-11-28: [compatibilidad local y contrato API](reports/2026-11-28_COMPATIBILIDAD_Y_API.md).
El motor pasó 251 pruebas sin omisiones, incluido el contrato de las 38
operaciones heredadas. La imagen nueva fue comprobada localmente; la aceptación
GKE anterior no corresponde a ese nuevo artefacto.

Revisión del 2026-11-27: [durabilidad, recuperación y ensayo de producción](reports/2026-11-27_CONTINUIDAD_PRODUCCION.md).
Incluye Redis con AOF/PVC e imagen corregida, recuperación tras caída del servidor
PostgreSQL y rechazo de una identidad de servicio vacía. Los reintentos fallidos
se conservan y las imágenes finales se identifican por ID.

Revisión anterior del 2026-11-26: [preparación para producción y ensayo GKE](reports/2026-11-26_REVISION_PRODUCCION.md).
La API del motor pasó una prueba aislada en GKE con las imágenes actuales; no
se instaló otro operador ni se cambiaron CRDs o workloads existentes. La madurez
general sigue siendo Beta y los gates productivos pendientes siguen abiertos.

Seguimiento del 2026-11-26: [cierre de preparación local](reports/2026-11-26_PREPARACION_LOCAL.md).
El verificador incorpora integración Go/Python, restauración de un archivo PostgreSQL
en otro servidor y persistencia de la consola en Compose. CI ejecuta las dos
últimas pruebas dentro de `operational-smoke`. La validación local y la ejecución
remota de ese workflow son evidencias distintas.

Seguimiento local del 2026-11-19: [resultados y pendientes](reports/2026-11-19_CIERRE_LOCAL.md).
El resultado local no sustituye CI remoto, pruebas prolongadas ni aceptación productiva.

La [revisión adicional de seguridad](reports/2026-11-19_REVISION_SEGURIDAD_FUNCIONAL.md)
registra los fallos reproducidos, sus correcciones y los nuevos controles HTTP,
TLS, de recomendaciones, de importación financiera y del recolector.

- [x] Rama independiente; baseline y diferencias registradas.
- [x] Eliminar éxito/ahorros ficticios de la consola principal y dashboard API.
- [x] Pruebas de módulos empresariales, API HTTP real y navegador local.
- [x] Correcciones del planificador, scopes, tenant admin, ACK persistente y drenado protegido.
- [x] Laboratorio Kind: resize sin reinicio y ciclo Helm, con límites documentados.
- [x] Pipeline incorpora cobertura, navegador, Redis y laboratorio con artefactos.
- [x] Perfil estricto de producción: mTLS, autenticación, tenant, Redis fail-closed y persistencia verificados en Kind y para el motor aislado en GKE.
- [x] Operador sin acceso a la clave privada TLS del servidor; Redis no desaloja contadores bajo presión en el perfil de producción.
- [x] Terraform corregido, validado y probado con dos planes simulados; valores por defecto aceptados por Helm. No se ejecutó un apply.
- [x] El workflow de publicación exige CI y supply-chain; sintaxis validada localmente. Su ejecución remota sigue pendiente.
- [ ] Pipeline remoto de los cambios actuales y branch protection confirmados. El historial público del commit base contiene una corrida fallida en `operational-smoke`; sus logs requieren autenticación.
- [ ] Validación de evacuación asistida en GKE y AKS, recuperación tras fallo del proceso y ejecución automática. La evacuación asistida de Deployments sin estado ya se prueba en Kind con un PDB.
- [x] PostgreSQL real, usuarios, retención y cuotas existentes verificados localmente sin omisiones.
- [x] Restauración de archivo PostgreSQL en otro servidor desechable, aislamiento de tenants, versiones y reaplicación de revocaciones (2026-11-26).
- [x] Consola Compose con Redis, autenticación y estado conservado al recrear el motor (2026-11-26).
- [x] Carrera de `resourceVersion` del cordón corregida, once regresiones y evacuación/recuperación real repetida en Kind (2026-11-26).
- [x] Failover local con estado persistido y nuevas escrituras tras SIGTERM, SIGKILL y pérdida de la sesión PostgreSQL.
- [x] Recuperación tras SIGKILL/reinicio del servidor PostgreSQL sobre su volumen, un solo escritor y revocaciones conservadas (2026-11-27).
- [x] Cuota Redis y TTL conservados tras SIGKILL; producción usa AOF síncrono y PVC retenido. Imagen Redis corregida y escaneada (2026-11-27).
- [x] Recuperación local de Redis en un volumen nuevo, con cuota por tenant y vencimiento exacto conservados. Restauración SQLite con hash de origen verificado antes de reaplicar revocaciones. [Procedimiento operativo](OPERATIONS.md#recover-the-bundled-redis-after-loss-of-its-pvc)
- [x] PostgreSQL 17 local con dos volúmenes independientes, primario aislado antes de la promoción, revocaciones conservadas y réplica de reemplazo sincronizada (2026-11-29).
- [ ] HA productiva en la infraestructura de destino, promoción automática con aislamiento del primario, objetivos RPO/RTO bajo carga y límites comerciales completos. El runtime sigue siendo de un solo escritor activo.
- [ ] Contrato OpenAPI exhaustivo de rutas heredadas y formularios empresariales completos.
- [x] Esquemas y autenticación comprobados por HTTP para las 38 operaciones heredadas; firma/replay del webhook y rechazo de ejecución UI incluidos (2026-11-28). Los formularios y la cobertura semántica empresarial completa siguen pendientes.
- [ ] Validar en destino los artefactos publicados en GHCR. Kind cubre el chart de trabajo, la actualización desde `v0.1.0` y la instalación, actualización de configuración y reversión del paquete local con imágenes por digest.
- [x] Repetir upgrade desde `v0.1.0`, rollback, conservación del PVC y resize sin reinicio con el árbol de trabajo local (2026-11-19).
- [x] Matriz API local en Kubernetes 1.33.4/1.34.0/1.35.0/1.36.0 con envtest y detector de carreras; corrección de fixture de nodos y rechazo de resize fuera de capacidad (2026-11-28).
- [ ] Matriz completa del artefacto distribuido: arquitecturas y clústeres gestionados con carga real. La matriz API local no cierra ese gate.
- [ ] GKE y AKS independientemente aprobados; soak prolongado.
- [x] Escaneo del historial local con Gitleaks: 131 commits; dos falsos positivos revisados y excluidos por fingerprint exacto.
- [x] `govulncheck` del operador y recolector: ninguna vulnerabilidad alcanzable tras exigir Go 1.27.4 en el recolector.
- [ ] Pentest externo y cierre de hallazgos relevantes.
- [x] Ensayo OCI en registro local con tres índices y seis manifiestos, SBOM y procedencia por arquitectura, escaneos y firmas con clave efímera. Helm asignó a cada workload la imagen verificada por digest.
- [ ] Validación de Redis en ARM64 nativo, firmas de la versión mediante la identidad de GitHub y verificación independiente de los artefactos publicados.
- [x] SBOMs, IDs inmutables, hashes y filtro HIGH/CRITICAL corregible de las dos imágenes locales; ensayo sin publicación `v0.2.1` (2026-11-19).
- [ ] Piloto y conciliación financiera atribuible aceptados; benchmark sin afirmaciones no probadas.
- [ ] Contratos/DPA/privacidad/SLA revisados por abogados y soporte operativo financiado.

Reproducir verificación local: `python hack/verify_enterprise.py --browser --integration`.
Añadir `--services --operational --output .local-validation/NEW` con
`KCA_TEST_POSTGRES_DSN` y `TEST_REDIS_URL` de servicios aislados. Laboratorio de
upgrade: `python hack/local_enterprise_lab.py`. Los runners devuelven un código
distinto de cero ante fallos y ante evidencia JUnit ausente, inválida o sin pruebas.
Los checks de navegador solicitados y los modos de servicios/operación rechazan
omisiones. El informe conserva los reintentos en directorios separados.
