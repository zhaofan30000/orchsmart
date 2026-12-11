#!/usr/bin/env bash
set -euo pipefail

row=${1:-1}
case "$row" in
  1|9) ;;
  *) echo "Expected DRLIC row 1 or 9" >&2; exit 64 ;;
esac

source "$HOME/miniconda3/etc/profile.d/conda.sh"
conda activate uca
source "$HOME/.drlic/cred/credentials.sh"
export COUCH_DB_URL COUCH_DB_USER COUCH_DB_PASS CIMIS_API_KEY ORCHSMART_MODEL_DIR
export ORCHSMART_ROW1_SITE_ID ORCHSMART_ROW9_SITE_ID

cd "$HOME/code/OrchSmart/code"
exec python -m drlic.field_controller --row "$row" --enqueue
