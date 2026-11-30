#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# test_spsfix.sh: run the SPS rewriter (sps.c via spsfix) over stored encoder
# streams and check the result with ffmpeg/ffprobe (and VideoToolbox on macOS).
# Prints one PASS/FAIL/SKIP line per check; exit status = number of failures.
# The streams are not in the repository: put them under test/ or name them
# with the SPSFIX_* variables below; a missing stream is a SKIP.
# Work files and SPS trace excerpts go to a temporary directory, removed at the
# end (set SPSFIX_TRACE_DIR to keep the <case>.sps.txt traces somewhere).
set -u
cd "$(dirname "$0")/.." || exit 1
W=$(mktemp -d "${TMPDIR:-/tmp}/spsfix.XXXXXX") || exit 1
trap 'rm -rf "$W"' EXIT
R=${SPSFIX_TRACE_DIR:-$W}
mkdir -p "$R"
gcc -O2 -Wall -Wextra -o "$W/spsfix" tool/spsfix.c tool/sps.c -lm || exit 1
S=$W/spsfix
# Input streams from the encoder (repo-relative; override with SPSFIX_*). A missing one is a SKIP.
T720=${SPSFIX_T720:-test/hw_testsrc2_720p_60f_qp28.h264}
M720=${SPSFIX_M720:-test/hw_mandelbrot_720p_60f_qp28.h264}
B1=${SPSFIX_B1:-test/b1.h264}               # 1920x1080, 10 frames
C1080=${SPSFIX_C1080:-test/f_T0_cbr6000.h264} # 1080p CBR 6000
T320=${SPSFIX_T320:-test/t320.h264}           # 320x240, 30 frames
fail=0
ok() { echo "PASS $*"; }
bad() { echo "FAIL $*"; fail=$((fail + 1)); }

# SPS count, and whether every non-SPS NAL of $1 equals the one in $2
nalcmp() {
	python3 - "$1" "$2" <<'EOF'
import re, sys
def nals(p):
    d = open(p, 'rb').read()
    starts = [m.end() for m in re.finditer(b'\x00\x00\x01', d)]
    out = []
    for i, s in enumerate(starts):
        e = starts[i + 1] - 3 if i + 1 < len(starts) else len(d)
        out.append(d[s:e].rstrip(b'\x00'))
    return out
a, b = nals(sys.argv[1]), nals(sys.argv[2])
sa = [x for x in a if x and x[0] & 0x1f == 7]
sb = [x for x in b if x and x[0] & 0x1f == 7]
ra = [x for x in a if not (x and x[0] & 0x1f == 7)]
rb = [x for x in b if not (x and x[0] & 0x1f == 7)]
same_sps = len(set(sb)) == 1
print(len(sa), len(sb), int(ra == rb), int(same_sps), len(ra))
EOF
}

# decoded frame hashes, every frame (passthrough: no frame-rate conversion)
md5s() { ffmpeg -v error -i "$1" -fps_mode passthrough -f framemd5 - | grep -v '^#' | awk -F, '{print $NF}'; }
# seconds between the first two packets of a container file
pktdt() { ffprobe -v error -select_streams v:0 -show_entries packet=pts_time -of csv=p=0 "$1" | head -2 | tr '\n' ' ' | awk '{printf "%.6f", $2 - $1}'; }
# the same through Apple's VideoToolbox decoder (a second SPS parser)
vtmd5s() {
	ffmpeg -v error -hwaccel videotoolbox -hwaccel_output_format videotoolbox_vld -i "$1" \
		-vf hwdownload,format=nv12 -fps_mode passthrough -f framemd5 - | grep -v '^#' | awk -F, '{print $NF}'
}
# frames the default ffmpeg pipeline (frame-rate conversion on) decodes
nfdef() { ffmpeg -v error -i "$1" -f framemd5 - | grep -vc '^#'; }

# case name in fps "spsfix opts" profile level rate [trace "field=value" ...]
check() {
	local name=$1 in=$2 fps=$3 opts=$4 prof=$5 lvl=$6 rate=$7
	shift 7
	if [ ! -f "$in" ]; then
		echo "SKIP $name: $in missing"
		return
	fi
	local o=$W/$name.h264
	# shellcheck disable=SC2086
	if ! $S -r "$fps" $opts "$in" "$o" 2>"$W/$name.log"; then
		bad "$name: spsfix $(cat "$W/$name.log")"
		return
	fi
	set -- "$@"
	read -r na nb same one nother <<<"$(nalcmp "$in" "$o")"
	[ "$na" = "$nb" ] && [ "$na" -ge 1 ] && grep -q "$na SPS rewritten" "$W/$name.log" &&
		ok "$name: $na/$na SPS rewritten" || bad "$name: SPS count in $na out $nb"
	[ "$same" = 1 ] && ok "$name: $nother non-SPS NALs (PPS, slices) byte-identical" ||
		bad "$name: non-SPS NALs differ"
	[ "$one" = 1 ] && ok "$name: all rewritten SPS identical" || bad "$name: rewritten SPS differ"

	local pr
	pr=$(ffprobe -v error -select_streams v:0 -show_entries stream=profile,level,color_range,color_space,color_primaries,color_transfer -of compact=p=0 "$o")
	echo "     ffprobe: $pr"
	echo "$pr" | grep -q "profile=$prof|level=$lvl|" && ok "$name: profile '$prof' level $lvl" ||
		bad "$name: want profile=$prof level=$lvl"

	ffmpeg -hide_banner -bsf:v trace_headers -i "$o" -c copy -f null - 2>&1 |
		sed 's/^\[trace_headers @ [^]]*\] //' |
		awk '/Sequence Parameter Set/{p=1} /Picture Parameter Set/{if(p)exit} p' >"$R/$name.sps.txt"
	local kv f v
	for kv in "$@"; do
		f=${kv%%=*}
		v=${kv#*=}
		grep -Eq "[[:space:]]$f[[:space:]].* = $v\$" "$R/$name.sps.txt" && ok "$name: trace $f = $v" ||
			bad "$name: trace $f != $v"
	done

	local e
	e=$(ffmpeg -v error -i "$o" -f null - 2>&1 | wc -l | tr -d ' ')
	[ "$e" = 0 ] && ok "$name: ffmpeg -v error decode clean" || bad "$name: $e decode error lines"
	md5s "$in" >"$W/$name.in.md5"
	md5s "$o" >"$W/$name.out.md5"
	local nf
	nf=$(wc -l <"$W/$name.in.md5" | tr -d ' ')
	cmp -s "$W/$name.in.md5" "$W/$name.out.md5" && [ "$nf" -gt 0 ] &&
		ok "$name: $nf decoded frame md5s identical to the original" || bad "$name: frame md5s differ"

	if [ "$(uname)" = Darwin ]; then
		vtmd5s "$in" >"$W/$name.vin.md5" 2>"$W/$name.vt.err"
		vtmd5s "$o" >"$W/$name.vout.md5" 2>>"$W/$name.vt.err"
		[ ! -s "$W/$name.vt.err" ] && [ -s "$W/$name.vout.md5" ] && cmp -s "$W/$name.vin.md5" "$W/$name.vout.md5" &&
			ok "$name: VideoToolbox decode clean, $(wc -l <"$W/$name.vout.md5" | tr -d ' ') frame md5s identical to the original" ||
			bad "$name: VideoToolbox decode differs or errors"
	fi

	local c rr dt want tol
	want=$(echo "$rate" | awk -F/ '{printf "%.6f", $2 / $1}')
	for c in mp4 flv; do
		if ! ffmpeg -v error -y -i "$o" -c copy "$W/$name.$c" 2>"$W/$name.$c.log" || [ -s "$W/$name.$c.log" ]; then
			bad "$name: $c mux: $(head -3 "$W/$name.$c.log")"
			continue
		fi
		rr=$(ffprobe -v error -select_streams v:0 -show_entries stream=r_frame_rate,profile,level -of compact=p=0 "$W/$name.$c")
		md5s "$W/$name.$c" >"$W/$name.$c.md5"
		dt=$(pktdt "$W/$name.$c")
		tol=0.0001
		[ "$c" = flv ] && tol=0.0015	# FLV timestamps are in ms
		echo "$rr" | grep -q "r_frame_rate=$rate" && cmp -s "$W/$name.in.md5" "$W/$name.$c.md5" &&
			awk -v a="$dt" -v b="$want" -v t="$tol" 'BEGIN{d=a-b; exit !(d < t && d > -t)}' &&
			ok "$name: -c copy $c clean, $rr, packet spacing ${dt}s, $nf frames identical, default-pipeline decode $(nfdef "$W/$name.$c")/$nf" ||
			bad "$name: $c $rr dt=$dt want $want"
	done
}

echo "== default options leave every stored stick stream byte-identical"
n=0
nbad=0
for f in $(find ${SPSFIX_STREAM_DIRS:-test} -name '*.h264' 2>/dev/null); do
	n=$((n + 1))
	if ! $S "$f" "$W/id.h264" 2>/dev/null || ! cmp -s "$f" "$W/id.h264"; then
		nbad=$((nbad + 1))
		echo "     not identical: $f"
	fi
done
if [ "$n" = 0 ]; then echo "SKIP identity: no streams found"
else [ "$nbad" = 0 ] && ok "identity: $n/$n streams byte-identical (parsed and re-encoded)" ||
	bad "identity: $nbad of $n differ"; fi

echo "== stock stream, default options (baseline for the mux checks)"
check t720_stock "$T720" 30 "" Baseline 40 25/1 vui_parameters_present_flag=0 constraint_set1_flag=0
echo "== recommended set (-X)"
check t720_30_rec "$T720" 30 -X "Constrained Baseline" 40 30/1 \
	constraint_set0_flag=1 constraint_set1_flag=1 constraint_set2_flag=0 level_idc=40 \
	vui_parameters_present_flag=1 video_full_range_flag=0 colour_primaries=1 \
	transfer_characteristics=1 matrix_coefficients=1 num_units_in_tick=1 time_scale=60 \
	fixed_frame_rate_flag=1 max_num_reorder_frames=0 max_dec_frame_buffering=1 \
	frame_cropping_flag=0
check m720_60_rec "$M720" 60 -X "Constrained Baseline" 40 60/1 level_idc=40 time_scale=120
check c1080_30_rec "$C1080" 30 -X "Constrained Baseline" 40 30/1 \
	level_idc=40 frame_cropping_flag=1 frame_crop_bottom_offset=4 time_scale=60
check c1080_60_rec "$C1080" 60 -X "Constrained Baseline" 42 60/1 \
	level_idc=42 frame_cropping_flag=1 frame_crop_bottom_offset=4 time_scale=120
echo "== single options"
check b1_2997_cb_timing "$B1" 29.97 "-S cb,timing" "Constrained Baseline" 40 30000/1001 \
	num_units_in_tick=1001 time_scale=60000 frame_crop_bottom_offset=4 \
	video_signal_type_present_flag=0 bitstream_restriction_flag=0
check t320_cbx_l42_full "$T320" 30 "-S cbx,level=42,full" "Constrained Baseline" 42 25/1 \
	constraint_set2_flag=1 level_idc=42 video_full_range_flag=1 colour_primaries=1 \
	timing_info_present_flag=0 bitstream_restriction_flag=0
check t720_bsr "$T720" 30 "-S bsr" "Baseline" 40 25/1 \
	constraint_set1_flag=0 timing_info_present_flag=0 bitstream_restriction_flag=1 max_dec_frame_buffering=1

echo "== edge cases"
if [ -f "$T720" ]; then
	$S -S cb "$T720" "$W/cb.h264" 2>/dev/null
	d=$(cmp -l "$T720" "$W/cb.h264" | tr -s ' ' | sed 's/^ //')
	# cmp -l: 1-based offset, octal bytes; offset 7 = constraint byte after 00 00 00 01 67 42
	[ "$d" = "7 0 300" ] && ok "cb only: exactly one byte differs (offset 7, 0x00 -> 0xc0)" || bad "cb only: $d"
	$S -r 60 -S level=auto "$T720" "$W/la.h264" 2>/dev/null && cmp -s "$T720" "$W/la.h264" &&
		ok "level=auto at 720p60 keeps 4.0: byte-identical" || bad "level=auto 720p60 changed the stream"
fi
if [ -f "$W/t720_30_rec.h264" ]; then
	r=$W/t720_30_rec.h264
	python3 -c "import sys;d=open(sys.argv[1],'rb').read();i=d.index(b'\x00\x00\x01\x68');sys.exit(0 if b'\x00\x00\x03' in d[:i] else 1)" "$r" &&
		ok "rewritten SPS contains emulation prevention bytes" || bad "no EPB in rewritten SPS"
	$S "$r" "$W/rt.h264" 2>/dev/null && cmp -s "$r" "$W/rt.h264" &&
		ok "SPS with VUI and EPBs: default round trip byte-identical" || bad "EPB round trip"
	$S -S level=42 "$r" "$W/l42.h264" 2>/dev/null &&
		ffprobe -v error -show_entries stream=level,profile -of compact=p=0 "$W/l42.h264" | grep -q "Constrained Baseline|level=42" &&
		[ "$(ffmpeg -v error -i "$W/l42.h264" -f null - 2>&1 | wc -l | tr -d ' ')" = 0 ] &&
		ok "level=42 on an SPS that already has a VUI: kept VUI, decodes clean" || bad "level on VUI SPS"
	if $S -X "$r" "$W/dbl.h264" 2>"$W/dbl.log"; then
		bad "adding a VUI to an SPS that has one was accepted"
	else
		ok "adding a VUI to an SPS that already has one is refused: $(cat "$W/dbl.log")"
	fi
fi
if [ -f "$T720" ] && [ -f "$W/t720_30_rec.h264" ]; then
	# henc's path: the ucode's SEQUENCE output is SPS+PPS only, rewritten once into a 512-byte buffer
	python3 -c "import sys;d=open(sys.argv[1],'rb').read();open(sys.argv[2],'wb').write(d[:d.index(b'\x00\x00\x01\x65')-1])" "$T720" "$W/hdr.in"
	python3 -c "import sys;d=open(sys.argv[1],'rb').read();open(sys.argv[2],'wb').write(d[:d.index(b'\x00\x00\x01\x65')-1])" "$W/t720_30_rec.h264" "$W/hdr.want"
	$S -r 30 -X "$W/hdr.in" "$W/hdr.out" 2>/dev/null && cmp -s "$W/hdr.out" "$W/hdr.want" &&
		ok "header-only buffer (henc path): $(wc -c <"$W/hdr.in" | tr -d ' ') -> $(wc -c <"$W/hdr.out" | tr -d ' ') bytes, same as in the full-stream rewrite" ||
		bad "header-only rewrite differs"
fi
$S -S bogus "$T720" "$W/x.h264" 2>/dev/null && bad "bad -S item accepted" || ok "bad -S item rejected (usage)"

echo "== $fail failure(s)"
exit "$fail"
