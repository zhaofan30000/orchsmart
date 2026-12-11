#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/../server"
exec "${ORCHSMART_PYTHON:-python3}" -m uvicorn main:app --host 127.0.0.1 --port "${ORCHSMART_API_PORT:-8000}"
