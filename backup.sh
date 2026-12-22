#!/bin/bash
# Back up or restore your trades and AI lessons:   ./backup.sh   |   ./backup.sh list   |   ./backup.sh restore
cd "$(dirname "$0")" && exec .venv/bin/python scripts/backup.py "$@"
