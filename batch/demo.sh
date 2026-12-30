#!/usr/bin/env bash
set -eu
set -a
source .env
set +a
timeout 22m .venv/bin/python -m batch.demo "$@"
