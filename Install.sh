#!/bin/sh
set -eu
cd "$(dirname "$0")"
admin(){
 if [ "$(id -u)" -eq 0 ]; then "$@"
 elif command -v sudo >/dev/null; then sudo "$@"
 else echo 'sudo is required to install missing packages.' >&2; exit 1; fi
}
case "$(uname -s)" in Linux) ;; *) echo 'Linux only. On macOS use Install.command.'; exit 1;; esac
if command -v apt-get >/dev/null; then
 manager=apt; tk=python3-tk; compiler=g++
elif command -v dnf >/dev/null; then
 manager=dnf; tk=python3-tkinter; compiler=gcc-c++
elif command -v pacman >/dev/null; then
 manager=pacman; tk=tk; compiler=gcc
else
 echo 'Unsupported package manager. Install Python 3.10+, Tk, g++ or clang++ manually.'
 exit 1
fi
py=python3
if [ "$manager" = pacman ]; then py=python; fi
set --
python3 -c 'import sys;assert sys.version_info >= (3,10)' >/dev/null 2>&1 || set -- "$@" "$py"
python3 -c 'import tkinter' >/dev/null 2>&1 || set -- "$@" "$tk"
command -v "${CXX:-clang++}" >/dev/null || command -v g++ >/dev/null || set -- "$@" "$compiler"
if [ "$#" -gt 0 ] || ! command -v "${MICROPYTHON:-micropython}" >/dev/null; then
 case "$manager" in
 apt)
  admin apt-get update
  if ! command -v micropython >/dev/null && apt-cache show micropython >/dev/null 2>&1; then set -- "$@" micropython; fi
  if [ "$#" -gt 0 ]; then admin apt-get install -y "$@"; fi;;
 dnf)
  if ! command -v micropython >/dev/null && dnf info micropython >/dev/null 2>&1; then set -- "$@" micropython; fi
  if [ "$#" -gt 0 ]; then admin dnf install -y "$@"; fi;;
 pacman)
  if ! command -v micropython >/dev/null && pacman -Si micropython >/dev/null 2>&1; then set -- "$@" micropython; fi
  if [ "$#" -gt 0 ]; then admin pacman -S --needed --noconfirm "$@"; fi;;
 esac
fi
python3 -B source/check_setup.py
echo 'Ready. Run sh Start.sh'
