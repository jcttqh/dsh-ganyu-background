#!/bin/bash
set -e
cd "$(dirname "$0")/voice/mac"
exec /bin/bash ./launch.sh --benchmark "$@"
