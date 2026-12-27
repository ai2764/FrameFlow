#!/bin/bash
set -euo pipefail
umask 077
prefix="${HOME}/.local/opt/FrameFlow"
while (($#)); do
    case "$1" in
        --prefix) prefix="${2:?missing absolute prefix}"; shift 2 ;;
        --help) echo "bash $0 [--prefix /absolute/path]"; exit 0 ;;
        *) echo "Unknown option $1" >&2; exit 2 ;;
    esac
done
[[ "$(uname -s -m)" == "Linux x86_64" ]] || { echo "Linux x86_64 required" >&2; exit 1; }
[[ "$prefix" == /* && ! -e "$prefix" && ! -L "$prefix" ]] || { echo "Choose a new absolute installation path" >&2; exit 1; }
mkdir -p "$(dirname "$prefix")"
stage="$(mktemp -d "$(dirname "$prefix")/.frameflow.XXXXXXXX")"
trap 'rm -rf -- "$stage"' EXIT
tail -n +@LINE@ "$0" | tar -xzf - -C "$stage"
(cd "$stage" && sha256sum --quiet -c SHA256SUMS)
"$stage/python/bin/python3" -I -B -c "import requests, aiohttp, PIL.Image"
mv -T "$stage" "$prefix"
trap - EXIT
echo "Installed FrameFlow. Run $prefix/frameflow"
if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
    echo "Install the ffmpeg package before rendering. On Ubuntu run sudo apt install ffmpeg."
fi
exit 0
