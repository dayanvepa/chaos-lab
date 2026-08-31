# Chaos Lab - Game Day Plan

Laboratorio de Chaos Engineering para validar la resiliencia de una arquitectura de microservicios desplegada en Kubernetes, utilizando OpenTelemetry, Prometheus, Jaeger y Chaos Mesh.

## Tabla de Contenidos

- [Descripción](#descripción)
- [Arquitectura](#arquitectura)
- [Requisitos Previos](#requisitos-previos)
- [Instalación](#instalación)
- [Hipótesis y Experimentos](#hipótesis-y-experimentos)
- [Ejecución](#ejecución)
- [Evidencias del Experimento 1](#-evidencias-del-experimento-1)
- [Métricas y Alertas](#métricas-y-alertas)
- [Resultados Esperados](#resultados-esperados)
- [Remediación](#remediación)
- [Referencias](#referencias)

## Descripción

Este laboratorio aplica los principios del **Chaos Engineering** para:
- Validar hipótesis sobre el comportamiento del sistema bajo condiciones adversas
- Identificar debilidades sistémicas antes de que ocurran en producción
- Fortalecer la resiliencia mediante observabilidad en tiempo real
- Implementar estrategias de remediación basadas en evidencia

## Arquitectura

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  service-a  │────▶│  service-b  │────▶│ data-service│
│  (FastAPI)  │     │  (FastAPI)  │     │  (puerto    │
│             │     │             │     │   8002)     │
└──────┬──────┘     └──────┬──────┘     └─────────────┘
       │                   │
       │                   ▼
       │            ┌─────────────┐
       │            │ PostgreSQL  │
       │            └─────────────┘
       │
       ▼
┌─────────────────────────────────────────┐
│      OpenTelemetry Collector            │
│  (Traces → Jaeger, Metrics → Prometheus)│
└─────────────────────────────────────────┘
       │                   │
       ▼                   ▼
┌─────────────┐     ┌─────────────┐
│   Jaeger    │     │ Prometheus  │
│  (Traces)   │     │  (Metrics   │
│             │     │  + Alerts)  │
└─────────────┘     └─────────────┘
```

### Componentes Principales

| Componente | Rol | Puerto |
|------------|-----|--------|
| **service-a** | API REST principal | 8000 |
| **service-b** | Servicio de inventario | 8001 |
| **data-service** | Servicio de datos críticos | 8002 |
| **PostgreSQL** | Base de datos | 5432 |
| **OTel Collector** | Recolector de telemetría | 4317/4318 |
| **Prometheus** | Métricas y alertas | 9090 |
| **Jaeger** | Trazas distribuidas | 16686 |
| **Chaos Mesh** | Inyección de caos | - |

## Requisitos Previos

- **Kubernetes** local (Docker Desktop, minikube, o kind)
- **kubectl** configurado
- **Chaos Mesh** instalado
- **Namespace** `chaos-lab` creado

### Verificar el entorno

```bash
# Verificar que Kubernetes está corriendo
kubectl cluster-info

# Verificar que Chaos Mesh está instalado
kubectl get pods -n chaos-mesh

# Verificar namespace chaos-lab
kubectl get namespace chaos-lab
```

## Instalación

### 1. Desplegar la arquitectura base

```bash
# Aplicar ConfigMaps
kubectl apply -f k8s/01-configmaps.yaml

# Desplegar servicios
kubectl apply -f k8s/02-deployments.yaml

# Verificar que todos los pods están Running
kubectl get pods -n chaos-lab
```

### 2. Configurar observabilidad

```bash
# Configurar OTel Collector
kubectl apply -f otel/collector-config.yaml

# Configurar Prometheus
kubectl apply -f prometheus/prometheus-config.yaml

# Verificar servicios de observabilidad
kubectl get svc -n chaos-lab | grep -E "prometheus|jaeger|otel"
```

### 3. Inicializar base de datos

```bash
# Port-forward a PostgreSQL
kubectl port-forward -n chaos-lab postgres-0 5432:5432 &

# Ejecutar script de inicialización
psql -h localhost -U app -d appdb -f init-db.sql
```

## Hipótesis y Experimentos

### Hipótesis 1: Latencia de Red en service-b

**Declaración**: Cuando inyectamos 150ms de latencia en `service-b`, esperamos que el p99 de latencia en `service-a` exceda 250ms y dispare la alerta `ChaosLatencyDetected`.

**Experimento 1**: NetworkChaos - Latencia bidireccional
- **Tipo**: Network delay
- **Blast radius**: 1 pod (mode: one)
- **Duración**: 5 minutos
- **Rollback**: Automático

### Hipótesis 2: Tasa de Error Elevada en data-service

**Declaración**: Cuando inyectamos 10% de errores HTTP 500 en `data-service`, esperamos que Prometheus detecte tasa de error > 5% y dispare `HighErrorRate5xx`.

**Experimento 2**: HTTPChaos Programado - Errores HTTP
- **Tipo**: HTTP error injection (500)
- **Blast radius**: Todos los pods de data-service
- **Duración**: Continuo (duty cycle 10%: 30s cada 5min)
- **Rollback**: Automático por Schedule

### Hipótesis 3: Anomalía Correlacionada

**Declaración**: Cuando ocurren simultáneamente latencia alta (p99 > 0.8s) y error rate > 3% por más de 90s, esperamos alerta `AIOpsCorrelatedAnomaly`.

**Experimento 3**: NetworkChaos Programado - Horario de oficina
- **Tipo**: Network delay + correlation
- **Blast radius**: 1 pod de service-b
- **Duración**: 5 minutos (10:00 AM y 2:00 PM, MON-FRI)
- **Rollback**: Automático

## ⚡ Ejecución

### Generar tráfico de prueba

```bash
kubectl apply -f traffic/traffic-service-a.sh
```

### Ejecutar Experimento 1 (NetworkChaos)

```bash
# Aplicar experimento
kubectl apply -f chaos-mesh/experiment-1-latency.yaml -n chaos-lab

# Verificar NetworkChaos activo
kubectl get networkchaos -n chaos-lab

# Monitorear en Prometheus
kubectl port-forward -n monitoring svc/prometheus 9090:9090
# Abrir http://localhost:9090/graph
```

### Ejecutar Experimento 2 (HTTPChaos + Schedules)

```bash
# Aplicar experimento con Schedules
kubectl apply -f chaos-mesh/experiment-2-http-error.yaml -n chaos-lab

# Verificar Schedules creados
kubectl get schedule -n chaos-lab

# Ver detalles del Schedule
kubectl describe schedule error-rate-data-service-10pct -n chaos-lab

# Verificar instancias activas de chaos
kubectl get httpchaos,podchaos,stresschaos -n chaos-lab
```

### Eliminar experimentos

```bash
# Eliminar Experimento 1
kubectl delete -f chaos-mesh/experiment-1-latency.yaml -n chaos-lab

# Eliminar Experimento 2 (elimina Schedule y futuras ejecuciones)
kubectl delete -f chaos-mesh/experiment-2-http-error.yaml -n chaos-lab

# Verificar limpieza
kubectl get schedule,httpchaos,networkchaos -n chaos-lab
```

## Evidencias del Experimento 1

Esta sección documenta la ejecución completa del **Experimento 1: NetworkChaos - Latencia en service-b**, mostrando el impacto observable en Prometheus y Jaeger.

### 1. Estado Inicial - Sistema en Estado Estable

#### Prometheus: Alertas Inactivas (Antes del Experimento)

![Prometheus Before](./images/Prometheus%20Before.png)

**Observaciones:**
- ✅ Todas las alertas en estado `Inactive` (31 inactivas)
- ✅ `ChaosLatencyDetected` configurada pero no disparada
- ✅ Sistema operando dentro de umbrales normales

#### Jaeger: Latencias Basales (~2-3ms)

![Jaeger Sin Caos](./images/Jagger%20Cuando%20no%20se%20ejecuta%20el%20Experimento.png)

**Observaciones:**
- ✅ Traces de `service-a` → `service-b` con latencias **muy bajas**: 1.58ms - 3.91ms
- ✅ Operación `call.service-b.inventory` responde en milisegundos
- ✅ Sin degradación observable en el flujo de requests

---

### 2. Inyección de Caos - Aplicación del Experimento

#### Comandos de Ejecución

![Ejecución Experimento 1](./images/Ejecucion%20de%20Experimento1.png)

**Comandos ejecutados:**
```bash
# Dry-run para validación
kubectl apply --dry-run=server \
  -f chaos-mesh/experiment-1-network-latency.yaml \
  -n chaos-lab

# Aplicación real del experimento
kubectl apply \
  -f chaos-mesh/experiment-1-network-latency.yaml \
  -n chaos-lab
```

**Resultado:**
- ✅ `networkchaos.chaos-mesh.org/latency-service-b-200ms` creado
- ✅ `workflow.chaos-mesh.org/experiment-1-with-verification` creado
- ✅ NetworkChaos activos: `inject-latency-gsnrf-khqlg`, `latency-service-b-200ms`

---

### 3. Detección Temprana - Alerta en Estado Pending

#### Prometheus: Alerta ChaosLatencyDetected PENDING

![Prometheus Pending](./images/Prometheus%20Pending%20Alerta.png)

**Observaciones:**
- ⚠️ Estado: **PENDING** (amarillo)
- ⚠️ Latencia p99 detectada: **2.40 segundos** (superior al umbral de 0.25s)
- ⏱️ Active Since: `2026-08-31T01:52:50.476432743Z`
- 📊 La alerta aún no cumple el tiempo mínimo de `for: 1m` para pasar a FIRING

**Query PromQL ejecutada:**
```promql
histogram_quantile(0.99, 
  sum by (le) (
    rate(otelcol_service_a_http_request_duration_seconds_bucket{
      endpoint="/order/{order_id}",
      exported_job="chaos-lab/service-a"
    }[2m])
  )
) > 0.25
```

---

### 4. Impacto Completo - Alerta Disparada

#### Prometheus: Alerta ChaosLatencyDetected FIRING

![Prometheus Firing](./images/Prometheus%20Firing%20Alerta.png)

**Observaciones:**
- 🔴 Estado: **FIRING** (rojo) - Alerta crítica activa
- 🔴 Latencia p99: **2.29 segundos** (9x superior al umbral)
- ⏱️ Active Since: `2026-08-31T01:52:50.476432743Z`
- ✅ La alerta superó el umbral temporal de `for: 1m`

**Annotations:**
- **Description**: "La latencia p99 del endpoint /order/{order_id} de service-a supera 250 ms"
- **Summary**: "Latencia anómala en service-a → service-b — Chaos Mesh activo"

**Labels activos:**
- `alertname=ChaosLatencyDetected`
- `experiment=chaos-mesh-network-latency`
- `severity=warning`

---

#### Jaeger: Latencias Elevadas Durante Caos (~400ms)

![Jaeger Durante Caos](./images/Jagger%20Durante%20Ejecucion%20Experimento.png)

**Observaciones:**
- 🔴 Traces de `service-a` → `service-b` con latencias **significativamente elevadas**: 389.31ms - 776.34ms
- 🔴 Incremento de **100x - 300x** respecto a latencia basal
- 📊 Distribución temporal muestra picos de latencia correlacionados con la inyección de NetworkChaos
- ✅ **No hay pérdida de requests**: todos los traces completan exitosamente (HTTP 200)

**Comparativa:**

| Métrica | Sin Caos | Durante Caos | Factor de Incremento |
|---------|----------|--------------|---------------------|
| Latencia mínima | 1.58ms | 389.31ms | 246x |
| Latencia máxima | 3.91ms | 776.34ms | 199x |
| Latencia promedio | ~2.5ms | ~450ms | 180x |

---

### 5. Validación de Hipótesis

**Hipótesis 1 Original:**
> "Cuando inyectamos 150ms de latencia en service-b, esperamos que el p99 de latencia en service-a exceda 250ms y dispare la alerta ChaosLatencyDetected."

**Resultados Obtenidos:**

| Métrica | Esperado | Obtenido | Estado |
|---------|----------|----------|--------|
| Latencia p99 | > 250ms | **2.29 segundos** | ✅ SUPERADO |
| Alerta disparada | ChaosLatencyDetected | **FIRING** | ✅ VALIDADO |
| Tiempo de detección | ~1 minuto | **~1 minuto** | ✅ CORRECTO |
| Pérdida de requests | 0% | **0%** | ✅ VALIDADO |
| Recuperación | < 30s post-caos | No medido aún | ⏳ PENDIENTE |

**Conclusión:**
- ✅ La **hipótesis es correcta**: la latencia inyectada en `service-b` se propaga upstream a `service-a`
- ✅ El sistema de **observabilidad funciona**: Prometheus detecta y alerta correctamente
- ✅ El sistema **mantiene disponibilidad**: no hay errores 5xx durante el caos
- ⚠️ **Debilidad sistémica confirmada**: sin circuit breaker, la latencia se amplifica en toda la cadena

---

## Métricas y Alertas

### Métricas Principales

```promql
# Latencia p99
histogram_quantile(0.99, 
  rate(otelcol_http_request_duration_seconds_bucket[2m])
)

# Tasa de error 5xx
rate(otelcol_http_requests_total{status=~"5.."}[5m]) / 
rate(otelcol_http_requests_total[5m])

# Throughput
rate(otelcol_service_b_http_requests_total[1m])
```

### Alertas Configuradas

| Alerta | Condición | Umbral | Severidad |
|--------|-----------|--------|-----------|
| **ChaosLatencyDetected** | p99 > 0.25s | 60s | warning |
| **HighErrorRate5xx** | error rate > 5% | 120s | warning |
| **AIOpsCorrelatedAnomaly** | p99 > 0.8s AND error > 3% | 90s | critical |

### Acceder a Dashboards

```bash
# Prometheus
kubectl port-forward -n monitoring svc/prometheus 9090:9090
# http://localhost:9090

# Jaeger
kubectl port-forward -n chaos-lab svc/jaeger 16686:16686
# http://localhost:16686

# Ver alertas activas
# http://localhost:9090/alerts
```

## Resultados Esperados

### Experimento 1 (NetworkChaos)
- ✅ Latencia p99 aumenta de ~100ms a 250-350ms
- ✅ Alerta `ChaosLatencyDetected` dispara después de 1 minuto
- ✅ Recuperación a latencia basal < 30 segundos post-caos
- ✅ No pérdida de requests (100% completitud)

### Experimento 2 (HTTPChaos)
- ✅ Pulsos de error cada 5 minutos durante 30s
- ✅ Tasa de error salta a ~100% durante pulsos
- ✅ Alerta `HighErrorRate5xx` dispara tras 2 pulsos
- ✅ Recuperación automática entre pulsos

### Experimento 3 (Schedule Business Hours)
- ✅ Caos solo ejecuta en horario laboral (10AM/2PM MON-FRI)
- ✅ Latencia correlacionada observable en traces
- ✅ Sin ejecución fuera de horario programado

## 🛠️ Remediación

### Debilidades Identificadas

1. **❌ Sin circuit breaker en service-a**
   - **Impacto**: Reintentos infinitos amplifican congestión
   - **Remediación**: Implementar Hystrix/resilience4j con timeout 500ms

2. **❌ Sin rate-limiting en data-service**
   - **Impacto**: No rechaza gracefully requests excesivos
   - **Remediación**: Token bucket con límite 100 req/s por pod

3. **❌ Replicas = 1 (punto único de fallo)**
   - **Impacto**: Caos afecta 100% del tráfico
   - **Remediación**: Escalar a 3 pods + PodDisruptionBudget (minAvailable: 2)

4. **❌ Sin autoscaling automático**
   - **Impacto**: Escalada manual ante degradación
   - **Remediación**: HPA basado en p99 > 500ms o error_rate > 1%

### Implementar Circuit Breaker (Ejemplo)

```python
# service-a/main.py
from pybreaker import CircuitBreaker

breaker = CircuitBreaker(
    fail_max=5,
    timeout_duration=10,
    reset_timeout=30
)

@breaker
def call_service_b(product_id):
    return requests.get(f"http://service-b:8001/inventory/{product_id}")
```

### Escalar réplicas

```bash
kubectl scale deployment service-a --replicas=3 -n chaos-lab
kubectl scale deployment service-b --replicas=3 -n chaos-lab
kubectl scale deployment data-service --replicas=3 -n chaos-lab
```

## Referencias

1. **OpenTelemetry Authors. (2024).** OpenTelemetry Specification: Traces, Metrics, and Logs. Recuperado de https://opentelemetry.io/docs/

2. **Jaeger.** Architecture Documentation. https://www.jaegertracing.io/docs/architecture/

3. **Rosenthal, C., & Hochstein, L. (2017).** Chaos Engineering: Building Confidence in System Behavior through Experiments. O'Reilly Media.

4. **Beyer, B., Jones, C., Petoff, J., & Murphy, N. R. (2016).** Site Reliability Engineering: How Google Runs Production Systems. O'Reilly Media.

5. **Chaos Mesh Authors. (2024).** Chaos Mesh Documentation: HTTPChaos, NetworkChaos, and Scheduling. Recuperado de https://chaos-mesh.org/docs/

6. **Prometheus Authors. (2024).** Prometheus Documentation: Querying, Alerting, and Best Practices. Recuperado de https://prometheus.io/docs/

7. **Nygard, M. T. (2018).** Release It! Design and Deploy Production-Ready Software (2nd ed.). Pragmatic Bookshelf.


---

## Grupo

- Dayan Velásquez
- Anuar Edilson Vargas Calderon

**Universidad de la Sabana** - Observabilidad en Ambientes Productivos

Agosto 2026
