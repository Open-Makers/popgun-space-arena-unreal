#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

cd "${ROOT_DIR}"

forbidden="$(find . -maxdepth 8 \
  -not -path './.git/*' \
  -not -path './Plugins/PopgunSDK/*' \
  | sed 's|^\./||' \
  | grep -E '(^|/)(server\.toml|\.env(\.|$)|build-cache\.json$)|\.(dll|so|dylib|pck|exe|apk|aab|ipa|lib|pdb|exp|a|o|obj)$' || true)"
if [[ -n "${forbidden}" ]]; then
  printf 'error: forbidden files present:\n%s\n' "${forbidden}" >&2
  exit 1
fi

extra_forbidden="$(find . -maxdepth 8 -not -path './.git/*' | sed 's|^\./||' | grep -E 'SourceAssets/Audio/SFX/|SW_.*\.wav$' || true)"
if [[ -n "${extra_forbidden}" ]]; then
  printf 'error: non-redistributable audio/assets present:\n%s\n' "${extra_forbidden}" >&2
  exit 1
fi

server_refs="$(grep -rIEn \
  --exclude-dir=.git --exclude-dir=Plugins \
  --exclude='check-hygiene.sh' \
  '(cargo run --bin popgun-|popgun-(fps|space|moba|survival)( |$))' . || true)"
if [[ -n "${server_refs}" ]]; then
  printf 'error: closed server binary references found:\n%s\n' "${server_refs}" >&2
  exit 1
fi

if [[ -d .github/workflows ]]; then
  bad_wf="$(grep -rIEn '(self-hosted|popgunbuilder|pull_request_target|workflow_run|issue_comment)' .github/workflows || true)"
  if [[ -n "${bad_wf}" ]]; then
    printf 'error: forbidden workflow construct found:\n%s\n' "${bad_wf}" >&2
    exit 1
  fi
fi

printf 'Hygiene check passed.\n'
