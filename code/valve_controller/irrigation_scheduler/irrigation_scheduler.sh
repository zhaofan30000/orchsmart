#!/bin/bash

LOG_FILE="$HOME/logs/irrigation_scheduler.log"
CODE_HOME="$HOME/code/OrchSmart"

failure_message() {
    msg=$1
    echo "\033[31m[FAILURE] ${msg}\033[0m"
}

success_message() {
  msg=$1
  echo "\033[32m[SUCCESS] ${msg}\033[0m"
}

source $HOME/miniconda3/etc/profile.d/conda.sh

conda activate uca
success_message "Running Irrigation Scheduler script at $(date)" >> ${LOG_FILE} 2>&1
. "$HOME/.drlic/cred/credentials.sh"
export COUCH_DB_URL CIMIS_API_KEY

python "$CODE_HOME"/code/valve_controller/schedule_irrigation.py \
  --dbuser "$COUCH_DB_USER" --dbpass "$COUCH_DB_PASS"