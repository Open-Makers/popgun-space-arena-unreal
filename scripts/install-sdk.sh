#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PIN_FILE="${ROOT_DIR}/.popgun-sdk-version"

if [[ ! -f "${PIN_FILE}" ]]; then
  printf 'error: missing %s\n' "${PIN_FILE}" >&2
  exit 1
fi

SDK_REPO=""
SDK_VERSION=""
SDK_ZIP=""
SDK_SHA256=""

while IFS= read -r raw_line || [[ -n "${raw_line}" ]]; do
  line="${raw_line%$'\r'}"
  [[ -z "${line}" || "${line}" == \#* ]] && continue
  key="${line%%=*}"
  val="${line#*=}"
  if [[ "${key}" == "${line}" ]]; then
    printf 'error: malformed line in %s: %s\n' "${PIN_FILE}" "${line}" >&2
    exit 1
  fi
  case "${key}" in
    SDK_REPO) SDK_REPO="${val}" ;;
    SDK_VERSION) SDK_VERSION="${val}" ;;
    SDK_ZIP) SDK_ZIP="${val}" ;;
    SDK_SHA256) SDK_SHA256="${val}" ;;
    *)
      printf 'error: unexpected key in %s: %s\n' "${PIN_FILE}" "${key}" >&2
      exit 1
      ;;
  esac
done < "${PIN_FILE}"

if [[ ! "${SDK_REPO}" =~ ^Open-Makers/popgun-(godot|unity|unreal)-sdk$ ]]; then
  printf 'error: invalid SDK_REPO in %s: %s\n' "${PIN_FILE}" "${SDK_REPO}" >&2
  exit 1
fi
if [[ ! "${SDK_VERSION}" =~ ^v[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z.-]+)?$ ]]; then
  printf 'error: invalid SDK_VERSION in %s: %s\n' "${PIN_FILE}" "${SDK_VERSION}" >&2
  exit 1
fi
if [[ ! "${SDK_ZIP}" =~ ^[A-Za-z0-9._-]+\.zip$ ]]; then
  printf 'error: invalid SDK_ZIP in %s: %s\n' "${PIN_FILE}" "${SDK_ZIP}" >&2
  exit 1
fi
if [[ ! "${SDK_SHA256}" =~ ^[0-9a-fA-F]{64}$ ]]; then
  printf 'error: invalid SDK_SHA256 in %s: %s\n' "${PIN_FILE}" "${SDK_SHA256}" >&2
  exit 1
fi

sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    printf 'error: neither sha256sum nor shasum found\n' >&2
    exit 1
  fi
}

tmp_dir="$(mktemp -d)"
trap 'rm -rf "${tmp_dir}"' EXIT

url="https://github.com/${SDK_REPO}/releases/download/${SDK_VERSION}/${SDK_ZIP}"
archive="${tmp_dir}/${SDK_ZIP}"

printf 'Downloading %s (%s)...\n' "${SDK_ZIP}" "${SDK_VERSION}"
curl -fsSL --proto '=https' --tlsv1.2 --retry 3 --retry-delay 2 "${url}" -o "${archive}"

actual_sha="$(sha256_file "${archive}" | tr '[:upper:]' '[:lower:]')"
expected_sha="$(printf '%s' "${SDK_SHA256}" | tr '[:upper:]' '[:lower:]')"
if [[ "${actual_sha}" != "${expected_sha}" ]]; then
  printf 'error: SHA256 mismatch for %s\n  expected: %s\n  actual:   %s\n' \
    "${SDK_ZIP}" "${expected_sha}" "${actual_sha}" >&2
  exit 1
fi

stage_dir="${tmp_dir}/extract"
mkdir -p "${stage_dir}"
python3 - "${archive}" "${stage_dir}" <<'PY'
import os
import stat
import sys
import zipfile

archive_path = sys.argv[1]
stage_dir = os.path.realpath(sys.argv[2])

with zipfile.ZipFile(archive_path, "r") as zf:
    for info in zf.infolist():
        name = info.filename
        if name.startswith("/") or name.startswith("\\") or ".." in name.replace("\\", "/").split("/"):
            raise SystemExit(f"error: unsafe archive path: {name}")
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            raise SystemExit(f"error: symlink entry not allowed in SDK archive: {name}")
        dest = os.path.realpath(os.path.join(stage_dir, name))
        if dest != stage_dir and not dest.startswith(stage_dir + os.sep):
            raise SystemExit(f"error: archive path escapes stage dir: {name}")
        zf.extract(info, stage_dir)
PY

dest="${ROOT_DIR}/Plugins/PopgunSDK"
rm -rf "${dest}"
mkdir -p "${ROOT_DIR}/Plugins"
if [[ -f "${stage_dir}/PopgunSDK/PopgunSDK.uplugin" ]]; then
  cp -R "${stage_dir}/PopgunSDK" "${dest}"
elif [[ -f "${stage_dir}/PopgunSDK.uplugin" ]]; then
  mkdir -p "${dest}"
  cp -R "${stage_dir}/." "${dest}/"
else
  printf 'error: unexpected Unreal SDK archive layout in %s\n' "${SDK_ZIP}" >&2
  exit 1
fi

printf 'Installed PopGun Unreal SDK %s into Plugins/PopgunSDK/\n' "${SDK_VERSION}"
