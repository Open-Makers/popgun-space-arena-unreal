#!/bin/bash
set -euo pipefail

# Native UE 5.9 Shipping packager for standalone SpaceArena (Windows Git Bash & Linux).
# Usage: bash scripts/package-space-arena.sh windows|linux <vTAG> <abs-out-dir>

WORK_DIR=""
DEFAULT_GAME_INI=""
PLATFORM=""

die() { printf 'error: %s\n' "$*" >&2; exit 1; }
cleanup() {
  if [[ -n "$WORK_DIR" && -f "${WORK_DIR}/DefaultGame.ini.bak" && -n "$DEFAULT_GAME_INI" ]]; then
    cp "${WORK_DIR}/DefaultGame.ini.bak" "$DEFAULT_GAME_INI"
  fi
  if [[ -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then rm -rf "$WORK_DIR"; fi
}
conv_path() { if [[ "$PLATFORM" == "windows" ]] && command -v cygpath >/dev/null 2>&1; then cygpath "$1" "$2"; else printf '%s\n' "$2"; fi; }
run_ue() { if [[ "$PLATFORM" == "windows" ]]; then MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' "$@"; else "$@"; fi; }
resolve_python() {
  local py
  for py in python3 python; do
    if command -v "$py" >/dev/null 2>&1 && "$py" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
      printf '%s\n' "$py"; return 0
    fi
  done
  die "Python 3.9+ not found"
}

if [[ $# -ne 3 ]]; then
  printf 'Usage: bash scripts/package-space-arena.sh windows|linux <vTAG> <abs-out-dir>\n' >&2
  exit 2
fi

PLATFORM="$1"
TAG="$2"
RAW_OUT_DIR="$3"
[[ "$PLATFORM" == "windows" || "$PLATFORM" == "linux" ]] || die "platform must be windows or linux, got: $PLATFORM"
[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z.-]+)?$ ]] || die "invalid tag: $TAG"

if [[ "$PLATFORM" == "windows" ]]; then
  [[ "$RAW_OUT_DIR" == /* || "$RAW_OUT_DIR" =~ ^[A-Za-z]:[/\\] ]] || die "path must be absolute: $RAW_OUT_DIR"
  case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) ;; *) die "windows build requires Windows Git Bash" ;; esac
else
  [[ "$RAW_OUT_DIR" == /* ]] || die "path must be absolute: $RAW_OUT_DIR"
  [[ "$(uname -s)" == "Linux" ]] || die "linux build requires native Linux"
fi
[[ -n "${UE_ROOT:-}" ]] || die "UE_ROOT environment variable is required"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UPROJECT="${REPO_ROOT}/SpaceArena.uproject"
DEFAULT_GAME_INI="${REPO_ROOT}/Config/DefaultGame.ini"
CREDITS_SRC="${REPO_ROOT}/CREDITS.txt"
[[ -f "$UPROJECT" && -f "$DEFAULT_GAME_INI" && -s "$CREDITS_SRC" ]] || die "missing SpaceArena.uproject, DefaultGame.ini, or CREDITS.txt"

UE_ROOT_POSIX="$(conv_path -u "$UE_ROOT")"; UE_ROOT_POSIX="${UE_ROOT_POSIX%/}"
OUT_DIR="$(conv_path -u "$RAW_OUT_DIR")"; OUT_DIR="${OUT_DIR%/}"
[[ -d "$UE_ROOT_POSIX" ]] || die "UE_ROOT directory not found: $UE_ROOT_POSIX"
PYTHON_BIN="$(resolve_python)"

if [[ "$PLATFORM" == "windows" ]]; then
  UE_PLATFORM="Win64"; STAGE_NAME="Windows"; FFI_NAME="popgun_ffi.dll"; ARCHIVE_EXT="zip"
  RUN_UAT="${UE_ROOT_POSIX}/Engine/Build/BatchFiles/RunUAT.bat"
  UE_BUILD="${UE_ROOT_POSIX}/Engine/Build/BatchFiles/Build.bat"
  UE_EDITOR_CMD="${UE_ROOT_POSIX}/Engine/Binaries/Win64/UnrealEditor-Cmd.exe"
  UE_PAK="${UE_ROOT_POSIX}/Engine/Binaries/Win64/UnrealPak.exe"
else
  UE_PLATFORM="Linux"; STAGE_NAME="Linux"; FFI_NAME="libpopgun_ffi.so"; ARCHIVE_EXT="tar.gz"
  RUN_UAT="${UE_ROOT_POSIX}/Engine/Build/BatchFiles/RunUAT.sh"
  UE_BUILD="${UE_ROOT_POSIX}/Engine/Build/BatchFiles/Linux/Build.sh"
  UE_EDITOR_CMD="${UE_ROOT_POSIX}/Engine/Binaries/Linux/UnrealEditor-Cmd"
  UE_PAK="${UE_ROOT_POSIX}/Engine/Binaries/Linux/UnrealPak"
fi
for tool in "$RUN_UAT" "$UE_BUILD" "$UE_EDITOR_CMD" "$UE_PAK"; do
  [[ -f "$tool" && ( "$PLATFORM" == "windows" || -x "$tool" ) ]] || die "missing UE tool: $tool"
done

FFI_SRC="${REPO_ROOT}/Plugins/PopgunSDK/Source/ThirdParty/popgun_ffi/lib/${UE_PLATFORM}/${FFI_NAME}"
[[ -s "$FFI_SRC" ]] || die "FFI library not found (run ./scripts/install-sdk.sh first): $FFI_SRC"
if [[ "$PLATFORM" == "linux" ]]; then chmod 0755 "$FFI_SRC"; fi

mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"
WORK_DIR="$(mktemp -d)"
STAGE_DIR="${WORK_DIR}/stage"
mkdir -p "$STAGE_DIR"
trap cleanup EXIT

NATIVE_UPROJECT="$(conv_path -w "$UPROJECT")"
NATIVE_PREPARE="$(conv_path -w "${REPO_ROOT}/scripts/prepare_space_arena_assets.py")"
NATIVE_IMPORT="$(conv_path -w "${REPO_ROOT}/scripts/ue_import_space_arena_assets.py")"
NATIVE_STAGE_DIR="$(conv_path -w "$STAGE_DIR")"

printf '==> Building SpaceArenaEditor (%s Development)...\n' "$UE_PLATFORM"
run_ue "$UE_BUILD" SpaceArenaEditor "$UE_PLATFORM" Development "$NATIVE_UPROJECT" -WaitMutex

printf '==> Preparing SpaceArena assets...\n'
"$PYTHON_BIN" "$NATIVE_PREPARE"

IMPORT_MANIFEST="${REPO_ROOT}/Intermediate/imported_assets_manifest.json"
rm -f "$IMPORT_MANIFEST"
printf '==> Importing SpaceArena assets via UnrealEditor-Cmd...\n'
run_ue "$UE_EDITOR_CMD" "$NATIVE_UPROJECT" -NullRHI -NoSplash -Unattended -NoSound \
  -LogCmds="LogInterchangeEngine Off" "-ExecutePythonScript=${NATIVE_IMPORT}"

[[ -s "$IMPORT_MANIFEST" ]] || die "asset import failed (missing manifest $IMPORT_MANIFEST)"
for sentinel in \
  Models/Ships/SM_vanguard_viper.uasset Models/Ships/SM_vanguard_viper_cockpit.uasset \
  Models/Arena/SM_aurora.uasset Models/Arena/SM_bastion.uasset \
  Audio/Music/SW_music_01.uasset Audio/SFX/SW_player_laser_v1.uasset Audio/SFX/SW_engine_hum_loop.uasset \
  Materials/M_GasGiant.uasset Materials/M_SpaceSky.uasset Materials/M_FireVolume.uasset \
  UI/HologramAurora.png UI/HologramBastion.png; do
  [[ -s "${REPO_ROOT}/Content/${sentinel}" ]] || die "missing asset sentinel: Content/$sentinel"
done

mkdir -p "${REPO_ROOT}/Content/Maps"
cp -f "${REPO_ROOT}/maps/carriers.toml" "${REPO_ROOT}/Content/Maps/carriers.toml"

cp "$DEFAULT_GAME_INI" "${WORK_DIR}/DefaultGame.ini.bak"
"$PYTHON_BIN" - "$DEFAULT_GAME_INI" "${TAG#v}" <<'PY'
import pathlib, re, sys

ini_path = pathlib.Path(sys.argv[1])
version = sys.argv[2]
text = ini_path.read_text(encoding="utf-8")
section = "[/Script/EngineSettings.GeneralProjectSettings]"
if section in text:
    if re.search(r"(?m)^ProjectVersion=.*$", text):
        text = re.sub(r"(?m)^ProjectVersion=.*$", f"ProjectVersion={version}", text, count=1)
    else:
        text = text.replace(section, f"{section}\nProjectVersion={version}", 1)
else:
    text = f"{text.rstrip()}\n\n{section}\nProjectVersion={version}\n"
ini_path.write_text(text, encoding="utf-8")
PY
printf '\n[/Script/UnrealEd.ProjectPackagingSettings]\n+DirectoriesToAlwaysCook=(Path="/Game/Models")\n+DirectoriesToAlwaysCook=(Path="/Game/Audio")\n+DirectoriesToAlwaysCook=(Path="/Game/Materials")\n' >> "$DEFAULT_GAME_INI"

printf '==> Packaging SpaceArena Shipping (%s)...\n' "$UE_PLATFORM"
run_ue "$RUN_UAT" BuildCookRun "-project=${NATIVE_UPROJECT}" -noP4 "-targetplatform=${UE_PLATFORM}" \
  "-platform=${UE_PLATFORM}" -clientconfig=Shipping -cook -allmaps -build -stage \
  "-stagingdirectory=${NATIVE_STAGE_DIR}" -pak -nodebuginfo -utf8output

STAGED_DIR=""
for cand in "${STAGE_DIR}/${STAGE_NAME}" "${STAGE_DIR}/${STAGE_NAME}NoEditor"; do
  if [[ -d "$cand" ]]; then STAGED_DIR="$cand"; break; fi
done
[[ -n "$STAGED_DIR" ]] || die "staged build directory not found under $STAGE_DIR"

find "$STAGED_DIR" -type f \( -name '*.pdb' -o -name '*.debug' -o -name '*.sym' -o -name 'Manifest_DebugFiles_*.txt' \) -delete
find "$STAGED_DIR" -type d -name '*.dSYM' -exec rm -rf {} +
STRAY="$(find "$STAGED_DIR" \( -name '*.pdb' -o -name '*.debug' -o -name '*.sym' -o -name 'UnrealEditor*' \) -print -quit)"
[[ -z "$STRAY" ]] || die "unexpected debug/editor artifact in stage: $STRAY"

BIN_DIR="${STAGED_DIR}/SpaceArena/Binaries/${UE_PLATFORM}"
if [[ "$PLATFORM" == "windows" ]]; then
  [[ -s "${STAGED_DIR}/SpaceArena.exe" ]] || die "missing SpaceArena.exe"
  [[ -s "${BIN_DIR}/SpaceArena-Win64-Shipping.exe" || -s "${BIN_DIR}/SpaceArena.exe" ]] || die "missing Win64 Shipping exe"
else
  SHIP_BIN="${BIN_DIR}/SpaceArena-Linux-Shipping"
  [[ -s "$SHIP_BIN" ]] || SHIP_BIN="${BIN_DIR}/SpaceArena"
  [[ -s "${STAGED_DIR}/SpaceArena.sh" && -s "$SHIP_BIN" ]] || die "missing Linux launcher or Shipping binary"
  chmod 0755 "${STAGED_DIR}/SpaceArena.sh" "$SHIP_BIN"
fi
STAGED_FFI="${BIN_DIR}/${FFI_NAME}"
if [[ ! -s "$STAGED_FFI" ]] || ! cmp -s "$FFI_SRC" "$STAGED_FFI"; then die "staged FFI missing or mismatched: $STAGED_FFI"; fi
if [[ "$PLATFORM" == "linux" ]]; then chmod 0755 "$STAGED_FFI"; fi

PAKS_DIR="${STAGED_DIR}/SpaceArena/Content/Paks"
PAK_FILE="$(find "$PAKS_DIR" -maxdepth 1 -name '*.pak' -type f | head -n 1 || true)"
[[ -f "$PAK_FILE" ]] || die "cooked .pak not found under $PAKS_DIR"
UTOC_FILE="${PAK_FILE%.pak}.utoc"; UCAS_FILE="${PAK_FILE%.pak}.ucas"; SIZE_FILE="$PAK_FILE"
if [[ -f "$UTOC_FILE" && -f "$UCAS_FILE" ]]; then SIZE_FILE="$UCAS_FILE"; fi
PAK_BYTES="$(wc -c < "$SIZE_FILE" | tr -d '[:space:]')"
(( PAK_BYTES > 30000000 )) || die "cooked payload too small (${PAK_BYTES} bytes): $SIZE_FILE"
PAK_LIST="$(run_ue "$UE_PAK" "$(conv_path -w "$PAK_FILE")" -List)"
if [[ -f "$UTOC_FILE" ]]; then PAK_LIST+=$'\n'"$(run_ue "$UE_PAK" "$(conv_path -w "$UTOC_FILE")" -List)"; fi
for asset in SM_vanguard_{viper,nova,wraith,bastion,viper_cockpit} M_Vanguard{Skin,Metal,Light} T_VanguardPanels \
  SM_aurora SM_bastion SW_music_01 SW_player_laser_v1 SW_engine_hum_loop M_GasGiant M_SpaceSky M_FireVolume; do
  grep -Eq "(^|[/\\\\])${asset}\\.uasset([^[:alnum:]_]|$)" <<< "$PAK_LIST" || die "cooked asset missing: $asset"
done
for asset in HologramAurora.png HologramBastion.png ShipPreview_{Viper,Nova,Wraith,Bastion}.png; do
  [[ -s "${STAGED_DIR}/SpaceArena/Content/UI/${asset}" ]] || grep -Eq "(^|[/\\\\])UI[/\\\\]${asset}([^[:alnum:]_]|$)" <<< "$PAK_LIST" || die "UI image missing: $asset"
done
[[ -s "${STAGED_DIR}/SpaceArena/Content/Maps/carriers.toml" ]] || grep -Eq "(^|[/\\\\])Maps[/\\\\]carriers\\.toml([^[:alnum:]_]|$)" <<< "$PAK_LIST" || die "Menu backdrop map missing: Maps/carriers.toml"
cp -f "$CREDITS_SRC" "${STAGED_DIR}/CREDITS.txt"

PAYLOAD_NAME="PopGun-Arena-Unreal"
FINAL_ARCHIVE="${OUT_DIR}/popgun-arena-unreal-${TAG}-${PLATFORM}.${ARCHIVE_EXT}"
mv "$STAGED_DIR" "${WORK_DIR}/${PAYLOAD_NAME}"
printf '==> Creating %s...\n' "$FINAL_ARCHIVE"
if [[ "$PLATFORM" == "windows" ]]; then
  "$PYTHON_BIN" - "$(conv_path -w "$WORK_DIR")" "$PAYLOAD_NAME" "$(conv_path -w "$FINAL_ARCHIVE")" <<'PY'
import pathlib, sys, zipfile
work, name, out = pathlib.Path(sys.argv[1]), sys.argv[2], pathlib.Path(sys.argv[3])
with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    for p in sorted((work / name).rglob("*")):
        if p.is_file():
            zf.write(p, p.relative_to(work).as_posix())
PY
else
  tar -C "$WORK_DIR" -czf "$FINAL_ARCHIVE" "$PAYLOAD_NAME"
fi
printf 'Packaged %s (%s bytes)\n' "$FINAL_ARCHIVE" "$(wc -c < "$FINAL_ARCHIVE" | tr -d '[:space:]')"
