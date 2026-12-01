# Hardware H.264 encoding on Amlogic S905L / GXL with a mainline kernel

Repository: `s905-hwenc`, by Artur Bondarenko.

Out-of-tree Linux modules and small userspace tools that drive the video
encoder block ("HCODEC") of Amlogic GXL chips on a mainline kernel: H.264 through
its own device or through V4L2 for ffmpeg's `h264_v4l2m2m`, and JPEG/MJPEG. Plus
tools to disassemble, assemble and patch the encoder's AMRISC microcode.

Experimental. It was built and tested on one S905L TV-stick board running
Armbian with Linux 6.12.114. Other GXL boards (S905X, S905W, S905D) use the same
block but have not been tested.

**No Amlogic firmware is included.** You download the stock encoder ucode from a
public source yourself; `firmware/fetch-and-verify.py` does that and checks its
sha256. The firmware patches here are text diffs, applied to that download.

## What works

- NV12 in, H.264 **Baseline (CAVLC)** out, as an Annex-B stream that ffmpeg decodes
  cleanly. Up to 1920x1088.
- Packed RGB in (`henc -f rgb24` or `-f rgba`): the hardware converts it with BT.601,
  limited range. This saves CPU only when the source is RGB already; from NV12 it costs more.
- Multi-slice pictures (`henc -y ROWS`, ROWS macroblock rows per slice).
- ffmpeg `-c:v h264_v4l2m2m` through `v4l2/amvenc_v4l2.ko`, with the same rate control
  and the same quality and speed as `henc` (63 fps at 720p, 28.6 fps at 1080p on fast game footage).
- JPEG stills and MJPEG streams through `jpeg/amvjpeg.ko` and `jpeg/hjpeg`: libjpeg's
  quality and size at about 10x libjpeg-turbo's speed per frame (4.9 ms per 1080p frame
  at `clock_level=6`, 49 ms for libjpeg-turbo on one core).
- Timeouts recover inside the stream and log the firmware's wait point and the
  bitstream buffer use.
- Constant QP, or a frame-level CBR rate control with a 1-second VBV (`henc -b`).
- Optional SPS rewrite on the host (`henc -X`): Constrained Baseline flags, level 4.2
  when needed, and a VUI with frame timing, so `-c copy` into MP4/FLV gets the right
  frame rate. For exact packet timestamps over long runs, give ffmpeg the input option
  `-r 30` (STREAM-TIMESTAMPS.md).
- Soak runs: 1800 frames at 720p and 3600 frames at 1080p with no timeout; a
  31-minute paced 1080p30 run.
- A 60-minute live stream: 720p30 CBR 6 Mbit/s (`henc -p -X -g 60`, piped into ffmpeg
  `-c copy -f flv`) to an RTMP server. All 108,000 frames arrived. After
  start-up it never fell more than 39 ms behind real time, with zero decode errors and no
  encoder timeout. The stream's timestamps ran 10 ppm short (36 ms over the hour) because
  of how ffmpeg 5.1 times a raw H.264 input; input `-r 30` instead of `-framerate 30`
  fixes it, checked in a second 60-minute stream (STREAM-TIMESTAMPS.md). A public
  internet upload (Twitch, YouTube) was not tested.

Measured on the S905L board (Xiph "Twitch" game clips; VMAF v0.6.1 computed off
the device against the decoded source):

| | hardware encoder | x264 on the same board |
|---|---|---|
| CPU | about 0.4 of one core | 2-3.3 of the 4 cores |
| 720p30, fast game footage | 65 fps (up to 108 fps on easier content) | ultrafast about 45 fps on about 2 cores |
| 1080p | about 50 fps on static UI, 27-30 fps on fast game footage (just short of real time) | ultrafast 23-29 fps on all 4 cores, never 30 |
| bitrate for equal VMAF, fast motion | 1.8x ultrafast, 2.5x veryfast, 3.1x medium at 1080p; 1.3-1.6x ultrafast at 720p | |
| 1080p fast-motion bitrate floor | about 10 Mbit/s, whatever QP or target | |
| static UI/text, constant QP, VMAF 90 | 0.7x ultrafast, 0.86x superfast, 1.3x veryfast | |

At 720p30 and 6000 kbit/s the hardware held its target (6151 kbit/s, VMAF 84.5)
with 2x speed headroom. That is the setting we recommend for live streaming from
such a board. Host-side tuning of the CBR table layout and two thresholds
(`henc -T 1` plus two module overrides) lowered the bitrate for equal quality on
fast 1080p motion by about 21%.

## What does not work

- **No CABAC, Main or High profile.** The GXL HCODEC has no working CABAC engine:
  the G12A CABAC ucode writes CABAC headers around CAVLC data and hangs on P frames.
- No B-frames, no interlaced coding, no multiple reference frames.
- One process at a time (`/dev/amvenc_avc` allows one open, the V4L2 node one stream).
- One HCODEC module at a time. `amvenc`, `amvenc_v4l2` and `amvjpeg` share the block and
  its interrupt, so each one refuses to load or open while another is loaded. H.264 and
  JPEG cannot run at the same time. Concurrent H.264 hardware decode and encode was tested
  with the patched decoder in `dec/`; concurrent JPEG encode and hardware decode is untested.
- The modules write the HCODEC clock register directly, behind the clock
  framework. `amvenc` allocates a 28 MiB CMA buffer per open (20 MiB vendor layout
  plus an 8 MiB bitstream buffer, `bs_kib`).
- The ucode cannot drain a full bitstream buffer, so the module refuses, before the
  hardware starts, any frame whose QP is below the floor for its size and buffer.
  With the default 8 MiB buffer every QP 0-51 is allowed up to 1920x1088 (worst case
  measured on full-range noise: 6.66 MB at 1080p, QP 0).

## Get the firmware

```
python3 firmware/fetch-and-verify.py            # h264_enc_mc_gxl.bin, the one the module loads
python3 firmware/fetch-and-verify.py --list     # every known public variant, URL and sha256
python3 firmware/fetch-and-verify.py --all      # fetch and check all of them
```

The GXL file comes from khadas/linux commit `1bd6972c` (`h264_enc_gxl.h`, a C
array) and must have sha256
`9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684`. The script
refuses anything else. Python 3 standard library only.

## Build (on the board)

You need the kernel headers for the running kernel, gcc, make and Python 3.

```
# first, only on the tested board setup (kernel built with a newer gcc and glibc, see below):
(cd /lib/modules/$(uname -r)/build/scripts/mod && \
  gcc -O2 -I. -I../include -o "$OLDPWD/hosttools/modpost" modpost.c file2alias.c sumversion.c symsearch.c)
make -C kmod                                     # builds kmod/amvenc.ko
make -C v4l2                                     # builds v4l2/amvenc_v4l2.ko (optional)
make -C jpeg && make -C jpeg hjpeg               # builds jpeg/amvjpeg.ko and jpeg/hjpeg (optional)
gcc -O2 -Wall -pthread -o tool/henc tool/henc.c tool/sps.c -lm
```

The first command rebuilds the headers package's own `modpost` as
`hosttools/modpost` with the board's gcc; it runs in a subshell, so you stay at
the top of the repository. It is needed only because the kernel we used was
built with gcc 15 and glibc 2.38 while the board's Debian had gcc 12 and glibc
2.36, so the shipped `modpost` does not run. Once `hosttools/modpost` exists,
the `kmod`, `v4l2` and `jpeg` Makefiles build with it and with
`hosttools/gcc-wrap`. Without it they use the kernel's own compiler settings
and `modpost`, which is what a system whose compiler matches the kernel needs.

The module finds the DOS registers, clocks and power domain through the mainline
`amlogic,gxl-vdec` device-tree node; the device tree is not changed.

## Load, encode, unload

```
sudo install -D -m644 firmware/h264_enc_mc_gxl.bin /lib/firmware/amvenc/h264_enc_mc_gxl.bin
sudo insmod kmod/amvenc.ko          # dmesg: "amvenc: ready, /dev/amvenc_avc, ..."
ffmpeg -f lavfi -i testsrc2=size=1280x720:rate=30 -frames:v 150 -pix_fmt nv12 -f rawvideo in.nv12
sudo tool/henc -W 1280 -H 720 -i in.nv12 -o out.h264 -q 28 -g 30           # constant QP
sudo tool/henc -W 1280 -H 720 -i in.nv12 -o out.h264 -b 4500 -r 30 -g 60 -X # CBR 4.5 Mbit/s
ffmpeg -i src -f rawvideo -pix_fmt nv12 - \
  | sudo tool/henc -W 1280 -H 720 -i - -o - -b 6000 -r 30 -g 60 -p -X \
  | ffmpeg -f h264 -r 30 -i - -c copy -f flv out.flv                        # live-style pipe
sudo rmmod amvenc
```

`henc` options: `-W`/`-H` size (width a multiple of 16, of 32 for the fast
two-slot path), `-q` QP, `-b` CBR kbit/s, `-r` fps, `-Q qmin:qmax`, `-g` IDR
interval, `-n` frames, `-i -`/`-o -` for stdin/stdout, `-p` real-time pacing,
`-L n` loop the input, `-l file.csv` per-frame stats, `-S list`/`-X` SPS rewrite,
`-y rows` macroblock rows per slice, `-f nv12|rgb24|rgba` input format.

Module parameters: `fw_name` (ucode file under `/lib/firmware`, default
`amvenc/h264_enc_mc_gxl.bin`), `fw_iface` (0: 3.14 host interface, 1: the 4.9
media_modules interface used by newer ucodes), `bs_kib` (bitstream buffer,
256..16384 KiB, default 8192; a smaller buffer raises the QP floor), and
`ovr_reg`/`ovr_val`/`ovr_mask` (up to 16 register overrides written just before
each frame starts; see the comment in `kmod/amvenc.c`).

## ffmpeg through V4L2

`v4l2/amvenc_v4l2.ko` compiles `kmod/amvenc.c` in and replaces its device with a
V4L2 mem2mem encoder node. Load it instead of `amvenc.ko`, never next to it:

```
sudo insmod v4l2/amvenc_v4l2.ko
ffmpeg -f rawvideo -pix_fmt nv12 -s 1280x720 -r 30 -i in.nv12 \
     -c:v h264_v4l2m2m -b:v 4500k -g 60 -qmax 40 -f h264 out.h264
ffmpeg -i in.mkv -vf format=nv12 -c:v h264_v4l2m2m -b:v 4500k -g 60 -qmax 40 out.mp4
sudo rmmod amvenc_v4l2
```

**The user who runs ffmpeg must be in group `video`** (the node is `root:video 0660`). Add the user once
with `sudo usermod -aG video "$USER"`, then log in again: a group change only reaches new logins, and a
running tmux server keeps the old groups. Without it ffmpeg fails with "Could not find a valid device".
It takes NV12 only. `henc` and `hjpeg` still need root for `/dev/amvenc_avc` and `/dev/jpegenc`.

## JPEG and MJPEG

The same block encodes baseline JPEG with a different Amlogic ucode, which has no
redistribution licence either. `jpeg/fetch-firmware.py` downloads it from a pinned
public URL and checks its sha256 (`4cbb8a9c…`); `fetch-and-verify.py ce_jpeg` gets the same file.

```
python3 jpeg/fetch-firmware.py
sudo install -D -m644 jpeg/firmware/gxl_jpeg_enc.bin /lib/firmware/amvjpeg/gxl_jpeg_enc.bin
sudo insmod jpeg/amvjpeg.ko clock_level=6
sudo jpeg/hjpeg -W 1920 -H 1080 -q 85 -i in.nv12 -o 'f%04d.jpg'            # one JPEG per frame
ffmpeg -i clip.mkv -pix_fmt nv12 -f rawvideo - | sudo jpeg/hjpeg -W 1280 -H 720 -q 85 -i - -o out.mjpeg
sudo rmmod amvjpeg
```

`hjpeg` takes `-f nv12|nv21|yuv420p|yuyv422|yuv444p|rgb24`, `-s 420|422` and `-q 1..100`
(the same scaling as libjpeg). The MJPEG output is plain JPEGs back to back (`ffmpeg -f mjpeg`).

## Patch the firmware

The ucode is plain AMRISC code; the module loads a patched file as it is. `re/tools/dis1.py --asm`
turns a blob into editable assembler source and `re/tools/asm.py` assembles it
back; the round trip is byte-identical for all six known GX-family encoder
blobs (`python3 re/tools/test_asm.py` after `fetch-and-verify.py --all`).

A patch in `re/patches/` is a unified diff of that source with a header that pins
the stock blob's sha256, the source's sha256 and the result's sha256.
`re/tools/fwpatch.py apply` checks all three, applies hunks by exact context with
no fuzz, and assembles with warnings treated as errors:

```
python3 firmware/fetch-and-verify.py
python3 re/tools/fwpatch.py apply firmware/h264_enc_mc_gxl.bin re/patches/gxl-level42.patch -o gxl-level42.bin
sudo cp gxl-level42.bin /lib/firmware/amvenc/
sudo rmmod amvenc; sudo insmod kmod/amvenc.ko fw_name=amvenc/gxl-level42.bin
# back to stock: sudo rmmod amvenc; sudo insmod kmod/amvenc.ko
```

Load a patched file under its own name and keep the stock file as the default,
so a module reload always gets you back. The patches:

| patch | change | on the S905L board |
|---|---|---|
| `gxl-level42.patch` | SPS `level_idc` 40 -> 42 | runs; the stream differs from stock in exactly that SPS byte |
| `gxl-mesub-refmv4.patch` | `ME_SUB_REF_MV_CTL[27:24]` 2 -> 4 | runs; no rate-distortion change beyond run-to-run noise |
| `gxl-mesub-host.patch` | the ucode stops writing the seven `ME_SUB_*` registers, so the host owns them | runs; with the stock values it matches stock |
| `gxl-heartbeat.patch` | per-macroblock counters in two scratch registers, to locate a hang | runs; 8160 counts per 1080p frame, no measurable cost |
| `gxl-nop-sadctl0-w2482.patch` | one register write at word 2482 becomes a nop | **not run** |
| `gxl-throttle-ionly.patch` | keeps the stock QDCT/VLC throttle on IDR pictures, none on P pictures | runs; +4-19% encoder speed on static content, about +0.5% on fast motion; IDR output identical to stock; no timeout in any test, a 30-minute soak included. The recommended opt-in |
| `gxl-throttle-lead2.patch` | QDCT may run 2 macroblocks ahead of VLC instead of 1 | runs; as fast as `ionly`, but IDR pictures change slightly |
| `gxl-throttle-fast1.patch` | the throttle hand-over moves into the interrupt handler | runs; no speed gain |
| `gxl-throttle-lead4.patch`, `gxl-throttle-none.patch` | lead 4, or no throttle | **hang** on large 1080p IDR pictures, like the CoreELEC ucode. Kept to show the limit |

The throttle patches come from `re/tools/mkthrottle.py`; the stock file stays the
default. To try `ionly`:

```
python3 re/tools/fwpatch.py apply firmware/h264_enc_mc_gxl.bin re/patches/gxl-throttle-ionly.patch -o h264_enc_mc_gxl_ionly.bin
sudo install -m 644 h264_enc_mc_gxl_ionly.bin /lib/firmware/amvenc/
sudo insmod kmod/amvenc.ko fw_name=amvenc/h264_enc_mc_gxl_ionly.bin
```

`fwpatch.py make` writes a new patch from an edited source file.

## Layout

| path | what | licence |
|---|---|---|
| `kmod/` | the module: mainline glue (`amvenc.c`) around Amlogic's 3.14 encoder logic (`vendor_encoder.inc`); `amvenc_limits.h` (buffer layouts, QP floor) | GPL-2.0-or-later |
| `tool/` | `henc`, the SPS rewriter (`sps.c`, `spsfix.c`), `fwpack.py` (list/extract Amlogic PACK firmware files), `mbstat.py`, `test_limits.*` | GPL-2.0-or-later |
| `v4l2/` | the V4L2 mem2mem module (`amvenc_v4l2.c`, which makes the built module GPL-2.0-only) and its rate control (`rc.h`, host test `test_rc.c`) | GPL-2.0-only; `rc.h`, `test_rc.c` GPL-2.0-or-later |
| `jpeg/` | the JPEG module (Amlogic 4.9 `jpegenc` logic in `vendor_jpegenc.*`), `hjpeg`, the libjpeg-turbo reference `tjref`, firmware fetcher, host header test | GPL-2.0-or-later |
| `harden/` | `kcheck.c` (module refusal test on the board), `rgbfit.py` (RGB matrix fit), `slices.py` (slice checker), `worst.py` (worst-frame table) | GPL-2.0-or-later |
| `hosttools/` | the gcc wrapper described above | GPL-2.0-or-later |
| `re/tools/` | AMRISC disassembler, assembler, patch tool, blob fetcher, analysis helpers | 0BSD |
| `re/ext/amlogic-video-codec-re/` | Forest Crossman's AMRISC notes and disassembler, which `dis1.py` builds on | code 0BSD; notes and README CC-BY-SA-4.0 |
| `re/patches/` | firmware source patches | our lines GPL-2.0-or-later; see `LICENSE` |
| `re/hcodec_regmap.txt` | HCODEC register names, from the GPL kernel headers | GPL-2.0-or-later |
| `firmware/` | `fetch-and-verify.py` only; downloaded blobs stay out of git | 0BSD |
| `data/charts/` | the website's chart data (numeric tables with exactly the plotted values) and `charts.py`, which draws the charts from them; see its `README.md` | GPL-2.0-or-later |
| `dec/` | the mainline `meson_vdec` staging decoder from the board kernel's tree, with fixes for running it next to the encoder (shared DOS register lock, spurious-IRQ and STREAMOFF teardown fixes); provenance and build in `dec/README.md` | GPL-2.0-or-later (upstream notices); `Makefile`, `Kconfig`, `build.sh` GPL-2.0-only |
| `patches/` | `decoder-stability.patch` (the `dec/` changes against the upstream files) and `encoder-shared-registers.patch` (the matching `kmod/` and `v4l2/` changes, against those files as they were before the shared-register work). The published files already contain both; each patch's header says how to rebuild its base (`git apply -R`) | as the files they patch |

## Related work

- [devkeviny/meson-gxl-codecs](https://github.com/devkeviny/meson-gxl-codecs): a
  V4L2 encoder for the same block using the newer CoreELEC ucode; it reports
  encode timeouts.
- [YoungSx/onecloud-meson8b-vcodec](https://github.com/YoungSx/onecloud-meson8b-vcodec):
  H.264 and JPEG encoding on the older Meson8b HCODEC as V4L2 modules.
- [cyrozap/amlogic-video-codec-re](https://github.com/cyrozap/amlogic-video-codec-re):
  AMRISC instruction set notes.
- [khadas/linux, branch Nougat](https://github.com/khadas/linux/tree/Nougat/drivers/amlogic/amports):
  the vendor 3.14 driver this module is ported from.

## Licence

See `LICENSE`. The licences cover our code only. **They grant nothing for Amlogic
firmware**, its disassembly, or binaries built from it. This is not legal advice.

Documentation has the licence of the code it sits with; this README and the top-level
notes are GPL-2.0-or-later. Forest Crossman's notes in `re/ext/` are CC-BY-SA-4.0.
