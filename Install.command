#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! xcode-select -p >/dev/null 2>&1; then
  echo '請在系統視窗安裝 Command Line Tools。安裝程式會等待完成。'
  xcode-select --install || true
  for i in {1..360}; do
    xcode-select -p >/dev/null 2>&1 && break
    sleep 5
  done
  xcode-select -p >/dev/null 2>&1 || { echo '開發工具尚未就緒，完成後請重新執行。'; exit 1; }
fi
packages=()
python3 -c 'import sys;assert sys.version_info >= (3,10)' >/dev/null 2>&1 || packages+=(python)
command -v "${MICROPYTHON:-micropython}" >/dev/null || packages+=(micropython)
if (( ${#packages} )); then
  if ! command -v brew >/dev/null; then
    echo '需要 Homebrew 才能安裝缺少的套件。接下來會啟動 Homebrew 官方安裝程序。'
    installer=$(mktemp)
    trap 'rm -f "$installer"' EXIT
    /usr/bin/curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh -o "$installer"
    /bin/bash "$installer"
    rehash
  fi
  brew install "${packages[@]}"
  rehash
fi
python3 -B source/check_setup.py
echo '完成。請雙擊 Start.command 啟動。'
