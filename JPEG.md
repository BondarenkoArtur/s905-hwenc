# The GXL HCODEC as a hardware JPEG / MJPEG encoder (2026-11-27)

Claims are marked **CONFIRMED** (shown by a file and line, a run on the stick, a decoded file or a register value) or
**INFERRED** (my reading of that evidence, not proven on this chip). All stick numbers are from the S905L stick on
2026-11-27 (stick logs, not published).

## Short answer

- **It works. CONFIRMED.** `jpeg/amvjpeg.ko` (an out-of-tree module, separate from `amvenc.ko`) drives the HCODEC in
  JPEG mode with Amlogic's `gxl_jpeg_enc.bin` ucode. `jpeg/hjpeg` turns raw frames into JPEG files or an MJPEG stream
  (JPEGs back to back). Every file decoded with ffmpeg: 288 stills, 7 input-format tests, 2 x 300-frame MJPEG streams
  (0 ffmpeg errors, 300 frames each), plus a 6000-frame 1080p run with byte-repeatable output.
- **Quality and size are the same as libjpeg-turbo. CONFIRMED.** The module writes the same Annex K quant and Huffman
  tables as libjpeg at the same quality. The hardware files are 0.0-0.5% smaller and within 0.05 dB PSNR of
  libjpeg-turbo's at q10-q95. At q100 they are 3-5% smaller and 0.3 dB lower (the DCT path rounds differently,
  INFERRED).
- **Speed: about 10x libjpeg-turbo per frame, at under 60% of one core in total. CONFIRMED.** At 1080p the encoder
  takes 4.9 ms per frame at the 667 MHz clock (12.9 ms at the vendor's default 250 MHz). libjpeg-turbo takes 49 ms
  on one A53 core (20 fps). End to end, `hjpeg` sustains 81 fps at 1080p into a pipe at 59% of one core. The CPU
  copies, not the encoder, set that rate.
- **Stable in what was tested. CONFIRMED.** 79 forced timeouts (40 in the final build) all recovered in the same
  open, and 20/20 reopen rounds decoded. The block refuses to load or open next to `amvenc` (3/3 cases). After all the
  JPEG use, stock `amvenc.ko` with the stock ucode encoded 30 H.264 frames that decode cleanly.
- **Use**: fast stills or a local MJPEG preview. Twitch and YouTube take no MJPEG, and the JPEG mode and H.264 cannot run
  at the same time (one HCODEC). INFERRED.

## Prior work (searched before the port)

- [YoungSx/onecloud-meson8b-vcodec](https://github.com/YoungSx/onecloud-meson8b-vcodec) @`b5a700e8` runs H.264 and
  JPEG encoding on the older Meson8b (S805) HCODEC as V4L2 mem2mem modules on a 5.15 kernel. Its `venc/jpeg.c` is a
  port of Hardkernel's 3.10 `jpegenc.c` and writes the JPEG header into the bitstream buffer itself, with
  `HENC_SCRATCH_1` = header size. Its microcode comes from Hardkernel's S805 GPL tree, not from a GXL pack. CONFIRMED
  (files read at that commit). Nothing GXL-specific; I used it only to confirm that `HENC_SCRATCH_1` seeds
  `VLC_TOTAL_BYTES`, which the GXL ucode listing also shows (below).
- devkeviny/meson-gxl-codecs (already known, REPORT.md) has no JPEG encoder. The `CONFIG_AM_JPEG_ENCODER`
  lines in its `venc-h264/encoder.c` are vendor leftovers. CONFIRMED.
- No mainline or out-of-tree GXL JPEG encoder port was found (GitHub and web searches for `jpegenc`,
  `gxl_jpeg_enc`, "Amlogic HCODEC JPEG"). Khadas documents a vendor-kernel `jpeg_enc_test` only (VIM3/VIM4 on 5.4/5.15
  vendor kernels).

## Firmware: provenance and licence

| | |
|---|---|
| file | `gxl_jpeg_enc.bin`, 16384 bytes, sha256 `4cbb8a9c25038d5d968f2e79de544a469aec820b470d91f0d3cd24d1e210223f`, zlib crc32 `709db1e1` |
| inside | the Amlogic PACK `firmware/video_ucode.bin` (1,871,104 bytes, sha256 `44c660960ba330ccd7f077f92fdc1b7e4f785c97e6eacaa3651e08911e24756b`, git blob `4fd3dc09`) |
| tree | [CoreELEC/media_modules-aml @60561618](https://github.com/CoreELEC/media_modules-aml/tree/60561618f2bf154c1438d3c790b625ff01f215c3) (branch `amlogic-4.9.269`) |
| entry head | name `gxl_jpeg_enc.bin`, cpu `gxl`, format `jpeg_enc`, version `v0.3.20.Ia2ce17b.f942075`, built Sat Nov 13 2021 |

- CONFIRMED: downloaded live on 2026-11-27 by `jpeg/fetch-firmware.py`; both hashes matched. The copy used in the
  PROFILES study is the same blob. The stick module reported `fw_crc 709db1e1`
  and `fw_size 16384` after loading it.
- **Licence: none found.** CONFIRMED for the facts: the GitHub API reports no licence for `CoreELEC/media_modules-aml`,
  the tree at that commit has no LICENSE file (top level: `.gitignore`, `Makefile`, `Media.mk`, `drivers`, `firmware`),
  and the pack carries no licence text. linux-firmware's `LICENSES/LICENSE.amlogic_vdec` (commit `66a9a755`) grants
  redistribution of the "aforementioned firmware files", and `WHENCE` lists only `meson/vdec/*` decoder files under
  it. No encoder ucode is listed. INFERRED: that licence does not cover this blob.
- So the blob is **not in the public repository**. `jpeg/fetch-firmware.py` downloads the pack from the pinned public URL, checks the
  pack's sha256, extracts the entry with `tool/fwpack.py`, checks the entry's sha256, and writes
  `jpeg/firmware/gxl_jpeg_enc.bin` (gitignored by `jpeg/.gitignore:2`). With `--install` it writes
  `/lib/firmware/amvjpeg/gxl_jpeg_enc.bin` instead. That is its own directory: the H.264 ucode in `/lib/firmware/amvenc/`
  is never touched.
- Code licences: the vendor driver logic is Amlogic's `jpegenc.c`/`jpegenc.h`, GPL-2.0-or-later per their file headers.
  My glue, `hjpeg`, `tjref` and the scripts are GPL-2.0-or-later to match. `kmod/hcodec_regs.h` and `kmod/dos_regs.h` are
  used read-only through the include path.

## What the ucode does (from its listing)

A listing of the extracted blob made with `re/tools/dis1.py` (280 lines, word indices). The listing facts are CONFIRMED; the reading is
INFERRED, except where the stick register dumps (Stability) confirm it.

- Boot (@0-14): clear LMEM, `call 42`: `VLC_TOTAL_BYTES = HENC_SCRATCH_1` (@42-43), `HENC_SCRATCH_0 = 0`, then
  `HENC_SCRATCH_0 = 1` and a software interrupt to itself (@12-13), then the idle loop `@14: jmp 14`. All work runs in
  interrupt handlers. CONFIRMED on the stick: every timeout dump shows the PC at 14/15.
- Start (@53-139): reads `VLC_PIC_SIZE` and `VLC_PIC_POSITION[1:0]` (picture format) and computes the MCU grid:
  4:2:0 = 16x16 MCUs, 4:2:2 = 16x8, else 8x8. Sets `VLC_JPEG_CTRL[1:0]`, `QDCT_JPEG_SOF_RESUME = 1`,
  `VLC_ENC_PEND_CMD = 6` and `HENC_SCRATCH_0 = 3` (MCU). CONFIRMED: the dumps show `VLC_JPEG_CTRL=0x31310701` (bit 0
  set by the ucode over the host's `0x31310700`) and status 3.
- Per MCU (@145-171, vector "VLC MB done"): three nested counters (blocks, columns, rows); each step re-arms with
  `VLC_ENC_PEND_CMD = 6` (@216).
- End (@172-213): pad to a byte with 1-bits, push `FFD9` (EOI, @178-180), wait for the VB pre-buffer and flush
  (@189-209), `HENC_SCRATCH_0 = 4` (DONE), raise `ASSIST_MBOX2` (the host IRQ), and halt (@214). CONFIRMED: every
  output ends in `FF D9` (hjpeg checks it).
- VB full (@219-224): spins until `VLC_VB_CONTROL[12:11]` is 0. There is no drain path. CONFIRMED on the stick: a full
  buffer stalls the picture until the host resets the block. The PC was in the idle loop then, not in this ISR, as the hardening work (HARDEN.md)
  saw for H.264.
- The ucode never reads the header. The host writes SOI .. SOS (vendor `prepare_jpeg_header()`); the ucode writes the
  entropy-coded scan and EOI.

## Bring-up (file:line at the final commit)

| Where | What |
|---|---|
| `jpeg/mkvendor.py` | regenerates `vendor_jpegenc.inc`/`.h` from the 4.9 `jpegenc.c`/`.h` (git blobs `cd22e95c`/`61062fbe`, checked). It copies 6 fixed line ranges (tables, zigzag, reciprocal, header, encoder init, output buffer, MFDIN, input format, start/stop, power) and applies 5 edits, each of which must match exactly once |
| `jpeg/amvjpeg.c:152-215` | compat layer, copied from `kmod/amvenc.c`: DOS/HHI `ioremap`, AO through the vdec node's syscon, the vdec node's `dos` clock as the DOS gate, mainline meson-canvas for `canvas_config()` |
| `jpeg/amvjpeg.c:224-257` | `hcodec_busy()`: refuses while a module in `excl_mods` (`:65`, default `amvenc,amvenc_v4l2,meson_venc`) is loaded (`/sys/module/<name>` via `kern_path`), or while `AO_RTI_GEN_PWR_SLEEP0[1:0]` shows the HCODEC powered (`:250`). Checked at insmod, open and CONFIG_INIT |
| `jpeg/amvjpeg.c:260-303` | `jpeg_loadmc()`: `request_firmware("amvjpeg/gxl_jpeg_enc.bin")` (`:57`). It refuses a PACK or a 512-byte-headed entry, then runs the vendor IMEM DMA of 16 KiB |
| `jpeg/amvjpeg.c:305-356` | ISR (mailbox 2 clear, status from `HENC_SCRATCH_0`), `jpeg_hw_stop()`/`jpeg_hw_start()` = vendor `jpegenc_init()`: power on, `ASSIST_MMC_CTRL1=0x32`, ucode load, shared IRQ on GIC SPI 45 (`:899`, the same mapping amvenc creates) |
| `jpeg/amvjpeg.c:352-474` | timeout dump after the stick-proven hardening build: 8 PC samples, 27 registers, scan-buffer fill, the "buffer FULL" cause line, a wait-point name from the JPEG listing. Then `jpeg_quiesce()`: `MPSR=0`, up to 10 ms for LMEM DMA and DRAM writes |
| `jpeg/amvjpeg.c:476-550` | `jpeg_encode()` = vendor `jpegenc_start_cmd()` plus: `HENC_SCRATCH_1 = 0` (`:503`), a synchronous wait with `timeout_ms`, and a **bounded reset** on timeout (dump, quiesce, power cycle, ucode reload, one try, then `-EIO` and a reopen). Also the `test_vb_limit` cap with a 64 KiB guard check (`overrun`) and cache maintenance for the cached scan buffer (`:545`) |
| `jpeg/amvjpeg.c:553-619` | user-boundary checks: only `LOCAL_BUFF` input (`:592`); canvas and physical-address input would let a caller point the DMA anywhere. Sizes 16..max, input bytes inside the input area, output 4:2:0 or 4:2:2, quality 1..100, quant table 0..2 (`:615`) |
| `jpeg/amvjpeg.c:621-694` | per-open buffers: input (3 B/px) and header page in one coherent buffer. The scan buffer is 4 B/px (`:643`, 8.4 MB at 1920x1088). By default it is a separate cached `dma_alloc_noncoherent()` buffer (`:648`, `bs_cached=1`); with `bs_cached=0` it sits uncached in the coherent buffer |
| `jpeg/amvjpeg.c:764-792` | two mmaps: offset 0 = input and header (uncached), offset `bs_off` = scan buffer (cached, read-only, `remap_pfn_range` `:775`) |
| `jpeg/amvjpeg.c:794-952` | init: the same DT lookups as amvenc, 3 consecutive canvases (got 4..6), misc device `/dev/jpegenc` (`:920`) |
| `jpeg/amvjpeg.h` | the userspace ABI: the vendor's ioctl numbers ('J' 0x00-0x04, 0xf0) and NEW_CMD word layout |

Port changes against the vendor code, all CONFIRMED by reading the source (the effects are noted):
- **I420 bug fixed** (`mkvendor.py` edit 4): the vendor configured the U-plane canvas at `+2` and then overwrote it with
  V at `+2`, so canvas `+1` was never set (`jpegenc.c:2611,2616`). After the fix, `yuv420p` input gives a file
  byte-identical to `nv12` input (196012 B, same PSNR). CONFIRMED.
- **Quant table id 3 refused**: the vendor accepted ids < 4 (`jpegenc.c:3020`) but uses `jpeg_quant[id*2+1]`
  (`:2057`) from a 7-row table, so id 3 reads `jpeg_quant[7]`, past the end.
- **4:4:4 output refused**: the vendor sets MFDIN to 4:2:0 (`oformat 0`) for anything but 4:2:2 (`:2529`) while the
  header says 4:4:4 (`:1743`). INFERRED: that mix is broken; it was not tried.
- **`HENC_SCRATCH_1 = 0` before each start**: the ucode copies it into `VLC_TOTAL_BYTES` (@42-43) and the vendor never
  set it. The dumps show it 0 and the sizes exact.
- **Header outside the scan buffer, as the 4.9 vendor driver does** (not the M8 in-buffer layout). `GET_OUTPUT_SIZE`
  returns {header bytes, scan bytes}; userspace writes both. The header is 592 bytes for every size (a multiple of 8,
  vendor 0xff fill).
- Vendor oddities left alone: `jpegenc_start()` ends `WRITE_HREG(MFDIN_REG7_SCMD - 8, 1 << 28),` with a comma, so the
  `MPSR=1` write belongs to the `if` (harmless on GXL, where the `if` is true). Component ids are 0,1,2, not JFIF's 1,2,3,
  and there is no APP0; ffmpeg and djpeg accept that. CONFIRMED.

Mac-side check before any stick run (`jpeg/test/check_header.py` with `jpeg/test/host_vendor.c`, which compiles the same
`vendor_jpegenc.inc` against a fake register file). For 4 sizes x 5 qualities: the DQT and DHT equal libjpeg's
(`cjpeg -quality Q -baseline`). Our header in front of libjpeg's scan data decodes (djpeg) to the same pixels as
libjpeg's own file. The quant-LUT and Huffman-LUT register words equal an independent rebuild (canonical codes;
`reciprocal()` = round half up of 65535/q). ALL OK. CONFIRMED.

## Tool usage

Build on the stick (same host-tool workarounds as `kmod/`):

```
cd jpeg && make HT=<workdir>/hwenc/hosttools && make hjpeg
python3 fetch-firmware.py && sudo install -D -m644 firmware/gxl_jpeg_enc.bin /lib/firmware/amvjpeg/gxl_jpeg_enc.bin
#   (or: sudo python3 fetch-firmware.py --install, if the stick has the network)
sudo insmod amvjpeg.ko clock_level=6        # dmesg: "amvjpeg: ready, /dev/jpegenc, irq 50 (SPI 45), canvases 4..6"
sudo ./hjpeg -W 1920 -H 1080 -q 85 -i in.nv12 -o 'f%04d.jpg'            # one JPEG per frame
ffmpeg -i clip.mkv -pix_fmt nv12 -f rawvideo - | sudo ./hjpeg -W 1280 -H 720 -q 85 -i - -o out.mjpeg
ffmpeg -f mjpeg -i out.mjpeg ...            # the stream is plain JPEGs back to back
sudo rmmod amvjpeg
```

`hjpeg` options: `-f nv12|nv21|yuv420p|yuyv422|yuv444p|rgb24` (ffmpeg pix_fmt names, tightly packed),
`-s 420|422`, `-q 1..100` (IJG scaling, as libjpeg), `-t 0|1|2` (0: vendor "Canon" tables, which is the vendor default;
1: Annex K, the libjpeg tables, default here; 2: Annex K with a long-ZRL test tweak), `-n N`, `-L N` (loop a file),
`-N` (encode only), `-l file.csv` (per frame: bytes, ioctl and copy time), `-k` (keep going after a timeout), and
`-V bytes:frames` (test: cap the scan buffer for the first frames). It pads the bottom rows and right columns to the
16-pixel MCU edge by repeating the edge, as libjpeg does.

Module parameters: `clock_level` (0..6, vendor table: 1 = 250 MHz default, 3 = 333, 5 = 500, 6 = 667), `timeout_ms`
(1000), `reset_ms` (30), `max_w`/`max_h` (1920x1088), `bs_cached` (1), `excl_mods`, `ignore_power`, `test_vb_limit`.
Read-only counters: `frames`, `timeouts`, `resets`, `last_us`, `fw_crc`, `fw_size`, `overrun`.

`jpeg/tjref` is the software reference: same input and output, libjpeg-turbo's TurboJPEG API, YUV planes in
directly, accurate integer DCT (`-F` for the fast DCT), one thread. The stick has only `libjpeg.so.62`, so
`libturbojpeg0` 2.1.5 (the same libjpeg-turbo version) was unpacked into the work folder, not installed.

## Results

Test material: the Xiph CS:GO and Hearthstone mezzanines from REPORT.md (cut by a helper script, not published): 4 stills per
resolution (each clip at 5 s and 15 s), 30 consecutive CS:GO frames for speed, and the CS:GO 720p clip for the stream.

### Quality and size (metrics computed on the Mac)

PSNR and SSIM are computed on the decoded planes against the NV12 source planes as given to both encoders (no range
conversion). libjpeg-turbo files were made on the Mac. The stick's libjpeg-turbo 2.1.5 produced byte-identical files
for all 16 checked (q50 and q90, both sizes, 4 frames). CONFIRMED.

| 1080p, Annex K tables | q50 | q75 | q85 | q90 | q95 | q100 |
|---|---|---|---|---|---|---|
| hardware bytes (bpp) | 170,922 (0.66) | 254,774 (0.98) | 341,316 (1.32) | 429,710 (1.66) | 624,095 (2.41) | 1,162,916 (4.49) |
| libjpeg-turbo bytes | 171,058 | 255,228 | 342,674 | 431,442 | 626,538 | 1,223,880 |
| hardware PSNR-Y / SSIM-Y | 36.85 / 0.9580 | 39.57 / 0.9753 | 41.84 / 0.9837 | 43.79 / 0.9886 | 47.36 / 0.9940 | 58.84 / 0.9993 |
| libjpeg-turbo PSNR-Y / SSIM-Y | 36.85 / 0.9581 | 39.57 / 0.9753 | 41.84 / 0.9837 | 43.80 / 0.9886 | 47.38 / 0.9940 | 59.15 / 0.9994 |
| hardware minus libjpeg at the hardware's size (PSNR) | +0.00 dB | +0.01 | +0.03 | +0.03 | +0.03 | +0.59 |

- At matched size the hardware is within +0.00..+0.05 dB at q10-q95 for both 1080p and 720p (the 720p table
  is not reproduced here). At q100 it is +0.54..+0.59 dB, because libjpeg's q100 file is 3-5% bigger. CONFIRMED.
- The vendor's default "Canon" tables (`-t 0`) are 3-7% smaller than libjpeg's Annex K files for the same PSNR (q50-q90; size ratio 0.93-0.97), so their
  quality numbers do not map to libjpeg's. CONFIRMED.
- INFERRED: the hardware DCT and quantiser match libjpeg's integer DCT closely enough that the files differ by under 0.5%.
  The quality curve gives no reason to prefer either encoder.

### Speed and CPU (300 frames, input from the page cache, q85)

| 1080p | per-frame encode | encode-only fps | end to end into a pipe | CPU (of one core) |
|---|---|---|---|---|
| hardware, clock 1 (250 MHz, vendor default) | 12.87 ms | 77.7 | 32.1 fps | 58% |
| hardware, clock 3 (333 MHz) | 9.64 ms | 103.8 | 41.2 fps | 60% |
| hardware, clock 5 (500 MHz) | 6.49 ms | 154.1 | 47.4 fps | 69% |
| hardware, clock 6 (667 MHz), uncached scan buffer | 4.91 ms | 203.9 | 52.4 fps | 74% |
| **hardware, clock 6, cached scan buffer** (final default, 6000-frame run) | 4.95 ms | 202.1 | **81.3 fps** | **59%** |
| libjpeg-turbo, accurate DCT | 49.16 ms (+2.9 ms NV12 split) | 20.3 | 17.7 fps | 99% |
| libjpeg-turbo, fast DCT | 45.62 ms | 21.9 | 18.9 fps | 99% |

| 720p | per-frame encode | encode-only fps | end to end | CPU |
|---|---|---|---|---|
| hardware, clock 1 | 5.83 ms | 171.4 | 67.5 fps | 60% |
| hardware, clock 6, uncached scan buffer | 2.27 ms | 440.0 | 109.8 fps | 75% |
| hardware, clock 6, cached (q85, md5sum reader) | 2.38 ms | 419.8 | 133.3 fps | 54% |
| libjpeg-turbo, accurate DCT | 23.14 ms | 43.2 | 37.7 fps | 99% |

- **The encode time depends only on the pixel count and the clock, not on the quality.** At clock 5 it is 6.50 ms for
  q50, q85 and q95 at 1080p (44 KB to 578 KB per frame). That is about 1.5 clocks per pixel at 1080p. CONFIRMED.
- **End to end, the CPU copies set the rate.** At clock 6, 1080p: the copy into the uncached input buffer is 3.2 ms,
  the encode 4.9 ms, and reading the 3 MB frame about 3 ms (88 fps when the output is not read).
  Reading the output back from uncached memory cost another ~8 ms per 310 KB frame. It was so slow that output size
  drove the rate: at clock 5, 720p q95 ran at 74.7 fps against 127.8 fps at q50. CONFIRMED.
- **The cached scan buffer fixed that.** Same build, `bs_cached=1` against `0`: identical MJPEG bytes (md5
  `08dc1fc3…` at 1080p, `9119fed8…` at 720p, and the same md5 as the first build). CPU fell 36% at 1080p (4.21 to 2.71 s
  per 300 frames), and 720p q95 went from 80 to 167 fps. The cache maintenance adds about 0.1 ms per frame. CONFIRMED.
- Clock 6 is the clock `amvenc` uses for 720p and up (REPORT.md). The 6000-frame 1080p run was at clock 6 (59 C at
  the end). The vendor default stays 1; INFERRED that 6 is safe for JPEG too.
- Temperatures: 57-62 C during all runs.

### MJPEG streams

- 720p: `ffmpeg -i csgo_720.mkv -frames:v 300 -pix_fmt nv12 -f rawvideo - | hjpeg -q 85 -i - -o s720.mjpeg`: 300
  frames, 52,131,638 bytes (174 KB per frame), encode 5.8-11.1 ms at clock 1. ffprobe counts 300 frames, and ffmpeg
  decodes them with 0 errors, on the stick and on the Mac. CONFIRMED.
- 1080p: 30 distinct frames looped 10x, 300 frames, 93,064,020 bytes, 0 errors. The same with the final build, on the
  stick. CONFIRMED.

### Input formats (one 720p frame, q90; decoded and compared on the Mac)

| input | bytes | PSNR-Y vs the NV12 source | note |
|---|---|---|---|
| nv12 | 196,012 | 42.90 dB | reference |
| nv21 | 196,012 | 42.90 | byte-identical to nv12 |
| yuv420p (I420) | 196,012 | 42.90 | byte-identical; needed the canvas fix above |
| yuyv422 | 195,882 | 42.90 | MFDIN downsamples chroma |
| yuv444p | 195,647 | 42.90 | MFDIN downsamples chroma |
| rgb24 | 196,298 | 40.95 | MFDIN RGB-to-YUV; the hardening work fitted this matrix as BT.601 limited (HARDEN.md); the loss is the double conversion |
| nv12, `-s 422` | 204,815 | 42.90 | decodes as yuvj422p |

### Worst case for the scan buffer (1080p noise)

Uniform and binary (0/255) noise at q90, q95 and q100: the largest file was 5,719,990 bytes (binary noise, q100;
2.76 B/px). libjpeg-turbo gives 5,726,186 bytes for the same frame. The 4 B/px buffer (8,355,840 bytes) holds it with
46% to spare, and no timeout occurred. CONFIRMED. INFERRED: binary noise at q100 is the worst case for the
Annex K tables, so no picture inside `max_w` x `max_h` can fill the buffer.

## Stability

- **Forced timeouts and reopen, 20 rounds, twice** (stick test scripts and logs, not published):
  - Odd rounds: `timeout_ms=1`, two 1080p frames, so the reset lands while a picture runs. Even rounds: the scan buffer
    is capped at 4 KiB for two frames (`-V 4096:2`), a real buffer-full stall. Two normal frames follow in the same
    open. Every round then reopens and encodes 2 frames, which must decode.
  - Result: 0 bad rounds in both runs. Timeouts: 40/40 in the final build; 39/40 in the first, where one `timeout_ms=1`
    frame finished before the waiting thread ran and was correctly returned (388,540 B, the same as the normal frame).
  - In every capped round the 2 frames after the reset in the same open decoded (20/20 frames). Every reopen
    decoded (2/2 x 40). No reset failed (`resets` = `timeouts`). CONFIRMED.
  - **The buffer cap is honoured**: the 64 KiB guard after the 4 KiB limit stayed untouched in all 20 capped rounds
    (`overrun=0`). The dumps show `VLC_VB_WR_PTR = END_PTR + 1` and the FULL cause line. CONFIRMED.
  - Timeout signature: the PC in the idle loop (14/15), `HENC_SCRATCH_0 = 3` (MCU), `VLC_TOTAL_BYTES` past the cap
    (0x1200 for a 0x1000 cap, the pre-buffer count). The quiesce was idle after 0 us. The reset takes about 45 ms
    (power cycle plus 30 ms off plus ucode load). CONFIRMED.
- **Soak**: 6000 1080p frames at clock 6 (200 loops of 30 frames) in 74 s. 0 failures, 0 timeouts, and every frame
  the same size as the same input frame in the first loop. CONFIRMED.
- **Mutual exclusion** (run twice, 3/3 both times; CONFIRMED):
  1. With `amvenc` loaded, `insmod amvjpeg.ko` fails (`not loading: module amvenc is loaded`).
  2. With `amvjpeg` loaded and then `amvenc` loaded, opening `/dev/jpegenc` fails (`open refused: module amvenc is loaded`).
  3. With `excl_mods=none` and `henc` encoding 1080p, `insmod` fails on the power check
     (`HCODEC power is on (AO_RTI_GEN_PWR_SLEEP0=0xfffffcfc)`; it is `0xfffffcff` when off). That henc run completed (150 frames).
- **H.264 after JPEG**: with `amvjpeg` unloaded, the stock `kmod/amvenc.ko` (`e08f8023…`) and the stock ucode
  (`9a2a1e62…`) encoded 30 720p frames (929,067 B, Baseline). ffprobe counts 30 frames, with 0 decode errors. That
  came after more than 13,000 JPEG frames and 79 resets. CONFIRMED.
- No hang, reboot, replug or kernel warning (`dmesg` has no Oops or BUG). CONFIRMED.

## Stick changes and end state

Afterwards (CONFIRMED): test modules unloaded, `/lib/firmware/amvenc/` holds only the stock `h264_enc_mc_gxl.bin`
(`9a2a1e62…`), no `/lib/firmware/amvjpeg`, the work directory removed, no reboot needed. The dead-man never fired.

## Not done / limits

- **The reverse exclusion check** (fixed in integration; the integration log is not published). Both modules map the same GIC SPI 45
  with `irq_create_of_mapping()`, which has no reference count, so unloading either one while the other is loaded
  tears down the other's mapping. Before that fix the order "amvjpeg loaded, then amvenc loaded" was unsafe.
  `kmod/amvenc.c` now refuses to load or open while `amvjpeg` or `amvenc_v4l2` is loaded (`amvenc_hcodec_taken()`,
  the same `/sys/module` test as `hcodec_busy()`).
- **The V4L2 module name** in `excl_mods` was a guess when this was written. The real name (V4L2.md) is `amvenc_v4l2`,
  which the default already lists, so it needs no change. `meson_venc` stays as a guard for a future mainline driver.
- Not tried: 4:4:4 output (refused, see above), RGBA and 10/12-bit input (refused), sizes above 1920x1088 (the vendor
  supports up to 8192; `max_w`/`max_h` raise the buffers), widths that are not a multiple of 16 (the padding code
  handles them; not run on the stick), restart markers, and Huffman optimisation (the ucode has neither).
- No V4L2 interface: `hjpeg` uses the vendor-style ioctl ABI. ffmpeg can only read its output, not drive the encoder.
- The input copy into the uncached input buffer (3.2 ms per 1080p frame) is the next CPU cost. Reading straight into
  the mapping, or a cached input buffer with a cache clean before the encode, would remove part of it. Not done.
- Concurrent hardware decode (`meson_vdec` was loaded and idle throughout) was not exercised. Like amvenc,
  `jpegenc_poweron()` pulses `DOS_SW_RESET1 = 0xffffffff`, and the DOS clock-gate register is shared with the decoder.
- Clock: the HHI clock bits are written behind the clock framework, as in amvenc. After a JPEG run at clock 6, `amvenc`
  logged `HHI_VDEC_CLK_CNTL=0x02000000` at load (the mux bits are left set). amvenc sets its own value when it starts
  and encoded fine. INFERRED harmless.
- Conformance beyond decoding (ffmpeg, djpeg, libjpeg) was not checked.

Files: `jpeg/` (module, tool, reference, firmware fetcher, host tests), `JPEG.md`.
Not checked: ffmpeg's `-f mjpeg` muxing into MP4/MKV and any network streaming (not in scope).
