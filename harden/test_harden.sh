#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Host tests for the hardening logic (HARDEN.md). Exit 0 = all pass.
#   amvenc_limits.h (layouts, QP floor), rgbfit.py (matrix fit, against
#   ffmpeg's own conversions), slices.py (slice-structure checker).
# The single-slice checks need two 720p encoder streams (HARDEN_STREAMS, default
# test/hw_*_720p_60f_qp28.h264); a missing stream is a SKIP. Needs ffmpeg.
# Everything is written to a temporary directory, which is removed at the end.
cd "$(dirname "$0")/.."
D=$(mktemp -d "${TMPDIR:-/tmp}/th.XXXXXX") || exit 1
trap 'rm -rf "$D"' EXIT
fails=0
ok() { echo "PASS $1"; }
no() { echo "FAIL $1"; fails=$((fails + 1)); }

tool/test_limits.sh > "$D/limits.out" && ok "test_limits ($(grep -o '[0-9]* pass, [0-9]* fail' "$D/limits.out"))" \
	|| { cat "$D/limits.out"; no test_limits; }

python3 harden/rgbfit.py selftest > "$D/self.out" && ok "rgbfit selftest" || { cat "$D/self.out"; no "rgbfit selftest"; }

# rgbfit against ffmpeg's swscale: it must name the matrix and range ffmpeg used
python3 harden/rgbfit.py gen 640 360 "$D/p"
for c in "rgb24 bt601 tv 3 bt601 limited RGB" "rgb24 bt709 tv 3 bt709 limited RGB" \
	 "rgb24 bt709 pc 3 bt709 full RGB" "bgr24 bt601 tv 3 bt601 limited BGR" \
	 "rgba bt709 tv 4 bt709 limited RGBX" "bgra bt601 pc 4 bt601 full BGRX" "argb bt709 tv 4 bt709 limited XRGB"; do
	set -- $c
	ffmpeg -v error -y -f rawvideo -pix_fmt $1 -s 640x360 -i "$D/p.$([ $4 = 3 ] && echo rgb24 || echo rgba)" \
		-vf scale=out_color_matrix=$2:out_range=$3 -pix_fmt yuv420p -f rawvideo "$D/s.yuv"
	best=$(python3 harden/rgbfit.py fit "$D/p.json" "$D/s.yuv" $4 | sed -n '5p' | awk '{print $3, $4, $5}')
	# ffmpeg reads our R,G,B(,A) bytes as $1, so the fit must report $1's byte order
	[ "$best" = "$5 $6 $7" ] && ok "rgbfit: ffmpeg $1 $2 $3 -> $best" || no "rgbfit: ffmpeg $1 $2 $3 -> '$best', want '$5 $6 $7'"
done

# slices.py on stored single-slice 720p streams: rows 45 passes, rows 1 and 10 must fail
for f in ${HARDEN_STREAMS:-test/hw_testsrc2_720p_60f_qp28.h264 test/hw_mandelbrot_720p_60f_qp28.h264}; do
	if [ ! -f "$f" ]; then echo "SKIP slices.py single-slice checks: $f missing"; continue; fi
	python3 harden/slices.py $f 1280 720 45 60 > /dev/null && ok "slices.py single slice $f" || no "slices.py single slice $f"
	python3 harden/slices.py $f 1280 720 1 > /dev/null && no "slices.py rows 1 accepted $f" || ok "slices.py rejects rows 1 on $f"
	python3 harden/slices.py $f 1280 720 45 59 > /dev/null && no "slices.py wrong frame count accepted" || ok "slices.py rejects a wrong frame count"
done
# a multi-slice stream from libx264 (slices of 4 rows at 720p = 12 slices, last one 1 row)
ffmpeg -v error -y -f lavfi -i testsrc2=size=1280x720:rate=30 -frames:v 10 -c:v libx264 -profile:v baseline \
	-x264-params slice-max-mbs=320:sliced-threads=0 "$D/x.h264" 2>/dev/null
if [ -s "$D/x.h264" ]; then
	python3 harden/slices.py "$D/x.h264" 1280 720 4 10 > /dev/null && ok "slices.py on libx264 4-row slices" || no "slices.py on libx264 4-row slices"
	python3 harden/slices.py "$D/x.h264" 1280 720 5 > /dev/null && no "slices.py rows 5 accepted on 4-row slices" || ok "slices.py rejects rows 5 on 4-row slices"
else
	echo "SKIP libx264 multi-slice check (no libx264)"
fi
echo "== $fails failure(s)"
exit $((fails != 0))
