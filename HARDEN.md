# HW13: encoder driver hardening and RGB input (2026-11-27)

**Stick-proven code: the hardening build** (`kmod/amvenc.ko` sha256 `4226b0a2…`, `tool/henc` `bb698a5c…`,
built on the stick). Later changes touch only docs and test scripts.

Every claim is marked **CONFIRMED** (measured on the stick or tested on the Mac) or
**INFERRED** (reasoned, not measured).

## Result

- **Timeouts now explain themselves.** A timeout dumps 33 registers, 8 `MPC_E` samples, how much of the bitstream
  buffer is used, the cause when the buffer is full, and the firmware wait point from the RE2 hang map. The
  error path stops the AMRISC and waits for LMEM DMA and DRAM writes (at most 10 ms) before the light reset.
  A forced buffer-full timeout was dumped, recovered and followed by a byte-identical encode, twice. CONFIRMED.
- **Multi-slice works.** The vendor's three `mb_per_slice` calculations used the MB height; all three now use the
  width. `henc -y ROWS` gives ceil(mb_height/ROWS) slices per picture at the right `first_mb_in_slice` values. It
  was tested with 1, 4, 10 and 17 rows at 720p and 1080p, fixed QP and CBR. Every stream decodes with no errors
  in ffmpeg and VideoToolbox. CONFIRMED.
- **The output buffer can no longer overflow inside the supported envelope.** Full-range noise at 1080p makes
  frames of up to 6.66 MB (QP 0) and 2.50 MB at henc's default QP 28. In the old 1 MiB buffer such content fits
  only at QP 50-51, and with the 25% margin at no QP. The bitstream buffer is now 8 MiB by default (`bs_kib`), and the module refuses any frame
  whose QP is below the floor for its size and buffer, before the hardware starts. With the default buffer, every
  QP 0-51 is allowed up to 1920x1088. CONFIRMED (measurement and refusal tests); the bound for content worse than
  noise is INFERRED.
- **Defaults are byte-identical to main.** Every case has byte-identical main/hw13 pairs: one-frame runs
  match in all 18 tries, and all six full-clip cases have at least one identical pair. CONFIRMED.
- **RGB input works.** `henc -f rgb24` and `-f rgba` feed packed RGB (memory order R,G,B; the 4th byte of RGBA is
  ignored) through MFDIN. The hardware converts with **BT.601, limited range**. CONFIRMED.
- **RGB CPU: it depends on the source.** If the source is RGB, the hardware conversion saves 346 ms of CPU per 1080p
  frame against ffmpeg's conversion (17.5 vs 363.7 ms/frame; ffmpeg alone manages only 7.9 fps). If the source is
  already NV12, RGB costs more: 17.5 vs 7.8 ms/frame at 1080p and 5.4 vs 3.8 at 720p. 1080p RGB also runs
  single-slot (27.6 fps wall against 55.0 fps for NV12). CONFIRMED.

## What changed (file:line at the stick-proven build)

| file:line | change |
|---|---|
| `kmod/amvenc_limits.h` (new, 118 lines) | shared by the module and henc; plain C |
| `kmod/amvenc_limits.h:26-71` | `amvenc_layout()`: bytes MFDIN reads for NV12 / RGB888 / RGBA8888, LOCAL_BUFF (rows padded to 16) or PHYSICAL_BUFF (h rows); everything else refused |
| `kmod/amvenc_limits.h:82-91` | `amvenc_worst_bpm[52]`: measured worst bytes per MB per QP |
| `kmod/amvenc_limits.h:92-117` | `AMVENC_DEFAULT_BS` 8 MiB, 125% margin, 4096 fixed bytes, `amvenc_worst_bytes()`, `amvenc_min_qp()` |
| `kmod/amvenc.c:251-267` | params `bs_kib` (0444, 256..16384, checked at load), `test_vb_limit` (0644, test only), `timeouts` (0444) |
| `kmod/amvenc.c:306-362` | `wait_map[]` (every RE2 §2.2 poll loop, delay slot included, :312-348) and the 33-register `diag_regs[]` (:350-361) |
| `kmod/amvenc.c:365-393` | `wait_point()`: one `MPC_E` sample to a named state (main-loop cases from RE2 §2.3) |
| `kmod/amvenc.c:395-452` | `port_timeout_dump()`: the dump, buffer use, `cause: bitstream buffer FULL` |
| `kmod/amvenc.c:451-471` | `port_quiesce()`: `MPSR=0`, then up to 10 ms for `LMEM_DMA_CTRL[15]=0` and `WRRSP_LMEM[11:0]=0` |
| `kmod/amvenc.c:537`, `:566-567` | buffer = vendor layout (20 MiB) + `bs_kib`; bitstream at offset 0x1400000. Other vendor offsets unchanged; the vendor's 1 MiB slot at 0xf00000 is unused |
| `kmod/amvenc.c:632-636` | timeout branch: dump, quiesce, light reset (was 2 partial `pr_err` lines) |
| `kmod/amvenc.c:644-692` | `port_check_request()`: per IDR/P frame, before the hardware starts. Refuses (`-EINVAL`) any format outside the envelope, `CANVAS_BUFF`, `scale_enable`, or a PHYSICAL_BUFF input not wholly inside the encoder's own buffer. Refuses (`-ERANGE`) when the lowest QP over the 16×96 CBR table bytes, the host QP tables and the request QP is below the floor |
| `kmod/amvenc.c:724` | NEW_CMD calls it |
| `kmod/amvenc.c:762-773` | CONFIG_INIT: rows_per_slice 0 or > MB height → one slice; computes the floor; `-ERANGE` if no QP fits |
| `kmod/vendor_encoder.inc:714`, `:2344`, `:2442` | slice fix: `(encoder_width + 15) >> 4` × rows |
| `kmod/vendor_encoder.inc:527-531` | `VLC_VB_END_PTR` = start + `test_vb_limit` − 1 when the test param is set |
| `tool/henc.c:358-368` | `-y rows`, `-f nv12\|rgb24\|rgba` |
| `tool/henc.c:291-306`, `:389-411` | floor check before the encoder is opened: reads `bs_kib` from sysfs; checks `-q`, or `qmin` with `-b`, and the lowest QP in a `-K` file; exit 2 |
| `tool/henc.c:432` | rows per slice into CONFIG_INIT |
| `tool/henc.c:136`, `:493-506`, `:536`, `:565-567` | format code in the request; layout from `amvenc_layout()`; two-slot mode when the plane has no padding and fits the second slot; RGB row copy |
| `tool/test_limits.c`, `tool/test_limits.sh` | host tests of the header (398 checks) |
| `harden/` | `kcheck.c` (module refusal test), `rgbfit.py` (matrix fit), `slices.py` (slice checker), `worst.py` (noise → table), `test_harden.sh` (Mac tests). The staging script and the stick run scripts (`harden/stick/`) are not published |

Inferred side effect: the module's per-open CMA allocation grows from 20 MiB to 28 MiB (`0x1c00000`, dmesg). The
stick had CmaTotal 256 MiB and CmaFree 198 MiB before the run (CONFIRMED), so this is cheap.
`bs_kib=4096` gives 24 MiB with a 1080p floor of QP 21.

## Supported envelope

| item | supported |
|---|---|
| size | 16..1920 × 16..1088; henc: width a multiple of 16, height even |
| formats | NV12 (`FMT_NV12`=3), packed RGB888 (6), packed RGBA8888 (9). Everything else is refused, including I420, NV21 and YUV444, which the vendor code has but nobody tested |
| input | LOCAL_BUFF, or PHYSICAL_BUFF inside the module's own buffer |
| QP | ≥ `amvenc_min_qp(w, h, bs_kib·1024)`. Default 8 MiB: QP 0 up to 1920x1088. 4 MiB: 1080p ≥ 21, 720p ≥ 0. 2 MiB: 1080p ≥ 40, 720p ≥ 18. 1 MiB (main's size): 1080p none, 720p ≥ 36 |
| rule | worst(qp) = MBs × `worst_bpm[qp]` × 1.25 + 4096 ≤ buffer |
| not supported | GE2D scaling, CANVAS_BUFF, the other vendor formats |

The worst-frame table (from a noise sweep on the stick, reduced with `harden/worst.py`, CONFIRMED):

| QP | binary noise 1080p I / P | uniform noise 1080p I / P | uniform 720p I / P | table (B/MB) | 1080p worst + margin |
|---|---|---|---|---|---|
| 0 | 799.0 / 816.5 | 662.0 / 695.4 | 665.7 / 700.1 | 817 | 8.34 MB |
| 18 | 440.5 / 448.0 | 365.5 / 372.6 | 367.4 / 374.8 | 449 | 4.58 MB |
| 28 | 301.1 / 305.8 | 245.3 / 249.7 | 246.5 / 251.0 | 306 | 3.12 MB |
| 40 | 196.4 / 197.9 | 147.4 / 147.2 | 148.2 / 148.0 | 198 | 2.02 MB |
| 51 | 114.0 / 114.1 | 65.3 / 59.8 | 65.4 / 59.8 | 115 | 1.18 MB |

- Method: `amvenc.ko bs_kib=8192`, `henc -q QP -g 1000 -n 3` (one IDR, two P) for every QP 0-51 on two
  three-frame 1080p clips. Uniform: every byte random 0..255. Binary: every byte 0 or 255. 720p uniform at 6 QPs.
  No timeouts. The table takes the maximum over everything at this QP or any higher QP, rounded up.
- Per-MB size does not depend on the picture size: 720p is within 1% of 1080p. CONFIRMED.
- P frames of noise are 1-4% larger than the IDR. CONFIRMED.
- INFERRED: binary full-swing noise is the worst case for this CAVLC encoder: maximum residual energy, and no
  prediction helps. Real content is far below it: the largest real frame on record is 655,774 B at QP 18
  (REPORT.md), 80 B/MB.
- henc default `-q 28` on 1080p noise makes 2.50 MB frames. CONFIRMED by size, and the forced test below shows
  what an overflow does. So main's 1 MiB buffer would have hung on such content (INFERRED from the two; not run
  on main).

## Test evidence

### Mac (CONFIRMED)

- `tool/test_limits.sh`: **398 pass, 0 fail**. NV12 layout equals main henc's `cw*ph*3/2` at five sizes; RGB
  strides; everything fits the 8 MiB input area; refused formats and sizes; table never rises with QP; floor
  tight (QP floor−1 would not fit) for 4 sizes × 64 buffer sizes; default buffer floor 0 at 1080p; 1, 4 MiB values.
- `harden/test_harden.sh`: **17 pass, 0 fail**:
  - `rgbfit.py` selftest;
  - rgbfit names the matrix, range and byte order ffmpeg's swscale used in 7 cases (rgb24/bgr24/rgba/bgra/argb,
    bt601/709, tv/pc);
  - `slices.py` accepts single-slice stored streams, rejects wrong row counts and frame counts, and accepts
    libx264 4-row slices.
- `tool/test_spsfix.sh`: **0 failures** (exit 0), unchanged.
- `clang -Wall -fsyntax-only` on henc.c and kcheck.c: only the two existing `sem_init` deprecation warnings.

### Stick (CONFIRMED)

S905L, Linux 6.12.114-ophub (stick logs, not published). Two runs: the final build, and a first run with a 4 MiB
build `e4b40bbe…` of an earlier revision.
- Preflight: no HCODEC module and only `h264_enc_mc_gxl.bin` `9a2a1e62…`. Then the dead-man
  was armed.
- **Build**: no new compiler warnings against main's build. Main's henc
  builds to `5f8a2c93…`, the same as the integration build (integration log, not published).

**Byte identity**:
- Main = `main/kmod/amvenc.ko` `25388d5a…` + `main/tool/henc` `5f8a2c93…`, built from main before these changes. hw13 = `4226b0a2…`
  + `bb698a5c…`. The two were run alternately, each with its module freshly loaded with defaults.
- Inputs are the HEADERS.md testsrc2 clips, with the same hashes as in the integration check: `in720` `8e821744…` and
  `in1080` `f04aaf80…`.

| case (henc args) | main runs → distinct streams | hw13 runs → distinct | identical main/hw13 pairs |
|---|---|---|---|
| 720p `-q 28 -g 60 -n 1` | 3 → 1 `1179efc7` | 3 → 1 `1179efc7` | all (= integration check) |
| 1080p `-q 28 -g 30 -n 1` | 3 → 1 `d56651bb` | 3 → 1 `d56651bb` | all (= integration check) |
| 1080p `-q 28 -g 30`, 60 frames | 3 → 2 | 3 → 3 | `96249583` |
| 720p `-q 28 -g 60`, 120 frames | 9 → 3 | 9 → 6 | `5573aa4d` (= the integration check's stored stream), `749a13fa`, `90e6d206` |
| 720p `-b 6000 -r 30 -q 30 -g 60` | 9 → 5 | 9 → 6 | `a17e9ca0`, `cae5b452` |
| 720p `-q 28 -g 60 -r 30 -X` | 9 → 5 | 9 → 4 | `36c408c1`, `92250ed7`, `c12656aa`, `c874f19d` |

The full clips vary run to run inside each binary too. This is the known hardware P-frame variation (REPORT.md),
which is why only matching pairs prove identity.

**Envelope refusals** (module loaded with `bs_kib=4096` so that the 1080p floor is 21):
- henc 1080p: `-q 10`, `-q 20` and `-b 6000 -Q 18:40` exit 2 with `QP n is below the output-buffer floor 21 for
  1920x1080 (bitstream buffer 4096 KiB, HARDEN.md)`, before the device is opened. `-q 21`, `-b 6000 -Q 21:40`
  and 720p `-q 0` encode.
- `kcheck`, which bypasses henc: **15 pass, 0 fail**.
  - Refused `-EINVAL`: I420, RGB565, CANVAS_BUFF, scale_enable, PHYSICAL_BUFF src 0x1000, past the end, below
    the start.
  - Refused `-ERANGE`: CBR table QP 10, request QP 10, one table entry at QP 1.
  - Then good frames from LOCAL_BUFF and PHYSICAL_BUFF return stage 9.
  - The module logs each refusal, for example `frame QP 10 is below the floor 21 for 1920x1088 with a
    4194304-byte bitstream buffer: refused`.
- With the default 8 MiB buffer, `-q 1` at 1080p encodes.
- `timeouts` stayed 0: no refused frame reached the hardware.

**Forced timeout and recovery**:
- Setup: `test_vb_limit=16384` and one 1080p testsrc2 IDR at QP 28, normally 60,465 bytes.
- Result, twice: henc `frame 0 failed` (exit 1). After the light reset and a new open, the same frame is
  **byte-identical** to the one before (`cmp`). A 60-frame clip right after encodes with no error.
- An earlier try with a 64 KiB limit did not overflow, because the frame fits in 64 KiB. The script was then
  changed to 16 KiB.

The dump from the final build:

```
amvenc: encode timeout #1: cmd 3 1920x1080 fmt 3 qp 28 left 0 frame 0
amvenc: MPC_E x8: 0xa15 0x35 0xa0f 0xa15 0xa1a 0xa15 0x35 0xa1a
amvenc: regs ENCODER_STATUS=0x00000005 MPSR=0x00000005 CPSR=0x00000000 MPC_P=0x00000a18
amvenc: regs MPC_D=0x00000a16 MPC_W=0x00000a0e MCPU_INTR_MSK=0x0000fff1 MCPU_INTR_REQ=0x00004100
amvenc: regs HENC_SCRATCH_M=0x80005ae4 HENC_SCRATCH_N=0x00000000 DEBUG_REG=0x00000000 LMEM_DMA_CTRL=0x000002f8
amvenc: regs WRRSP_LMEM=0x3f000000 IMEM_DMA_CTRL=0x00000000 VLC_VB_CONTROL=0x0000007a VLC_VB_START_PTR=0x32e00000
amvenc: regs VLC_VB_END_PTR=0x32e03fff VLC_VB_WR_PTR=0x32e04000 VLC_VB_SW_RD_PTR=0x32e00000 VLC_TOTAL_BYTES=0x00004200
amvenc: regs VLC_STATUS_CTRL=0x70000007 VLC_ENC_PEND_CMD=0x0000000f VLC_MB_INFO=0x802a0589 VLC_INT_CONTROL=0x0000000f
amvenc: regs VLC_INPUT_STATUS=0x0000392f QDCT_STATUS_CTRL=0x00000000 QDCT_INT_STATUS=0x00000009 QDCT_Q_STATUS=0x000071c4
amvenc: regs ME_STATUS=0x00000000 V3_TOP_LEFT_CTL=0x00042b00 MC_STATUS0=0x04800000 DBLK_STATUS=0x09a00000
amvenc: regs MCW_DBLK_WRRSP_CNT=0x80000000
amvenc: bitstream buffer 16384 of 8388608 bytes written (hw limit 16384), VLC_VB_CONTROL[12:11]=0
amvenc: cause: bitstream buffer FULL (VLC_VB_WR_PTR reached VLC_VB_END_PTR): the frame is larger than the buffer, the ucode cannot drain it and VLC stalls
amvenc: wait point (PC 0xa15 = 2581): main loop, QDCT command parked on the VLC throttle: VLC MB-done interrupt not arriving
amvenc: quiesce idle after 0 us (LMEM_DMA_CTRL 0x2f8 WRRSP_LMEM 0x3f000000), light reset
amvenc_avc_light_reset finish, wq:00000000f7a3e48d. ret=0
```

What the dump shows (CONFIRMED on 6 forced timeouts across 3 builds, with the same register values each time):
- **RE2's prediction was wrong in one point.** RE2 §2.3 expected a full buffer to park the ucode in the VB-full
  ISR at PC 1845-1848. In fact the ISR is never entered: `VLC_VB_CONTROL[12:11]` stays 0.
- VLC stops with `WR_PTR = END_PTR + 1`, and `VLC_TOTAL_BYTES` reads 0x4200, ahead of WR_PTR (INFERRED: those bytes
  are held in VLC's internal buffer).
- The ucode keeps cycling its main loop (2569-2603). Each pass also runs the throttle check
  `apply_deferred_qdct_top_ctl` (49-57) and `rc_long_step`/`rc_short_step` (2300-2342, 2501-2528); the
  samples landed in all of these. `HENC_SCRATCH_M` holds a parked QDCT command.
- So the stuck signature for a full buffer is "main loop + `SCRATCH_M`≠0 + `WR_PTR` at `END_PTR`". The dump
  checks the pointer first and names the cause in one line.
- The quiesce found LMEM DMA and DRAM writes already idle (0 µs).

The stick-proven build folds the RC and throttle routines into the main-loop class. The build before it printed `not in a known
wait loop` for PCs 51 and 2324.

**Slices** (checked with `harden/slices.py` and decoded on the Mac):

| stream | rows/slice | slices/picture (all pictures checked) | bytes | PSNR avg (dB) | ffmpeg / VideoToolbox errors |
|---|---|---|---|---|---|
| 1080p `-q 28 -g 30`, 60 f | 68 (one) | 1 | 2,544,543 | 44.83 | 0 / 0 |
| | 17 | 4 | 2,546,795 | 44.75 | 0 / 0 |
| | 4 | 17 | 2,571,260 | 44.64 | 0 / 0 |
| | 1 | 68 | 2,639,841 | 44.41 | 0 / 0 |
| 720p `-q 28 -g 60`, 120 f | 45 (one) | 1 | 2,579,843 | 44.04 | 0 / 0 |
| | 10 (last slice 5 rows) | 5 | 2,594,723 | 43.93 | 0 / 0 |
| | 1 | 45 | 2,703,275 | 43.58 | 0 / 0 |
| 720p `-b 6000 -q 30 -g 60` | 4 | 12 | 3,291,726 | 46.52 | 0 / 0 |

- `first_mb_in_slice` values are exactly k × rows × mb_width in every picture, and each picture has one slice type.
- Cost: +3.7% bytes and −0.42 dB at one row per slice at 1080p; +1.0% at 4 rows.
- After the multi-slice runs, a default one-frame encode in the same load equals `d56651bb` (single slice back).
- Inferred: Constrained Baseline stays honest (HEADERS.md), because slices come in raster order with no ASO.

**RGB colour**:
- Test frames: `harden/rgbfit.py gen`, 144 flat patches at 1080p and 720p (primaries, secondaries, greys,
  random colours), RGBA with a random 4th byte. Encoded at QP 20, decoded on the Mac.
- Fit: patch interiors averaged, then a free least-squares fit plus every standard matrix × range × byte order.
- **Result: BT.601 limited, memory order R,G,B (RGBA: R,G,B,X, the 4th byte's fitted weight is below 0.001), rms 0.318** over
  Y,U,V of 144 patches.
- Next best: BT.2020 limited at rms 4.94, BT.601 full 6.86, BT.709 limited 7.00.
- Free fit for Y: 0.2574 R + 0.5037 G + 0.0981 B + 16.02. Times 255/219 that is 0.2997 / 0.5865 / 0.1142, the BT.601
  weights.
- Control: ffmpeg's own BT.601 tv NV12 of the same frame through henc gives rms 0.282.
- Same at 1080p (LOCAL_BUFF) and at 720p (two-slot PHYSICAL_BUFF, frames 0 and 1 of a 4-frame run). All 8 streams
  decode cleanly.
- Consequence: `-X` and `-S color` tag the SPS BT.709 (HEADERS.md). That is wrong for `-f rgb24/rgba` input. Use
  `-S cb,level=auto,timing,bsr` there, or add a BT.601 entry to sps.c. sps.c is outside this item, so it was not
  changed. The default `r2y_mode` 1 is the vendor's "fixed to 1 (TODO)"; the other modes 0, 2 and 3 were not
  tried.

**RGB CPU**:
- testsrc2, 30 frames looped, page cache warm, unpaced. Median of 3 alternating rounds.
- CPU = henc's own `getrusage` (all threads), plus ffmpeg's user+sys from bash `time` in case C.

| size | case | frames | CPU ms/frame | wall fps | hw fps |
|---|---|---|---|---|---|
| 1080p | A: NV12 file → henc | 120 | 7.8 | 55.0 | 55.9 |
| 1080p | B: RGB24 file → `henc -f rgb24` | 30 | 17.5 | 27.6 | 58.8 |
| 1080p | C: RGB24 → ffmpeg → NV12 pipe → henc | 120 | 363.7 (henc 6.6) | 7.9 | 50.9 |
| 720p | A | 120 | 3.8 | 118.1 | 121.0 |
| 720p | B | 120 | 5.4 | 112.3 | 114.5 |
| 720p | C | 120 | 157.0 (henc 3.0) | 16.6 | 108.3 |

- Net against NV12 input: RGB costs +9.7 ms/frame at 1080p and +1.6 at 720p. Most of henc's CPU is the copy into
  uncached DMA memory (REPORT.md), and RGB24 moves 2× the bytes of NV12.
- Net against converting RGB on the CPU: −346 ms/frame at 1080p and −152 at 720p. ffmpeg's single-threaded
  swscale cannot convert 1080p RGB faster than 7.9 fps on this stick.
- 1080p RGB runs single-slot: a 6.2 MB frame does not fit the 3 MiB second slot. Without the reader/encoder overlap,
  wall fps halves (27.6 vs 55.0) even though the hardware is as fast (58.8 vs 55.9 hw fps). 720p RGB keeps two slots.
- B at 1080p has 30 frames, not 120. henc's `-L` rewinding exists only in two-slot mode (pre-existing), so the
  single-slot run stopped at the end of the file. The table therefore compares per-frame figures.

## Claims from an independent review, checked

| claim | verdict |
|---|---|
| "a frame can never overflow" is false for arbitrary QP while the ucode cannot drain | CONFIRMED, and stronger: with 1 MiB, 1080p noise fits only at QP ≥ 50 (none with the margin) |
| post-frame `res[0] > bssize` is too late | CONFIRMED: the overflow hangs the hardware before henc sees a size (forced test) |
| timeout dump partial (main `amvenc.c:443-457`) | CONFIRMED: it printed 7 registers and 4 PCs; now 33 and 8 |
| three slice calculations use height (vei:709-713, 2338-2342, 2435-2439) | CONFIRMED and fixed |
| MFDIN RGB888/RGBA paths exist; 8 MiB input fits 1920x1088x4 | CONFIRMED (`test_limits`, stick encodes) |
| RGB CPU saving not guaranteed | CONFIRMED: negative against NV12 input, large against CPU conversion |
| current 20 MiB coherent CMA; "28-30 MiB CmaFree after allocation" (REPORT.md) | today, before loading: CmaTotal 256 MiB, CmaFree 198 MiB. Not re-measured under REPORT's conditions |
| RE2: VB-full parks the ucode in the ISR at 1845-1848 | not what happens (forced test above) |

Found on the way: main's module let userspace pass any bus address as a PHYSICAL_BUFF input. MFDIN would DMA-read
from it. The device is `0660 root`. Now refused (kcheck). CONFIRMED.

## Not tested / limits

- Content worse than full-swing binary noise is not known to exist for this encoder, but that it doesn't is not
  proved. The margin is 25% over the largest measured frame. INFERRED.
- Main's module overflowing on noise was not run. It follows from the measured sizes and the forced test.
- Timeouts other than a full buffer: no real hang was seen this session, so the other wait-map entries are
  untested labels.
- The quiesce never had to wait (0 µs each time). Whether it prevents the reboots devkeviny reports is untested.
- The other `r2y_mode` values; NV21/I420/YUV444, which are now refused; RGB with `-b`; RGB with multi-slice; long
  soaks of any new path. The hw11 soak covers only the default NV12 path's predecessor.
- henc `-L` with single-slot input (pre-existing limit, not changed).
- sps.c still writes BT.709 under `-X` for RGB input (see above).
- Nothing about ucode A / `fw_iface=1`: the PC map says so when the loaded ucode's crc32 is not `b43413d4`.
- An intermediate run's outputs were partly lost before they were copied off the stick. The whole sequence was
  rerun on the final build, and every table above comes from that rerun.

## Stick changes and rollback

Afterwards (CONFIRMED): test modules unloaded, `/lib/firmware/amvenc/` holds only the stock `h264_enc_mc_gxl.bin`
`9a2a1e62…`, the work directory removed, no autoload installed, no hang and no reboot needed. The dead-man never
fired, and the 6 timeouts in dmesg were all forced.

## Reproduce

Mac: `tool/test_limits.sh`, `harden/test_harden.sh`, `tool/test_spsfix.sh`.

Stick (no other HCODEC user), with the stick harness (not published):
1. Copy the tree to the stick and build the module and henc there, with a dead-man armed.
2. Run the identity, noise, envelope, forced-timeout, slice, RGB and second identity tests.
3. Copy the outputs back, run `harden/worst.py`, `harden/slices.py` and `harden/rgbfit.py fit` on the Mac,
   then roll the stick back.
