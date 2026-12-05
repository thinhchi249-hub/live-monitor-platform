#!/bin/bash
set -euo pipefail

source_dir="$(cd "$(dirname "$0")" && pwd)"
app="${1:-$HOME/Applications/同刻直播录制.app}"
parent="$(dirname "$app")"
mkdir -p "$parent"
if [[ -e "$app" ]]; then
  printf '应用已存在。请传入一个新路径构建，或先在访达移走旧版本。\n' >&2
  exit 1
fi
stage="$(mktemp -d "$parent/.tongke-build.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
bundle="$stage/Tongke.app"
mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources"
cp "$source_dir/Info.plist" "$bundle/Contents/"
cp "$source_dir"/resources/* "$bundle/Contents/Resources/"
swiftc "$source_dir/Launcher.swift" -target "$(uname -m)-apple-macosx13.0" -o "$bundle/Contents/MacOS/Tongke"
codesign --force --sign - "$bundle"
codesign --verify --strict "$bundle"
mv "$bundle" "$app"
printf '%s\n' "$app"
