#!/bin/bash

kubectl run traffic-service-a \
  -n chaos-lab \
  --rm -it \
  --restart=Never \
  --image=curlimages/curl:8.10.1 \
  -- sh -c '
i=0

for request in $(seq 1 120); do
  i=$((i + 1))
  timestamp=$(date -u +"%Y-%m-%dT%H:%M:%SZ")

  curl -sS \
    --connect-timeout 3 \
    --max-time 10 \
    -o /dev/null \
    -w "${timestamp} request=${request} HTTP=%{http_code} total=%{time_total}s\n" \
    "http://data-service-svc:8002/data/products" \
    2>&1

  sleep 3
done
'