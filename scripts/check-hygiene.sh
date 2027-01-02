#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

cd "${ROOT_DIR}"

forbidden="$(find . -maxdepth 8 \
  -not -path './.git/*' \
  -not -path './Plugins/PopgunSDK/*' \
  | sed 's|^\./||' \
  | grep -E '(^|/)(server\.toml|\.env(\.|$))|\.(dll|so|dylib|pck|exe|apk|aab|ipa|lib|pdb|exp|a|o|obj)$' || true)"
if [[ -n "${forbidden}" ]]; then
  printf 'error: forbidden files present:\n%s\n' "${forbidden}" >&2
  exit 1
fi

sonniss_refs="$(grep -rIin \
  --exclude-dir=.git --exclude-dir=Plugins \
  --exclude='check-hygiene.sh' \
  'sonniss' . || true)"
if [[ -n "${sonniss_refs}" ]]; then
  printf 'error: non-redistributable Sonniss references found:\n%s\n' "${sonniss_refs}" >&2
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
  bad_wf="$(grep -rIEn '(popgunbuilder|pull_request_target|workflow_run|issue_comment)' .github/workflows || true)"
  if [[ -n "${bad_wf}" ]]; then
    printf 'error: forbidden workflow construct found:\n%s\n' "${bad_wf}" >&2
    exit 1
  fi
  bad_sh="$(grep -rIEn --exclude='release.yml' 'self-hosted' .github/workflows || true)"
  if [[ -n "${bad_sh}" ]]; then
    printf 'error: self-hosted runners are forbidden outside release.yml:\n%s\n' "${bad_sh}" >&2
    exit 1
  fi
fi

printf 'Hygiene check passed.\n'
