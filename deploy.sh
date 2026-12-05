#!/usr/bin/env bash
set -euo pipefail

SERVICE_NAME="${SERVICE_NAME:-yongin-tennis}"
REGION="${REGION:-asia-northeast3}"

for arg in "$@"; do
  case "$arg" in
    --service=*)
      SERVICE_NAME="${arg#*=}"
      ;;
    --region=*)
      REGION="${arg#*=}"
      ;;
    -h|--help)
      cat <<'EOF'
Usage: ./deploy.sh [--service=NAME] [--region=REGION]

Deploys the Yongin Tennis Availability web app to Google Cloud Run with
cost-minimized settings (min-instances=0, max-instances=1, CPU throttled).
Default region: asia-northeast3 (Seoul)

Options:
  --service=NAME    Cloud Run service name (default: yongin-tennis)
  --region=REGION   Cloud Run region (default: asia-northeast3)
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

echo "Deploying '${SERVICE_NAME}' to Cloud Run (${REGION}) with min-instances=0..."
gcloud run deploy "$SERVICE_NAME" \
  --source . \
  --region "$REGION" \
  --allow-unauthenticated \
  --min-instances=0 \
  --max-instances=1 \
  --memory 256Mi \
  --cpu 1 \
  --timeout 60
