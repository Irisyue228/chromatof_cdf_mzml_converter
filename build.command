#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
[[ "$(uname -m)" = arm64 ]] || { echo "Use a native Apple Silicon terminal."; exit 1; }
xcrun --find swiftc >/dev/null
mkdir -p .build
if [[ -z "${CHROMATOF_BUILD_PYTHON:-}" ]]; then
    python3.13 -m venv .build/venv
    python="$PWD/.build/venv/bin/python"
    "$python" -m pip install -r requirements.txt 'pyinstaller==6.22.3'
else
    python="$CHROMATOF_BUILD_PYTHON"
fi
"$python" -c 'import platform; assert platform.machine() == "arm64"'
export PYINSTALLER_CONFIG_DIR="$PWD/.build/pyinstaller-cache"
app="$PWD/dist/ChromaTOF Converter.app"
[[ ! -e "$app" ]] || { echo "Move dist/ChromaTOF Converter.app aside before rebuilding."; exit 1; }
"$python" -m PyInstaller --noconfirm --distpath .build/engine-dist --workpath .build/pyinstaller cdf-engine.spec
mkdir -p "$app/Contents/"{MacOS,Resources}
cp Info.plist "$app/Contents/"
cp assets/AppIcon.icns "$app/Contents/Resources/"
cp -R .build/engine-dist/cdf-engine "$app/Contents/Resources/Engine"
swiftc -parse-as-library -target arm64-apple-macosx15.0 -module-cache-path "$PWD/.build/swift-cache" \
    App.swift -o "$app/Contents/MacOS/ChromaTOFConverter"
codesign --force --sign - "$app"
echo "Built $app"
