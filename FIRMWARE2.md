# Newer H.264 encoder firmware on the S905L stick (2026-11-27)

**Conclusion: no newer firmware fixes the bitrate floor.** I found every public GXL-capable
encoder ucode, loaded each on the stick, and encoded with it. They behave the same as the current
ucode (`firmware/h264_enc_mc_gxl.bin`, from the stock Android eMMC):
- the same bitrate at every QP, within 0.2%;
- the same PSNR within 0.01 dB, the same VMAF within 0.05, and the same encoder speed on CS:GO within about 1%;
- the same floor on fast-motion 1080p: about 9.0 Mbit/s on 120 frames of CS:GO, and 10.26 Mbit/s for the 20 s clip at a 6000 target.

The ucodes are about 97% identical word for word, so they are small revisions of one program. The floor comes from the
hardware's mode decision and the host-programmed weights, not the ucode. REPORT.md's recommendation
(hardware at 720p30, about 6 Mbit/s) is unchanged. All numbers are measured on the stick unless labelled otherwise.

## Candidates found

All the CoreELEC/Amlogic trees I checked carry the same three encoder ucodes, in a `PACK`/`KCAP` container (format below):
- CoreELEC `media_modules-aml`, every branch, in `h264_enc.bin` and `video_ucode.bin`;
- LineageOS `android_kernel_amlogic_media-modules`;
- aml-streambox `media_modules`, from Amlogic's Yocto 5.15;
- codewalkerster `platform_hardware_amlogic_media_modules`, from openlinux 5.15;
- McMCCRU `media_modules`, 4.9.

Two other trees had no encoder in them: khadas `android_hardware_amlogic_media_modules` (Oreo) and McMCCRU's `video_ucode.bin`.
The ucode bytes are the same everywhere; only the version string in the 512-byte head changes between releases.

| Id | Entry / origin | Data sha256 | Size (non-zero) | Head version / date | Used by | Result on GXL |
|---|---|---|---|---|---|---|
| base | `h264_enc_mc_gxl`, built into the stock Android 3.14.29 kernel (eMMC `boot`) | `9a2a1e62a81fb60f…` | 10520 | none (kernel `.init.data`) | current amvenc.ko | works (reference) |
| A | `gxl_h264_enc.bin`, CoreELEC [h264_enc.bin](https://github.com/CoreELEC/media_modules-aml/blob/a4ceeb2ff0ac/firmware/h264_enc.bin) (also in every `video_ucode.bin`) | `edc596f81d0ff334595ed84172c5cce92769d0572999f1f735c0ef6269a909f6` (md5 `548df082…`, the file devkeviny/meson-gxl-codecs uses) | 24576 (10384) | v1.0, 2018-01-25 (c4d1f86) up to v0.4.109 (2026 branch); data unchanged | 4.9/5.x vendor driver on GXL | works, same numbers as base |
| B | `txl_h264_enc_cavlc.bin`, CoreELEC [video_ucode.bin](https://github.com/CoreELEC/media_modules-aml/blob/5.15.196_20260225/firmware/video_ucode.bin) (4.9.269, 5.15, 6.12 branches; LineageOS; aml-streambox) | `47f66437ea1dbc10a67f8b33f8454d5595451b67a1d4b00280628cd4278e8b56` | 24576 (10400) | v0.3.20 (4.9 branch) … v0.4.b8 (openlinux 5.15) | vendor driver on TXL and later TV chips | works **only** with the 4.9 host interface (fw_iface=1); same numbers as base |
| (B-old) | `txl_h264_enc_cavlc.bin` in `h264_enc.bin` 2018-2019 | = A | | | | same blob as A |
| C | `ga_h264_enc_cabac.bin` | `b3f1c3c8e3d26b1b…` (2019+), `b93018e4e3d04fd9…` (2018) | 24576 | | G12A (S905X2) and later, CABAC | **not tested**: its driver path is G12A-only (`get_cpu_type() >= G12A`), and GXL's HCODEC has no CABAC engine in the vendor code |
| T | `h264_enc_mc_txl`, same stock Android kernel | `5ef2a2c3b3c861c5…` | 10480 | none | 3.14 driver on TXL | works, same numbers (tested as a control) |
| G | `h264_enc_mc_gxtv`, same stock Android kernel | `be74b635b7a28382…` | 10480 | none | 3.14 driver on GXTVBB | works, same numbers (tested as a control) |

Word-level similarity of the non-zero ucode (`difflib` on 32-bit words):
- base vs A: 0.972
- base vs B: 0.973
- A vs B: 0.981
- base vs T: 0.985
- base vs G: 0.995

**Licence**: no licence text ships with any of these. CoreELEC `media_modules-aml` has no LICENSE file, and the GitHub API reports none.
The blobs are Amlogic binaries. They are treated as not cleared for redistribution, so they are not in the public
repository; `firmware/fetch-and-verify.py` downloads and verifies them.

**Container format** (`tool/fwpack.py` lists and extracts entries):
- an optional 256-byte signature, then a 256-byte `KCAP` package header;
- per entry, 256 bytes of info: name, format and cpu (each 32 bytes), and the length at offset 96;
- then a 512-byte firmware head (`EDOC` magic, name, cpu, format, version, author, date; data size at offset 200), then the ucode.

The encoder ucode is the first 16 KB of the 24 KB entry (`IMEM_DMA_COUNT = 0x1000` words). The rest is zeros, and the module checks that.

## Host-interface check (vendor 3.14 vs 4.9 driver)

I compared function by function: our 3.14 source (khadas `Nougat` `encoder.c`) against CoreELEC
`media_modules-aml` `amlogic-4.9.269` `drivers/frame_sink/encoder/h264/encoder.c`, the driver that loads A/B/C.

- **Unchanged**: the command layout, the scratch registers (status, QP, buffer IDs, CBR), `avc_init_*`, `avc_canvas_init`,
  the quant tables, the ME/IE weights and all tuning constants, the GXL-path MFDIN programming, the buffer layout, and the ucode load.
- **Changed, applying to GXL**:
  1. Before each IDR/P frame the 4.9 driver writes `H264_ENC_SVC_PIC_TYPE` (`HCODEC_HENC_SCRATCH_K`) = `0x8410` (`ENC_SLC_REF`).
  2. After the per-frame reset it stops the AMRISC (`amvenc_stop()`) and restarts it (`reload_flag`).
- **Changed, not applying to GXL**: the `qp_mode` V5 register (TXL and later), the SC2 reset-control and MFDIN size field,
  and the 5.x DMA-buf input.

I added both GXL changes to `amvenc.ko` behind module parameters. The defaults are the old behaviour, and the default
path re-encodes identically to before:
`insmod amvenc.ko fw_name=amvenc/<file> fw_iface=0|1`.

What change 1 does (evidence: the ucode B test stream, not published):
- Ucode B with `fw_iface=0` produced P slices whose NAL header byte was `0x9a` (forbidden bit set, type 26). ffmpeg rejects them, and only the IDR frame decodes.
- With `fw_iface=1` the same frames start `0x41` (P slice, nal_ref_idc 2) and all decode.
- So the newer ucode takes the P-slice NAL header from `SCRATCH_K`. Ucode A happens to work either way.

## Results

### Constant-QP sweep: 120 frames of CS:GO 1080p (the fast-motion clip), PSNR vs source

| QP | base kbit/s / PSNR | A (iface 0) | A (iface 1) | B (iface 1) | T (3.14 txl) | G (3.14 gxtv) |
|---|---|---|---|---|---|---|
| 26 | 26533 / 40.43 | 26534 / 40.43 | 26532 / 40.43 | 26533 / 40.43 | | |
| 30 | 17786 / 38.11 | 17790 / 38.11 | 17782 / 38.11 | 17784 / 38.11 | 17781 / 38.11 | 17787 / 38.11 |
| 34 | 12594 / 35.92 | 12597 / 35.93 | 12597 / 35.92 | 12590 / 35.92 | | |
| 38 | 9817 / 33.83 | 9811 / 33.84 | 9812 / 33.83 | 9820 / 33.83 | 9811 / 33.83 | 9803 / 33.84 |
| 42 | **9021** / 32.00 | **9028** / 32.00 | **9021** / 32.00 | **9033** / 32.00 | **9021** / 32.00 | **9024** / 32.00 |
| 46 | 9042 / 30.07 | 9053 / 30.07 | 9044 / 30.07 | 9048 / 30.07 | | |
| 51 | 9074 / 27.48 | 9072 / 27.48 | 9071 / 27.47 | 9076 / 27.48 | 9077 / 27.48 | 9082 / 27.48 |

The lowest achievable bitrate, about 9.0 Mbit/s at QP 42, is the same for every ucode.
Encoder-only speed at QP 30 was 30.7-30.9 fps for all of them. No configuration had decode errors.

### CBR, full 20 s clips, same `henc` settings as REPORT.md (`-b B -g 60`), VMAF v0.6.1 on the Mac

| Clip, target | Encoder | Actual kbit/s | VMAF mean / min | PSNR | SSIM | Encoder fps (hw-wait) |
|---|---|---|---|---|---|---|
| CS:GO 1080p, 6000 | base | 10262 | 73.88 / 61.0 | 33.73 | 0.9265 | 29.8 |
| | A | 10263 | 73.87 / 60.9 | 33.73 | 0.9265 | 30.0 |
| | B | 10262 | 73.90 / 61.0 | 33.73 | 0.9265 | 30.1 |
| | x264 ultrafast (from REPORT) | 5987 | 79.15 / 51.2 | 33.93 | 0.9299 | 22.7 unpaced (does not keep up) |
| | x264 veryfast (from REPORT) | 6014 | 86.43 / 67.9 | 36.10 | 0.9688 | 5.1 |
| CS:GO 720p, 6000 | base | 6150 | 84.45 / 65.7 | 35.03 | 0.9387 | 66.0 |
| | A | 6151 | 84.48 / 65.8 | 35.04 | 0.9387 | 66.4 |
| | B | 6151 | 84.46 / 65.7 | 35.03 | 0.9387 | 66.4 |
| | x264 ultrafast (from REPORT) | 5989 | 91.06 / 60.6 | 35.33 | 0.9537 | 44.8 |
| | x264 veryfast (from REPORT) | 6016 | 96.22 / 85.0 | 37.83 | 0.9818 | 10.4 |
| Hearthstone 1080p, 4500 | base | 4036 | 92.99 / 65.6 | 44.30 | 0.9960 | 40.4 |
| | A | 4036 | 92.99 / 65.6 | 44.30 | 0.9960 | 46.7 |
| | B | 4036 | 92.99 / 65.6 | 44.30 | 0.9960 | 47.0 |
| | x264 veryfast (from REPORT) | 4481 | 96.28 / 90.2 | 47.02 | 0.9996 | 13.1 |

The x264 rows are the measurements from the main comparison (same mezzanines, same metric build). They were not re-run.
On Hearthstone, base measured 40.4 fps against 46.7-47.0 for A and B (one run each, pipe-fed, with the decode in the same loop).
I did not repeat it, so I can't say whether that is noise or a real speed-up on static content. On CS:GO the encoder speed was equal for all ucodes, in both the QP sweep and the CBR runs.
The decoded output of base and B differs (PSNR between them is 37.1 dB). Two base runs differ by the same amount (37.1 dB),
which is the known run-to-run variation.

### Picture

A crop of CS:GO 1080p frame 330, 2x zoom (plots and crops are not in the public repo).
The panels are source | base | B | x264 veryfast, all at the 6000 target. Base and B look the same, with the same blocking on the truck. x264 veryfast is sharper at 60% of the bits.

### Short soak: ucode B, CS:GO 720p30, CBR 6000, paced, live FLV mux, 5 min

- 9000 frames, no encode errors. Real time held: 30.0 fps over 300.0 s, with the encoder alone at 67 fps.
- Bitrate: **6008 kbit/s average (1.00x)**. The largest 1-second window was 7960 (1.33x); 0.5% of windows were over 1.1x. QP stayed in 27-39.
- Keyframes: 150 IDRs, always 60 frames (2.0 s) apart.
- CPU: henc 29% of one core, ffmpeg FLV mux 12%, whole stick 14% of 4 cores. Temperature 55-57 °C. MemAvailable 635-651 MB.
- The FLV probes as H.264 Baseline 1280x720, 30 fps. Its only 2 decode-error lines are at the end, from the `head -c` cut of the kept 60 s sample (the same as the main soak).

This matches the base ucode's behaviour in REPORT.md.

## Why this was a dead end, and what would be next

The ucodes are minor revisions of the same program, and the host programs the same weights and thresholds
in both vendor drivers. The intra-heavy P frames therefore come from the fixed-function mode decision and its host-side
parameters, not from the ucode version. Next steps, all estimates and none tried here:
- **Host-side ME/IE tuning.** REPORT.md tried the intra weights through the "adjusted QP" request and saw no effect.
  The weights could instead be written directly in `avc_prot_init`: `HCODEC_IE_WEIGHT`, `HCODEC_SAD_CONTROL_0/1`,
  `V3_F_ZERO_CTL`, and the `ME_SAD_ENOUGH`/`ME_MV_MERGE` parameters. That would need a sweep, with uncertain payoff.
- Pre-scaling the input, since 720p already works.

A newer firmware is not available: GXL's encoder ucode has not changed in any public tree since 2018.

## Changes on the stick for this task

- Copied four extra ucode files to `/lib/firmware/amvenc/` for the tests, and **removed them at the end**.
  Only the original `h264_enc_mc_gxl.bin` is left.
- Rebuilt `<workdir>/kmod/amvenc.ko` with the `fw_name`/`fw_iface` parameters (defaults = the old behaviour).
- The test mezzanines and raw frames were copied again for the tests and deleted afterwards.
- The module is **unloaded**, and nothing loads it at boot (`/etc/modules-load.d` has no amvenc entry).
- Undo is unchanged: `rm -r <workdir>`, `sudo rm -r /lib/firmware/amvenc`, `sudo apt-get purge lzop`.

Things not checked:
- ucode C (CABAC, G12A only);
- B combined with the TXL-only V5 registers;
- the 5.x DMA-buf input path.
