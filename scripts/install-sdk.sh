#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

# shellcheck source=/dev/null
source "${ROOT_DIR}/.popgun-sdk-version"

tmp_dir="$(mktemp -d)"
trap 'rm -rf "${tmp_dir}"' EXIT

url="https://github.com/${SDK_REPO}/releases/download/${SDK_VERSION}/${SDK_ZIP}"
archive="${tmp_dir}/${SDK_ZIP}"

printf 'Downloading %s (%s)...\n' "${SDK_ZIP}" "${SDK_VERSION}"
curl -fsSL --retry 3 --retry-delay 2 "${url}" -o "${archive}"

if command -v sha256sum >/dev/null 2>&1; then
  actual_sha="$(sha256sum "${archive}" | awk '{print $1}')"
else
  actual_sha="$(shasum -a 256 "${archive}" | awk '{print $1}')"
fi

if [[ "${actual_sha}" != "${SDK_SHA256}" ]]; then
  printf 'error: SHA256 mismatch for %s\n  expected: %s\n  actual:   %s\n' \
    "${SDK_ZIP}" "${SDK_SHA256}" "${actual_sha}" >&2
  exit 1
fi

rm -rf "${ROOT_DIR}/Plugins/PopgunSDK"
unzip -q "${archive}" -d "${tmp_dir}/extract"
mkdir -p "${ROOT_DIR}/Plugins"
mv "${tmp_dir}/extract/PopgunSDK" "${ROOT_DIR}/Plugins/PopgunSDK"
printf 'Installed PopGun Unreal SDK %s into Plugins/PopgunSDK/\n' "${SDK_VERSION}"
