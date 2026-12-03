# Preparación local — 2026-11-26

Base: `8283386dc6d9bced15c3cbeace53b1df67c4e7cd`, con cambios locales.
Madurez: **Beta, apta para evaluación local y piloto supervisado**. La aceptación
de producción del árbol actual sigue pendiente.

## Cambios

- Compose sirve `web/app.html` y sus activos desde un montaje de solo lectura.
  El motor usa Redis y SQLite persistente en `engine-data`. Recrear el motor
  conserva el estado; eliminar los volúmenes explícitamente lo borra.
- La imagen prepara `/data` para el usuario sin privilegios. Los puertos del
  stack local se enlazan a `127.0.0.1`, con puertos configurables. La salud de
  Compose consulta `/readyz`, que verifica las dependencias.
- La prueba de Compose usa un proyecto desechable y puertos dinámicos: verifica
  consola, activos, rechazo de acceso sin credencial, registro real de un clúster
  y conservación del registro al recrear el motor. Limpia sus contenedores,
  imágenes y volúmenes al terminar.
- `verify_enterprise.py --integration` incorpora los controladores Go con el
  motor Python real. `--operational` incorpora además restauración de un archivo
  PostgreSQL en otro servidor y la prueba de Compose. CI ejecuta ambas junto a
  las pruebas operativas existentes y conserva JUnit.
- El verificador rechaza evidencia JUnit ausente, malformada, vacía o con errores,
  aunque el proceso termine con código cero. Una omisión del navegador solicitado
  también hace fallar el resultado. Once pruebas cubren estos controles y los
  controles previos de omisiones y errores de procesos.
- Instalación, limitaciones y estado distinguen el operador histórico de la API
  empresarial actual. El autodiagnóstico deja de decir que no existe ejecutor
  asistido: identifica la aceptación en clúster gestionado como pendiente.
- El laboratorio reprodujo una carrera real del ejecutor asistido: un heartbeat
  del nodo adelantaba `resourceVersion` entre el preflight y el cordón, provocando
  el rechazo del parche. El ejecutor relee el nodo y permite hasta tres intentos
  con precondiciones atómicas de UID y versión. Rechaza cambios de identidad,
  propietario, opt-in, especificación, condiciones, capacidad o borrado; un
  resultado ambiguo solo se confirma si coincide con toda la reserva esperada.
  Once regresiones verifican esas restricciones y el límite de intentos.

## Validación

El [resumen versionable](evidence/readiness-20261126/summary.json) contiene los
resultados finales, hashes de evidencia e identificadores inmutables de imagen.
Los logs completos permanecen en `.local-validation/readiness-current-20261126/`
y los artefactos de imagen en `.local-validation/readiness-images-final-20261126/`.

El motor pasó 208 pruebas sin omisiones, con 85,59 % de cobertura. Tras actualizar
el texto de su autodiagnóstico, las 20 pruebas de API empresarial y GPU/GreenOps/
GameDay volvieron a pasar. Los controles de Helm, JavaScript, Ruff y sintaxis YAML
de workflows también pasaron.

La ejecución integrada original conserva **un fallo de evacuación y cinco pruebas
operativas aprobadas** en su JUnit y resultado global. Tras corregir la carrera,
se repiten la prueba Kind afectada y los checks locales que incluyen sus nuevas
regresiones. No se presenta la ejecución original como una pasada limpia.
Backup, benchmarks y controles del verificador/ejecutor pasaron 32 pruebas tras
la corrección. La restauración PostgreSQL y Compose pasaron una prueba cada uno.
La repetición de Kind pasó en 153,17 segundos: verificó bloqueo por PDB,
reubicación de dos pods, cordón y recuperación repetible de una reclamación
interrumpida. Los cuatro escenarios de failover y Alertmanager habían pasado
en la ejecución original. Son **250 pruebas Python efectivas aprobadas**, sumando
los grupos corregidos y evitando contar otra vez sus ejecuciones anteriores;
no fueron 250 pruebas en una única pasada limpia.

| Comprobación | Resultado final |
|---|---|
| Motor, con PostgreSQL real y TLS | 208 pruebas, sin omisiones; 85,59 % de cobertura |
| Backup, benchmarks, verificador y concurrencia del cordón | 32 pruebas, sin omisiones |
| Navegador y Redis real | 1 prueba cada uno |
| Kind, Alertmanager y cuatro fallos del motor | 6 pruebas; Kind aprobado tras corregir la carrera |
| Restauración PostgreSQL y persistencia Compose | 1 prueba cada uno |
| Go, integración Go/Python y vet | Aprobados en los 36 paquetes del operador |
| Recolector de auditoría, Helm, JavaScript y Ruff | Aprobados |
| SBOM y filtro de vulnerabilidades de ambas imágenes | Aprobados |

Los SBOM y escaneos del operador y de la imagen nueva del motor pasaron: cero
vulnerabilidades HIGH/CRITICAL con corrección disponible según la base Trivy
actualizada el 2026-11-26, válida hasta el 2026-11-27. Esto describe el filtro del
escaneo; no equivale a un pentest ni a ausencia de toda vulnerabilidad.

Se conservó el intento interrumpido en
`.local-validation/readiness-images-20261126/`: había seleccionado una caché de
noviembre 16 e iniciado una descarga. La ejecución final utilizó la caché ya
disponible y vigente de `.local-validation/artifacts-20261126/cache/`, sin omitir
la comprobación de actualización ni cambiar el filtro de vulnerabilidades.

## Reproducción

Instalar las dependencias de [INSTALL.md](../INSTALL.md) y ejecutar:

```sh
python hack/verify_enterprise.py --browser --integration --services --operational --output .local-validation/NEW
```

`KCA_TEST_POSTGRES_DSN` y `TEST_REDIS_URL` deben apuntar a servicios aislados.
La ejecución de este informe creó dependencias desechables en loopback, con una
contraseña PostgreSQL efímera; no usó bases de otros proyectos. El resto de las
pruebas operativas crea y limpia sus propios recursos Docker/Kind.

Para analizar las imágenes locales con una caché vigente:

```sh
python hack/verify_release_artifacts.py --engine-image kubecost-auto-hpa-engine:readiness-20261126 --cache-dir .local-validation/artifacts-20261126/cache --output .local-validation/IMAGES-NEW
```

## Pendientes de producción

- CI remoto del contenido actual y protección de rama: GitHub CLI no tiene una
  sesión autenticada. La modificación del workflow no demuestra su ejecución.
- Aceptación independiente en GKE y AKS, carga real prolongada, recuperación de
  PostgreSQL en producción y matriz de compatibilidad del artefacto publicado.
- Validación del proveedor de pagos en sandbox y aceptación de límites comerciales.
- Piloto con ahorro atribuible conciliado contra facturas.
- Evaluación independiente de seguridad y revisión de los borradores contractuales.
- Firmas y provenance de una publicación real, pendientes de la aceptación de
  release. No se creó una etiqueta ni se publicaron imágenes.

Los formularios y contratos tipados todavía pueden ampliarse; disponer de 61
rutas OpenAPI y pruebas de contrato no acredita exhaustividad semántica de cada
campo. No se declara completado todo el roadmap empresarial.
