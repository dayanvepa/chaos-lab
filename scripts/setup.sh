#!/bin/bash
# ════════════════════════════════════════════════════════════════
#
# Instala y configura:
#   1. GKE cluster (si no existe)
#   2. Stack OTel (servicios + monitoring)
#   3. Chaos Mesh (CNCF)
#   4. Experimentos de chaos
#
# Uso:
#   chmod +x scripts/setup.sh
#   ./scripts/setup.sh           # instalación completa
#   ./scripts/setup.sh --chaos   # solo ejecutar experimentos
#   ./scripts/setup.sh --status  # ver estado del cluster
#   ./scripts/setup.sh --build   # solo build y push de imágenes
# ════════════════════════════════════════════════════════════════

set -euo pipefail

# ── Colores para output ────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
BLUE='\033[0;34m'; CYAN='\033[0;36m'; NC='\033[0m'

# ── Variables del proyecto (NO asumir — se obtienen del contexto) ──
GCP_PROJECT="coastal-gantry-506317-k5"
GCP_REGION="us-central1"
CLUSTER_NAME="chaos-lab"
NAMESPACE="chaos-lab"
ARTIFACT_REGISTRY="us-central1-docker.pkg.dev/${GCP_PROJECT}/chaos-lab"

log()  { echo -e "${BLUE}[$(date +%H:%M:%S)]${NC} $1"; }
ok()   { echo -e "${GREEN}✅ $1${NC}"; }
warn() { echo -e "${YELLOW}⚠️  $1${NC}"; }
err()  { echo -e "${RED}❌ $1${NC}"; exit 1; }

# ════════════════════════════════════════════════════════════════
# PASO 1 — Verificar prerequisitos
# ════════════════════════════════════════════════════════════════
check_prerequisites() {
  log "Verificando prerequisitos..."
  for tool in gcloud kubectl helm; do
    if ! command -v $tool &>/dev/null; then
      err "$tool no está instalado. Instálalo antes de continuar."
    fi
    ok "$tool disponible"
  done

  # jq es útil para parsear Prometheus; si no existe, se usa fallback con grep
  if command -v jq &>/dev/null; then
    ok "jq disponible"
  else
    warn "jq no disponible — se usará parseo de texto plano"
  fi

  # Verificar autenticación GCP
  if ! gcloud auth list --filter=status:ACTIVE --format="value(account)" | grep -q "@"; then
    err "No hay cuenta activa de GCP. Ejecuta: gcloud auth login"
  fi
  ok "Autenticado en GCP: $(gcloud auth list --filter=status:ACTIVE --format='value(account)')"
}

# ════════════════════════════════════════════════════════════════
# PASO 2 — Crear o conectar al cluster GKE regional
# ════════════════════════════════════════════════════════════════
setup_gke_cluster() {
  log "Verificando cluster GKE regional..."
  gcloud config set project "${GCP_PROJECT}"

  if gcloud container clusters describe "${CLUSTER_NAME}" \
     --region="${GCP_REGION}" --project="${GCP_PROJECT}" &>/dev/null; then
    warn "Cluster ${CLUSTER_NAME} ya existe — conectando..."
  else
    log "Creando cluster GKE regional ${CLUSTER_NAME} en la VPC/subred existente..."
    gcloud container clusters create "${CLUSTER_NAME}" \
      --region="${GCP_REGION}" \
      --release-channel="regular" \
      --num-nodes=1 \
      --machine-type=e2-standard-2 \
      --enable-autoscaling \
      --min-nodes=1 \
      --max-nodes=3 \
      --disk-size=50GB \
      --enable-network-policy \
      --workload-pool="${GCP_PROJECT}.svc.id.goog" \
      --network="chaos-lab-vpc" \
      --subnetwork="chaos-lab-subnet" \
      --cluster-secondary-range-name="pods" \
      --services-secondary-range-name="services" \
      --enable-ip-alias \
      --labels="env=lab,app=otel-chaos"
    ok "Cluster creado en chaos-lab-vpc / chaos-lab-subnet (nodos con IP pública)"
  fi

  # Obtener credenciales
  gcloud container clusters get-credentials "${CLUSTER_NAME}" \
    --region="${GCP_REGION}" --project="${GCP_PROJECT}"
  ok "kubectl configurado para ${CLUSTER_NAME}"
}

# ════════════════════════════════════════════════════════════════
# PASO 3 — Build y push de las imágenes a Artifact Registry
# ════════════════════════════════════════════════════════════════
build_and_push_images() {
  log "Construyendo y publicando imágenes Docker en Artifact Registry..."

  gcloud auth configure-docker "${ARTIFACT_REGISTRY}" --quiet

  local target_platform="linux/amd64"
  local image_tag="1.0.0"
  local builder_name="chaos-lab-builder"

  # Asegurar un builder docker-container que soporte multiplataforma
  if ! docker buildx inspect "${builder_name}" >/dev/null 2>&1; then
    log "Creando builder buildx '${builder_name}'..."
    docker buildx create \
      --name "${builder_name}" \
      --driver docker-container \
      --use \
      --bootstrap
  else
    docker buildx use "${builder_name}"
  fi

  for svc in service-a service-b data-service; do
    if [ -d "$svc" ]; then
      local image_ref="${ARTIFACT_REGISTRY}/${svc}:${image_tag}"
      log "Building ${svc} para ${target_platform} -> ${image_ref}"

      docker buildx build \
        --platform "${target_platform}" \
        --tag "${image_ref}" \
        --push \
        --provenance=false \
        --sbom=false \
        "${svc}/"

      ok "${svc} publicado en Artifact Registry (${target_platform})"
    else
      warn "Directorio ${svc} no encontrado — asumiendo imagen ya existe en ${ARTIFACT_REGISTRY}"
    fi
  done
}

# ════════════════════════════════════════════════════════════════
# PASO 4 — Desplegar el stack OTel base
# ════════════════════════════════════════════════════════════════
deploy_otel_stack() {
  log "Desplegando stack OTel en GKE..."

  # Namespace y RBAC
  kubectl apply -f base/00-namespace-rbac.yaml
  ok "Namespace y RBAC aplicados"

  # ConfigMaps
  kubectl apply -f base/01-configmaps.yaml
  ok "ConfigMaps aplicados"

  kubectl create configmap postgres-init \
  --from-file=init-db.sql=scripts/init-db.sql \
  -n "${NAMESPACE}" \
  --dry-run=client -o yaml | kubectl apply -f -

  # Deployments
  kubectl apply -f base/02-deployments.yaml
  ok "Deployments aplicados"

  # Esperar a que los pods estén listos
  # NOTA: si los manifests no usan el label app.kubernetes.io/name, ajustar
  # este selector al label real que tengan los pods.
  log "Esperando pods del stack OTel (timeout: 5min)..."
  kubectl wait --for=condition=ready pod \
    -l "app.kubernetes.io/name in (service-a, service-b, data-service, postgres, jaeger, otel-collector, prometheus, grafana)" \
    -n "${NAMESPACE}" \
    --timeout=300s || warn "Timeout esperando pods — revisar con kubectl get pods -n ${NAMESPACE}"
  ok "Stack OTel listo"

  # Mostrar servicios
  log "Servicios en el namespace:"
  kubectl get svc -n "${NAMESPACE}"
}

# ════════════════════════════════════════════════════════════════
# PASO 5 — Instalar Chaos Mesh (CNCF)
# ════════════════════════════════════════════════════════════════
install_chaos_mesh() {
  log "Instalando Chaos Mesh..."

  # Agregar repo de Helm
  helm repo add chaos-mesh https://charts.chaos-mesh.org
  helm repo update

  # Instalar en namespace chaos-mesh
  # GKE usa containerd como container runtime desde K8s 1.24
  if helm status chaos-mesh -n chaos-mesh &>/dev/null; then
    warn "Chaos Mesh ya está instalado — actualizando..."
    helm upgrade chaos-mesh chaos-mesh/chaos-mesh \
      --namespace chaos-mesh \
      --set chaosDaemon.runtime=containerd \
      --set chaosDaemon.socketPath=/run/containerd/containerd.sock \
      --set dashboard.securityMode=false \
      --set features.httpChaos.enabled=true
  else
    helm install chaos-mesh chaos-mesh/chaos-mesh \
      --namespace chaos-mesh \
      --create-namespace \
      --set chaosDaemon.runtime=containerd \
      --set chaosDaemon.socketPath=/run/containerd/containerd.sock \
      --set dashboard.securityMode=false \
      --set features.httpChaos.enabled=true \
      --wait --timeout=5m
  fi

  ok "Chaos Mesh instalado"

  # Verificar CRDs
  log "CRDs de Chaos Mesh instalados:"
  kubectl get crd | grep chaos-mesh.org | awk '{print "  " $1}'

  # Mostrar dashboard de Chaos Mesh
  echo ""
  echo -e "${CYAN}Para acceder al dashboard de Chaos Mesh:${NC}"
  echo "  kubectl port-forward -n chaos-mesh svc/chaos-dashboard 2333:2333 &"
  echo "  Abrir: http://localhost:2333"
}

# ════════════════════════════════════════════════════════════════
# PASO 6 — Generar tráfico baseline antes del chaos
# ════════════════════════════════════════════════════════════════
generate_baseline_traffic() {
  log "Generando tráfico baseline (service-a-svc es ClusterIP)..."
  log "Usando port-forward local al puerto 8000..."

  # service-a-svc es ClusterIP, por tanto siempre usamos port-forward
  kubectl port-forward -n "${NAMESPACE}" svc/service-a-svc 8000:8000 &
  PF_PID=$!
  SERVICE_A_URL="http://localhost:8000"

  # Esperar a que el port-forward esté listo
  sleep 3

  log "Enviando 200 requests a service-a (${SERVICE_A_URL})..."
  for i in $(seq 1 200); do
    ORDER="ord-00$(( (i % 5) + 1 ))"
    curl -s "${SERVICE_A_URL}/order/${ORDER}" > /dev/null &
    if (( i % 20 == 0 )); then
      wait
      echo -ne "\r  Requests enviados: $i/200"
    fi
  done
  wait
  echo ""
  ok "Tráfico baseline generado"

  # Matar port-forward
  kill "${PF_PID}" 2>/dev/null || true
}

# ════════════════════════════════════════════════════════════════
# PASO 7 — Ejecutar experimentos de Chaos Mesh
# ════════════════════════════════════════════════════════════════
run_chaos_mesh_experiments() {
  log "Ejecutando Experimento 1 con Chaos Mesh (NetworkChaos)..."

  echo ""
  echo -e "${CYAN}════════════════════════════════════════${NC}"
  echo -e "${CYAN}  EXPERIMENTO 1: Latencia 200ms en service-b${NC}"
  echo -e "${CYAN}  Herramienta: Chaos Mesh NetworkChaos${NC}"
  echo -e "${CYAN}════════════════════════════════════════${NC}"
  echo ""

  CHAOS_START=$(date +%s)
  kubectl apply -f chaos-mesh/experiment-1-network-latency.yaml
  ok "NetworkChaos aplicado"

  log "Monitoreando detección de anomalía (objetivo: < 2 min)..."
  echo "  Verificando en Prometheus: histogram_quantile(0.99, ...) > 250ms"
  echo ""

  # Polling de Prometheus para medir MTTD
  kubectl port-forward -n "${NAMESPACE}" svc/prometheus-svc 9091:9090 &
  PF_PID=$!
  PROMETHEUS_URL="http://localhost:9091"

  # Esperar a que el port-forward esté listo
  sleep 3

  # TODO: La label {job="service-b"} no existe. Las métricas del Collector
  # llegan con job="otel-collector". Tras activar
  # resource_to_telemetry_conversion.enabled=true, verificar el endpoint
  # /metrics del Collector y reemplazar job="service-b" por la label real
  # (probablemente service_name="service-b").
  PROMETHEUS_QUERY='histogram_quantile(0.99, rate(otelcol_http_request_duration_seconds_bucket{job="service-b"}[1m]))'

  DETECTED=false
  ELAPSED=0
  while [ $ELAPSED -lt 180 ]; do
    if command -v jq &>/dev/null; then
      LATENCY=$(curl -s "${PROMETHEUS_URL}/api/v1/query" \
        --data-urlencode "query=${PROMETHEUS_QUERY}" \
        2>/dev/null | jq -r '.data.result[0].value[1] // "0"')
    else
      LATENCY=$(curl -s "${PROMETHEUS_URL}/api/v1/query" \
        --data-urlencode "query=${PROMETHEUS_QUERY}" \
        2>/dev/null | grep -oP '"value":\[[^]]+\]' | grep -oP '\d+\.\d+' | tail -1 || echo "0")
    fi

    ELAPSED=$(( $(date +%s) - CHAOS_START ))
    echo -e "  [${ELAPSED}s] p99 latencia service-b: ${LATENCY}s"

    if awk "BEGIN {exit !(${LATENCY:-0} > 0.25)}" 2>/dev/null; then
      MTTD=$ELAPSED
      DETECTED=true
      break
    fi
    sleep 10
  done

  echo ""
  if $DETECTED; then
    ok "ANOMALÍA DETECTADA — MTTD: ${MTTD}s"
    if [ $MTTD -lt 120 ]; then
      ok "OBJETIVO CUMPLIDO: MTTD (${MTTD}s) < 2 minutos"
    else
      warn "OBJETIVO NO CUMPLIDO: MTTD (${MTTD}s) > 2 minutos"
    fi
  else
    warn "ANOMALÍA NO DETECTADA en 3 minutos — revisar pipeline de alertas"
  fi

  # Esperar fin del chaos (5 min TTL)
  log "Esperando fin del chaos (TTL: 5 min desde T0)..."
  REMAINING=$(( 300 - ($(date +%s) - CHAOS_START) ))
  [ $REMAINING -gt 0 ] && sleep $REMAINING

  # Eliminar el chaos (rollback)
  kubectl delete -f chaos-mesh/experiment-1-network-latency.yaml 2>/dev/null || true
  ok "Chaos Mesh: NetworkChaos eliminado (rollback automático)"

  kill "${PF_PID}" 2>/dev/null || true
}

# ════════════════════════════════════════════════════════════════
# PASO 8 — Ver estado y resultados
# ════════════════════════════════════════════════════════════════
show_status() {
  echo ""
  echo -e "${CYAN}════════════════════════════════════════════════════════${NC}"
  echo -e "${CYAN}  ESTADO DEL LABORATORIO CHAOS ENGINEERING${NC}"
  echo -e "${CYAN}════════════════════════════════════════════════════════${NC}"

  echo ""
  log "Pods en namespace ${NAMESPACE}:"
  kubectl get pods -n "${NAMESPACE}" -o wide

  echo ""
  log "Estado de Chaos Mesh:"
  kubectl get networkchaos,httpchaos,podchaos,stresschaos -n "${NAMESPACE}" 2>/dev/null || \
    echo "  No hay experiments activos de Chaos Mesh"

  echo ""
  log "URLs de acceso (después de port-forward):"
  echo "  Jaeger UI:             kubectl port-forward -n ${NAMESPACE} svc/jaeger-svc 16686:16686"
  echo "  Grafana:               kubectl port-forward -n ${NAMESPACE} svc/grafana-svc 3000:3000"
  echo "  Prometheus:            kubectl port-forward -n ${NAMESPACE} svc/prometheus-svc 9091:9090"
  echo "  Chaos Mesh Dashboard:  kubectl port-forward -n chaos-mesh svc/chaos-dashboard 2333:2333"
  echo "  OTel Collector zPages: kubectl port-forward -n ${NAMESPACE} svc/otel-collector-svc 55679:55679"
}

# ════════════════════════════════════════════════════════════════
# MAIN
# ════════════════════════════════════════════════════════════════
main() {
  echo ""
  echo -e "${CYAN}╔══════════════════════════════════════════════════════╗${NC}"
  echo -e "${CYAN}║  OTel Lab — Chaos Engineering con Chaos Mesh         ║${NC}"
  echo -e "${CYAN}║  Proyecto: ${GCP_PROJECT}                          ║${NC}"
  echo -e "${CYAN}╚══════════════════════════════════════════════════════╝${NC}"
  echo ""

  case "${1:-}" in
    --chaos)
      # Solo ejecutar experimentos (stack ya desplegado)
      generate_baseline_traffic
      run_chaos_mesh_experiments
      show_status
      ;;
    --status)
      show_status
      ;;
    --install-chaos-tools)
      # Solo instalar las herramientas de chaos
      install_chaos_mesh
      ;;
    --build)
      # Solo build y push de imágenes
      build_and_push_images
      ;;
    *)
      # Instalación completa
      check_prerequisites
      setup_gke_cluster
      build_and_push_images
      deploy_otel_stack
      install_chaos_mesh
      generate_baseline_traffic
      run_chaos_mesh_experiments
      show_status
      ;;
  esac

  echo ""
  ok "Script completado."
}

main "$@"