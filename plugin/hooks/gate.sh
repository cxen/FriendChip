#!/bin/sh
# Runs gate_interpretation.py; without a python3 on PATH the gate stays open
# rather than failing every Read (a hook must never wedge a session).
command -v python3 >/dev/null 2>&1 || exit 0
exec python3 -I "$(dirname "$0")/gate_interpretation.py"
