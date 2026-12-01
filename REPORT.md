# S905L hardware H.264 encoder on Linux 6.12: REPORT (2026-11-27)

**Result: (a) working.** The GXL HCODEC block encodes NV12 to Baseline H.264 on the
stick's mainline kernel (Armbian 26.11, 6.12.114-ophub) through an out-of-tree module
(`kmod/amvenc.ko`) and a small userspace program (`tool/henc`). The output decodes cleanly with
ffmpeg on the Mac and on the stick. Two soak runs, 1800 frames at 720p and 3600 frames at 1080p,
finished with no timeout, and every frame decoded. A 31-minute paced 1080p30 run is reported under
"Sustained run".

For streaming, see "Comparison: hardware encoder vs x264". In short:
- it is fast and cheap on CPU: about 0.4 of one core. It is real time at 720p30 (65-108 fps) and on slower 1080p content (50 fps). On fast 1080p game footage it tops out at 27-30 fps, so it is just short of real time. x264 can't do 1080p30 here at any preset;
- on fast game motion it needs about 1.3-3x the bitrate of x264 for the same VMAF, and it has a bitrate floor of about 10 Mbit/s at 1080p;
- on static UI it is roughly as efficient as x264 superfast.

All numbers below were measured on the stick on 2026-11-27 unless they are labelled otherwise.

## What it is

- **Ucode**: `firmware/h264_enc_mc_gxl.bin` (10520 bytes, sha256 `9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684`).
  It comes from the stick's own stock Android 7 kernel (3.14.29, built 2023-02-25), in the eMMC
  `boot` partition backup. The EmuELEC 3.9 SD kernel has no encoder. How it was extracted is in `README.md`.
- **Driver logic**: Amlogic's 3.14 `drivers/amlogic/amports/encoder.c`/`encoder.h` from
  [khadas/linux, branch Nougat](https://github.com/khadas/linux/tree/Nougat/drivers/amlogic/amports)
  (blob `0a5c0a98`, branch head `1bd6972c`). I picked that branch because its ucode name table (gx, gxtv, gxl, txl)
  is the same as the stick's Android kernel. About 2400 lines are used as they are (`kmod/vendor_encoder.inc`):
  register programming, the ucode command protocol, input format (MFDIN), and the motion and intra weights.
- **Mainline glue** (`kmod/amvenc.c`, about 600 lines):
  - DOS registers come from the mainline `amlogic,gxl-vdec` node (`0xc8820000`). HHI is mapped with ioremap at `0xc883c000`.
  - AO power and isolation bits go through the vdec node's `amlogic,ao-sysctrl` syscon.
  - The DOS clock gate is the vdec node's `dos` clock.
  - The HCODEC core clock is set by writing `HHI_VDEC_CLK_CNTL[16:26]` directly (500 MHz below 720p, 667 MHz at 720p and up), as the vendor code does.
  - Canvases come from the mainline meson-canvas driver. It needs 9 consecutive indices and got 4..12.
  - The IRQ is GIC SPI 45 ("mailbox_2", from the stock dtb), mapped by the module.
  - A 20 MB `dma_alloc_coherent` (CMA) buffer is allocated per open.
  - `request_firmware("amvenc/h264_enc_mc_gxl.bin")`.
  - The vendor's ioctl ABI is kept on `/dev/amvenc_avc`. Each command runs synchronously, so there is no work-queue thread.
    One ioctl was added (`0x0b`, the buffer's bus address) so userspace can pass frames as `PHYSICAL_BUFF` and double-buffer them.
- **Userspace**: `henc` sends SEQUENCE (SPS+PPS), then an IDR or P command per frame, and writes Annex-B
  (to a file or stdout). SPS/PPS are repeated before every IDR. It has:
  - constant QP (`-q`), or a frame-level CBR rate control (`-b kbit/s`) that I wrote. It uses a 1-second VBV as OBS
    does for x264 CBR, re-encodes a frame that would overflow the VBV, and clamps QP to 18..40 (see the QP note below);
  - a reader thread that fills one of two input slots while the encoder works on the other (widths that are multiples of 32);
  - `-g` IDR interval, `-r` fps, `-p` real-time pacing, `-L` input looping, and `-l` per-frame CSV (type, QP, bytes, encode ms, VBV fill, time).

The device tree, `/boot` and the kernel are not changed. The module finds everything it needs in the existing dtb.

## Commands

On the stick, from `<workdir>`:

```
cd kmod && make && cd ..                       # build (gcc-wrap + rebuilt modpost, see README)
cd tool && gcc -O2 -Wall -pthread -o henc henc.c -lm && cd ..
sudo install -D -m644 firmware/h264_enc_mc_gxl.bin /lib/firmware/amvenc/h264_enc_mc_gxl.bin
sudo insmod kmod/amvenc.ko                     # dmesg: "amvenc: ready, /dev/amvenc_avc, irq 50 (SPI 45), canvases 4..12"
ffmpeg -f lavfi -i testsrc2=size=1280x720:rate=30 -frames:v 150 -pix_fmt nv12 -f rawvideo in.nv12
sudo tool/henc -W 1280 -H 720 -i in.nv12 -o out.h264 -q 28 -g 30          # constant QP
sudo tool/henc -W 1280 -H 720 -i in.nv12 -o out.h264 -b 4500 -r 30 -g 60  # CBR 4.5 Mbit/s, 2 s GOP
# live-style: raw NV12 on stdin, FLV out (what an RTMP push would carry)
ffmpeg -i src -f rawvideo -pix_fmt nv12 - | sudo tool/henc -W 1280 -H 720 -i - -o - -b 4500 -g 60 -p \
  | ffmpeg -f h264 -framerate 30 -i - -c copy -f flv out.flv
sudo rmmod amvenc
```

I tested rmmod followed by insmod and an encode: it works.

## Test clips (not published)

- `hw_testsrc2_720p_60f_qp28.h264` (1,214,738 B) and `.mp4` (stream copy, `-r 30`)
- `hw_mandelbrot_720p_60f_qp28.h264` (1,613,511 B) and `.mp4`
- ffprobe output, for example:

```
codec_name=h264  profile=Baseline  width=1280  height=720  pix_fmt=yuv420p  level=40  nb_read_frames=60
```

The SPS has no VUI timing, so ffprobe guesses 25 fps. Give the frame rate when muxing (`-r 30`).

## First benchmark: synthetic clips, constant QP (measured)

This was the first quick check. The streaming-style comparison on real game footage is in the next
section and supersedes it.

Setup:
- Source: raw NV12 already in the page cache. testsrc2 is mostly flat with moving parts. ffmpeg's mandelbrot is detailed and zooming.
- HW: constant QP 28, GOP 30.
- libx264 (Debian ffmpeg 5.1.9, 4 threads): `-b:v` set to the HW bitrate, `-g 30 -bf 0`. x264 overshot the target by 4-31%, which gives it a small advantage.
- PSNR and SSIM are against the source.
- The bench script and its logs are not published.
- "HW enc fps" is the time spent inside the encode ioctl. "end-to-end" adds reading the file and copying the frame into the uncached DMA buffer.

| Clip | Encoder | fps (enc / end-to-end) | CPU time | kbit/s @30 | PSNR avg | SSIM |
|---|---|---|---|---|---|---|
| testsrc2 720p, 150 f | **HW** | **125 / 79** | 0.69 s (~0.36 core) | 4969 | 44.10 | 0.9932 |
| | x264 ultrafast | 42 | 9.36 s (~2.6 cores) | 5470 | 46.38 | 0.9965 |
| | x264 veryfast | 24 | 18.4 s (~3.0 cores) | 5012 | 48.49 | 0.9983 |
| mandelbrot 720p, 150 f | **HW** | **104 / 56** | 0.97 s (~0.36 core) | 9026 | 40.93 | 0.9881 |
| | x264 ultrafast | 37 | 11.3 s (~2.8 cores) | 11814 | 42.18 | 0.9891 |
| | x264 veryfast | 17 | 28.8 s (~3.3 cores) | 11171 | 43.98 | 0.9937 |
| testsrc2 1080p, 90 f | **HW** | **57.5 / 35** | 0.94 s (~0.37 core) | 10107 | 44.67 | 0.9936 |
| | x264 ultrafast | 21 | 12.0 s (~2.8 cores) | 11681 | 47.57 | 0.9970 |
| | x264 veryfast | 12 | 23.0 s (~3.0 cores) | 10509 | 49.23 | 0.9985 |

QP sweep, HW, mandelbrot 720p, 150 frames:

| QP | kbit/s | PSNR | fps (enc) |
|---|---|---|---|
| 20 | 16748 | 46.55 | 106 |
| 28 | 9026 | 40.93 | 104 |
| 34 | 5373 | 36.81 | 101 |
| 40 | 3177 | 32.98 | 96 |

What this shows:
- The HW encoder is 3-5x faster than x264 ultrafast and uses about a third of one core instead of 2.6-2.8 cores.
- At about the same bitrate, its picture is about 1.2-2.9 dB PSNR worse than ultrafast and 3-5 dB worse than veryfast.
- These are synthetic clips only. No camera or natural footage was tested.
- Soaks: 1800 frames at 720p (mandelbrot, piped from stdin) gave 103.8 fps encode with no errors. 3600 frames at 1080p (testsrc2) gave 57.5 fps encode with no errors.
- Temperature stayed at 53-59 °C, well under the 80 °C throttle point.
- The CPU time on the HW rows is mostly reading the file and copying into uncached memory, not the encoder itself.

## The one non-obvious fix

The first build produced "QP 28" streams at 21 Mbit/s and 66 dB PSNR, which is near-lossless. The
vendor code always programs the ucode's CBR registers on GXTVBB and later chips. The ucode then
takes each macroblock's QP from the CBR table in the shared buffer, not from the request. A table
that is all zeros means QP 0. `henc` now fills the 0x800-byte table with the wanted QP before each
frame. After that, QP 20-40 behaves as expected (table above).
[devkeviny/meson-gxl-codecs](https://github.com/devkeviny/meson-gxl-codecs) describes the same behaviour in its `venc.c`.

## Comparison: hardware encoder vs x264, for live streaming (measured, 2026-11-27)

### Short answer

- **Speed and CPU**: this is where the hardware wins. It uses about 0.4 of one core.
  - 1080p: 50 fps on static UI, but only 29.9 fps on CS:GO. The 31-minute paced CS:GO 1080p run with live FLV muxing
    averaged 27.0 fps and fell behind real time.
  - x264 cannot do 1080p30 on this stick at any preset: ultrafast manages 23-29 fps on all 4 cores.
  At 720p30 the hardware has headroom (65 fps on CS:GO). x264 ultrafast just about keeps up at 720p
  (45 fps unpaced) but needs about 2 of the 4 cores.
- **Quality per bit on fast motion**: the hardware is much worse.
  - On CS:GO at 1080p it **cannot go below about 10 Mbit/s**, whatever QP or target is set.
  - To reach the same VMAF it needs about 1.8x the bitrate of x264 ultrafast, 2.5x veryfast and 3.1x medium (VMAF 80).
  - At 720p it needs about 1.3-1.6x ultrafast and 1.8-2.2x veryfast.
- **Quality per bit on static UI/text** (Hearthstone): the hardware is competitive.
  - In constant-QP mode it needs 0.7x the bitrate of x264 ultrafast and 0.86x superfast for VMAF 90, but 1.3x veryfast.
  - Its CBR mode loses some of that: 3.5 Mbit/s for VMAF 90 at 1080p, against 1.6 Mbit/s for x264 veryfast.
- **For Twitch/YouTube at 1080p30, 6000 kbit/s**:
  - CS:GO-like motion: the hardware gives VMAF 74 at **10.3 Mbit/s** (it overshoots the target by 1.7x).
    x264 can't encode 1080p30 live on this stick at any preset.
  - At **720p30, 6000 kbit/s** the hardware holds the target (6151 kbit/s, VMAF 84.5).
    x264 ultrafast at the same bitrate scores VMAF 91 but uses about 2 cores, and the paced run reached 28.1 fps, slightly under 30 (see the speed table).
  - Static or slow content works well at 1080p (VMAF 93-94 at 4-4.5 Mbit/s).
- **For long streams from this stick** (my reading of the numbers, not a tested stream):
  - Use the hardware at 720p30, 6000 kbit/s, 2 s keyframes. It holds the bitrate, has 2x speed headroom, and costs 20% of one core.
  - Use 1080p30 only for slow or static content.
  - Fast-motion 1080p30 does not fit: the bitrate floor and the 27-30 fps ceiling rule it out.

### Test material and method

- **Clips**: from the Xiph "Twitch" game set ([media.xiph.org/video/derf/twitch](https://media.xiph.org/video/derf/twitch/),
  public domain per its `copyright.txt`).
  - **CS:GO** is high motion: first person, fast turns, fine textures. Source 20-40 s.
  - **Hearthstone** is mostly static UI with text and occasional animations. Source 10-30 s.
  - Both were cut to 20 s, converted 60 to 30 fps, and encoded on the Mac as x264 mezzanines (CS:GO crf 12, Hearthstone crf 6).
    The mezzanines are the reference ("source") for every metric.
  - 720p versions were scaled with lanczos before the mezzanine encode.
  - I did not use a portrait 1080x1920 source from another application: the encoder's buffers top out at 1920x1088.
    Hearthstone covers the "static with text/UI" case.
- **Encodes**, all on the stick, 600 frames, 30 fps, keyframe every 60 frames (2 s), no scene-cut keyframes:
  - HW CBR: `henc -b <kbit/s> -g 60`, my frame-level rate control.
  - HW const-QP: `henc -q 18..42`, used for the rate-distortion curve.
  - x264: Debian ffmpeg 5.1.9 / libx264 164, OBS-style CBR:
    `-preset P -b:v B -minrate B -maxrate B -bufsize B -x264-params nal-hrd=cbr:force-cfr=1:keyint=60:min-keyint=60:scenecut=0`.
    Presets ultrafast/superfast/veryfast at 1500/2500/4500/6000/9000 kbit/s, and medium at 2500/4500/6000.
  - The input was decoded from the mezzanine on the stick and piped in. Encode times from these runs include
    that decode, so the speed numbers come from separate runs (below).
- **Metrics**, computed on the Mac:
  - VMAF v0.6.1 (libvmaf 3.2.1 CLI built from source; Homebrew ffmpeg has no libvmaf).
  - PSNR as (6Y+U+V)/8, and float SSIM.
  - All against the decoded mezzanine at the encode resolution (720p is scored at 720p).
  - Bitrate is the video stream's own packet bytes.
- Scripts (not published): encode scripts on the stick; metrics, analysis, rate-control and picture scripts on the Mac.
  The full tables, RD plots, crops, encoded files and VMAF JSONs (2.1 GB) are not published. The decoded reference YUVs
  (5.4 GB) were deleted; the metrics script rebuilds them from the mezzanines.

### Same bitrate (selected rows)

"Actual" is the measured video bitrate. HW CBR overshoots on CS:GO because of the bitrate floor
explained below.

| Clip | Target | HW actual / VMAF / PSNR / SSIM | x264 ultrafast VMAF / PSNR | x264 veryfast VMAF / PSNR | x264 medium VMAF / PSNR |
|---|---|---|---|---|---|
| CS:GO 1080p | 2500 | 10258 / 73.9 / 33.73 / 0.926 | 59.6 / 30.95 | 64.9 / 32.80 | 70.3 / 33.28 |
| CS:GO 1080p | 4500 | 10260 / 73.9 / 33.73 / 0.926 | 72.6 / 32.98 | 80.0 / 35.01 | 86.1 / 35.54 |
| CS:GO 1080p | 6000 | 10264 / 73.9 / 33.73 / 0.926 | 79.1 / 33.93 | 86.4 / 36.10 | 92.1 / 36.62 |
| Hearthstone 1080p | 2500 | 2765 / 85.0 / 38.06 / 0.990 | 88.6 / 38.57 | 93.8 / 42.50 | 95.6 / 44.32 |
| Hearthstone 1080p | 4500 | 4035 / 93.0 / 44.30 / 0.996 | 94.1 / 43.16 | 96.3 / 47.02 | 97.0 / 49.49 |
| Hearthstone 1080p | 6000 | 4404 / 94.1 / 45.19 / 0.997 | 95.5 / 45.75 | 96.9 / 49.43 | 97.3 / 51.51 |
| CS:GO 720p | 2500 | 4640 / 71.6 / 32.83 / 0.903 | 72.3 / 32.39 | 80.4 / 34.49 | 86.9 / 34.99 |
| CS:GO 720p | 4500 | 5065 / 76.7 / 33.67 / 0.917 | 85.6 / 34.33 | 92.3 / 36.69 | 96.8 / 37.27 |
| CS:GO 720p | 6000 | 6151 / 84.5 / 35.04 / 0.939 | 91.1 / 35.33 | 96.2 / 37.83 | 99.1 / 38.47 |
| Hearthstone 720p | 2500 | 2256 / 92.9 / 43.21 / 0.994 | 93.8 / 42.08 | 96.1 / 45.80 | 96.9 / 47.77 |
| Hearthstone 720p | 4500 | 2656 / 96.0 / 45.40 / 0.998 | 96.4 / 47.29 | 97.1 / 50.14 | 97.4 / 51.26 |
| Hearthstone 720p | 6000 | 2778 / 96.3 / 45.69 / 0.998 | 96.9 / 49.50 | 97.3 / 52.14 | 97.5 / 53.21 |

x264 hit its targets within 2% in every run. File sizes are in the comparison results (not published); 20 s at 6000 kbit/s is 15.0 MB.
The worst single frame is much better with x264 medium and veryfast. The hardware's CBR minimum on
Hearthstone 1080p is VMAF 63-66, during an animation where it hits the QP cap.

### Same quality: bitrate needed for a given VMAF

The values are interpolated (log-linear) on each encoder's measured curve.
- "> X" means the target was not reached up to the highest bitrate tested.
- "< X" means it was already exceeded at the lowest bitrate tested.
- The HW const-QP curve uses only its non-dominated points, because it turns back on itself (next section).

| Clip | VMAF | HW const-QP | HW CBR | x264 ultrafast | superfast | veryfast | medium | **HW / ultrafast** | **HW / veryfast** | **HW / medium** |
|---|---|---|---|---|---|---|---|---|---|---|
| CS:GO 1080p | 80 | 11282 | 11555 | 6234 | 5293 | 4517 | 3589 | **1.81x** | **2.50x** | **3.14x** |
| CS:GO 1080p | 90 | 14539 | 15452 | > 8980 | 8474 | 7313 | 5434 | > 1.6x | **1.99x** | **2.68x** |
| CS:GO 720p | 80 | 5431 | 5502 | 3510 | 2958 | 2469 | < 2506 | **1.55x** | **2.20x** | > 2.2x |
| CS:GO 720p | 90 | 7240 | 7614 | 5663 | 4747 | 4032 | 3014 | **1.28x** | **1.80x** | **2.40x** |
| Hearthstone 1080p | 90 | 2087 | 3503 | 2945 | 2436 | 1632 | < 2492 | **0.71x** | **1.28x** | n/a |
| Hearthstone 1080p | 95 | 3654 | 4600 | 5526 | 5047 | 3295 | < 2492 | **0.66x** | **1.11x** | n/a |
| Hearthstone 720p | 95 | 2087 | 2518 | 3324 | 3051 | 1939 | < 2494 | **0.63x** | **1.08x** | n/a |

So on game motion "hardware needs 1.3-1.8x the bits of x264 ultrafast, and about 2-3x medium".
On static UI it is about as efficient as x264 superfast to veryfast.
The HW const-QP vs x264 CBR comparison slightly favours the hardware, since constant QP is not bound by a VBV.

### Why the hardware hits a floor: it spends more bits at higher QP

Constant-QP sweeps (bitrate in kbit/s, 600 frames):

| QP | 18 | 22 | 26 | 30 | 34 | 38 | 42 |
|---|---|---|---|---|---|---|---|
| CS:GO 1080p | 73927 | 50683 | 32556 | 21263 | 14596 | 10995 | 9810 |
| Hearthstone 1080p | 5498 | 3863 | 2592 | 1950 | **1797** | 2412 | 4485 |
| CS:GO 720p | 35648 | 24364 | 15634 | 10170 | 6881 | 5031 | 4394 |
| Hearthstone 720p | 2977 | 2137 | 1448 | 1064 | **908** | 1170 | 2237 |

Earlier QP 36/44/51 runs on 60 CS:GO 1080p frames gave 10355, 8881 and 9151 kbit/s.

What the sweeps show:
- Past a content-dependent QP (about 34 on Hearthstone, about 44 on CS:GO), the bitrate goes **up** while quality keeps falling.
- ffmpeg's macroblock-type dump of a CS:GO P frame shows most macroblocks coded as intra (I4x4/I16x16), with few P16x16 or skip.
  The ucode's intra/inter decision uses SAD plus fixed per-mode weights. As the QP rises the reference frames get worse, so intra wins more often.
- Tried and dropped, with no effect or broken output:
  - raising the intra weights with QP through the vendor's "adjusted QP" request: bitrate unchanged to 0.1%;
  - forcing other `IE_ME_MB_TYPE` values for P frames: 12 dB PSNR, broken.
- `henc` therefore caps the QP at 40 in CBR mode.
- A static-frame check (the same frame 30 times) gives P frames of 41-1143 bytes, and a 16 px/frame pan gives P frames 3-10 KB against a 65 KB I frame.
  So inter prediction works; the hardware's mode decision is weak on complex motion.

### Pictures (plots and crops are not in the public repo)

- CS:GO 1080p frame 330 crop, 2x nearest-neighbour: source | HW (target 6000, actual 10264 kbit/s) | x264 veryfast 6014 kbit/s.
  At 1.7x the bits, the hardware shows more blocking on the truck and wall than veryfast.
- The same frame at a 2500 target. HW is again 10.3 Mbit/s; x264 veryfast is 2.5 Mbit/s and smeared.
- Hearthstone 1080p frame 200 crops at 2500 and 4500, card text, 2x.
  At 2500 the hardware (2765 kbit/s) is visibly blockier on the card banners than veryfast. At 4500 they are close.
- CS:GO and Hearthstone 720p frame 330 crops at 2500, 3x zoom.
- Grids: full frames, 2x2 (source, HW, x264 veryfast, x264 ultrafast) at the same target.
- RD plots: VMAF vs bitrate for each clip.

### Streaming fitness: speed and CPU (measured)

Setup:
- Input: 120 frames of raw NV12 in the page cache, looped to 600, with no decoding in the loop. CBR 6000, 2 s GOP.
- "max" means unpaced. "paced" means real time (`henc -p`, or `ffmpeg -re`), so its CPU figure is the cost of running live.
- CPU is per cent of one core (the stick has 4), from `/usr/bin/time`.
- Temperatures were 66-74 °C, with no throttling (cooling state 0, 1.2 GHz).

| Clip | Encoder | fps max | CPU (max run) | real time at 30 fps? | CPU when paced to 30 fps |
|---|---|---|---|---|---|
| CS:GO 1080p | **HW** | **29.9** | 40% | **just** (no headroom) | 41% |
| CS:GO 1080p | x264 ultrafast | 22.7 | 361% | no | n/a |
| CS:GO 1080p | x264 superfast | 8.5 | 362% | no | n/a |
| CS:GO 1080p | x264 veryfast | 5.1 | 371% | no | n/a |
| CS:GO 1080p | x264 medium | not run (killed; ~1.5 fps in the quality runs incl. decode) | | no | n/a |
| Hearthstone 1080p | **HW** | **49.7** | 39% | **yes** | 38% |
| Hearthstone 1080p | x264 ultrafast | 28.6 | 348% | no | n/a |
| Hearthstone 1080p | x264 superfast | 15.8 | 368% | no | n/a |
| Hearthstone 1080p | x264 veryfast | 13.1 | 354% | no | n/a |
| CS:GO 720p | **HW** | **64.8** | 40% | **yes** | **20%** |
| CS:GO 720p | x264 ultrafast | 44.8 | 339% | yes | 197% (28.1 fps with `-re`) |
| CS:GO 720p | x264 superfast | 18.0 | 367% | no | n/a |
| CS:GO 720p | x264 veryfast | 10.4 | 371% | no | n/a |
| CS:GO 720p | x264 medium | 3.4 | 378% | no | n/a |
| Hearthstone 720p | **HW** | **108.3** | 40% | **yes** | **20%** |
| Hearthstone 720p | x264 ultrafast | 49.8 | 333% | yes | 174% (28.1 fps with `-re`) |
| Hearthstone 720p | x264 superfast | 30.0 | 353% | no headroom | n/a |
| Hearthstone 720p | x264 veryfast | 24.7 | 345% | no | n/a |
| Hearthstone 720p | x264 medium | 8.5 | 365% | no | n/a |

The paced x264 runs show 28.1 fps because of how `ffmpeg -re` paces a looped input (the unpaced runs do 45-50 fps).
That pacing is not an x264 limit.

Notes:
- On complex 1080p content the hardware itself runs at about 30 fps: 33 ms per frame inside the encode ioctl, from 29.3-31.5 fps
  across the CS:GO runs. So 1080p30 high-motion streaming has no margin. 720p30 has about 2x margin.
- The HW CPU figure is almost all `sys` time from copying 3.1 MB frames into the uncached DMA buffer in the reader thread.
  It is not encoding work. The stick's other three cores stay free for capture, audio and the RTMP client.
- x264 superfast and slower presets are not usable live on this stick at either resolution.

### Rate control and keyframes (from the per-frame logs)

Checks over the 20 s clips at the 2500/4500/6000 targets:
- Keyframe interval: exactly 60 frames (2.00 s) in every HW and x264 run.
- Average bitrate vs target:
  - x264 CBR: 1.00-1.02x.
  - HW on Hearthstone and CS:GO 720p at 6000: 0.46-1.13x. It undershoots on static content because of the QP-18 floor, and that is allowed under CBR.
  - HW on CS:GO 1080p at any target, and CS:GO 720p at 2500: 1.7-4.1x, which is the bitrate floor above.
- Largest 1-second window vs target (bursts): x264 1.38-1.60x.
  HW 1.33-1.73x where it can meet the target, and 2.3x on the Hearthstone animation at 2500.
  An OBS-style 1-second VBV allows short windows above the average, as x264 shows. The hardware is in the same range when it can meet the target at all.

### Sustained run (31 min of video, 34.5 min wall clock)

Setup:
- HW only, the worst case: CS:GO 1080p (120 raw frames looped from the page cache), CBR 6000, GOP 60, paced to 30 fps.
- Output piped live into `ffmpeg -c copy -f flv` (to `/dev/null`). The first 90 MB were also kept as an FLV for checking.
- Sampled every 5 s: CPU, temperature, MemAvailable and CmaFree, plus a per-frame log (not published).
- A first attempt died after 75 s from a harness bug: ffmpeg refused to overwrite `/dev/null` without `-y`. That was not the encoder.

Results:
- **Stability**: 55,800 frames, no encode error or timeout, nothing new in dmesg. ffmpeg's FLV muxer logged no errors.
- **Time per frame inside the encoder**: median 33.68 ms, p99 34.39 ms, max 38.57 ms.
- **Real time: no, on this content.** End to end it averaged **27.0 fps** (27.1 in the first 5 minutes, 26.8 in the last 5).
  The output fell behind real time by 207 s over the run, about 6.7 s per minute.
  - The hardware alone runs at about 29.7 fps on this content (the median above), so it is already at the limit.
    Writing to the pipe adds the rest. CPU is not the bottleneck: the whole stick was only 19.5% busy.
  - A live 1080p30 stream of fast game footage would drop frames, or need the input at 25-27 fps.
  - 720p30 (65 fps unpaced) and 1080p30 of slower content (50 fps unpaced) have headroom.
- **CPU**: henc 48% of one core (mean), ffmpeg FLV mux 15%, whole stick 19.5% of 4 cores (max 26.8%).
- **Temperature**: 59-64 °C, flat over the run. **Memory**: MemAvailable 622-643 MB. CmaFree 28-30 MB (the 20 MB encoder buffer is allocated at open).
  No drift in any of them.
- **Rate control**: the first five frames ramped through QP 28, 30, 33, 36 and 39; the remaining 55,795 frames sat at the QP-40 cap.
  The average was **9275 kbit/s, 1.55x the 6000 target**; 1-second windows ran 7.2-10.8 Mbit/s.
  This is the bitrate floor again: on this content the target cannot be met.
  A stream set to 6000 kbit/s would actually send about 9.3 Mbit/s on this content.
  I did not look up the services' current ingest limits.
  The 20 s 720p and Hearthstone runs above show the rate control tracking where the content allows it.
  I did not run a 30-minute soak on one of those.
- **Keyframes**: one IDR every 60 frames for the whole run (930 IDRs, spacing always 60). In the FLV, ffprobe shows
  keyframes at 0, 2, 4, 6, 8, 10 s... (39 in 77.7 s).
- **FLV/RTMP**: the Annex-B output muxes to FLV with `ffmpeg -f h264 -framerate 30 -i - -c copy -f flv`.
  ffprobe reads `first60.flv` as `flv`, H.264 Baseline 1920x1080, 30 fps, 9275 kbit/s.
  It decodes cleanly except the last 3 frames, which the 90 MB `head -c` cut mid-frame.
  I did not test a real RTMP server (nginx-rtmp is not installed), and I streamed nothing.

## Prior work found online (searched after the port worked, when requested)

- [devkeviny/meson-gxl-codecs](https://github.com/devkeviny/meson-gxl-codecs) (last push 2026-11-13) is the same goal on the
  same kernel (6.12.114-ophub) on an S905W P281 box.
  - It is a V4L2 mem2mem driver usable as ffmpeg `h264_v4l2m2m`. It was ported from
    [ray38080289/meson-sm1-codecs](https://github.com/ray38080289/meson-sm1-codecs) (SM1) and uses the newer
    4.9/5.x vendor encoder (5444 lines).
  - Its ucode is a different one: `gxl_h264_enc.bin`, 24,576 bytes, from CoreELEC `media_modules-aml`.
  - Its README reports intermittent EIO encode timeouts and 4 unexplained box reboots in one day.
    It also reports that the mainline vdec's `DOS_GCLK_EN0 = 0x3ff` write clears the HCODEC clock gates,
    which hangs the encoder while the decoder runs. (Their claims; I did not reproduce them.)
  - If ffmpeg integration is wanted later, that project is the shortest path. My port is independent:
    a smaller driver with the older 3.14 ucode from this stick's own firmware, and no V4L2.
- [YoungSx/onecloud-meson8b-vcodec](https://github.com/YoungSx/onecloud-meson8b-vcodec) is the same idea for Meson8b (S805) on 5.15.
- [ODROID forum "Hardware h264 encoding"](https://forum.odroid.com/viewtopic.php?t=23680) (2016) and
  [OtherCrashOverride/c2_vpcodec](https://github.com/OtherCrashOverride/c2_vpcodec) are userspace for the 3.14 vendor kernel only.
- The ophub issues [#2075](https://github.com/ophub/amlogic-s9xxx-armbian/issues/2075) and
  [#3243](https://github.com/ophub/amlogic-s9xxx-armbian/issues/3243) say mainline has no encoder.

## Known limits

- **Rate control**: frame-level only, in `henc` (one QP per frame through the ucode's CBR table).
  Per-macroblock QP tables are possible but not used.
  - On fast motion there is a **bitrate floor**: about 10 Mbit/s at 1080p and 4.4-5 Mbit/s at 720p on CS:GO.
    Above QP ~34-44 the encoder makes more bits, not fewer, so CBR targets below the floor are overshot.
  - The QP is capped at 18..40 (`-Q` to change).
  - There is no filler, so static content undershoots the target. A CBR stream may do that.
- **Profile**: Baseline, level 4.0, CAVLC, one slice per picture, I and P frames only. There is no VUI.
- **Size**: up to 1920x1088, which is the vendor buffer layout. `henc` wants the width to be a multiple of 16.
  The two-slot fast path needs a multiple of 32. 1080 rows are cropped in the SPS (ffprobe reports 1920x1080).
  The bitstream buffer is 1 MB per frame. The largest frame seen was an I frame of 655,774 bytes
  (CS:GO 1080p, QP 18). A QP below about 16 on detailed 1080p could overflow it (estimate, untested).
  `henc`'s CBR mode keeps QP >= 18.
- **Speed**: about 30 fps on complex 1080p (CS:GO), 50 fps on static 1080p, and 65-108 fps at 720p.
  1080p30 high-motion live streaming has no margin.
- **Formats**: the driver accepts NV12, NV21, I420, YUV444 and RGB (vendor MFDIN). `henc` only feeds NV12.
- **Single instance**: one open at a time (`-EBUSY` otherwise).
- **Stage code**: P frames come back with stage 9 (`IDR_DONE`) instead of 10. The P slices are correct
  (NAL type 1, and they decode). `henc` accepts either.
- **Run-to-run variation**: two encodes of the same input differ from the first P frame on
  (3,105,634 vs 3,105,998 bytes, same PSNR to 0.001 dB). The cause is not known. A guess, not verified: motion search timing or
  uninitialised assist memory.
- **Not tested**: encoding while `meson_vdec` decodes. Per the report above, the vdec rewrites the
  shared `DOS_GCLK_EN0` register, so running both at once could hang the encoder. The HHI clock bits are
  also written behind the clock framework's back.
- **Kernel taint**: loading the module taints the kernel with `O` (out-of-tree). `C` was already set by the staging meson_vdec.

## Kernel updates

Rebuild the module against the new headers: `cd <workdir>/kmod && make`. It uses only stable in-kernel
APIs (meson-canvas, syscon, clk, irq_create_of_mapping, dma, misc) and needs no DT change.

Two build workarounds are specific to ophub's headers package:
- `hosttools/gcc-wrap` exists because the kernel was built with gcc 15.3 and bookworm has gcc 12.
- `hosttools/modpost` exists because the shipped modpost needs glibc 2.38. Rebuild it from the new headers (command in `README.md`).

`kmod/dkms.conf` is written but not installed, and DKMS is not on the stick. It would work with the
same Makefile. The module would stop working if a future dtb renamed the `amlogic,gxl-vdec` node or its `dos` clock.

## Changes left on the stick (2026-11-27)

| Change | Undo |
|---|---|
| `lzop` package (1 package, no dependencies) | `sudo apt-get purge lzop` |
| `/lib/firmware/amvenc/h264_enc_mc_gxl.bin` | `sudo rm -r /lib/firmware/amvenc` |
| `<workdir>` (4.6 MB: source, `amvenc.ko`, `henc`, hosttools, scripts and logs; test media deleted) | `rm -r <workdir>` |
| Module **not loaded** now; no autoload | nothing to undo |

Nothing in `/boot`, the dtb, `/usr/src` or the u-boot env was touched. The test media was deleted.

## Licences

- `encoder.c`/`encoder.h`, `hcodec_regs.h`, `dos_regs.h`: Amlogic, GPL v2 or later (per their file headers).
  My glue and `henc` are GPL-2.0-or-later to match.
- The ucode is an Amlogic binary blob taken out of a vendor kernel image. The image carries no licence
  text for it. linux-firmware's `LICENCE.amlogic_vdec` covers Amlogic's decoder firmware, and I have not checked
  whether it covers this encoder blob. Treat it as not cleared for redistribution. It is not in the
  public repository; `firmware/fetch-and-verify.py` downloads and verifies it.

## Not checked

Things not checked in this phase:
- camera footage (only recorded game footage and synthetic clips);
- concurrent HW decode + HW encode. Later checked, see `DECODE-ENCODE-SOAK.md`, `DECODER.md`, `DECODER-RACE-FIX.md` and `DECODER-STREAMOFF-FIX.md`;
- a real RTMP server: the output was muxed to FLV locally, and nothing was streamed. Later checked: a 60-minute
  stream to an RTMP server, see `STREAM.md`;
- reboot persistence (nothing autoloads);
- bitstream conformance beyond ffmpeg decoding cleanly;
- the newer CoreELEC encoder ucodes. Update: this has now been checked, see `FIRMWARE2.md`.
  They give the same bitrate, quality and speed, and the same ~9-10 Mbit/s floor on 1080p fast motion, so the recommendation stands.
