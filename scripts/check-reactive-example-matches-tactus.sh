#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 /path/to/Tactus-checkout" >&2
  exit 2
fi

tactus_checkout="$1"
repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

diff "${tactus_checkout}/examples/86-reactive-refund-desk.tac" \
  "${repository_root}/08-event-driven/01-reactive-refund-desk.tac"
echo "08-event-driven/01-reactive-refund-desk.tac matches examples/86-reactive-refund-desk.tac"
