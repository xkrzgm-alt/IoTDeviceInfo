#!/usr/bin/env bash
# Deploy the IoTdeviceInfo FastAPI service to the Aliyun host.
# Run from the IoTdeviceInfo project root using Bash/WSL/Git Bash.
# Credentials are managed separately via ops/credentials/sync_aliyun.py.
set -Eeuo pipefail

SSH_TARGET="${SSH_TARGET:-root@118.31.49.14}"
REMOTE_DIR="${REMOTE_DIR:-/root/IoTdeviceInfo}"
REMOTE_PORT="${REMOTE_PORT:-8080}"
HEALTH_PATH="${HEALTH_PATH:-/health}"
UPDATE_DEVICE_CREDENTIALS="${UPDATE_DEVICE_CREDENTIALS:-0}"

if [[ "$UPDATE_DEVICE_CREDENTIALS" != "0" ]]; then
  echo "Credential updates moved to ops/credentials/sync_aliyun.py" >&2
  exit 1
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

FILES=(
  "config.py"
  "hongdian_client.py"
  "jc_module_client.py"
  "device_info.py"
  "temperature_client.py"
  "hologram_reporting.py"
  "backend/main.py"
  "backend/routers/sim_usage.py"
  "backend/routers/query.py"
  "backend/models/schemas.py"
)

# A report-only release must not upload unrelated provider/query changes.
if [[ "${SIM_REPORTS_ONLY:-0}" == "1" ]]; then
  FILES=("hologram_reporting.py" "backend/main.py" "backend/routers/sim_usage.py")
fi

for file in "${FILES[@]}"; do
  [[ -f "$file" ]] || { echo "Missing deployment file: $file" >&2; exit 1; }
done

command -v ssh >/dev/null || { echo "ssh is required" >&2; exit 1; }
command -v scp >/dev/null || { echo "scp is required" >&2; exit 1; }
command -v curl >/dev/null || { echo "curl is required" >&2; exit 1; }

if [[ "${SKIP_TESTS:-0}" != "1" ]]; then
  echo "Running tests..."
  python -m pytest -q tests
  python -m compileall -q .
fi

timestamp="$(date +%Y%m%d-%H%M%S)"
staging="/tmp/iotdeviceinfo-deploy-${timestamp}-$$"
backup="/root/IoTdeviceInfo-backup-${timestamp}.tgz"

cleanup() {
  ssh "$SSH_TARGET" "rm -rf '$staging'" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "Preparing remote staging directory..."
ssh "$SSH_TARGET" "mkdir -p '$staging/backend/routers' '$staging/backend/models'"

for file in "${FILES[@]}"; do
  echo "Uploading $file..."
  scp "$file" "$SSH_TARGET:$staging/$file"
done

echo "Creating remote backup: $backup"
ssh "$SSH_TARGET" "cd '$REMOTE_DIR' && tar czf '$backup' backend config.py router_code.py hongdian_client.py jc_module_client.py device_info.py temperature_client.py \$(test ! -f hologram_reporting.py || echo hologram_reporting.py)"

rollback() {
  echo "Restoring backend backup after deployment failure: $backup" >&2
  ssh "$SSH_TARGET" "tar -xzf '$backup' -C '$REMOTE_DIR' && systemctl restart iot-backend.service" || true
}
trap rollback ERR

echo "Validating staged files and installing selected release..."
for file in "${FILES[@]}"; do
  ssh "$SSH_TARGET" "python3 -m py_compile '$staging/$file'"
done
for file in "${FILES[@]}"; do
  ssh "$SSH_TARGET" "install -m 0644 '$staging/$file' '$REMOTE_DIR/$file'"
done

echo "Restarting FastAPI via systemd..."
ssh "$SSH_TARGET" "systemctl restart iot-backend.service && systemctl is-active --quiet iot-backend.service"

echo "Waiting for health check..."
for attempt in $(seq 1 20); do
  if ssh "$SSH_TARGET" "curl -fsS --max-time 5 http://127.0.0.1:${REMOTE_PORT}${HEALTH_PATH}"; then
    echo
    echo "Deployment successful. Backup: $backup"
    exit 0
  fi
  sleep 2
done

echo "Health check failed; rolling back the backend." >&2
rollback
exit 1
