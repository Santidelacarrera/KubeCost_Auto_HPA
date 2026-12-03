# Compatibilidad local y contrato API — 2026-11-28

La madurez continúa en **Beta**. Esta pasada amplía las comprobaciones que pueden
ejecutarse localmente y corrige fallos encontrados; no acredita producción
desatendida. Continúa la [revisión del día 27](2026-11-27_CONTINUIDAD_PRODUCCION.md).
El [resumen verificable](evidence/production-20261128/summary.json) conserva
resultados, alcance, imágenes, fuentes y hashes de evidencia.

## API y correcciones

- Las 38 operaciones heredadas de OpenAPI tienen pruebas HTTP de sus respuestas
  o rechazos previstos. Se validan tipos y estructuras anidadas, campos nullable,
  las solicitudes de 15 POST operativos y los dos POST especiales: ejecución UI
  deshabilitada y webhook firmado. Las pruebas usan datos sintéticos.
- Los GET se verifican también con `X-API-Key`, sin credencial y con un tenant
  contradictorio. Los POST operativos verifican 401 y 403 antes del caso válido.
  El contrato declara ambos métodos de autenticación, errores JSON y el rechazo
  por cuota. El webhook conserva exclusivamente su autenticación por firma.
- El webhook declaraba y aceptaba `data.object: null` durante la validación, pero
  después intentaba consultar metadata sobre `None`. Ahora normaliza ese valor
  a un objeto vacío. La prueba verifica firma, repetición y rechazo de firma
  inválida sin contactar al proveedor ni realizar cobros.
- Un POST rechazado antes de leer su cuerpo podía cerrar el socket con datos
  pendientes y ocultar el 401 en Windows. El motor responde primero y descarta
  como máximo 64 KiB en 50 ms cuando el framing es inequívoco. No interpreta
  ni ejecuta ese cuerpo. Las pruebas verifican rechazos repetidos y liberación
  del único worker aunque el cliente mantenga abierta la conexión sin enviar el
  cuerpo. Los cuerpos grandes y ambiguos se cierran sin consumirlos.

La suite actual del motor pasó **251 pruebas sin omisiones**, con **87,11 % de
cobertura**, PostgreSQL/Redis desechables y OpenSSL disponibles. Este recuento
corresponde al motor, no a una repetición de las 17 comprobaciones del día 27.
La pasada de contrato HTTP separada pasó 55 pruebas; está incluida en esa suite.
También pasaron los cinco escenarios de fallo/recuperación del motor reconstruido:
SIGTERM, SIGKILL, pérdida de sesión PostgreSQL, desconexión de red y reinicio del
servidor PostgreSQL. El perfil Helm de producción con la imagen nueva pasó en Kind,
incluido el POST sin Bearer sobre mTLS. Son 257 pruebas Python distintas en esas
tres ejecuciones finales; no se suman los reintentos ni las 55 pruebas duplicadas.

## Compatibilidad del operador

Se ejecutaron suites contra API servers reales, con etcd 3.5.21, para Kubernetes
**1.33.4, 1.34.0, 1.35.0 y 1.36.0**, bajo el detector de carreras Go en Linux/amd64.
Cada suite completa tiene 104 resultados aprobados, incluidas subpruebas. El
resumen separa las suites originales de las repeticiones tras corregir la fixture
de 1.36: suite completa de 1.36 y los tres escenarios afectados en cada versión
anterior. Los binarios y sus versiones se verificaron con checksums oficiales.

El operador pasó además su suite con `-race`; el recolector pasó sus 10 resultados
Go con el mismo detector. No se atribuye instrumentación de carreras a subprocesos
que las pruebas compilan con sus propios flags. Envtest no ejecuta kubelet ni
scheduler: publica estado de pods y nodos desde las fixtures. Esta matriz verifica
API, reconciliación, resize, PDB, pausa y proceso manager; no reemplaza ensayos
del artefacto distribuido en clústeres gestionados con carga real.

CI queda preparado para las cuatro versiones, con checksums de API server/etcd,
salida JSON por versión, `pipefail` y un guard que rechaza fallos, omisiones o
evidencia sin pruebas completas. Se probó ese guard con una corrida real y tres
casos negativos. Actionlint pasó; el workflow no se ejecutó en GitHub.

## Imágenes y aislamiento

Se reconstruyó el motor y se verificó que sus 33 módulos Python coinciden con
los archivos actuales. El ensayo de la imagen usa autenticación y Redis reales:
el webhook firmado con objeto null se procesa, la deduplicación persiste al
reiniciar, una firma inválida devuelve 401 y la caída de Redis devuelve readiness
503 mientras health permanece 200. Los recursos locales de ese ensayo se limpian.

Las tres imágenes del perfil —operador, motor y Redis corregido— pasaron SBOM y
el filtro de vulnerabilidades HIGH/CRITICAL con corrección disponible usando la
base actualizada del día 28. Ese filtro no equivale a ausencia de vulnerabilidades
ni a un pentest. El resumen identifica los IDs exactos y la base usada.
Gitleaks no encontró secretos en los diez archivos de código/configuración
modificados en esta pasada; es un escaneo de su contenido actual, no del historial.

Se eliminaron los contenedores, volúmenes de caché y Kind temporales de la matriz.
El contexto predeterminado continúa en `kubecost-lab`. Se retienen las imágenes
verificadas y el builder local para revisión y reproducción.

No se creó infraestructura ni se modificaron GKE o AKS en esta pasada. La prueba
GKE del día 27 corresponde a su imagen anterior del motor y sigue siendo evidencia
histórica; no se presenta como aceptación de la imagen nueva.

## Reintentos conservados

El primer inicio del contenedor de matriz se adelantó a la exportación de la
imagen y no ejecutó pruebas. La siguiente corrida encontró que la copia aislada
omitía `docs/BENCHMARKS.md`, que utiliza una prueba del simulador. Se incorporó
esa fixture y se repitió el detector de carreras del operador; los logs originales
permanecen intactos.

La primera matriz encontró además tres fallos en 1.36: los pods de la fixture
estaban asignados a `node-a`, pero el laboratorio no registraba ese Node. El
validador de resize consulta ahora su plataforma y recursos allocatable
([implementación oficial de Kubernetes 1.36](https://raw.githubusercontent.com/kubernetes/kubernetes/v1.36.0/plugin/pkg/admission/podresize/admission.go)).
La fixture crea un Node Linux con capacidad publicada. Se conservan las aserciones
de resize y se añade una comprobación que exige rechazar una ampliación por encima
de su memoria disponible, manteniendo intactos los recursos aceptados previamente.
No se desactiva el admission controller ni se amplían permisos del operador.

La primera suite completa del motor reprodujo el cierre de conexión del POST y
omitió TLS porque el adaptador no añadía OpenSSL al PATH. Se corrigieron el cierre
y el adaptador; la repetición completa pasó sin omisiones. Una primera prueba de
liberación del worker consultaba health mientras aún estaba ocupado y tropezó con
el rechazo de sobrecarga del transporte; ahora comprueba su recuperación tras una
espera de 100 ms, manteniendo abierto el cliente original y un timeout de 2 s.

## Pendientes externos y de aceptación final

Siguen pendientes CI autenticado del contenido actual, protección de rama,
publicación y verificación de firmas/provenance del artefacto distribuido;
aceptación actual del operador en GKE/AKS y pruebas prolongadas con carga;
HA/recuperación de volúmenes con RPO/RTO medidos; cobertura semántica exhaustiva
de las demás rutas empresariales y formularios; proveedor de pagos en sandbox,
ahorro conciliado, pentest independiente y revisión legal/operativa.

El código y los ensayos locales permiten avanzar esos controles, pero no
sustituyen accesos, infraestructura de destino ni aceptaciones independientes.
