# 60-minute 720p30 live stream from the stick's hardware encoder to an RTMP server (2026-11-27)

Driver code: the stick-proven hardening build (HARDEN.md); `kmod/` and `tool/` are unchanged.

Every claim is marked **CONFIRMED** (measured; the run logs are not published) or **INFERRED**
(reasoned, not measured).

## Verdict

**Yes: this stick can stream 720p30 at about 6 Mbit/s for 60 minutes on fast-motion content.** In the 60-minute run
every one of the 108,000 frames reached the RTMP server and its reader, byte for byte. The encoder stayed in real
time: after start-up it was never more than 39 ms behind the wall clock. The stream decoded with zero decoder errors.
The bitrate stayed at 6.0 Mbit/s in every 10-second window, keyframes came every 2 s, there were no encoder timeouts
and no reconnects, and temperature and memory stayed flat. CONFIRMED.

This was tested under these conditions:
- The source was an 8-second CS:GO loop read from RAM. There was no capture device and no audio.
- A public internet upload such as Twitch or YouTube was not tested.

One defect showed up. The stream's timestamps run 10 ppm short: by the end of the hour the media clock is 35.7 ms
behind the frame count. Decoders do not mind (zero errors), but a strict ingest might. The cause is ffmpeg 5.1's
timestamp arithmetic for a raw H.264 input in stream copy, and it is fixed by giving ffmpeg the input option `-r 30`
instead of `-framerate 30` (STREAM-TIMESTAMPS.md; "What went wrong", item 2). CONFIRMED on the stick in a later
60-minute run with that one change.

## Settings (frozen before the first run)

| item | value |
|---|---|
| ucode | stock `/lib/firmware/amvenc/h264_enc_mc_gxl.bin`, sha256 `9a2a1e62…`, the only file there |
| module | the hardening build's `amvenc.ko`, built on the stick from its source (sha256 `998699ae…`, see "Builds"), default `bs_kib` 8192 |
| tuned settings (TUNING.md, "How to use the best setting") | `insmod amvenc.ko ovr_reg=0x1f6c,0x1f50 ovr_val=0x40,0x00080040 ovr_mask=0xfff,0xffffffff` (`ovr_on` default 1 = P frames only) plus `henc -T 1 -Q 18:46`. The module read the values back as given |
| headers | `henc -X`: Constrained Baseline, level auto, VUI timing 30 fps, BT.709 limited, bitstream_restriction (HEADERS.md) |
| size, rate | 1280x720 NV12, 30 fps |
| rate control | henc frame-level CBR `-b 6000` (kbit/s), `-r 30` |
| keyframes | `-g 60`: an IDR every 60 frames (2 s) |
| pacing | `henc -p`: frame n is released no earlier than t0 + n/30 s on the wall clock. A late frame is sent late, not dropped |
| source | the first 240 frames (8 s) of the CS:GO 720p30 mezzanine from REPORT.md (`csgo_720.mkv`, sha256 `dcb0aa97…`) as raw NV12 `clip.nv12`, sha256 `781ed61c…`. The Mac and the stick decoded it to the same hash. It loops from the page cache with `-L` |
| mux | stick ffmpeg 5.1.9: `-f h264 -framerate 30 -i - -c copy -f flv`, small probe (`-probesize 32768 -analyzeduration 0`) |
| server | MediaMTX v1.21.4 release binary. The tarball's sha256 `20dfa23c…` matches the release's `checksums.sha256`; the binary is `d7917947…`. RTMP only |

The stick command:

```
sudo tool/henc -W 1280 -H 720 -i clip.nv12 -L 100000 -n 108000 -o - \
     -b 6000 -r 30 -g 60 -T 1 -Q 18:46 -X -p -l out/run60/frames.csv 2> henc.err \
  | ffmpeg -hide_banner -v warning -probesize 32768 -analyzeduration 0 -f h264 -framerate 30 -i - -c copy \
     -f flv '<rtmp-url>' 2> ffmpeg.err
```

This is the command that ran. For a new stream, use `-r 30` in place of `-framerate 30`; that removes the
timestamp drift described under "What went wrong" (STREAM-TIMESTAMPS.md).

The reader (a script, not published) runs `ffmpeg -rw_timeout 15000000 -i <rtmp-url>
-c copy -copyts -flush_packets 1 -f flv pipe:1` and parses the output tag by tag. It logs each tag's arrival time
and keeps the bytes. MediaMTX also recorded the stream to fMP4 (`record: true`, one segment of
up to 2 h). The 60-minute FLV and MP4 are 2.70 GB each.

Builds (CONFIRMED):
- `henc` is `bb698a5c…`, the same hash as HARDEN.md.
- `amvenc.ko` is `998699ae…`, not HARDEN.md's `4226b0a2…`. The module embeds its build directory, which differed
  from the hardening build's. Swapping the path string alone does not give
  the hardening build's hash. INFERRED: the build ID and other path-dependent bytes differ too. The source is the
  same, and `git diff` of `kmod` and `tool` against the hardening build's source is empty.

## Results

### Runs

| run | content | frames sent (henc) | frames received (size-checked) | kbit/s (reader) | decoder errors | encoder timeouts |
|---|---|---|---|---|---|---|
| ctl1, 5 min | CS:GO loop | 9,000 | 9,000 of 9,000 (recording 8,869, reader 8,880) | 6,000 | 0 | 0 |
| ctl2, 5 min (control that gated the 60-min run) | CS:GO loop | 9,000 | 9,000 of 9,000 (recording 0..8998, reader 120..8999) | 6,000 | 0 | 0 |
| **run60, 60 min** | **CS:GO loop** | **108,000** | **108,000 of 108,000 (recording 0..107,998, reader 120..107,999)** | **6,000** | **0** | **0** |
| hs3, 3 min | Hearthstone loop (static UI) | 5,400 | 5,400 of 5,400 (recording 0..5398, reader 120..5399) | 2,203 | 0 | 0 |

All CONFIRMED. ctl1 ran with the default ffmpeg probe; see "What went wrong".

### The 60-minute run in detail

| measure | result |
|---|---|
| frames encoded | 108,000 (1,800 IDR), 2,700,382,160 bytes = 6,001 kbit/s, 0 re-encodes, 0 VBV overflows |
| wall time | 3,600.000 s for 108,000 frames = 30.0 fps. The last frame left at 3,599.982 s; ideal 3,599.967 s |
| encoder lag behind the wall clock | median 15.3 ms, p99 18.7 ms. Start-up catch-up (module open, ucode load): 1,429 ms at frame 3, back under 50 ms by frame 75. After that the maximum is 39.0 ms, with 0 frames over 50 ms and 1 over one frame time |
| time inside the encoder | median 12.80 ms per frame, p99 14.67, max 19.03 (about 2.6x real-time headroom) |
| QP | 26-38, median 32; never at the qmax of 46 |
| frames received, server side | MediaMTX recording: 107,999 packets = henc frames 0..107,998 in order, every packet's size equal to henc's |
| frames received, reader | 107,880 = henc frames 120..107,999, one connection. All 106,082 P-frame sizes and all 1,798 IDR sizes equal henc's |
| frames lost | **none**: the two artifacts together hold all 108,000 frames, each checked by size and order. Neither holds all of them alone. The reader joined at frame 120 because its own ffmpeg probes first (INFERRED). The recording lacks the final frame; INFERRED that MediaMTX writes a sample only when the next one arrives |
| full decode | `ffmpeg -i … -f null -`: recording 107,999 frames decoded, reader 107,880 (`ffprobe -count_frames`). 0 decoder messages. 667 `non monotonically increasing dts` messages from the null muxer come from the timestamp defect below |
| keyframes | recording: 1,800 IDRs, spacing always 60 packets (ffprobe flags). reader: 1,798, spacing 60, and the keyframe flag sits on exactly henc's IDRs |
| bitrate at the reader | average 6,000 kbit/s. 1-s windows 5,469-6,562 (median 5,989). 10-s windows 5,963-6,029 (median 6,008). No window over 9,000 |
| timestamps | FLV timestamps alternate 33/34 ms. Over the run they fall behind frame/30 by 1/3 ms per 1,000 frames: −35.67 ms at the end. This equals round(n × 33.333 ms). Fixed later with input `-r 30` ("What went wrong", item 2) |
| arrival drift (reader's wall clock vs the ideal 30 fps schedule) | after the reader's start-up burst: −84 to +103 ms around the reference, median −58 ms, last 60 s −63 ms. Frames 420..107,999 arrived in 3,585.935 s for 3,585.967 s of frame time (−9 ppm). No growing lag |
| largest arrival gap | 180 ms (frame 34,714), then 168 and 160 ms. Never long enough to show at the reader as a stall |
| reconnects / server errors | publisher: one RTMP session for the whole hour. Reader: one session. MediaMTX logged no ERR or WAR in the run window (the one ERR is ctl1's) |
| quality | VMAF v0.6.1 against the source, three 20 s windows: frames 1,800-2,399 **88.41** (min 73.77), 54,000-54,599 **87.18** (min 74.40), 106,800-107,399 **87.15** (min 74.02). PSNR-Y 34.1-34.6 dB. Quality holds across the hour |
| SoC temperature | 55-58 °C, mean 56.7, flat |
| MemAvailable | 630-652 MB, mean 642, flat |
| CmaFree | 0 MB for the whole run (21 MB in hs3, 172 MB after rollback). INFERRED: the page cache (the 332 MB clip) fills the CMA region, and the module's 28 MiB was allocated at open before that. Nothing failed |
| encoder timeouts | dmesg count 4 before and 4 after (all 4 from the V4L2 driver tests, V4L2.md, earlier this boot). The only new amvenc lines are `open` and `release` |

### Stick CPU for the encoder pipeline (CONFIRMED)

CPU is % of one core; the stick has four. The figures come from a sampler that read the per-process `/proc` stat
files every 5 s.

| process | run60 (6.0 Mbit/s) | hs3 (2.2 Mbit/s) |
|---|---|---|
| henc (mostly the copy into uncached DMA memory, REPORT.md) | 30.2 (max 32.2) | 24.4 |
| ffmpeg (FLV mux + RTMP client) | 22.6 (max 24.4) | 11.5 |
| henc + ffmpeg | 52.8 | 35.9 |

### Static content (hs3, CONFIRMED)

On Hearthstone the CBR undershoots to 2,211 kbit/s, because QP sits at the floor of 18 on most frames (median 18).
This is expected and allowed under CBR (REPORT.md). VMAF 96.20 (frames 1,800-2,399). Lag after start-up was at most
48.3 ms. All 5,400 frames arrived, and there were no decode errors.

## What went wrong

1. **Control 1 burst.** With ffmpeg's default probe (5 MB / 5 s), the stick ffmpeg held about 4 s of frames and then
   sent them in one burst. MediaMTX's recorder logged `detected drift between recording duration and absolute time,
   resetting`, started a second segment, and lost henc frames 170..299 from the recording. The reader had them,
   so all 9,000 frames still arrived. Fixed with `-probesize 32768 -analyzeduration 0`. That is
   safe with `-X`'s VUI timing: on the Mac a 60-frame stream kept exact 33/34 ms timestamps and decoded cleanly.
   ctl2, run60 and hs3 had no recorder reset and one segment each. CONFIRMED.
2. **Timestamps 10 ppm short (fixed afterwards).** The FLV timestamps equal round(n × 33.333 ms) instead of
   n × 33.3333 ms, so they lose 35.7 ms per hour against the frame count and the wall clock. CONFIRMED by the
   numbers. Cause, CONFIRMED in the ffmpeg 5.1.9 source and reproduced on the stick (STREAM-TIMESTAMPS.md): the raw
   H.264 demuxer gives packets no timestamps, and in stream copy ffmpeg then advances each frame's timestamp by
   1,000,000 / 30 µs in integer arithmetic, 33,333 µs. MediaMTX keeps millisecond timestamps: the recording's 90 kHz
   pts steps by 2,970/3,060, which is 33/34 ms. Effect: the null muxer reports duplicate dts after about 49,400
   frames, when the error passes half a frame (667 messages). The decoder reports nothing.
   **Fix:** input `-r 30` instead of `-framerate 30`. ffmpeg then computes each timestamp from the frame count. In
   10-minute and 60-minute runs on the stick every FLV timestamp equalled round(n × 1000/30) ms, with no slope.
   The `setts` bitstream filter suggested here before does not work as written on ffmpeg 5.1 (its timestamps come
   out 1,200 times too large); with an explicit `time_base=1/1000` it also works. Both are in STREAM-TIMESTAMPS.md.
3. **The reader always joins at frame 120.** It loses the first 4 s in every run. The server recording covers those
   frames, so the accounting uses both artifacts. Mapping reader frames by timestamp also broke after about 48,500
   frames because of item 2. The analysis now places frames by their size sequence and checks every one.

## Limits

- A public internet upload (Twitch, YouTube, with their current rules) was not tested. INFERRED: network stalls there
  would show as henc lag, which `-p` turns into late frames, not dropped ones.
- One 60-minute run on one 8-second fast-motion loop from RAM, with no capture device and no audio. A live capture
  adds its own CPU and memory traffic. INFERRED: the stick has room (about 3 of 4 cores idle).
- At 6,000 kbit/s on this 720p content the rate control met its target (QP 26-38). Content that pins QP at the
  qmax of 46 (the 1080p floor in REPORT.md and TUNING.md) would overshoot. That was not this test.
- VMAF covers three 20-second windows of the 60-minute run and one of hs3, not the whole stream.
- Glass-to-glass latency was not measured.
- The dead-man never fired, so its recovery path was not exercised in this run.
- The CmaFree reading of 0 during the run was not investigated further. Re-opening the encoder under that state was
  not tried.

## Rollback (CONFIRMED)

Afterwards: test modules unloaded (`meson_vdec` refcount 0), `/lib/firmware/amvenc/` holds only the stock
`h264_enc_mc_gxl.bin` `9a2a1e62…` and there is no `/lib/firmware/amvjpeg`, the work directory removed, no autoload
installed, the dmesg timeout count unchanged at 4, no reboot needed. The dead-man never fired. The RTMP server was
stopped.

## Reproduce

The streaming harness (server setup, reader, analysis and VMAF scripts) is not published. The stick side
is the command under "Settings", with the module loaded with the tuned parameters and the clip in the page
cache. The reading side is the ffmpeg reader above plus a MediaMTX recording, scored with VMAF v0.6.1 against
the source.
