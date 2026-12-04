#!/usr/bin/env bash
set -euo pipefail

mkdir -p files
curl --fail --location --silent --show-error \
  "https://api.lu.ma/ics/get?entity=calendar&id=cal-4v8EWQxKVHcq5Ch" \
  --output files/luma.ics

python events_import.py