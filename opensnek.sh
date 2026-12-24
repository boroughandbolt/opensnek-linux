#!/bin/sh
# Starts OpenSnek from this folder.
here=$(dirname "$(readlink -f "$0")")
python3 "$here/opensnek/requirements.py" || exit 1
# -P: never load code from the folder this happens to be started in.
PYTHONPATH="$here" exec python3 -P -m opensnek "$@"
