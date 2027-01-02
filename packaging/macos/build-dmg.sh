#!/bin/bash
set -euo pipefail

usage() {
  printf 'Usage: %s --app-zip <exported-macos.zip> --version <version> --out-dmg <output.dmg> --out-zip <signed-app.zip> [--app-name <name>] [--bundle-id <id>] [--url-scheme <scheme>] [--no-launcher-wrap] [--unreal-windowed]\n' "${0##*/}" >&2
}

app_zip=""
version=""
out_dmg=""
out_zip=""
app_name="PopGun Arena"
bundle_id="gg.maxc.popgun.arena"
url_scheme="popgun"
no_launcher_wrap=0
unreal_windowed=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --app-zip)
      app_zip="${2:-}"
      shift 2
      ;;
    --version)
      version="${2:-}"
      shift 2
      ;;
    --out-dmg)
      out_dmg="${2:-}"
      shift 2
      ;;
    --out-zip)
      out_zip="${2:-}"
      shift 2
      ;;
    --app-name)
      app_name="${2:-}"
      shift 2
      ;;
    --bundle-id)
      bundle_id="${2:-}"
      shift 2
      ;;
    --url-scheme)
      url_scheme="${2:-}"
      shift 2
      ;;
    --no-launcher-wrap)
      no_launcher_wrap=1
      shift
      ;;
    --unreal-windowed)
      unreal_windowed=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      usage
      exit 2
      ;;
  esac
done

if [[ -z "$app_zip" || -z "$version" || -z "$out_dmg" || -z "$out_zip" ]]; then
  usage
  exit 2
fi

required_cmds=(ditto codesign hdiutil plutil xattr file)
if [[ "$no_launcher_wrap" -eq 0 ]]; then
  required_cmds+=(clang)
fi
for cmd in "${required_cmds[@]}"; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    printf 'error: required macOS tool not found: %s\n' "$cmd" >&2
    exit 1
  fi
done

if [[ ! -f "$app_zip" ]]; then
  printf 'error: exported macOS zip not found: %s\n' "$app_zip" >&2
  exit 1
fi

mkdir -p "$(dirname "$out_dmg")" "$(dirname "$out_zip")"
out_dmg="$(cd "$(dirname "$out_dmg")" && pwd)/$(basename "$out_dmg")"
out_zip="$(cd "$(dirname "$out_zip")" && pwd)/$(basename "$out_zip")"
clean_version="${version#v}"

work_dir="$(mktemp -d)"
cleanup() { rm -rf "$work_dir"; }
trap cleanup EXIT

unpack_dir="$work_dir/unpack"
mkdir -p "$unpack_dir"
ditto -x -k "$app_zip" "$unpack_dir"

app_bundle="$(find "$unpack_dir" -maxdepth 2 -name '*.app' -type d | head -n 1)"
if [[ -z "$app_bundle" ]]; then
  printf 'error: no .app bundle found inside %s\n' "$app_zip" >&2
  exit 1
fi

stage_dir="$work_dir/dmg"
mkdir -p "$stage_dir"
target_app="$stage_dir/${app_name}.app"
mv "$app_bundle" "$target_app"

info_plist="$target_app/Contents/Info.plist"
if [[ -f "$info_plist" ]]; then
  /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier $bundle_id" "$info_plist" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleIdentifier string $bundle_id" "$info_plist"
  /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $clean_version" "$info_plist" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $clean_version" "$info_plist"
  /usr/libexec/PlistBuddy -c "Set :CFBundleVersion $clean_version" "$info_plist" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleVersion string $clean_version" "$info_plist"
  /usr/libexec/PlistBuddy -c "Delete :CFBundleURLTypes" "$info_plist" 2>/dev/null || true
  /usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes array" "$info_plist"
  /usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0 dict" "$info_plist"
  /usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0:CFBundleURLName string $bundle_id" "$info_plist"
  /usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0:CFBundleURLSchemes array" "$info_plist"
  /usr/libexec/PlistBuddy -c "Add :CFBundleURLTypes:0:CFBundleURLSchemes:0 string $url_scheme" "$info_plist"
  plutil -lint "$info_plist" >/dev/null
fi

# Wrap the executable with a tiny native Cocoa launcher so cold-start
# `popgun*://` URL events delivered before the engine loads are forwarded via
# `execv(..., "--", "popgun*://...")` in the same PID. Unity handles AppleEvents
# natively via Application.absoluteURL / deepLinkActivated (`--no-launcher-wrap`).
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
launcher_src="$script_dir/launcher.m"
bundle_exec=""
if [[ -f "$info_plist" ]]; then
  bundle_exec="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$info_plist" 2>/dev/null || true)"
fi
if [[ -z "$bundle_exec" ]]; then
  bundle_exec="$app_name"
fi
app_bin="$target_app/Contents/MacOS/${bundle_exec}"
if [[ "$no_launcher_wrap" -eq 0 && -f "$launcher_src" && -f "$app_bin" ]]; then
  mv "$app_bin" "${app_bin}.bin"
  clang_flags=(
    -fobjc-arc
    -O2
    -arch arm64
    -arch x86_64
    -mmacosx-version-min=11.0
    -framework Cocoa
  )
  if [[ "$unreal_windowed" -eq 1 ]]; then
    clang_flags+=(-DPOPGUN_UNREAL_WINDOWED)
  fi
  clang "${clang_flags[@]}" \
    "$launcher_src" \
    -o "$app_bin"
  chmod +x "$app_bin"
fi

# Strip Finder/resource-fork extended attributes restored by ditto before signing.
xattr -cr "$target_app"

# Sign inside-out: standalone Mach-O binaries/dylibs first, nested bundles/frameworks
# second, Contents/MacOS executables third, and the outer .app bundle last.
while IFS= read -r -d '' candidate; do
  if [[ "$candidate" == *.dylib || "$candidate" == *.so ]] || file -b "$candidate" | grep -q 'Mach-O'; then
    codesign --force --sign - "$candidate"
  fi
done < <(find "$target_app/Contents" -depth -type f ! -path "$target_app/Contents/MacOS/*" -print0)

while IFS= read -r -d '' nested_bundle; do
  codesign --force --sign - "$nested_bundle"
done < <(find "$target_app/Contents" -depth \( -name '*.bundle' -o -name '*.framework' \) -type d -print0)

if [[ -d "$target_app/Contents/MacOS" ]]; then
  while IFS= read -r -d '' mac_exec; do
    codesign --force --sign - "$mac_exec"
  done < <(find "$target_app/Contents/MacOS" -maxdepth 1 -type f -print0)
fi

codesign --force --sign - "$target_app"
codesign --verify --deep --strict "$target_app"

# Produce clean signed zip for Homebrew Cask (preserves code seal and symlinks).
rm -f "$out_zip"
ditto -c -k --sequesterRsrc --keepParent "$target_app" "$out_zip"

ln -s /Applications "$stage_dir/Applications"

cat > "$stage_dir/README.txt" <<EOF
${app_name} ${version}
=======================

1. Drag "${app_name}.app" into the Applications folder.
2. Because this is an unsigned open-source build, clear macOS Gatekeeper quarantine once:
   xattr -dr com.apple.quarantine "/Applications/${app_name}.app"
   (or open System Settings -> Privacy & Security -> Open Anyway).
3. Launch ${app_name}, enter your server IP:Port, and click Connect.
EOF

# Allocate explicit HFS+ headroom (+20% + 64 MiB) to avoid macOS hdiutil's
# auto-sized APFS container ENOSPC ("No space left on device") and retry if
# Spotlight briefly holds the temporary image ("Resource busy").
stage_kb="$(du -sk "$stage_dir" | awk '{print $1}')"
dmg_mb=$(( (stage_kb * 6 / 5 / 1024) + 64 ))
for attempt in 1 2 3; do
  rm -f "$out_dmg"
  if hdiutil create \
    -volname "${app_name} ${version}" \
    -fs HFS+ \
    -size "${dmg_mb}m" \
    -srcfolder "$stage_dir" \
    -ov \
    -format UDZO \
    "$out_dmg" >/dev/null; then
    break
  fi
  [[ "$attempt" -lt 3 ]] || exit 1
  sleep $(( attempt * 2 ))
done

[[ -s "$out_dmg" ]] || { printf 'error: dmg was not created: %s\n' "$out_dmg" >&2; exit 1; }
[[ -s "$out_zip" ]] || { printf 'error: signed app zip was not created: %s\n' "$out_zip" >&2; exit 1; }
