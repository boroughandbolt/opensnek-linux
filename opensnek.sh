#!/bin/sh
# Starts OpenSnek from this folder.
here=$(dirname "$(readlink -f "$0")")
# -P: never load code from the folder this happens to be started in.
PYTHONPATH="$here" exec python3 -P -m opensnek "$@"
