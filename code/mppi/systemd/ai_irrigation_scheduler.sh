#!/usr/bin/env bash
set -eo pipefail

row=${1:-3}
case "$row" in
  3) log_root="$HOME/logs/mppi" ;;
  7) log_root="$HOME/logs/mppi_row7" ;;
  *) echo "Expected MPPI row 3 or 7" >&2; exit 64 ;;
esac

repo="$HOME/code/OrchSmart"
source "$HOME/miniconda3/etc/profile.d/conda.sh"
conda activate uca
source "$HOME/.drlic/cred/credentials.sh"
export COUCH_DB_URL COUCH_DB_USER COUCH_DB_PASS CIMIS_API_KEY ORCHSMART_MODEL_DIR
export ORCHSMART_ROW3_SITE_ID ORCHSMART_ROW7_SITE_ID

hour_dir="$log_root/$(date -u +%Y-%m-%d-%H)Z"
mkdir -p "$hour_dir"
set +e
python "$repo/code/mppi/mppi.py" --row "$row" --enqueue 2>&1 | tee -a "$hour_dir/ai_irr_log.txt"
status=("${PIPESTATUS[@]}")
set -e
if (( status[0] != 0 )); then
  exit "${status[0]}"
fi
if (( status[1] != 0 )); then
  exit 74
fi

find "$log_root" -mindepth 1 -maxdepth 1 -type d \
  -name '????-??-??-??Z' -printf '%T@ %p\n' \
  | sort -nr | tail -n +24 | cut -d' ' -f2- | xargs -r -d '\n' rm -rf -- || exit 74

if [[ "$row" == 3 && -n "${ORCHSMART_MPPI_LOG_REMOTE:-}" ]]; then
  rclone sync "$log_root" "$ORCHSMART_MPPI_LOG_REMOTE" || exit 74
fi
