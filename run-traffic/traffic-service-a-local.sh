#!/bin/bash

kubectl run traffic-service-a \
  -n chaos-lab \
  --rm -it \
  --restart=Never \
  --image=curlimages/curl:8.10.1 \
  -- sh -c '
orders="ord-001 ord-002 ord-003 ord-004 ord-005"
i=0

for request in $(seq 1 120); do
  i=$((i + 1))
  order_id=$(echo $orders | awk "{print \$((($i - 1) % 5) + 1)}")
  timestamp=$(date -u +"%Y-%m-%dT%H:%M:%SZ")

  curl -sS \
    --connect-timeout 3 \
    --max-time 10 \
    -o /dev/null \
    -w "${timestamp} request=${request} order=${order_id} HTTP=%{http_code} total=%{time_total}s\n" \
    "http://service-a-svc:8000/order/${order_id}" \
    2>&1

  sleep 1
done
'