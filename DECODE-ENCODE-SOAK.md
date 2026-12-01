# ffmpeg HW decode -> HW encode, and 60 minutes of 1080p through ffmpeg h264_v4l2m2m (2026-11-28)

Stick: the S905L stick, Linux 6.12.114-ophub, Debian ffmpeg 5.1.9, stock ucode `h264_enc_mc_gxl.bin` (sha256 `9a2a1e62…`),
`amvenc_v4l2.ko` built on the stick (sha256 `6b88f6c1…`; `v4l2/` and `kmod/` unchanged from the previous item).

Labels: **CONFIRMED** = measured on the stick or read in source, with the file named. **INFERRED** = reasoned, not
measured. The run logs and the test scripts named below are not published.

## Verdicts

**Test A, HW decode (meson_vdec) -> HW encode (amvenc_v4l2) in one ffmpeg: it works, but it is not stable.**

- The command line runs as is. No `-vf` step is needed: the decoder hands ffmpeg NV12 (NM12, two planes), and the
  encoder takes it.
- The hardware decode is bit-exact. framemd5 matched libavcodec on 2,400 of 2,400 frames (four clips). CONFIRMED.
- Clean runs gave 600 of 600 frames and decoded with no errors (`ffmpeg -v error` printed nothing):
  - CS:GO 1080p, 3 of 3 runs: 21.7-21.9 fps;
  - CS:GO 720p, 2 of 2 runs: 47.6-47.8 fps;
  - Hearthstone 1080p, 1 run: 23.2 fps.

  That is faster than software decode at 1080p (15 fps on CS:GO), and the stick's CPU use falls from 90% to 27-31%
  of 4 cores. CONFIRMED.
- Frames go through the CPU. ffmpeg 5.1 has no DMABUF path between the two devices: it `memcpy`s every decoded frame
  out of the decoder's buffer into the encoder's buffer. That makes ffmpeg's single thread the limit, at 91-97% of one
  core. At 1080p it gives about 22 fps, against 28.6 fps from raw input (V4L2.md). CONFIRMED (ffmpeg source and the
  CPU numbers).
- **Not stable:** in 22 hardware-decode sessions before the soak, this item saw:
  - one encoder open that failed with CMA `-EBUSY`, after about 3 h 40 min of uptime;
  - one decoder start that stalled forever (SIGKILL needed);
  - one encoder ucode load timeout, in which the stream failed.

  **The stick hung and the watchdog rebooted it three times.** Each hang came in the encoder run right after one of
  those failed hardware-decode sessions. CONFIRMED (kernel log captured off the stick). The mechanism is INFERRED (see "Stability
  with both blocks in use").
- The 10-minute 720p HW->HW stability run was clean: 28,800 of 28,800 frames at 48.6 fps, no kernel errors.
  CONFIRMED.

**Test B, 60 minutes of 1080p30 CS:GO through ffmpeg h264_v4l2m2m: it runs clean for the hour, at 25.8 fps
average. That is not real time.**

- In 3,598.8 s of wall time, ffmpeg and the module both counted 92,825 frames:
  - 0 encoder timeouts, `frame_errors` 0, `hw_restarts` 0, one stream;
  - every frame in the files decodes, apart from the last one, which the stop cut short;
  - an IDR every 60 frames, 1,547 of them;
  - QP 40 (the qmax) on 92,811 of 92,816 frames;
  - 8,223 kbit/s against the 6000k target, 10-s windows 8,070-8,374. That is the known 1080p floor.
  - VMAF 70.42 / 70.40 / 70.44 at the start, middle and end. Quality does not drift.
  - 59-67 °C, MemAvailable 584-611 MB.

  CONFIRMED.
- **Speed:** 29.3 fps for the first 290 s, then 25.3-25.6 fps for the rest of the hour. The step came with the first
  pull of finished segments off the stick and did not recover between pulls. The hardware time per frame stayed 33.1 ms
  throughout (30.2 fps ceiling). See "Test B results" and the control run.
- The source was raw NV12, not the hardware decoder: Test A shows that HW decode -> HW encode is not stable.

## Settings

| item | value |
|---|---|
| module | `sudo insmod v4l2/amvenc_v4l2.ko` with default parameters (`copy_in=1`, `bs_kib=8192`), after the first reboot `busy_check=0` (see "What went wrong", item 4) |
| encoder tuning | the V4L2 driver's built-in default: stock ucode, CBR table in the vendor layout with the vendor mode costs (TUNING.md `-T 1`), no STICK-REPORT.md register overrides (V4L2.md "Controls") |
| ffmpeg encode options | `-c:v h264_v4l2m2m -b:v 6000k -g 60 -qmax 40` (QP range 18..40, GOP 60, CBR) |
| user | the stick user, in group `video`: ffmpeg ran without sudo throughout. Only insmod, rmmod, dmesg and drop_caches used sudo |
| sources (A) | the four REPORT.md mezzanines (x264 High, crf 12 / crf 6, 20 s, 600 frames, 30 fps): `csgo_1080.mkv` `1a6c19c7…` (61 Mbit/s), `csgo_720.mkv` `dcb0aa97…` (30 Mbit/s), `hs_1080.mkv` `debf7005…` (13 Mbit/s), `hs_720.mkv` `04c2b60c…` (7.8 Mbit/s) |
| source (B) | the first 90 frames of `csgo_1080.mkv` as raw NV12 (`csgo1080_90.nv12`, 279,936,000 B, sha256 `142f5347…`; the Mac and the stick decoded it to the same hash), looped with `-stream_loop -1` from the page cache |
| B output | `-f segment -segment_time 60 -segment_format h264`, one raw Annex-B file per 60 s of media. The stick has 1.3 GB free and the hour is 3.2 GB, so finished segments were pulled off the stick about every 6 min (rsync `--remove-source-files`). Only the VMAF window segments were kept |
| B stop | `timeout -s INT -k 60 3600 ffmpeg …`: 60 minutes of wall time, unpaced |
| crash logging | an off-stick logger: reconnecting `dmesg -w` from the stick and a stick sampler (1-s MemAvailable, CmaFree, CmaTotal, temp, top 5 by RSS), each line stamped with its arrival time. pstore is mounted but has no backend for crashes: `CONFIG_PSTORE_RAM` is not set (`/boot/config-6.12.114-ophub`), so nothing could be added without a new kernel |

## Test A

### 1. What meson_vdec offers (CONFIRMED; v4l-utils is not installed, so a small V4L2 format lister lists it)

- `/dev/video0`, driver `meson-vdec`, mplane m2m.
- OUTPUT (bitstream): VP9, HEVC, H.264, each with flags `0x9` (compressed, dynamic resolution), sizes 256..3840 x
  144..2160.
- CAPTURE after `S_FMT` H.264 1920x1080: only **NM12** (NV12 in two planes), 1920x1080, plane 0 bytesperline 1920 /
  2 MiB, plane 1 bytesperline 1920 / 1 MiB.
- The encoder `/dev/video1` takes NV12 single-plane (in the mplane API) 64..1920 step 32 x
  64..1088 step 2, and gives H.264.
- ffmpeg 5.1's encoder copies the decoder's two planes into the single-plane buffer, so the two meet without a
  filter. CONFIRMED by the runs below.

### 2. Decode only

`ffmpeg -c:v h264_v4l2m2m -i CLIP -f null -` against `ffmpeg -c:v h264 -i CLIP -f null -` (software, auto threads).
fps = frames / ffmpeg `rtime`; CPU = ffmpeg `utime+stime` / `rtime`; stick = all 4 cores over the wall time.

| clip | HW frames | HW fps | HW ffmpeg CPU | HW stick | SW fps | SW ffmpeg CPU | SW stick | framemd5 HW = SW |
|---|---|---|---|---|---|---|---|---|
| CS:GO 1080p (61 Mbit/s) | 597 of 600 | 90 | 32% of a core | 13.2% of 4 | 18.0 | 378% | 89.9% | 600 of 600 |
| CS:GO 720p | 600 | 189 | 36% | 15.0% | 36.4 | 369% | 83.0% | 600 of 600 |
| Hearthstone 1080p | 600 | 124 | 20% | 11.8% | 32.8 | 239% | 55.1% | 600 of 600 |
| Hearthstone 720p | 600 | 235 | 26% | 18.1% | 58.2 | 220% | 49.1% | 600 of 600 |

All CONFIRMED. The decode matches libavcodec bit for bit: per-frame MD5 of the NV12 picture, the same 600 MD5s in the
same order, dimensions 1920x1080 or 1280x720 on both sides. No dmesg line came from the decoder.

**The HW decoder loses up to 3 frames at the end of the stream when the consumer is fast.** On CS:GO 1080p, four
`-f null` runs gave 597, 598, 600 and 598 frames (the lost ones are the last: `time=00:00:19.96` against 20.00). Two
`-f framecrc` runs, which read every frame, gave 600 and 600. CONFIRMED. INFERRED: an
end-of-stream drain race between ffmpeg 5.1's `v4l2_m2m_dec` and meson_vdec. It did not show in any decode -> encode
run (all ended at 600 frames), where the encoder slows the consumer down.

### 3. Decode -> encode

```
ffmpeg -c:v h264_v4l2m2m -i CLIP -c:v h264_v4l2m2m -g 60 -qmax 40 -b:v 6000k out.mp4                  # HW decode
ffmpeg -c:v h264     -i CLIP -vf format=nv12 -c:v h264_v4l2m2m -g 60 -qmax 40 -b:v 6000k out.mp4       # SW decode
```

Each run is one ffmpeg process, 600 frames in. The output check is `ffmpeg -v error -i out.mp4 -f null -`
(error lines), `ffprobe -count_frames`, packet bytes and keyframe flags (the stick helper `h.sh`'s `outcheck`).

| clip | decode | runs | fps (600 / rtime) | ffmpeg CPU (of one core) | stick (of 4 cores) | kbit/s | output | MemAvailable min / CmaFree min |
|---|---|---|---|---|---|---|---|---|
| CS:GO 1080p | **HW** | 3 clean (+1 failed open, +0) | **21.7-21.9** | 94% | 27.0-30.6% | 9050-9051 | 600 frames, 0 errors, IDR every 60, Baseline 4.0, 3 of 3 | 496-508 / 44-70 MiB |
| CS:GO 1080p | SW | 2 | 15.1-15.5 | 360% | 90.3-90.4% | 9050-9052 | 600 frames, 0 errors, 2 of 2 | 540 / 102 MiB |
| CS:GO 720p | **HW** | 2 | **47.6-47.8** | 91% | 26.7% | 6144 | 600 frames, 0 errors (the run whose check was recorded) | — |
| CS:GO 720p | SW | 1 | 30.9 | 353% | not recorded | — | ffmpeg wrote 600 frames; the output check was lost in reboot 2 | — |
| Hearthstone 1080p | **HW** | 1 clean, 1 failed (ucode load timeout, reboot 3 followed) | **23.2** | 97% | not recorded | — | ffmpeg wrote 600 frames; check lost in reboot 2 | — |
| Hearthstone 1080p | SW | 1 (+1 hung the stick, reboot 3) | 23.3 | 251% | not recorded | — | ffmpeg wrote 600 frames; check lost in reboot 2 | — |
| Hearthstone 720p | HW | 1 | **stalled** before the first decoded frame; ignored SIGINT and SIGTERM; SIGKILL | — | — | — | none | — |
| Hearthstone 720p | SW | 1 | **hung the stick** (oops, reboot 2) at encoder open | — | — | — | none | — |

CONFIRMED (bench lines and summaries in the run logs). The "not recorded" cells were printed to a terminal session
that died when the stick rebooted; the ffmpeg logs on the stick kept their `bench:` and final `frame=` lines.

Comparison with the same encoder fed raw NV12 (V4L2.md, same module code): 28.6 fps at 1080p and 63.0 fps at 720p
on the encoder side, 26.5 / 53.1 fps end to end, with ffmpeg at 46-50% of one core.

- **HW decode beats SW decode at 1080p** on CS:GO (21.8 against 15.3 fps), and costs a quarter of the CPU (27-31%
  against 90% of the stick). On Hearthstone 1080p, where software decode is fast, both reach about 23 fps. CONFIRMED.
- **The bitrate does not depend on the decode path.** The decode is bit-exact, so the encoder gets the same frames:
  9050 against 9052 kbit/s, and file sizes within 0.03%. At 1080p the rate control sits at the known floor (QP 40 =
  qmax, about 9 Mbit/s on this clip against the 6000k target; TUNING.md, REPORT.md). CONFIRMED.

### Do frames go through the CPU? Yes (CONFIRMED in ffmpeg 5.1 `libavcodec/v4l2_buffers.c`, release/5.1)

- Decoder side: `v4l2_buffer_buf_to_swframe()` wraps the decoder's mmap'd CAPTURE planes in the AVFrame
  (`av_buffer_create(plane_info[plane].mm_addr …)`). No copy happens there.
- Encoder side: `v4l2_bufref_to_buf()` `memcpy`s each plane into the encoder's mmap'd OUTPUT buffer, and amvenc_v4l2
  (`copy_in=1`) copies the frame once more into its input slot (V4L2.md).
- There is no DMABUF hand-off. ffmpeg 5.1's v4l2 codecs use MMAP buffers only, so `-hwaccel`/`hwupload` cannot help.
- Cost: ffmpeg's one thread is 91-97% busy in the HW->HW runs, against 46-50% for raw input at a higher frame rate.
  - 1080p: 0.94 / 21.8 = 43 ms of CPU per frame, against 0.46 / 28.6 = 16 ms with raw input. That is about 27 ms
    more per 3.1 MB frame.
  - INFERRED: the extra time is the read from the decoder's CAPTURE buffers. On this non-coherent SoC they are mapped
    to userspace write-combined (uncached), and V4L2.md measured such a mapping at about 73 MB/s from the kernel side.
  - The separate read-speed check (`h.sh rd`) did not get to run; it was queued in the batch that reboot 3 ended.
- **What a real fix needs:** a DMABUF path, which takes three things.
  - The decoder exporting its CAPTURE buffers. meson_vdec already can: `.vidioc_expbuf = v4l2_m2m_ioctl_expbuf`,
    and CAPTURE `io_modes = VB2_MMAP | VB2_DMABUF` (CONFIRMED in 6.12.114 `drivers/staging/media/meson/vdec/vdec.c`).
  - The encoder importing them.
    - Its planes are two separate allocations (NM12), so amvenc_v4l2 would need an NV12M OUTPUT format.
    - It would also need a DMABUF queue that the encoder hardware reads in place, or a copy that does not read through
      an uncached mapping.
    - Today `copy_in=0` is single-plane only, and reading in place cost 42 against 63 fps at 720p (V4L2.md).
  - An application that passes DMABUFs: ffmpeg 5.1 does not. GStreamer `v4l2h264dec ! v4l2h264enc
    output-io-mode=dmabuf-import` would (INFERRED, not tested).

### 4. Stability with both blocks in use

**10-minute HW decode -> HW encode at 720p: clean** (boot 4, right after Test B and the control run). CONFIRMED.

```
timeout -s INT 900 ffmpeg -c:v h264_v4l2m2m -f concat -safe 0 -i soak720.txt -c:v h264_v4l2m2m -g 60 -qmax 40 -b:v 4500k soak720.mp4
```

- `soak720.txt` lists `csgo_720.mkv` 48 times, which makes 16 minutes of media. The concat demuxer feeds the decoder
  one continuous stream, so the run ends by draining at end of file, not by a signal.

| measure | result |
|---|---|
| frames | 28,800 in, 28,800 out (ffmpeg, module `frames_done` +28,800, `frame_errors` +0) |
| time | `rtime` 592.8 s = **48.6 fps** (9.9 min of wall time for 16 min of media) |
| output | 0 decode error lines (Mac, ffmpeg 8.0.1), 28,800 frames, 960.000 s at 30/1, Baseline level 4.0, 480 keyframes, every gap 60 frames, 4,679 kbit/s (target 4,500), sha256 `18bb4b01…` (file deleted after the checks) |
| CPU | ffmpeg 492.5 s user + 60.5 s system = **93% of one core**. Stick 24.7% of 4 cores over 695.9 s; that window includes about 100 s after ffmpeg ended, so about 29% during the encode (INFERRED) |
| memory, temperature | MemAvailable 557-677 MiB, CmaFree 182 -> 0 MiB (page cache), up to 69 °C |
| kernel | 3 new dmesg lines (`amvenc: open`, ucode, `release`); no meson_vdec message, no canvas or power-domain error, 0 encoder timeouts |

So a clean, drained HW->HW session holds up for 10 minutes. The failures in the table below came at the edges: an
encoder that could not open, a decoder that never started, and a ucode load. Each was followed by a hang in the next
session.

### Hardware-decode sessions this item ran (all CONFIRMED)

| # | boot | run | result |
|---|---|---|---|
| 1-13 | 1 | decode-only, framemd5 and the repeat counts, four clips (13 sessions) | clean (597-600 frames, see above) |
| 14 | 1 (up about 3:42) | CS:GO 1080p HW->HW | **encoder open failed**: `cma: __cma_alloc: linux,cma: alloc failed, req-size: 7168 pages, ret: -16`, then a `WARNING` in `__alloc_pages` (the 28 MiB fallback is above the page allocator's maximum order) and `amvenc: cannot allocate 29360128 bytes of DMA memory`. ffmpeg: `output VIDIOC_REQBUFS failed: Cannot allocate memory`. The CMA free list showed a 28,739-page (112 MiB) free run, so the failure is `-EBUSY` from page migration, not a lack of CMA |
| — | 1 | next run: CS:GO 1080p SW decode -> encode | **stick hung, watchdog reboot 1**; no kernel log survived |
| 15 | 2 | CS:GO 1080p HW->HW after `drop_caches` + `compact_memory` | clean, 600 frames, 22 fps |
| 16 | 2 | same with the page cache refilled (`Cached` 466 MiB, CmaFree 137 MiB, about the CmaFree #14 started with), no drop | clean, 600 frames, 22 fps |
| 17-18 | 2 | CS:GO 720p HW->HW, Hearthstone 1080p HW->HW | clean |
| 19 | 2 | Hearthstone 720p HW->HW | **decoder never delivered a frame**: ffmpeg sat in `poll()` for 3.5 min after `requesting formats: output=H264 capture=NM12`, ignored SIGINT and SIGTERM, ended with SIGKILL. The encoder was never opened. The same clip had decoded cleanly twice in boot 1 |
| — | 2 | next run: Hearthstone 720p SW decode -> encode | **kernel oops 17 ms after `amvenc: open`**, then a hang and **watchdog reboot 2**: `Unable to handle kernel NULL pointer dereference at virtual address 00000000000002d8`, `Comm: bash`, write fault (`WnR = 1`); the call trace did not reach the logger |
| 20-21 | 3 | CS:GO 1080p HW->HW, CS:GO 720p HW->HW | clean |
| 22 | 3 | Hearthstone 1080p HW->HW | **encoder ucode load timed out** (`amvenc: hcodec load mc timeout`, `encoder start failed: -16`), then two frame timeouts at wait points outside the known loops (PC 0x75b, 0x74e), and `3 in a row`: the stream failed and ffmpeg exited |
| — | 3 | next run: Hearthstone 1080p SW decode -> encode | **hang right after `amvenc: open`** (uptime 827.96 s), no oops line reached the logger, **watchdog reboot 3** |

The pattern (CONFIRMED from the table): **each of the three hangs came in the first encoder session after a
hardware-decode session that ended early or abnormally.** Those were an encoder open failure (#14), a decoder start
stall killed with SIGKILL (#19), and an encoder failure while the decoder was streaming (#22). Every session that
followed a clean decode -> encode was fine (#15-18, #20-21, and the software runs between them). The test plan
stopped at the third crash, so this was not chased further.

INFERRED mechanism, from source, not proven on the stick:
- meson_vdec writes registers that the HCODEC shares as whole words, not bit fields (CONFIRMED in 6.12.114 `vdec_1.c`):
  - `vdec_1_start()` sets `DOS_GCLK_EN0 = 0x3ff`. That clears the HCODEC's clock-gate bits [26:12], which the encoder
    sets with `WRITE_VREG_BITS(DOS_GCLK_EN0, 0x7fff, 12, 15)`.
  - It also sets `AO_RTI_GEN_PWR_ISO0 = 0`, and `__vdec_1_stop()` sets `AO_RTI_GEN_PWR_ISO0 = 0xc0`. Both
    overwrite the HCODEC's isolation bits.
  - amvenc_v4l2 puts its gate bits back before each frame (V4L2.md). Nothing restores them in the middle of a ucode
    load or a frame.
  - A decoder (re)start during the encoder's ucode DMA would fit #22's `load mc timeout`.
- Both drivers also do read-modify-write on `HHI_VDEC_CLK_CNTL` without a common lock: the decoder through the clock
  framework, the encoder directly on bits [26:16].
- The hangs themselves look like memory corruption or a bus hang:
  - an oops in an unrelated `bash` (reboot 2), and silent hard hangs that the watchdog daemon could not survive;
  - they follow early decoder teardown, so the decoder (or the HCODEC it disturbed) may still be running DMA into
    buffers that were freed and reused.
  - INFERRED; a crash dump would need ramoops (`CONFIG_PSTORE_RAM` is not set in this kernel) or a serial console.
- devkeviny/meson-gxl-codecs reports a HW-decode -> HW-encode wedge and unexplained reboots (V4L2.md "Prior work").
  This item reproduces that class of failure with our own encoder module.

### 5. What a real fix would need (not done: no decoder or kernel changes in this item)

- One owner for the shared DOS/AO registers. Either meson_vdec updates only its own bits (`DOS_GCLK_EN0`,
  `AO_RTI_GEN_PWR_ISO0`) with read-modify-write under a lock both drivers take, or the encoder becomes a second
  "core" inside meson_vdec's `amvdec_core`, which already owns the DOS register map.
- A common lock (or the clock framework on both sides) for `HHI_VDEC_CLK_CNTL`.
- Encoder-side defence, all in our own module:
  - re-assert the gate bits before the ucode load, not only before frames;
  - refuse to start while the decoder's state changes;
  - after a failed or aborted stream, power-cycle the HCODEC (light reset was not enough in #22).
- Kernel: ramoops (or a serial console) to capture the next oops; `kernel.panic_on_oops=1` with `kernel.panic=10`, so a
  wedged stick reboots on purpose instead of waiting for the watchdog.

## Test B results

Command (run by a stick script with a 5-s monitor):

```
timeout -s INT -k 60 3600 ffmpeg -hide_banner -nostdin -y -benchmark -stats_period 5 -progress run/b/progress.txt \
    -stream_loop -1 -f rawvideo -pix_fmt nv12 -s 1920x1080 -r 30 -i media/csgo1080_90.nv12 \
    -c:v h264_v4l2m2m -b:v 6000k -g 60 -qmax 40 \
    -f segment -segment_time 60 -segment_format h264 -segment_list run/b/segs.csv -segment_list_type csv run/b/seg_%04d.h264
```

| measure | result | source (run files, not published) |
|---|---|---|
| frames encoded | **92,825** in 3,598.8 s (ffmpeg `rtime`) = **25.79 fps** average. ffmpeg `frame=92825`; module `frames_done` 92,825, `frame_errors` 0, `hw_restarts` 0, `streams` 1 | `stick/run.txt` |
| fps per ~11 s (module counter) | 0-290 s: **29.3**. From the first pull on: **25.3-25.6** in every 5-minute block. Over the run: min 23.5 (during pulls), median 25.45, max 29.5 | `fps_10s.csv`, `summary.txt` |
| hardware time | `us_hw` 3,072.5 s = **33.1 ms per frame** (a ceiling of 30.2 fps), the same before and after the step. `us_job` 3,596.0 s, `us_idle` 2.6 s: the module was in a job for the whole hour, so the extra 6 ms per frame after the step is spent inside jobs, not waiting for ffmpeg between them | `stick/run.txt`, `stick/monitor.csv` |
| frames in the files | 92,816 in 52 segments (51 x 1,800 + 1,016). The other 9 were in ffmpeg's write buffer when SIGINT stopped it (`Failure occurred when ending segment … Immediate exit requested`); the last segment is cut at 34,865,152 B (a 4 KiB boundary) inside its 1,016th frame | `segments.csv`, `stick/ffmpeg.log` |
| decode | `ffmpeg -v error -f h264 -i SEG -f null -` per segment: **0 error lines in segments 0-50 (91,800 frames)**. In segment 51, 2 lines (`cbp too large`, `error while decoding MB 106 38`), from the cut last frame. Without that frame's bytes, segment 51 decodes 1,015 frames with 0 errors. `ffprobe -count_frames` counts 92,816 | `segments.csv`; check by hand |
| keyframes | 1,547 IDRs, the first at frame 0, **every gap exactly 60 frames**. Each segment starts with an IDR + SPS/PPS | `summary.txt` (a per-frame slice-QP parser) |
| bitrate | **8,223 kbit/s** over all 92,816 frames (bytes x 8 x 30 / frames). 10-s windows of 300 frames: 8,070-8,374, median 8,258. Target 6000k: the encoder is at its 1080p floor (expected about 8 Mbit/s, TUNING.md) | `bitrate_10s.csv` |
| QP | **40 (qmax) on 92,811 of 92,816 frames**; 28, 30, 33, 36, 39 on frames 0-4 | `summary.txt`, `frames/seg_0000.csv` |
| VMAF v0.6.1 vs the source loop, 600 frames each | start (frames 1,800-2,399) **70.42** (min 63.54); middle (50,400-50,999) **70.40** (63.54); end (91,800-92,399) **70.44** (63.54); PSNR-Y 31.05 in all three. Positive control: the start window against a reference shifted by one frame gives 46.61, so the alignment is right. The three windows start on the same phase of the 90-frame loop and the 60-frame GOP, so equal scores mean no drift | `vmaf_*.json` |
| encoder timeouts | dmesg count 0 before and 0 after. New kernel lines in the hour: `amvenc: open`, the ucode line, `amvenc: release`, and journald flushes | `stick/run.txt` |
| SoC temperature | 59-67 °C, mean 64.8 (trip points 80/90/110 °C; cooling state 0) | `stick/monitor.csv` |
| MemAvailable | 584-611 MB, mean 603 | `stick/monitor.csv` |
| CmaFree | 0-46 MB, mean 13.8. The page cache (the 280 MB source plus the segments) fills the CMA region, as STREAM.md saw. The encoder's 28 MiB was allocated at the start, and nothing failed | `stick/monitor.csv` |
| CPU | ffmpeg 29-49% of one core (mean 36.6; `bench` 520.9 s user + 670.6 s system = 33% over the run). Stick 17-41% of 4 cores (mean 21.9), including the segment pulls and the two logging streams, which took a mean 3.7% and up to 20.6% of one core during a pull (approximate: their processes come and go) | `summary.txt` |
| disk on the stick | 788-1,300 MB free | `stick/monitor.csv` |

**The control run, to explain the fps step** (same command with `-f h264 /dev/null`, no
segment files, no pulls): 12,244 frames in 418.5 s = **29.26 fps**, with no step over 7 minutes. Hardware time
33.2 ms per frame, ffmpeg 41% of one core, `frame_errors` 0, 0 timeouts, 8,226 kbit/s. CONFIRMED.

In B the step came at 287 s, within this window, together with the first rsync pull (ffmpeg CPU fell from 47% to
30% and the pull rose to 17%). It stayed after the pull ended, at 35% ffmpeg CPU and 25.4 fps. **The fps loss in B is
therefore tied to the segment pulls or the file output, not to the encoder heating up or wearing down.** CONFIRMED:
same hardware time per frame, the control run, temperatures. Why it persists between pulls is not known: page
cache, writeback or scheduler state are guesses (INFERRED, not measured). The encoder's own sustained rate on this
content, from raw input in memory, is about 29.3 fps at 1080p, which is not quite real time for 30 fps.

Only segments 0001, 0028 and 0051 (the VMAF windows) were kept; every segment's size and sha256 was recorded, and the
others were deleted after their checks.

## What went wrong

1. **Three watchdog reboots**, all described in Test A above. Each came back by itself in about a minute, with no
   replug. The first left no log. That is why the off-stick crash logger was added; it caught the oops of reboot 2
   and the failure lines before reboot 3.
2. **The first HW->HW run failed at encoder open with CMA `-EBUSY`** (#14, after 3:42 of uptime and many earlier
   module loads from other items). It did not come back after reboot 1: two runs right after a `drop_caches` +
   `compact_memory` and with a full page cache both worked. INFERRED: unmovable or pinned pages in the CMA region left
   by the earlier hours, which a fresh boot cleared. The planned further fallbacks were not needed: `bs_kib=2048`
   and a larger `cma=` boot argument. So no boot configuration was changed.
3. **ffmpeg stuck in a HW decoder start** (#19) ignored SIGINT and SIGTERM. `xc` runs got a hard `timeout -k 10 300`
   after that.
4. **`busy_check` refused `open()` after every watchdog reset.** The HCODEC power bits in `AO_RTI_GEN_PWR_SLEEP0` are
   in the always-on domain and survive the reset (`0xfffffcfc` against `0xfffffcff` on a clean boot). So the module's
   "someone else has powered the HCODEC" check refused `open()` (`Device or resource busy`). ffmpeg then reported
   `Could not find a valid device`, because its probe could not open `/dev/video1`. Loading with `busy_check=0` (or
   writing it at run time) was correct here, since nothing else was loaded. CONFIRMED. A fix in our module would be to treat "powered, with HCODEC clocks off and no
   module owning it" as stale. Not done.
5. **Results printed to a terminal session were lost** when a reboot cut the session. After the first loss, batches
   wrote to files. Files written in the last ~30 s before a hang were also lost (ext4 writeback), for example
   two batch summaries.
6. **Stopping B with SIGINT lost the last 9 frames** in ffmpeg's segment writer and cut the last file mid-frame (see
   the table). A `-frames:v` limit would have ended cleanly. The encoder side is not affected (92,825 frames done).
7. **Harness bugs fixed on the way:**
   - the per-process CPU delta was keyed on pid+comm, and a kworker's comm changes with its work item, which gave
     impossible percentages in the decode logs. It is now keyed on pid. The totals and ffmpeg's own `bench` were
     not affected;
   - `bpull.sh`'s loop lost stdin to ffmpeg;
   - `sliceqp.py` labelled P slices "I" and I slices "P" (the type column only; IDR flags and QP were right; the
     stored CSVs were relabelled).
8. **The dead-man fired once**, on an idle module, after the soak's heartbeat loop had been killed. It
   unloaded the module cleanly (see Rollback).

## Limits

- One stick, one kernel (6.12.114-ophub), ffmpeg 5.1.9 only. GStreamer and newer ffmpeg (which has DMABUF-capable
  v4l2 paths in some forks) were not tried.
- The HW->HW numbers come from 20-second clips (600 frames), plus the 10-minute soak. The instability findings come
  from 23 HW decode sessions. The rate of failure per session is not known with any precision.
- The crash mechanism is INFERRED. No call trace or register dump of a hang was captured: no ramoops, no serial
  console.
- Test B used one 3-second loop of fast-motion content that pins QP at 40. Content that the rate control can meet at
  6000k would give different bitrate and quality numbers (STREAM.md at 720p, REPORT.md).
- VMAF covers three 20-s windows of B, not the hour.
- The read-speed check of the decoder's CAPTURE mapping (`h.sh rd`) was not run, so the copy cost is attributed from
  CPU time, not measured directly.

## Rollback

Afterwards (CONFIRMED on the stick): the test module unloaded (no `amvenc`, `amvenc_v4l2` or `amvjpeg` loaded,
`meson_vdec` refcount 0), stock firmware unchanged (`/lib/firmware/amvenc/` holds only `h264_enc_mc_gxl.bin`, sha256
`9a2a1e62…`; no `/lib/firmware/amvjpeg`), no autoload installed and no boot configuration changed (no `cma=`), the
stick user still in group `video`, 0 encoder timeouts this boot. No reboot was needed for recovery.

The module was unloaded by the dead-man, not by hand: `heartbeat 904 s old`. The soak's heartbeat loop had been
killed to unblock the harness, and the output check that followed ran past 900 s. The module was idle, and the
dead-man logged `amvenc_v4l2 unloaded … left loaded: ;` and exited without a reboot. That is the dead-man's recovery
path working once, by accident.

## Files

The test scripts are not published: a stick helper (`h.sh`: preflight, dead-man arm/disarm, build, format probe,
load/unload, decode, md5, decode -> encode, soak), the integration smoke harness's detached token-checked dead-man (900 s stale heartbeat;
unloads, never reboots), a V4L2 format/size lister, the decode -> encode batch, the Test B run and 5-s monitor, the
1-s memory/temperature/RSS sampler, the off-stick crash logger, the staging script, the Test B segment pull, analysis
and VMAF scripts, and a per-frame type, size and slice-QP parser for Annex-B streams (positive control: a 720p
testsrc2 clip encoded at QP 28 gives QP 28 on all 60 frames). The run logs are not published either.

## Skipped

- The decode -> encode check of Hearthstone 720p (stalled, then a crash) and the output checks lost in the reboots.
- The read-speed check (`h.sh rd`).
- `bs_kib=2048` and a `cma=` boot argument: not needed after the reboot.
- Test B with the hardware decoder as source: Test A showed that path is not stable.
- Any change to meson_vdec, the kernel or our module.
