# Better H.264 stream headers by rewriting the ucode's SPS (2026-11-27)

## Result

- `henc` can now rewrite the SPS that the GXL ucode emits, on the host, with no ucode patch.
  `-X` turns on the recommended set: Constrained Baseline (`42 c0`), level 4.2 when 4.0 is too
  small for width x height x fps, and a VUI with frame timing, BT.709 limited range and
  bitstream_restriction (no reordering, 1-frame DPB). PPS and slice data are not touched.
- With no new flag, henc runs exactly as before. The rewrite code is not called.
- Mac tests on stored stick streams: 123 checks pass, 0 fail (`tool/test_spsfix.sh`).
  Every rewritten stream decodes to the same frames as
  the original in ffmpeg and in Apple's VideoToolbox decoder. All 163 stored stick streams pass
  through the rewriter byte for byte when no option is set.
- Main practical gain (CONFIRMED): with `-c copy` to MP4 or FLV, the stock stream gets
  25 fps timestamps (40 ms between packets), whatever the real rate. ffmpeg's default decode of
  the 60-frame 720p MP4 gives 51 frames (52 for FLV). With `timing`, packets are 1/fps apart and
  all 60 frames come back.
- The VUI gives ffmpeg the frame rate; it does not make the packet timestamps exact. In ffmpeg 5.1 a raw
  H.264 input in stream copy gets its timestamps from a counter that adds whole microseconds per frame
  (33,333 µs at 30 fps), so FLV timestamps fall behind the frame count by 10 ppm: about 6 ms in
  10 minutes and 36 ms in an hour (CONFIRMED on the stick; INFERRED the same for MP4). Input `-r 30`
  (instead of `-framerate 30`) makes ffmpeg compute each timestamp from the frame count, and every FLV
  timestamp is then the exact time rounded to the millisecond (CONFIRMED on the stick,
  STREAM-TIMESTAMPS.md).
- Not run on the stick in this phase (Mac only); the validation procedure is at the end. `henc -X` was later built
  and run on the stick in the 60-minute stream (STREAM.md).

## Flags

`henc -S list` and `spsfix -S list` take a comma list. `-X` is the same as `-S rec`. The frame
rate comes from `-r` (default 30, the same `-r` that CBR uses).

| item | effect | SPS bytes / fields |
|---|---|---|
| `cb` | constraint_set0 + constraint_set1: Constrained Baseline | byte 1 `00` -> `c0` |
| `cbx` | also constraint_set2 (Extended-compatible, WebRTC's `42e0xx` form) | byte 1 -> `e0` |
| `level=auto` | 4.2 when MBs x fps > 245760 or MBs > 8192 (level 4.0 limits). Only raises 4.0; any other level is kept | byte 2 `28` -> `2a` at 1080p60 |
| `level=<idc>` | force level_idc (9..62), e.g. `level=42` | byte 2 |
| `timing` | VUI timing_info, fixed_frame_rate_flag 1. 30 -> 1/60, 60 -> 1/120, 29.97 -> 1001/60000 | num_units_in_tick, time_scale |
| `color` | VUI video_signal_type: format 5 (unspecified), limited range, BT.709 primaries, transfer and matrix (1/1/1) | |
| `full` | as `color` with video_full_range_flag 1 | |
| `bsr` | VUI bitstream_restriction: max_num_reorder_frames 0, max_dec_frame_buffering = max_num_ref_frames (1), MV lengths 15 (no bound), no byte limits | |
| `rec` / `-X` | `cb,level=auto,timing,color,bsr` | |

Byte example, 720p30 (a stored 60-frame 720p testsrc2 stick stream at QP 28; the test streams are not published):

```
stock  67 42 00 28 f4 02 80 2d c8
-X     67 42 c0 28 f4 02 80 2d d3 50 10 10 14 00 00 03 00 04 00 00 03 00 f2 3c 20 10 a8
```

The `00 00 03` sequences are emulation prevention bytes inside num_units_in_tick/time_scale.
The SPS grows by 18 bytes per IDR with `-X`.

Code: `tool/sps.c` and `tool/sps.h` (the rewriter, built into henc), `tool/spsfix.c` (Mac CLI on the
same `sps.c`), `tool/test_spsfix.sh` (tests). Build: `gcc -O2 -Wall -pthread -o henc henc.c sps.c -lm`.
How it works: strip emulation prevention, parse with an Exp-Golomb reader up to
vui_parameters_present_flag, copy those bits as they are (only bytes 1 and 2 change), write the new
VUI and trailing bits, add emulation prevention back. Each SPS NAL in an Annex-B stream is rewritten.
Other NALs are copied byte for byte. henc rewrites its one SPS+PPS buffer once, and that buffer is
written before every IDR. Refused (henc exits 1, spsfix exits 1): profiles other than 66/77/88, and
adding a VUI to an SPS that already has one.

## Evidence

All of the following is CONFIRMED on the Mac with ffmpeg 8.0.1 unless marked Inferred. Per-case SPS
traces from `ffmpeg -bsf:v trace_headers` were kept (not published).

Cases (`tool/test_spsfix.sh`, about 70 s):

| case | input | fps | options | ffprobe | SPS rewritten |
|---|---|---|---|---|---|
| t720_stock | 720p testsrc2 stick stream, 60 frames, QP 28 | | none | Baseline, 40 | 1/1, unchanged |
| t720_30_rec | same | 30 | `-X` | Constrained Baseline, 40, tv/bt709 | 1/1 |
| m720_60_rec | 720p mandelbrot stick stream, 60 frames, QP 28 | 60 | `-X` | Constrained Baseline, 40 | 1/1 |
| c1080_30_rec | tuning run `f_T0_cbr6000` output (1080p CBR, bottom crop 4, 600 frames) | 30 | `-X` | Constrained Baseline, 40 | 10/10 |
| c1080_60_rec | same | 60 | `-X` | Constrained Baseline, **42** | 10/10 |
| b1_2997_cb_timing | FIRMWARE2.md ucode B test stream (1080p, crop, 10 frames) | 29.97 | `-S cb,timing` | Constrained Baseline, 40 | 1/1 |
| t320_cbx_l42_full | small stick test stream `t320` | | `-S cbx,level=42,full` | Constrained Baseline, 42, pc/bt709 | 1/1 |
| t720_bsr | 720p testsrc2 | | `-S bsr` | Baseline, 40 | 1/1 |

For every case the script checks all of these:
- The number of SPS rewritten equals the number in the input, and all rewritten SPS are identical.
- Every non-SPS NAL (PPS, slices) is byte-identical to the input.
- ffprobe shows the expected profile and level. trace_headers shows the expected field values: constraint flags,
  level_idc, crop (frame_crop_bottom_offset 4 on 1080p), colour, num_units_in_tick/time_scale,
  fixed_frame_rate_flag, max_num_reorder_frames, max_dec_frame_buffering.
- `ffmpeg -v error -i out -f null -` prints nothing.
- Per-frame `framemd5` hashes (`-fps_mode passthrough`) are identical to the original's. This holds in
  software and through VideoToolbox (`-hwaccel videotoolbox`, a second, independent SPS parser).
- `-c copy` to MP4 and to FLV prints no errors. ffprobe on the container shows the right `r_frame_rate`:
  30/1, 60/1, 30000/1001, and 25/1 when there is no timing. Packet spacing matches 1/fps (33.333 ms MP4,
  33 ms FLV, 33.367 ms at 29.97). Decoded frames are identical to the original. (60 frames are too few
  to show the 10 ppm timestamp drift of long runs; see above.)

Other checks:
- With no options, all 163 stored `.h264` streams from this work's runs (tuning, static analysis, CABAC; most are not published) round trip
  byte-identical. Each SPS is parsed and re-encoded, not skipped. The trees include Main-profile `4d`
  headers from the CABAC experiment (CABAC-TEST.md).
- `-S cb` alone changes exactly one byte, offset 7: `0x00` -> `0xc0`.
- `-r 60 -S level=auto` at 720p leaves the stream byte-identical, because 3600 MBs x 60 = 216000 fits level 4.0.
  1080p30 also stays at 4.0: 8160 x 30 = 244800 <= 245760.
- An SPS that already has a VUI and emulation prevention bytes (the `-X` output) round trips byte-identical.
  `level=42` on it keeps the VUI and decodes clean. A second `-X` on it is refused.
- The header-only buffer, which is what henc rewrites (720p SPS+PPS, 21 bytes), becomes 39 bytes. Those
  39 bytes are identical to the header in the full-stream rewrite.
- The x264 reference behaves the same way: a libx264 30 fps raw `.h264` also shows `r_frame_rate=60/1
  avg_frame_rate=25/1` in ffprobe on the raw ES. ffmpeg reports the tick rate for raw H.264. In MP4/FLV it shows
  30/1, as ours does. So ffprobe on the raw `.h264` is not the place to read the frame rate.
- `henc.c` with the change passes `gcc -Wall -fsyntax-only` on the Mac. The only warnings are the existing
  two `sem_init` deprecations. It was not built or run on Linux.

Constrained Baseline is honest for this encoder. PPS fields from the trace: num_slice_groups_minus1 0,
redundant_pic_cnt_present_flag 0, entropy_coding_mode_flag 0. henc uses one slice per picture, so
arbitrary slice order cannot occur. Slices are I and P only (PROFILES.md).
- Inferred: the level's MaxMvsPer2Mb (16 at levels 3.1 and up) holds. The bound is the same with or without
  the new flags. A small MV counter (not published) counts at most 5-8 MVs per 2 consecutive MBs in four stored
  streams. ffmpeg exports P_8x8 as four 8x8 vectors and does not show sub-8x8
  partitions, so this count is a lower bound. RE2 rates ucode sub-8x8 as speculative.

Colour (CONFIRMED): ffmpeg's default RGB->NV12 conversion uses BT.601. A red frame gives Y=81.
With `scale=out_color_matrix=bt709` it gives Y=63. So `color` (and `-X`) is only correct when the
producer of henc's NV12 converts with BT.709. With ffmpeg, add
`-vf scale=out_color_matrix=bt709:out_range=tv` (`out_range=pc` with `full`). Players already treat
untagged HD as BT.709 (Inferred, common player behaviour), so tagging changes nothing for those players.
A `bt601` choice was not added. It would be one more table entry if 601 input turns out to be common.

Inferred limits:
- fixed_frame_rate_flag 1 claims CFR. This is true for henc's one-input-frame-per-tick model. If the
  capture upstream drops frames, the stream still claims CFR, as a raw ES without timestamps already does.
- The level takes no account of bitrate. Baseline 4.0 allows 20 Mbit/s, which henc CBR stays well under.
  Very low constant QP can exceed it, with or without the tag.
- log2_max_mv_length 15 is the loosest bound, because the GXL search range was not measured. ffmpeg's cbs
  accepts it.

## Hardware validation procedure

This is userspace only. It builds into a separate directory and does not replace `<workdir>/tool/henc`. No
rollback is needed. It needs amvenc.ko loaded with the default ucode.

On the Mac, from this repository:

```
rsync -a tool/henc.c tool/sps.c tool/sps.h tool/spsfix.c \
  user@<stick-ip>:<workdir>/headers/
```

On the stick (`ssh user@<stick-ip>`):

```
cd <workdir>/headers
gcc -O2 -Wall -pthread -o henc henc.c sps.c -lm && gcc -O2 -Wall -o spsfix spsfix.c sps.c -lm
lsmod | grep amvenc            # must be loaded; else: sudo insmod <workdir>/kmod/amvenc.ko
ffmpeg -v error -f lavfi -i testsrc2=size=1280x720:rate=30 -frames:v 120 -vf scale=out_color_matrix=bt709:out_range=tv -pix_fmt nv12 -f rawvideo in720.nv12
ffmpeg -v error -f lavfi -i testsrc2=size=1920x1080:rate=60 -frames:v 60 -vf scale=out_color_matrix=bt709:out_range=tv -pix_fmt nv12 -f rawvideo in1080.nv12
sudo ./henc -W 1280 -H 720 -i in720.nv12 -o d720.h264 -q 28 -g 60
sudo ./henc -W 1280 -H 720 -i in720.nv12 -o x720.h264 -q 28 -g 60 -r 30 -X
sudo ./henc -W 1920 -H 1080 -i in1080.nv12 -o d1080.h264 -q 28 -g 30
sudo ./henc -W 1920 -H 1080 -i in1080.nv12 -o x1080.h264 -q 28 -g 30 -r 60 -X
xxd -p -l 40 x720.h264
./spsfix -r 30 -X d720.h264 y720.h264 && cmp x720.h264 y720.h264 && echo SAME720
./spsfix -r 60 -X d1080.h264 y1080.h264 && cmp x1080.h264 y1080.h264 && echo SAME1080
```

Expected:
- The `-X` runs print `SPS rewritten: header 39 bytes` (720p) and `SPS rewritten: header 40 bytes`
  (1080p) after the usual `sps .. pps .. bytes` line. The default runs do not print it.
- `xxd -p -l 21 d720.h264` gives `0000000167420028f402802dc80000000168ce3880`, the same as today's
  streams.
- `xxd` of `x720.h264` starts `000000016742c028f402802dd350101014000003000400000300f23c2010a8` then
  `0000000168ce3880`.
- `spsfix` reports `2 SPS rewritten` for both streams (720p: 120 frames at -g 60; 1080p: 60 frames at -g 30).
  Then `SAME720` and `SAME1080` print. This proves the in-henc path equals the tested offline path on
  ARM.
  If `SAME*` does not print, check whether only slice bytes differ (`cmp -l | head`). That would mean
  the hardware output is not repeatable between runs, not that the rewriter is at fault. The SPS bytes
  must still match.

Back on the Mac (pull `x720.h264 x1080.h264 d720.h264` with the same rsync form), from this repository:

```
for f in x720 x1080; do
  ffprobe -v error -show_entries stream=profile,level,color_range,color_space -of compact=p=0 $f.h264
  ffmpeg -v error -i $f.h264 -f null -
  for c in mp4 flv; do ffmpeg -v error -y -i $f.h264 -c copy $f.$c; ffprobe -v error -show_entries stream=r_frame_rate -of csv=p=0 $f.$c; done
done
cmp <(ffmpeg -v error -i d720.h264 -fps_mode passthrough -f framemd5 - | grep -v '^#' | awk -F, '{print $NF}') \
    <(ffmpeg -v error -i x720.h264 -fps_mode passthrough -f framemd5 - | grep -v '^#' | awk -F, '{print $NF}') && echo FRAMES_SAME
```

Expected: `profile=Constrained Baseline|level=40|color_range=tv|color_space=bt709` for x720 and `level=42` for
x1080. No decode or mux error lines. `30/1` twice for x720 and `60/1` twice for x1080. Then `FRAMES_SAME`
(henc's default and `-X` streams decode to the same frames).

Not done in this phase (later done in STREAM.md, see above): no stick run; henc was not compiled on Linux, only syntax-checked on the Mac. No HRD
parameters, SAR or chroma location are written. MaxMvsPer2Mb is not proven for sub-8x8 partitions.
