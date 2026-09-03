#!/usr/bin/env bash
set -euo pipefail

NAMESPACE="chaos-lab"
FALCO_NAMESPACE="falco"

log() { echo "[$(date +%H:%M:%S)] $*"; }
warn() { echo "[WARN] $*"; }

log "Aplicando ConfigMaps de monitoreo para Módulo C"
kubectl apply -f monitoring/prometheus-config-local.yaml
kubectl apply -f monitoring/grafana-provisioning-local.yaml
kubectl apply -f monitoring/grafana-dashboard-security-local.yaml

log "Instalando/actualizando Falco + Falcosidekick"
helm repo add falcosecurity https://falcosecurity.github.io/charts >/dev/null 2>&1 || true
helm repo update >/dev/null
helm upgrade --install falco falcosecurity/falco \
  -n "${FALCO_NAMESPACE}" \
  --create-namespace \
  -f monitoring/falco-values-local.yaml

log "Instalando/actualizando Trivy Operator para métricas de CVEs"
helm repo add aqua https://aquasecurity.github.io/helm-charts/ >/dev/null 2>&1 || true
helm repo update >/dev/null
helm upgrade --install trivy-operator aqua/trivy-operator \
  -n trivy-system \
  --create-namespace \
  -f monitoring/trivy-operator-values-local.yaml

if kubectl -n kube-system get ds cilium >/dev/null 2>&1; then
  log "Cilium detectado en el clúster. Habilitando Hubble y métricas."
  helm repo add cilium https://helm.cilium.io >/dev/null 2>&1 || true
  helm repo update >/dev/null
  helm upgrade --install cilium cilium/cilium \
    -n kube-system \
    -f monitoring/cilium-values-local.yaml
else
  warn "Cilium no detectado. Se mantiene CNI actual para evitar reemplazo disruptivo en clúster existente."
  warn "Fallback habilitado: observabilidad de red con Linkerd (E-W) + reglas/alertas de Prometheus del Módulo C."
  warn "Si deseas Cilium+Hubble completo, crea clúster limpio e instala Cilium como CNI primario."
fi

log "Reiniciando Prometheus y Grafana para recargar reglas y dashboards"
kubectl rollout restart deploy/prometheus -n "${NAMESPACE}"
kubectl rollout restart deploy/grafana -n "${NAMESPACE}"
kubectl rollout status deploy/prometheus -n "${NAMESPACE}" --timeout=180s
kubectl rollout status deploy/grafana -n "${NAMESPACE}" --timeout=180s

log "Módulo C aplicado."
