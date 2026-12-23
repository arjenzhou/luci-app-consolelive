#!/bin/sh
set -eu
work=$(mktemp -d)
cleanup() {
    for job in "${sink:-}" "${relay:-}"; do
        [ -n "$job" ] || continue
        kill "$job" 2>/dev/null || :
        wait "$job" 2>/dev/null || :
    done
    rm -f "$work/out.flv" "$work/progress" "$work/session"
    rm -f "$work/source.flv" "$work/expected" "$work/actual"
    rmdir "$work"
}
trap cleanup EXIT
ffmpeg -loglevel error -f lavfi -i testsrc2=size=320x180:rate=25 -f lavfi -i sine \
    -t 3 -c:v libx264 -c:a aac -metadata title=private-marker -f flv "$work/source.flv"
router=127.0.0.1
url=rtmp://127.0.0.1:11936/live/test
timeout 15 ffmpeg -loglevel error -listen 1 -i rtmp://127.0.0.1:11936/live -c copy "$work/out.flv" &
sink=$!
printf '{"url":"%s","router":"%s","work":"%s","mode":"rtmp","limit":4}' "$url" "$router" "$work" |
    ucode -L "$PWD/root/usr/share/ucode" root/usr/share/ucode/consolelive/media.uc "$$" &
relay=$!
sleep 1
ffmpeg -loglevel error -i "$work/source.flv" -c copy -f flv rtmp://127.0.0.1:11935/app/consolelive
wait "$relay"
relay=
wait "$sink"
sink=
test ! -e "$work/progress"
test ! -e "$work/session"
grep -q private-marker "$work/source.flv"
if grep -q private-marker "$work/out.flv"; then exit 1; fi
# A listening FFmpeg can log an input I/O error when its RTMP peer disconnects.
# Check actual coded packets and decoded samples, including the tail of the clip.
for codec in copy decode; do
    set --
    if [ "$codec" = copy ]; then set -- -c copy; fi
    ffmpeg -loglevel error -xerror -i "$work/source.flv" -map 0:v -map 0:a "$@" -f streamhash -hash sha256 - > "$work/expected"
    ffmpeg -loglevel error -xerror -i "$work/out.flv" -map 0:v -map 0:a "$@" -f streamhash -hash sha256 - > "$work/actual"
    test "$(wc -l < "$work/actual")" -eq 2
    cmp "$work/expected" "$work/actual"
    printf 'Matching video and audio hashes (%s)\n' "$codec"
done
