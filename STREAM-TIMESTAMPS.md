# Exact stream timestamps: the 10 ppm drift in ffmpeg 5.1 stream copy, and its fix (2026-11-30)

The 60-minute stream in STREAM.md lost 35.7 ms per hour: its FLV timestamps were round(n × 33.333 ms) instead of
n × 1000/30 ms. This note finds the cause in the ffmpeg source, reproduces it on the stick, tests three fixes and
checks the chosen one in a second 60-minute stream.

Labels: **CONFIRMED** = measured on the stick, or read in the ffmpeg 5.1.9 source. **INFERRED** = reasoning, not
tested.

## Result

**Use the input option `-r 30` instead of `-framerate 30`:**

```
sudo tool/henc -W 1280 -H 720 -i clip.nv12 -L 100000 -n 108000 -o - \
     -b 6000 -r 30 -g 60 -T 1 -Q 18:46 -X -p 2> henc.err \
  | ffmpeg -hide_banner -v warning -probesize 32768 -analyzeduration 0 -f h264 -r 30 -i - -c copy \
     -f flv '<rtmp-url>' 2> ffmpeg.err
```

With it, every FLV timestamp is n × 1000/30 ms rounded to the nearest millisecond, which is the best FLV can
carry (it stores whole milliseconds). The residual against the exact schedule stays within ±1/3 ms and has no
slope. CONFIRMED in 10-minute runs and in a 60-minute run on the stick (108,000 frames: final residual +0.333 ms, slope 1.1 × 10⁻⁷ ms per 1,000 frames).

## Cause (CONFIRMED in the source, reproduced on the stick)

Source: FFmpeg n5.1.9, the version the stick runs (`ffmpeg version 5.1.9-0+deb12u1`).

- The raw H.264 demuxer gives the stream a 1/1,200,000 time base and passes the `-framerate` option only to the
  decoder context; its packets carry no timestamps (`libavformat/rawdec.c:91-92`).
- In stream copy, a packet without a DTS gets the input stream's running DTS, kept in microseconds
  (`fftools/ffmpeg.c:1868-1869`).
- After each video packet, `fftools/ffmpeg.c:2523-2536` advances that DTS:
  - with an input `-r` (`ist->framerate`, set at `fftools/ffmpeg_opt.c:966-967`), it converts the DTS to a frame
    count and back, so frame n gets round(n × 33,333.33) µs, with no accumulated error (lines 2524-2528);
  - otherwise, with the frame rate from the stream (the `-framerate` option or the SPS's VUI timing), it adds
    `AV_TIME_BASE * den * ticks / num / ticks_per_frame` in integer arithmetic, which at 30 fps is 33,333 µs, a
    third of a microsecond short per frame (lines 2531-2535). That is 10 ppm: 6 ms per 18,000 frames, 36 ms per hour.
- The FLV muxer writes millisecond timestamps, so the stream steps 33/34 ms and falls 1 ms further behind every
  3,000 frames.

The SPS's VUI timing (HEADERS.md) gives ffmpeg the frame rate. It does not change this arithmetic.

### Why the `setts` filter suggested in STREAM.md fails on ffmpeg 5.1

`-bsf:v 'setts=pts=N/(30*TB):dts=N/(30*TB)'` gives timestamps 1,200 times too large on the stick (frame 17,999 at
719,960,000 ms; CONFIRMED). ffmpeg 5.1 sets the filter's input time base, `TB`, from the output stream before the
muxer header is written (`fftools/ffmpeg.c:2694`); here that is the input's 1/1,200,000. After the FLV header the
muxing time base becomes the stream's 1/1000 (`fftools/ffmpeg_mux.c:268-269`), and packets reach the filter in
that time base, so the filter's result is read as milliseconds. Setting the filter's output time base explicitly
works: `-bsf:v 'setts=time_base=1/1000:pts=N/(30*TB_OUT):dts=N/(30*TB_OUT)'` (CONFIRMED below). It depends on FLV's
1/1000 time base, so `-r 30` is the simpler fix.

## Runs

All on the stick: ffmpeg 5.1.9, henc built from this tree (sha256 `bb698a5c…`, the same as STREAM.md), stock ucode
`9a2a1e62…`, the tuned register overrides, the same 240-frame CS:GO 720p30 loop from RAM, 6 Mbit/s CBR, IDR every
60 frames, small probe. The RTMP runs publish to MediaMTX v1.21.4, as in STREAM.md. Two artifacts are kept per run:
MediaMTX's recording of the stream (fMP4, 90 kHz) and an FLV reader artifact (the stream as MediaMTX serves it to an
RTMP reader).

How each run is scored: every packet of each artifact gets its own frame index n by matching its size and key flag
against henc's per-frame log (for the V4L2 runs, which have no encoder log, against the recording), so artifacts
that miss edge frames line up and a missing or swapped packet shows up. The
timestamp t(n), normalized to the artifact's first frame, is compared with n × 1000/30 ms. Reported: the residual
at the last frame, the largest |residual|, the least-squares slope of the residual against n, and how many
timestamps equal round(n × 1000/30). The recording's 90 kHz timestamps are checked the same way and against the
reader's on the frames both hold. Every artifact was also decoded with `ffmpeg -f null` to count non-monotonic dts
warnings. A packet that matches no frame, matches ambiguously, repeats or reverses the frame order, or leaves a
frame missing inside an artifact fails the run; the scoring was checked against a copy of a stored run with one
frame removed and against one with two frames swapped, and rejects both.

The reproducible evidence is the archived per-packet lists (timestamp, size and key flag of every packet of every
artifact) and the encoder's per-frame log, not the raw media: the FLV and MP4 files were not archived. The decode
results below were measured on the raw files before they were deleted.

### Local check on the stick (local FLV file, no RTMP)

240 frames from henc, concatenated 75 times (18,000 frames, every 60-frame GOP starts with SPS, PPS and an IDR),
muxed by the stick's ffmpeg to a local FLV:

| ffmpeg input / filter | packets | final residual | max \|residual\| | slope | = round(n × 1000/30) |
|---|---|---|---|---|---|
| `-framerate 30` (the STREAM.md command) | 18,000 | −5.667 ms | 6.333 ms | −0.3338 ms per 1,000 frames (−10.02 ppm) | 1,502 of 18,000 |
| `-r 30` | 18,000 | +0.333 ms | 0.333 ms | 0.0000 | 18,000 of 18,000 |
| `setts=pts=N/(30*TB):dts=N/(30*TB)` | 18,000 | +719,360,033 ms | — | timestamps 1,200 times too large | 1 of 18,000 |
| `setts=time_base=1/1000:pts=N/(30*TB_OUT):dts=N/(30*TB_OUT)` | 18,000 | +0.333 ms | 0.333 ms | 0.0000 | 18,000 of 18,000 |

All CONFIRMED. In every case dts and pts rise strictly and pts = dts.

### 10-minute RTMP runs (18,000 frames each)

| run | reader FLV: frames, final residual, max \|e\|, slope | recording (90 kHz): frames, final residual, slope | all frames in reader or recording | null-decode dts warnings |
|---|---|---|---|---|
| control: `-framerate 30` | 120..17,999; −5.667 ms; 6.333 ms; −0.3338 ms/1,000 frames (−10.01 ppm) | 0..17,998; −6.333 ms; −10.02 ppm | 18,000 of 18,000 | 0 / 0 |
| (a) `-r 30` | 120..17,998; −0.333 ms; 0.333 ms; 0.0000 | 0..17,998; −0.333 ms; 0.0000 | 17,999 of 18,000 (see below) | 0 / 0 |
| (b) `setts=time_base=1/1000:…TB_OUT` | 120..17,998; −0.333 ms; 0.333 ms; 0.0000 | 0..17,998; −0.333 ms; 0.0000 | 17,999 of 18,000 (see below) | 0 / 0 |
| (c1) V4L2 `h264_v4l2m2m`, timestamped input (rawvideo in NUT) | 120..17,999; +0.333 ms; 0.333 ms; 0.0000 | 0..17,998; −0.333 ms; 0.0000 | 18,000 of 18,000 | 0 / 0 |
| (c2) V4L2 `h264_v4l2m2m`, rawvideo input with `-r 30` | 120..17,999; +0.333 ms; 0.333 ms; 0.0000 | 0..17,998; −0.333 ms; 0.0000 | 18,000 of 18,000 | 0 / 0 |

All CONFIRMED. In every run: dts and pts rise strictly, pts = dts, every packet's size and key flag match henc's log (or the
recording's), the recording steps 2,970/3,060 ticks (33/34 ms), and on the frames both hold the reader's and the
recording's timestamps agree exactly (difference 0 ms throughout). In the control the residual grows as
round(n × 33.333 ms) predicts; in (a), (b), (c1) and (c2) every reader and recording timestamp equals
round(n × 1000/30).

The control's null decode printed no non-monotonic dts warning because 18,000 frames are too few: the error
passes half a frame only after about 49,400 frames (STREAM.md, item 2).

**The final frame in (a) and (b).** In both, frame 17,999 is in neither the reader nor the recording. The
recording always lacks the final frame (STREAM.md). The reader got it in the control, (c1) and (c2). The stick's
ffmpeg wrote all 18,000 packets with the same options in the local check, and its last RTMP write ended without
error. INFERRED: the final frame is lost in the end-of-stream teardown between MediaMTX and the reader, not by the
fix; this was not proven. So (a) and (b) meet the timestamp part of the bar but not "every frame delivered"; the
60-minute run with `-r 30` meets both.

### V4L2 path

`h264_v4l2m2m` in ffmpeg 5.1 sets no codec extradata, so the FLV muxer writes no AVC sequence header and MediaMTX
closed the first V4L2 publish after 2 s with `no tracks found` (CONFIRMED). Adding `-bsf:v extract_extradata`
puts SPS and PPS in side data on the first IDR, and the FLV muxer writes the sequence header from it
(`libavformat/flvenc.c:845-851`). With that, the V4L2 path keeps the input's timestamps
(`V4L2_BUF_FLAG_TIMESTAMP_COPY`, V4L2.md), and the encoder never needs to make timestamps up:

```
sudo insmod v4l2/amvenc_v4l2.ko
ffmpeg -re -f rawvideo -pix_fmt nv12 -s 1280x720 -r 30 -i in.nv12 \
     -c:v h264_v4l2m2m -b:v 6000k -g 60 -qmin 18 -qmax 46 -bsf:v extract_extradata -f flv '<rtmp-url>'
```

The rawvideo demuxer already timestamps each frame from the frame count, so `-r 30` and `-framerate 30` are the
same there (INFERRED from `rawvideo` setting the time base to 1/framerate; only `-r 30` was run).

## The 60-minute run with `-r 30`

Same settings and harness as STREAM.md's 60-minute run, with input `-r 30` as the only change (the command under
"Result"). 108,000 frames, 2026-11-30 23:06-00:06 local time. All CONFIRMED.

| measure | result |
|---|---|
| timestamps, reader FLV | frames 120..107,999 (107,880 packets): every dts = round(n × 1000/30) ms; final residual +0.333 ms; max \|residual\| 0.333 ms; slope +1.1 × 10⁻⁷ ms per 1,000 frames (0.0000 ppm); pts = dts; steps 33/34 ms |
| timestamps, MediaMTX recording | frames 0..107,998 (107,999 packets, one segment): every pts = round(n × 1000/30) ms at 90 kHz (steps 2,970/3,060 ticks); final residual −0.333 ms; no slope; equal to the reader's timestamps on every common frame |
| same measure in STREAM.md's run | −35.67 ms at the end, −10 ppm |
| frames delivered | 108,000 of 108,000 in the reader or the recording, every packet placed by its own size and key flag in henc's log: 107,880 reader and 107,999 recording packets, no gap, reorder or mismatch |
| decode | `ffmpeg -f null`: reader FLV and recording, 0 warning or error lines, 0 non-monotonic dts (STREAM.md's run: 667) |
| keyframes | every 60 frames; the reader's keyframe flags sit exactly on henc's IDRs |
| bitrate at the reader | average 6,000 kbit/s; 1-s windows 5,776-6,295; 10-s windows 5,976-6,015 |
| encoder lag behind the wall clock | median 15.3 ms, p99 18.3 ms; start-up 1,354 ms at frame 3; after frame 75 at most 23.0 ms, never over one frame time |
| arrival of the reader artifact's packets | median +9 ms around the reference after start-up, last 60 s +6 ms; one 2.6 s arrival gap before frame 43,346 (about 24 min in). The gap did not alter any DTS: frames 43,342..43,349 carry 1,444,733 … 1,444,967 ms, each round(n × 1000/30), and no frame is missing there. The encoder lag shows no stall then |
| sessions, server errors | MediaMTX log: one publishing session and one reading session for the whole run, no error or warning line (redacted excerpt kept with the run results) |
| stick CPU (% of one core) | henc 30.3, ffmpeg 22.7 (STREAM.md: 30.2 and 22.6) |
| SoC temperature | 53-56 °C |
| MemAvailable | 603-648 MB (CmaFree 23-40 MB) |
| encoder timeouts | 0 (dmesg count unchanged) |

A first attempt of this run became unusable after 26 minutes (frame 47,099), for a reason outside the stick, and
the stick run was stopped at about 34 minutes. In its reader artifact, frames 120..47,099, every timestamp equals
round(n × 1000/30) as well (CONFIRMED). Its recording's packet list was not retained. The run was repeated from the
start, and only the repeat counts for the result.

## Limits

- Only ffmpeg 5.1.9 was tested. Whether newer versions drift the same way was not tested.
- FLV keeps whole milliseconds, so a 30 fps stream's timestamps can be exact only to ±0.5 ms per frame. The
  residual here is ±1/3 ms, and its mean does not move.
- 29.97 fps (`-r 30000/1001`) was not run. INFERRED from the source: the same frame-count path handles it.
- A public internet upload (Twitch, YouTube) was still not tested.
- Audio was not part of any run. With audio, ffmpeg would have to keep the two streams in step; not tested.

## Publication checks

The publication checks were run from this tree after the changes: the release build and its scrub found
nothing, every tracked file was decided, and the scrub and site test suites both pass. The test scripts and raw
logs behind this note are not published.
