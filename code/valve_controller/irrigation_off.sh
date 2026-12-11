#!/usr/bin/env bash

LOG_FILE="$HOME/logs/irrigation.log"
CODE_HOME="$HOME/code/OrchSmart"
REQUEST_KEY=""

while [[ "$#" -gt 0 ]]; do
    case $1 in
        --request_key) REQUEST_KEY="$2"; shift ;;
        *) echo "Unknown parameter: $1"; exit 1 ;;
    esac
    shift
done

failure_message() {
    msg=$1
    echo "$(date) [FAILURE] ${msg}" >> $LOG_FILE
}

success_message() {
  msg=$1
  echo "$(date) [SUCCESS] ${msg}" >> $LOG_FILE
}


. $HOME/miniconda3/etc/profile.d/conda.sh
. "$HOME/.drlic/cred/credentials.sh"
export COUCH_DB_URL CIMIS_API_KEY

conda activate uca

echo ""
echo "------------------------------"
echo "The datetime is: $(date)"
python "$CODE_HOME"/code/valve_controller/turn_off_valve.py --persist Y \
  --dbuser "$COUCH_DB_USER" --dbpass "$COUCH_DB_PASS" --request_key "$REQUEST_KEY"

