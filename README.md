# Laboratorio Integrador U3 — Observabilidad End-to-End en Kubernetes Local

Implementación de un sistema observable de nivel productivo en Kubernetes local, integrando métricas, logs, trazas, AIOps, seguridad de runtime/red y resiliencia con caos controlado.

> **Autores**
> - Dayan Velásquez
> - Anuar Edilson Vargas Calderon


## Tabla de contenido

- [1. Introducción y objetivos](#1-introducción-y-objetivos)
- [2. Arquitectura del laboratorio](#2-arquitectura-del-laboratorio)
- [3. Requisitos](#3-requisitos)
- [4. Despliegue rápido (local)](#4-despliegue-rápido-local)
- [5. Módulo A — Arquitectura observable](#5-módulo-a--arquitectura-observable)
- [6. Módulo B — AIOps](#6-módulo-b--aiops)
- [7. Módulo C — Network & Security Observability](#7-módulo-c--network--security-observability)
- [8. Módulo D — Chaos Engineering y resiliencia](#8-módulo-d--chaos-engineering-y-resiliencia)
- [9. Módulo E — Autoevaluación de madurez](#9-módulo-e--autoevaluación-de-madurez)
- [10. Dashboards y observación operativa](#10-dashboards-y-observación-operativa)
- [11. Resultados consolidados](#11-resultados-consolidados)
- [12. Problemas comunes y solución](#12-problemas-comunes-y-solución)
- [13. Referencias](#13-referencias)

## 1. Introducción y objetivos

Este laboratorio implementa una arquitectura observable completa en **Kubernetes local** (sin dependencias activas de GCP/AWS), emulando capacidades multi-nube con herramientas open source.

### Objetivo general

Demostrar la integración de seis dominios de observabilidad:
1. Arquitectura observable
2. AIOps
3. Network Observability
4. Security Observability
5. Chaos Engineering
6. Madurez de observabilidad

### Objetivos específicos

- Instrumentar 3 microservicios con OpenTelemetry (métricas, logs, trazas).
- Detectar anomalías con baseline dinámico y correlación para reducir ruido.
- Validar observabilidad de seguridad y red con Falco + Cilium/Hubble (o fallback Linkerd).
- Ejecutar experimentos de caos con objetivo **MTTD < 2 min**.
- Evaluar madurez actual y proponer roadmap de mejora.

### Alcance y limitaciones

- **Alcance:** observabilidad de aplicación, infraestructura, seguridad, red, AIOps y resiliencia.
- **Limitación:** se trabaja en entorno local emulado por restricción presupuestaria cloud.

## 2. Arquitectura del laboratorio

El laboratorio usa el namespace `chaos-lab` con 3 capas: aplicación, observabilidad y resiliencia/seguridad.

### Componentes principales

| Componente | Rol | Puerto / Namespace | Archivo clave |
|---|---|---|---|
| `service-a` | API principal | `8000` | `service-a/main.py` |
| `service-b` | Inventario | `8001` | `service-b/main.py` |
| `data-service` | Datos críticos | `8002` | `data-service/main.py` |
| PostgreSQL (Cloud SQL emulado) | Persistencia principal | `5432` | `base/02-deployments-local.yaml` |
| PostgreSQL RDS emulado | Persistencia secundaria | `5432` | `base/02-deployments-local.yaml` |
| OTel Collector | Hub de telemetría | `4317/4318/8888/8889` | `otel-collector/collector-config-local.yaml` |
| Prometheus | Métricas y alertas | `9090` | `monitoring/prometheus-config-local.yaml` |
| Alertmanager | Routing/inhibición | `9093` | `monitoring/alertmanager-config-local.yaml` |
| Jaeger | Trazas distribuidas | `16686` | `base/02-deployments-local.yaml` |
| Grafana | Visualización | `3000` | `base/04-aiops-local.yaml` |
| Chaos Mesh | Inyección de fallos | `chaos-mesh` ns | `chaos-mesh/*.yaml` |
| Falco + Falcosidekick | Seguridad runtime | `falco` ns | `monitoring/falco-values-local.yaml` |
| Cilium/Hubble (opcional) | Observabilidad de red eBPF | `kube-system` | `monitoring/cilium-values-local.yaml` |

## 3. Requisitos

- Kubernetes local (Docker Desktop, minikube o kind)
- `kubectl`, `helm`
- Recursos sugeridos: mínimo 4 CPU / 8 GB RAM

Validación rápida:

```bash
kubectl cluster-info
kubectl get ns
helm version
```

## 4. Despliegue rápido (local)

### 4.1 Base del laboratorio

```bash
kubectl apply -f base/00-namespace-rbac.yaml
kubectl apply -f base/01-configmaps-local.yaml
kubectl apply -f base/02-deployments-local.yaml
kubectl apply -f base/03-linkerd-policy-local.yaml
```

### 4.2 Observabilidad (Prometheus, Alertmanager, Grafana)

```bash
kubectl apply -f monitoring/prometheus-config-local.yaml
kubectl apply -f monitoring/alertmanager-config-local.yaml
kubectl apply -f monitoring/grafana-provisioning-local.yaml
kubectl apply -f monitoring/grafana-dashboard-aiops-local.yaml
kubectl apply -f monitoring/grafana-dashboard-security-local.yaml
kubectl apply -f monitoring/grafana-dashboard-otel-lab-local.yaml
kubectl apply -f base/04-aiops-local.yaml
```

### 4.3 Verificación de estado

```bash
kubectl get pods -n chaos-lab
kubectl rollout status deploy/prometheus -n chaos-lab
kubectl rollout status deploy/grafana -n chaos-lab
```

## 5. Módulo A — Arquitectura observable

### Implementación

- Instrumentación OpenTelemetry en los 3 microservicios.
- Enriquecimiento con atributos Kubernetes (`k8sattributes`) y malla (`service.mesh=linkerd`) en Collector.
- Convenciones DB semánticas en spans (`db.system`, `db.statement`, `db.user`, etc.).

### Métricas clave reales del entorno

- `otelcol_service_a_http_requests_total`
- `otelcol_service_b_http_requests_total`
- `otelcol_data_requests_total`
- `otelcol_service_a_http_request_duration_seconds_bucket`
- `otelcol_service_b_http_request_duration_seconds_bucket`
- `otelcol_service_a_service_b_calls_total`

## 6. Módulo B — AIOps

### Capacidades implementadas

- Baseline dinámico y desviación estándar para error-rate (`baseline + 2σ`).
- Correlación de síntomas (error rate + latencia p99) para elevar severidad.
- Alertmanager con grouping, inhibition y routing por severidad.

### Reglas destacadas

- `ErrorRateStaticThreshold`
- `ErrorRateAnomalyDetected`
- `AIOpsCorrelatedAnomaly`
- `HighBurnRate_PAGE`
- `ChaosLatencyDetected`

## 7. Módulo C — Network & Security Observability

### 7.1 Integración de Falco (runtime security)

```bash
helm repo add falcosecurity https://falcosecurity.github.io/charts
helm repo update
helm upgrade --install falco falcosecurity/falco \
  -n falco --create-namespace \
  -f monitoring/falco-values-local.yaml
```

### 7.2 Integración de Trivy Operator (CVEs)

```bash
helm repo add aqua https://aquasecurity.github.io/helm-charts/
helm repo update
helm upgrade --install trivy-operator aqua/trivy-operator \
  -n trivy-system --create-namespace \
  -f monitoring/trivy-operator-values-local.yaml
```

### 7.3 Integración de Cilium/Hubble (si Cilium ya existe)

```bash
helm repo add cilium https://helm.cilium.io
helm repo update
helm upgrade --install cilium cilium/cilium \
  -n kube-system \
  -f monitoring/cilium-values-local.yaml
```

> Si tu clúster no usa Cilium como CNI, se mantiene **fallback no disruptivo** con métricas de Linkerd + reglas de Prometheus del Módulo C.

### 7.4 Automatización del módulo C

```bash
chmod +x scripts/setup-module-c-local.sh
./scripts/setup-module-c-local.sh
```

## 8. Módulo D — Chaos Engineering y resiliencia

### Experimento 1 — Latencia en `service-b`

```bash
kubectl apply -f chaos-mesh/experiment-1-network-latency.yaml -n chaos-lab
```

Resultado esperado: incremento de p99 y alerta `ChaosLatencyDetected` en ~1 minuto.

### Experimento 2 — Error rate en `data-service`

```bash
kubectl apply -f chaos-mesh/experiment-2-http-error.yaml -n chaos-lab
```

Incluye `HTTPChaos` programado (10% duty cycle), además de `PodChaos` y `StressChaos` para escenarios de resiliencia.

### Tráfico de prueba

```bash
bash run-traffic/traffic-service-a.sh
```

## 9. Módulo E — Autoevaluación de madurez

Archivo: `maturity-assessment.md`

- **Puntaje actual:** 3.5/5
- **Meta 3 meses:** 4.5/5
- **Dominios evaluados:** instrumentación, collection, storage/querying, visualización, alerting/automation, security/compliance, incident response, resiliencia/chaos.

## 10. Dashboards y observación operativa

### Acceso local

```bash
kubectl port-forward -n chaos-lab svc/prometheus-svc 9090:9090
kubectl port-forward -n chaos-lab svc/grafana-svc 3000:3000
kubectl port-forward -n chaos-lab svc/jaeger-svc 16686:16686
```

- Prometheus: http://localhost:9090
- Grafana: http://localhost:3000 (`admin` / `admin123`)
- Jaeger: http://localhost:16686

### Dashboards incluidos

- `monitoring/grafana-dashboard-aiops-local.yaml`
- `monitoring/grafana-dashboard-security-local.yaml`
- `monitoring/grafana-dashboard-otel-lab-local.yaml` (dashboard integrador principal)

## 11. Resultados consolidados

- Arquitectura observable de extremo a extremo desplegada localmente.
- AIOps con correlación y reducción de ruido operacional.
- Observabilidad de seguridad y red operativa (Falco + Cilium/Hubble o fallback).
- Validación de caos con evidencia de detección temprana (objetivo MTTD < 2 min).
- Línea base de madurez definida (3.5/5) con roadmap para evolución.

## 12. Problemas comunes y solución

### Falco falla por claves deprecadas (`falco.grpc`, `falco.grpc_output`)

Algunas versiones del chart rechazan esas claves. Si ocurre, fija una versión compatible del chart o actualiza los valores según la versión instalada:

```bash
helm search repo falcosecurity/falco --versions | head -20
```

### No aparecen métricas de seguridad en Grafana

1. Verifica pods en `falco`, `trivy-system`, `chaos-lab`.
2. Confirma `scrape_configs` en `monitoring/prometheus-config-local.yaml`.
3. Reinicia Prometheus y Grafana:

```bash
kubectl rollout restart deploy/prometheus -n chaos-lab
kubectl rollout restart deploy/grafana -n chaos-lab
```

### HTTPChaos no dispara alerta

- Asegura tráfico activo durante los pulsos de chaos.
- Valida presencia de recursos:

```bash
kubectl get schedule,httpchaos,podchaos,stresschaos -n chaos-lab
```

## 13. Referencias

1. Beyer, B., Jones, C., Petoff, J., & Murphy, N. R. (2016). *Site Reliability Engineering*. O'Reilly.
2. Rosenthal, C., & Hochstein, L. (2017). *Chaos Engineering*. O'Reilly.
3. OpenTelemetry Authors. (2024). https://opentelemetry.io/docs/
4. Jaeger Authors. (2024). https://www.jaegertracing.io/docs/
5. Chaos Mesh Authors. (2024). https://chaos-mesh.org/docs/
6. Prometheus Authors. (2024). https://prometheus.io/docs/
7. Falco Authors. (2024). https://falco.org/docs/
8. Linkerd Authors. (2024). https://linkerd.io/docs/
9. Grafana Labs. (2024). https://grafana.com/docs/
10. CNCF Observability TAG. (2024). *Observability Foundation Blueprint*.
