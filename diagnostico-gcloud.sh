echo "===== SUBNET ====="
gcloud compute networks subnets describe default \
  --region=us-central1 \
  --format="yaml(name,ipCidrRange,secondaryIpRanges,privateIpGoogleAccess)"

echo ""
echo "===== VPC ====="
gcloud compute networks describe default

echo ""
echo "===== FIREWALL ====="
gcloud compute firewall-rules list \
  --format="table(name,network,direction,priority,sourceRanges,allowed)"

echo ""
echo "===== OTEL SERVICE ACCOUNT ====="
gcloud iam service-accounts describe \
  otel-collector@coastal-gantry-506317-k5.iam.gserviceaccount.com

echo ""
echo "===== OTEL IAM ROLES ====="
gcloud projects get-iam-policy coastal-gantry-506317-k5 \
  --flatten="bindings[].members" \
  --filter="bindings.members:otel-collector@coastal-gantry-506317-k5.iam.gserviceaccount.com" \
  --format="table(bindings.role)"

echo ""
echo "===== GKE VERSIONS ====="
gcloud container get-server-config \
  --zone=us-central1-a \
  --format="yaml(channels,validImageTypes)"