#!/usr/bin/env bash
set -euo pipefail

SERVICE_NAME="${SERVICE_NAME:-yongin-tennis}"
REGION="${REGION:-asia-northeast3}"
SCHEDULER_TOKEN="${YONGIN_SCHEDULER_TOKEN:-}"
SETUP_SCHEDULER="false"

for arg in "$@"; do
  case "$arg" in
    --setup-scheduler)
      SETUP_SCHEDULER="true"
      ;;
    --scheduler-token=*)
      SCHEDULER_TOKEN="${arg#*=}"
      ;;
    --service=*)
      SERVICE_NAME="${arg#*=}"
      ;;
    --region=*)
      REGION="${arg#*=}"
      ;;
    -h|--help)
      cat <<'EOF'
Usage: ./deploy.sh [--setup-scheduler] [--scheduler-token=SECRET] [--service=NAME] [--region=REGION]

Deploys the Yongin Tennis Availability web app to Google Cloud Run with
cost-minimized settings (min-instances=0, max-instances=1, CPU throttled).
Default region: asia-northeast3 (Seoul)

Options:
  --setup-scheduler          Create/update Cloud Scheduler jobs (free tier: 3 jobs/month)
                             calling POST /check-alerts every 10 minutes from 06:00~00:00 KST
                             (disabled during 00:10~06:00 KST).
  --scheduler-token=SECRET   Optional shared token for X-Scheduler-Token on POST /check-alerts.
  --service=NAME             Cloud Run service name (default: yongin-tennis)
  --region=REGION            Cloud Run & Cloud Scheduler region (default: asia-northeast3)
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

ENV_VARS="YONGIN_ALERT_POLL_INTERVAL=600"
if [[ -n "$SCHEDULER_TOKEN" ]]; then
  ENV_VARS="${ENV_VARS},YONGIN_SCHEDULER_TOKEN=${SCHEDULER_TOKEN}"
fi

echo "Deploying '${SERVICE_NAME}' to Cloud Run (${REGION}) with min-instances=0..."
gcloud run deploy "$SERVICE_NAME" \
  --source . \
  --region "$REGION" \
  --allow-unauthenticated \
  --min-instances=0 \
  --max-instances=1 \
  --memory 256Mi \
  --cpu 1 \
  --timeout 60 \
  --set-env-vars "$ENV_VARS"

SERVICE_URL="$(gcloud run services describe "$SERVICE_NAME" --region "$REGION" --format='value(status.url)')"
CHECK_URL="${SERVICE_URL}/check-alerts"

echo ""
echo "Cloud Run URL: ${SERVICE_URL}"

upsert_scheduler_job() {
  local job_name="$1"
  local schedule="$2"
  local description="$3"
  local header_args=()
  if [[ -n "$SCHEDULER_TOKEN" ]]; then
    header_args=(--headers="X-Scheduler-Token=${SCHEDULER_TOKEN}")
  fi

  if gcloud scheduler jobs describe "$job_name" --location "$REGION" >/dev/null 2>&1; then
    gcloud scheduler jobs update http "$job_name" \
      --location "$REGION" \
      --schedule "$schedule" \
      --time-zone "Asia/Seoul" \
      --uri "$CHECK_URL" \
      --http-method POST \
      --description "$description" \
      "${header_args[@]}"
  else
    gcloud scheduler jobs create http "$job_name" \
      --location "$REGION" \
      --schedule "$schedule" \
      --time-zone "Asia/Seoul" \
      --uri "$CHECK_URL" \
      --http-method POST \
      --description "$description" \
      "${header_args[@]}"
  fi
}

if [[ "$SETUP_SCHEDULER" == "true" ]]; then
  echo ""
  echo "Setting up Cloud Scheduler jobs in ${REGION} (disabled 00:10~06:00 KST)..."
  upsert_scheduler_job \
    "${SERVICE_NAME}-alert-day" \
    "*/10 6-23 * * *" \
    "Check Yongin tennis alerts every 10 min (06:00-23:50 KST)"
  upsert_scheduler_job \
    "${SERVICE_NAME}-alert-midnight" \
    "0 0 * * *" \
    "Check Yongin tennis alerts at 00:00 KST before 00:10-06:00 quiet window"
  echo "Cloud Scheduler setup complete!"
else
  echo ""
  echo "To set up Cloud Scheduler (free up to 3 jobs/month, disabled 00:10~06:00 KST):"
  echo "  ./deploy.sh --setup-scheduler"
  echo ""
  echo "Or run manually:"
  echo "  gcloud scheduler jobs create http ${SERVICE_NAME}-alert-day \\"
  echo "    --location ${REGION} \\"
  echo "    --schedule '*/10 6-23 * * *' \\"
  echo "    --time-zone 'Asia/Seoul' \\"
  echo "    --uri '${CHECK_URL}' \\"
  echo "    --http-method POST"
fi
