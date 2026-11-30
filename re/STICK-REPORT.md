# HW7: stick experiments with the GXL encoder ucode (R1-R5 checks, HW6 patches) (2026-11-27)

## Result

- **The 6000 kbit/s CBR win bar (≤6300 kbit/s at VMAF ≥73.9 on the full 600-frame CS:GO 1080p clip) is
  NOT met.** The best result is the HW3 host setting with the QP cap at 40: **8060 kbit/s at VMAF 73.75**.
  With TUNING.md's cap of 46 it is 7202 kbit/s at VMAF 63.13. The old path (T0) gives 10261 kbit/s at
  VMAF 73.89. No patch moves these numbers (§6).
- **R1-R5:** all five read-only checks ran on the stock blob. R1, R3 (with the prediction as corrected by
  an independent review), R4 and R5 came out as predicted; R2 reads `0x0000fff1`, which only settles the combined
  register-width/sign behaviour (§1).
- **All four patched blobs load, run and decode cleanly** through `fw_name`, with stock reloaded around
  every patched run. None of them changes rate-distortion:
  - `gxl-level42`: the stream differs from stock in exactly one byte per SPS (`0x28` → `0x2a`),
    level_idc 42, nothing else.
  - `gxl-heartbeat`: counts 8160 VLC MB-done interrupts per 1080p frame, costs no measurable time, and
    located the `ME_SKIP_LINE = 0` stall (§3).
  - `gxl-mesub-refmv4`: `ME_SUB_REF_MV_CTL` reads back `0x0435120e`; equal-VMAF rate −0.2%, inside the
    run-to-run spread. No effect on CBR.
  - `gxl-mesub-host`: with the host writing the 7 stock values it is indistinguishable from stock
    (bytes, PSNR, VMAF, MB mix). Of 23 one-field changes to the 7 registers, 22 are RD-neutral within the
    control spread (±0.2% equal-VMAF rate). `MERGE_CTL[11:0] = 0` hangs the encoder (recovered).
- `gxl-nop-sadctl0-w2482` was not run, as an independent review recommended.
- Extra (suggested by an independent review): SAD-weighted MB-level region targets, built from the per-MB dump as the vendor
  does, beat uniform targets by about 5 VMAF at equal rate, but stay 16–23% worse than plain fixed QP
  (§7).
- Rollback is complete (§8): module unloaded, only the stock blob in `/lib/firmware/amvenc`, test media
  and outputs deleted.

## Setup and method (applies to every section)

- Stick (S905L), Linux 6.12.114-ophub. `kmod/amvenc.ko` and `tool/henc` from this repository (the HW3
  changes included); module sha256 `e08f8023…` for every run in this report.
- Added for these experiments, all off by default:
  - kmod: readback of `MPC_E` ×4, `MCPU_INTR_MSK`, `HENC_SCRATCH_2`/`_N` and the seven `ME_SUB_*`
    registers around frame `rb_frame`; `fw_crc`/`fw_size` (zlib crc32 of the ucode bytes actually loaded);
    a read-only `diag` parameter that samples `MPC_E` ×4 and `MCPU_INTR_MSK` live, only while the device
    is open and powered (it reads `off` otherwise); `SCRATCH_N` and three more PC samples in the timeout
    message.
  - henc: `-D PFX` writes the per-MB info buffer (offset 0x1300000, 0xa0000 B) and the CBR buffer
    (0x2000 B) from the existing coherent mapping after frames 0 and 1 and before close, and samples
    `diag`; `-A kbps -R n [-I k]` builds SAD-weighted region targets (§7). No `/dev/mem`.
- The HW7 harness scripts named in this report (`run.sh`, `load.sh`, `deadman.sh`, `vmaf_mac.sh`,
  `analyze.py`, `gate.py`, `dumpchk.py` and the batch scripts) are not published.
- Harness `run.sh` (a copy of HW3's tuning harness):
  - refuses to run unless the loaded module's `fw_name` is the one expected and its `fw_crc` equals the
    crc32 of that file;
  - refuses duplicate run names;
  - encodes under `timeout 10` (120 frames) or `timeout 90` (600 frames), on top of the driver's 2 s
    per-frame timeout;
  - records blob/module/media sha256, `fw_name`, temperature before and after, decoded frame count, decode
    error lines, h264 sha256, P-frame encodes against `ovr_applied`, and the readbacks;
  - on any failure unloads, reloads the stock module, proves a one-frame encode, and exits 1 (2 = stop).
- `load.sh` reloads the module with one blob and runs a sequence-header-only encode.
- Input: the first 120 frames of the CS:GO 1080p30 mezzanine as raw NV12 (`c120.nv12`, sha256 `8528f748…`,
  the same as TUNING.md), or the full `csgo_1080.mkv` (sha256 `1a6c19c7…`) decoded on the fly for 600 frames.
- "HW3 best" = `-T 1` with `ovr_reg 0x1f6c=0x40/0xfff` (V3_SKIP_CONTROL force_skip_sad_0) and
  `0x1f50=0x00080040` (ME_SAD_ENOUGH_01), on P frames (`ovr_on=1`), GOP 60.
- Metrics on the Mac by `vmaf_mac.sh`: VMAF v0.6.1 (libvmaf 3.2.1), PSNR (6Y+U+V)/8 and float SSIM
  against the decoded mezzanine. It rescores every file on every call (no cache), refuses a
  file that does not decode to exactly N frames or whose VMAF JSON has a different frame count,
  and appends name, h264 sha256, metrics and hashes of output frames 0 and N−1 to a metrics manifest
  (`metrics.jsonl`).
- `analyze.py` joins the stick's `results.jsonl` with `metrics.jsonl` and stops if any h264 sha256
  differs between the two.
- Pairing: each patch ran as stock → patch → stock, three times, in one session, with the
  module reloaded for every leg. The ME_SUB sweep ran on one load of the patched blob against a patched
  control that had first been shown equal to stock (§5).
- Equal-VMAF rate is log-linear interpolation between adjacent measured points (`rate_at` in `analyze.py`,
  the same rule as HW3's RD script).
- Totals over the 129 recorded runs: one module build (sha256 `e08f8023…`) for all of them; media
  `8528f748…` (121 runs) or `1a6c19c7…` (8); 0 decode error lines; 5 timeouts, all in the tests that
  were expected to hang or did hang (§3, §5, §8); SoC 52–67 °C.
- **CONFIRMED** = measured here. **Inferred** = my reading of the measurements.

Blob sha256 (each built on the Mac with `re/tools/fwpatch.py apply firmware/h264_enc_mc_gxl.bin
re/patches/gxl-X.patch`, which checked Base-sha256 and Result-sha256; the same sha256 on the stick):

| blob | sha256 | fw_crc (module) |
|---|---|---|
| stock `h264_enc_mc_gxl.bin` | `9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684` | 3023311828 |
| `gxl-level42.bin` | `589cf51729dddeef07fdda83a61e1f9f1cc3fefcba4de12011b38c0cea20292f` | 725751106 |
| `gxl-heartbeat.bin` | `421cc00ae7bd9865dea7ccfb238f05f8e1a530a340078bcc4e01502686d63132` | 3315835533 |
| `gxl-mesub-refmv4.bin` | `ab28734f20e95457ff4f95162f49edb5b9cc08b7802ed3287256bb73c4917c11` | 4280857946 |
| `gxl-mesub-host.bin` | `c3c498d11b790c6e02bf7a8a2c9d15d01a0397db9ad2b24f9951c96966f80830` | 1774864187 |

## 1. R1-R5 read-only checks on the stock blob

Runs `r_t0_rb0`, `r_t0_rb1` (henc default table, readback after frame 0 = IDR and frame 1 = P) and
`r_t1_rb1` (`-T 1`), 2 frames each at QP 30, with `-D`.

| check | predicted | observed | verdict |
|---|---|---|---|
| R1 `MPC_E` while idle | 2569–2603 (word indices, main loop) | 36 live samples with the device open between commands and before close: 0xa09–0xa20 = **2569–2592**; `pcwhere.py`: `main_loop`. The 8 readbacks right after each frame are in the same range | **CONFIRMED**: `MPC_E` counts words, and the idle PC is the main loop |
| R2 `MCPU_INTR_MSK` after load (`movi r0,#0xfff1` at 10–12) | `0xfffffff1` if the register is 32 bits wide | **`0x0000fff1`** in every sample (before and after frames, and live) | The read value is CONFIRMED. It does **not** settle `movi` sign extension: the register may implement only 16 bits. Report as combined width/sign behaviour. Static hint only: the ucode follows `movi rX,#0xffff` with `movhi rX,#0` in 7 places (e.g. @427–428), which is needed only if `movi` sign-extends. Not proven |
| R3 RC state with henc's own table | as corrected by an independent review: `SCRATCH_H` = 0x1c00, `VLC_TOTAL_BYTES − SCRATCH_J` small and ≥ 0 | `SCRATCH_H` = **0x1c00** after the IDR and after the P frame, both tables. `TOTAL − J` = **9 B** (IDR, `-T 0`), **12 B** (P, `-T 0`), **13 B** (P, `-T 1`). `SCRATCH_G` = 0x8c020004 before and after (the vendor path already sets CBR_CTL) | **CONFIRMED** as corrected. Inferred: the 9–13 B are the bytes written after the last MB-done interrupt (slice trailing bits, last MB) |
| R4 region targets under henc | all zero | CBR buffer 0x800–0x9ff and 0xa00–0x1fff are **all zero** after frames 0 and 1 and at close, for `-T 0` and `-T 1` | **CONFIRMED** |
| R5 dump layout | raster records, 24 B apart | see below | **CONFIRMED** |

R5 detail (`dumpchk.py`): the walker steps 24 B, or 80 B when that is what puts the next record at
the next raster position.

| dump | records | unique (x,y) | lengths | Σ per-MB bits / 8 | `VLC_TOTAL_BYTES` | type histogram | mbstat.py (P only) |
|---|---|---|---|---|---|---|---|
| `r_t0_rb0` frame 0 (IDR) | 8160 | 8160, raster order | 8160 × 24 B | 123,563 B | 123,571 (−8) | 9: 5123, 10: 3037 | n/a |
| `r_t0_rb0` frame 1 (P) | 8160 | 8160 | 8160 × 24 B | 74,649 B | 74,656 (−7) | 0: 641, 1: 3917, 2: 284, 3: 324, 9: 1562, 10: 1432 | intra 36.7, inter 55.4, skip 7.9 %; I4 52 % of intra; 16×16 87 % of inter |
| `r_t1_rb1` frame 1 (P) | 8160 | 8160 | 8154 × 24 + **6 × 80 B** | 74,332 B | 74,343 (−11) | 0: 700, 1: 4883, 2: 356, 3: 452, **8: 6**, 9: 695, 10: 1068 | intra 21.6, inter 69.8, skip 8.6 %; I4 39 %; 16×16 86 %, 8×8 0 % |

- Types: 0 = skip, 1 = P16×16, 2/3 = 16×8/8×16, 8 = P8×8 (the 80-byte records), 9 = I4, 10 = I16.
  Every count matches mbstat.py's percentages to its rounding (CONFIRMED). Which of 2/3 is 16×8 is not
  settled.
- QP byte (11, or 67 in 80-byte records) = 30 for all 8160 MBs (the run's QP).
- Bits (u16 LE at 16, or 72 in 80-byte records) sum to `VLC_TOTAL_BYTES` minus 7–11 bytes, i.e. minus
  the slice header. Nothing is written after the last record.

## 2. `gxl-level42`

Stock → level42 → stock, three times; 10 frames, all IDR (`-g 1`), QP 30, 1080p.

| check | result |
|---|---|
| SPS | stock `67 42 00 28 f4 03 c0 11 3f 2a` (level_idc 40), level42 `67 42 00 2a …` (**level_idc 42**), 3/3 runs; nothing else in the SPS changes |
| bytes vs stock | every level42 stream differs from the reference stock stream `l42_s2a` in exactly **10 bytes**, at the 10 SPS copies (one before each IDR), `0x28` → `0x2a` |
| decode | 10/10 frames, 0 error lines, 0 timeouts, all 9 runs |
| decoded YUV | all 3 level42 runs give md5 `b5e66914…`, the same as 4 of the 6 stock runs |

Stock is **not** bit-exact run to run even with only IDR frames: `l42_s1a` (md5 `1913dd00…`, 1 byte
shorter) and `l42_s3a` (`116aa360…`, 18 bytes shorter) differ from the other stock runs. Both were the first
encode after a reload, but `l42_s2a` was too and matched. So the decoded-YUV equality holds where the
stock pair itself agrees. **CONFIRMED**: level42 changes only the level byte.

## 3. `gxl-heartbeat`

Phase A (sequence-only, then 1 and 2 frames, QP 30; readback after the last frame):

| run | SCRATCH_2 (VLC MB-done ISR) | SCRATCH_N (QDCT ISR) |
|---|---|---|
| stock, 1 IDR / IDR+P | 0 / 0 | 0 / 0 |
| heartbeat, 1 frame (IDR) | **8160** | **8160** |
| heartbeat, IDR + P (after the P frame) | **8160** | **8228** = 8160 + 68 |

- Sequence-only (the encode inside `load.sh`) passed for both blobs. All decodes clean.
- **CONFIRMED**: one VLC MB-done interrupt per MB, skipped MBs included (8160 = 120 × 68). On P frames
  the QDCT ISR runs 68 more times, once per MB row, which fits RE2 §2.1's bit-2 ME-row event (inferred).
- Idle PCs with the heartbeat blob: 0xa0f–0xa26, the main loop moved by the inserted words.

Phase B, overhead: stock → heartbeat → stock ×3, 120 frames, QP 38, HW3 best.

| | kbit/s | total time in the encode ioctl, 120 frames | mean per P frame |
|---|---|---|---|
| stock (6 runs) | 7637–7654 | 3486.0–3490.1 ms | 29.334–29.369 ms |
| heartbeat (3 runs) | 7646–7649 | 3488.4–3489.9 ms | 29.355–29.368 ms |

**CONFIRMED**: no measurable overhead (inside the stock spread; 34.4 fps both). VMAF is unchanged too:
heartbeat 74.48–74.50, stock 74.44–74.54.

Phase C, the `ME_SKIP_LINE = 0` timeout (TUNING `r_skipline0`: QP 38, `-T 1`, skip0 0x40, `0x1f4d=0`).
Before each run a detached dead-man (`deadman.sh`, `setsid nohup`, 120 s) was armed. It reloads stock,
or reboots if `rmmod` fails, unless the test writes its marker after a post-recovery 2-frame encode
passes. It was never needed: both logs say "marker present, nothing to do".

| blob | timed out at | dmesg | stall |
|---|---|---|---|
| stock | frame 11 (P) | `mb info 0x800f05c1 status 0x5 dct 0x0 vlc 0x800000ef me 0x2114077d pc 0x5c3`, then pc 0x5c4 0x5c5 0x5c3 | `pcwhere`: 1475–1477, `mb_done_P`, polling `VLC_STATUS_CTRL[31:28]` while it is 8 |
| heartbeat | frame 7 (P) | `mb info 0x10410681 … vlc 0x800000ef me 0x21100775 pc 0x5c7 debug 0x1ee1`, `scratch_n 0x1f22`, pc 0x5c7 0x5c6 0x5c7 | `pcwhere --map`: patched 1478/1479 = stock 1475/1476, the same loop |

- With the heartbeat: VLC had finished **7905 MBs** (0x1ee1) = row 65, column 105 of 68 × 120, so it stalled
  on MB (105, 65), 255 MBs before the end of the frame. `SCRATCH_N − SCRATCH_2` = 65.
- Inferred from the phase A pattern (N = MBs + one per finished ME row): QDCT had also done 7905 MBs, and
  ME had finished 65 rows. So VLC, QDCT and ME stopped together near the bottom of the picture, and the
  ucode waits in `mb_done_P` for VLC to leave state 8. Not checked: whether `ME_SKIP_LINE = 0` disables the
  last rows' search or the stall depends on content.
- The timeout frame is not deterministic: frame 4 in HW3, 11 and 7 here, same input.
- Both recoveries worked: light reset, `rmmod`, `insmod` of stock, a one-frame and a two-frame encode.
- `OVR-MISMATCH` in these two log lines is expected: `ovr_applied` also counts the P frame that timed out,
  which has no CSV row.

## 4. `gxl-mesub-refmv4`

Stock → refmv4 → stock ×3; each leg runs q39, q41 and CBR 6000 (`-b 6000 -r 30 -Q 18:46`, start QP 30),
120 frames, HW3 best. Readback after frame 1: stock `ME_SUB_REF_MV_CTL` = 0x0235120e, refmv4 = **0x0435120e**
(CONFIRMED that the patch reaches the register). All 27 runs: 0 decode errors, 0 timeouts, 120/120 frames,
`ovr_applied` 118/118.

| point | set | kbit/s mean (range) | VMAF mean (range) | PSNR | SSIM | skip % | enc fps |
|---|---|---|---|---|---|---|---|
| q39 | stock (6) | 7270 (7265–7274) | 72.69 (72.67–72.72) | 33.99 | 0.923 | 42.1 | 34.2 |
| q39 | refmv4 (3) | 7268 (7266–7269) | 72.75 (72.72–72.78) | 34.00 | 0.923 | 42.1 | 34.3 |
| q41 | stock (6) | 6533 (6525–6539) | 67.30 (67.27–67.33) | 33.21 | 0.910 | 41.5 | 33.9 |
| q41 | refmv4 (3) | 6532 (6527–6535) | 67.40 (67.35–67.49) | 33.21 | 0.910 | 41.4 | 33.9 |
| CBR 6000 | stock (6) | 6833 (6820–6843) | 64.43 (64.36–64.49) | 32.86 | 0.896 | 38.0 | 34.2 |
| CBR 6000 | refmv4 (3) | 6828 (6814–6841) | 64.39 (64.28–64.50) | 32.86 | 0.896 | 38.0 | 34.0 |

Equal-VMAF rate (q39–q41 curve): VMAF 68: 6625 → 6610 kbit/s (−0.22%); VMAF 70: −0.18%; VMAF 72: −0.15%.
The VMAF gain at fixed QP (+0.06 at q39, +0.10 at q41) is two to three times the stock spread, so a real
but tiny effect is possible. It is far too small to matter, and CBR shows nothing.

## 5. `gxl-mesub-host` and the ME_SUB sweep

### 5a. Control: the patched blob with the 7 stock values written by the host

Stock (HW3 best) → mesub-host (HW3 best + `0x1f59=0x00005333 0x1f5a=0x0235120e 0x1f5b=0x50200000
0x1f5c=0xc0600040 0x1f5d=0x60205018 0x1f5e=0x30090603 0x1f5f=0x0700c013`, 9 of 16 override slots) → stock,
three times, q39/q40/q41, 120 frames. 27 runs, all clean.

| QP | set | kbit/s mean (range) | VMAF mean (range) | PSNR | skip % | enc fps |
|---|---|---|---|---|---|---|
| 39 | stock (6) | 7268.5 (7263–7272) | 72.72 (72.66–72.78) | 33.995 | 42.1 | 34.3 |
| 39 | mesub-host + stock values (3) | 7269.7 (7266–7275) | 72.72 (72.71–72.74) | 33.992 | 42.1 | 34.2 |
| 40 | stock (6) | 6805.7 (6802–6810) | 69.79 (69.74–69.82) | 33.555 | 42.2 | 34.1 |
| 40 | mesub-host + stock values (3) | 6810.0 (6804–6813) | 69.80 (69.79–69.83) | 33.554 | 42.1 | 34.0 |
| 41 | stock (6) | 6534.7 (6532–6540) | 67.31 (67.25–67.40) | 33.213 | 41.5 | 33.9 |
| 41 | mesub-host + stock values (3) | 6533.3 (6531–6535) | 67.32 (67.30–67.32) | 33.212 | 41.4 | 33.9 |

- The gate (`gate.py`, run on the stick before the sweep could start) passed. Every patched value was
  inside the stock range widened by the stock spread, for kbit/s and PSNR. Every patched run read back
  all 7 registers equal to the stock constants after the frame, and had `ovr_applied` = P encodes (118).
  VMAF, scored afterwards on the Mac, agrees within 0.01.
- On stock, the 7 registers read 0 before the first P frame and the stock constants after it. With the
  patched blob, the host values are there before and after. **CONFIRMED**: the patch hands these
  registers to the host, and the patched control is equivalent to stock.
- Not tested: whether the registers survive between frames without the host's per-frame write. The
  override hook writes them before every P frame, so it does not matter here.

### 5b. One field at a time (q40, 120 frames, one load of the patched blob)

The other six registers stayed at stock. A patched control ran before every block of 5 (6 controls in
total). "Rate vs control" is the run's kbit/s against the control curve (mean of the 3 control runs at each
of q39/q40/q41: 7270/72.72, 6810/69.80, 6533/67.32) at the run's own VMAF.

| field (stock → test) | run | kbit/s | VMAF | rate vs control |
|---|---|---|---|---|
| control ×6 | `msw_ctl1-6` | 6806–6817 | 69.72–69.88 | −0.12 … +0.16% |
| MERGE_CTL [11:0] 0x333 → 0x000 | `merge0` | **timeout on the first P frame** | | — |
| MERGE_CTL [11:0] 0x333 → 0x777 | `merge7` | 6807 | 69.80 | −0.03% |
| REF_MV_CTL [27:24] 2 → 4 (= refmv4) | `rmv4` | 6809 | 69.79 | +0.01% |
| REF_MV_CTL [27:24] 2 → 0 | `rmv0` | 6807 | 69.76 | +0.03% |
| REF_MV_CTL [19:16] 5 → 0xa | `rmv19a` | 6806 | 69.79 | −0.03% |
| REF_MV_CTL [15:8] 0x12 → 0x24 | `rmv15x24` | 6808 | 69.81 | −0.03% |
| REF_MV_CTL [7:0] 0x0e → 0x1c | `rmv7x1c` | 6807 | 69.84 | −0.12% |
| REF_MV_CTL [23:20] 3 → 6 | `rmv23x6` | 6806 | 69.81 | −0.06% |
| ANY_WEIGHT_SAD [31:24] 0x50 → 0x00 | `any31x00` | 6807 | 69.86 | −0.18% |
| ANY_WEIGHT_SAD [31:24] 0x50 → 0xa0 | `any31xa0` | 6808 | 69.86 | −0.15% |
| ANY_WEIGHT_SAD [23:16] 0x20 → 0x00 | `any23x00` | 6802 | 69.77 | −0.06% |
| ANY_WEIGHT_SAD [23:16] 0x20 → 0x40 | `any23x40` | 6810 | 69.87 | −0.14% |
| FIX_SAD [31:24] 0xc0 → 0x60 | `fix31x60` | 6814 | 69.78 | +0.10% |
| FIX_SAD [31:24] 0xc0 → 0xff | `fix31xff` | 6808 | 69.89 | −0.22% |
| FIX_SAD [7:0] 0x40 → 0x10 | `fix7x10` | 6808 | 69.82 | −0.07% |
| FIX_SAD [7:0] 0x40 → 0x80 | `fix7x80` | 6808 | 69.86 | −0.15% |
| FIX_MIN_SAD all bytes halved (0x30102808) | `fmin_half` | 6812 | 69.72 | +0.17% |
| FIX_MIN_SAD all bytes doubled (0xc040a030) | `fmin_dbl` | 6808 | 69.76 | +0.05% |
| SNAP_GLITCH [31:24] 0x30 → 0x00 | `snap31x00` | 6809 | 69.84 | −0.09% |
| SNAP_GLITCH [15:4] 0x060 → 0x000 | `snap15x00` | 6813 | 69.84 | −0.03% |
| ACT_CTL [19:8] 0x0c0 → 0x000 | `act19x00` | 6806 | 69.87 | −0.20% |
| ACT_CTL [19:8] 0x0c0 → 0x180 | `act19x180` | 6806 | 69.80 | −0.05% |
| ACT_CTL [4] 1 → 0 | `act4x0` | 6806 | 69.84 | −0.14% |

- Field boundaries come from the stock ucode's `ins` widths at @616–685. Their meanings are not known.
- Every readback after the frame showed the tested value (the stick's `results.jsonl`, `rb_after`
  indices 35–41). `ovr_applied` = 118 = P encodes in every completed run.
- PSNR 33.548–33.565 and MB mix 25.1–25.2 / 32.6–32.8 / 42.1–42.2 % in every completed run, the same as the
  controls.
- **CONFIRMED**: no tested ME_SUB field moves rate or quality measurably. The tests span −0.22…+0.17%
  and the six identical controls span −0.12…+0.16%, because control VMAF alone varies 69.72–69.88. So there is no ME_SUB winner to
  confirm on the full clip, and nothing here gets closer to 8243 kbit/s at VMAF 73.9.
- `MERGE_CTL[11:0] = 0` hangs the encoder: `mb info 0x1000003f status 0x5 dct 0x50000000 vlc 0x800000ef
  me 0x61120779 pc 0x5c3`. That is the same `mb_done_P` loop (1475–1477) as `ME_SKIP_LINE = 0`. The
  harness recovered, reloaded the patched blob, and the sweep went on. So the hardware does read at
  least this register (CONFIRMED), and a zero there is unsafe.
- Inferred: on this content and at this QP, the sub-pel/merge stage these registers tune is not what
  limits the encoder. HW3 found the limit in the mode decision and skip thresholds.

## 6. The 6000 kbit/s CBR win bar (full 600-frame clip)

CBR `-b 6000 -r 30`, GOP 60, start QP 30, with the same QP cap for both settings.
T0 = henc's old table, no overrides (the REPORT.md path). Best = HW3 best. 8 runs, 600/600 frames decoded,
0 decode errors, 0 timeouts, `ovr_applied` 590 = P encodes.

| qmax | T0 kbit/s | T0 VMAF / PSNR / SSIM | best kbit/s | best VMAF / PSNR / SSIM | best: P frames at qmax | VBV overflows T0 / best |
|---|---|---|---|---|---|---|
| 40 | 10261 | 73.89 / 33.73 / 0.9265 | **8060** | **73.75** / 33.68 / 0.9205 | 80.5% | 473 / 260 |
| 42 | 9837 | 68.08 / 32.92 / 0.9077 | 7554 | 70.17 / 33.21 / 0.9083 | 74.1% | 477 / 251 |
| 44 | 9701 | 62.11 / 32.20 / 0.8834 | 7316 | 66.40 / 32.77 / 0.8937 | 70.7% | 501 / 246 |
| 46 | 9628 | 56.97 / 31.34 / 0.8593 | 7202 | 63.13 / 32.26 / 0.8795 | 69.5% | 516 / 243 |

- **The win bar is not met.** No setting tested in HW7 delivers ≤6300 kbit/s at VMAF ≥73.9 at a 6000 kbit/s
  target. The closest is HW3 best with qmax 40: **8060 kbit/s at VMAF 73.75**, 1.34× the target and just
  under the VMAF bar. Raising qmax lowers the rate but VMAF falls faster; at qmax 46 it is 7202 kbit/s at VMAF 63.1.
- Best is better than T0 at every equal qmax: 21–25% fewer bits and higher VMAF from qmax 42 up (about
  equal VMAF at qmax 40). T0 pins 98–99% of P frames at the cap.
- Both HW3 reference points reproduce to the kbit/s: T0 qmax 40 = 10261 (REPORT.md 10264–10266, VMAF 73.87),
  best qmax 46 = 7202 (TUNING.md 7203, VMAF 63.11).
- So the qmax-46 CBR operating point in TUNING.md is the low-quality end of the curve, as an independent
  review suspected. qmax 40 is the better choice for this content.
- Nothing from §§2–5 moves this table: refmv4 and every ME_SUB value are RD-neutral within ±0.2%, so no full-clip
  confirmation (a script was written but not run) was needed.

## 7. Extra: SAD-weighted MB-level targets

- **What:** henc `-A kbps` (added for these experiments) recomputes the ucode's 240 region targets (6×6 MBs) before
  every frame from the previous frame's per-MB dump. It does what the vendor's `Prepare_CBR_BitsTable`
  does: each region gets the frame budget in proportion to its summed `final_sad`, the chosen mode's SAD
  minus that mode's cost, floored at 0.
- **Setup:** `-I 4` (added for these experiments, second set only) gives a frame 4× the budget when it is an IDR. The
  first IDR gets it from a 4×-target `-K` file. Ucode RC on (`SCRATCH_G` 0x8c020004, `SCRATCH_J`
  0x00060006, every frame), tables QP 38 + (t − 8) from `mkcbr.py`, plus HW3 best. 120 frames.
- **Check that it ran (CONFIRMED):** the targets used by frame 1 range
  72–3216 (8.8 B/MB) and sum to 37,500 B/frame at 9000 kbit/s. The uniform control has 1176 everywhere.
- **Comparison:** the fixed-QP curve for the same 120 frames, stock blob plus HW3 best, is the mean of the
  paired stock runs: q38 7646/74.49, q39 7268/72.72, q40 6806/69.79, q41 6535/67.31.

| run | target | kbit/s | VMAF (min) | PSNR | fixed-QP rate at that VMAF | vs fixed QP |
|---|---|---|---|---|---|---|
| uniform (TUNING idea 1) | 6000 / 7500 / 9000 | 7679 / 8584 / 9564 | 62.73 / 65.00 / 67.34 (≈48.7) | 32.59 / 33.01 / 33.36 | – / – / 6538 | – / – / **+46%** |
| SAD-weighted | 6000 / 7500 / 9000 | 6670 / 7642 / 8943 | 62.37 / 67.57 / 72.64 (≈48.7) | 32.54 / 33.34 / 34.11 | – / 6562 / 7256 | – / **+16%** / **+23%** |
| SAD-weighted, IDR ×4 | 7500 / 9000 / 10500 | 7924 / 9258 / 10572 | 69.81 / 74.72 / 78.37 (57.7–64.1) | 33.68 / 34.43 / 35.06 | 6808 / ≈7710* / – | **+16%** / ≈+20%* / – |

\* above the q38 point; extrapolated with TUNING's 120-frame q34 point (11660/85.43), which was not re-run here.

- **CONFIRMED:** SAD weighting is much better than uniform targets: at 9000 kbit/s it scores +5.3 VMAF
  for 6.5% fewer bits.
- **CONFIRMED:** it is still 16–23% worse than plain fixed QP with frame-level control on this clip. The
  IDR ×4 budget lifts the minimum VMAF from 48.7 to 57.7–64.1 but does not change the gap.
- So the MB-level RC cannot help the 6000 kbit/s bar in this form. The 600-frame confirmation was
  skipped because the 120-frame screen already loses.
- Inferred: the per-MB QP swings (tables span QP 30–45 and move every 2 MBs) cost more than the
  reallocation gains. Not tested: a narrower table span (e.g. ±2 QP), other region sizes, and the
  vendor's per-table cost shaping together with SAD targets.

## 8. Rollback evidence

- Afterwards: amvenc not loaded, no autoload installed, `/lib/firmware/amvenc/` holds only the stock
  `h264_enc_mc_gxl.bin` (sha256 `9a2a1e62…6684`), test media and outputs deleted, no reboot needed.
- Five forced or accidental encoder timeouts happened in total: two `ME_SKIP_LINE = 0` in §3, two more in
  the repeat below, and `MERGE_CTL[11:0] = 0` in §5. Every one recovered with the driver's light reset and
  a module reload. No dead-man fired.

Repeat of the heartbeat timeout, with the same dead-man:

| run | VLC MBs done (`debug`) | stall MB (x, y) | `SCRATCH_N − debug` | `VLC_MB_INFO` | PCs |
|---|---|---|---|---|---|
| `hbC_hb` (§3) | 7905 | (105, 65) | 65 | 0x10**41**0681 | 0x5c6/0x5c7 |
| `hbC2_hb_r1` | 7039 | (79, 58) | 58 | 0x80**3a**04e2 | 0x5c6–0x5c9 |
| `hbC2_hb_r2` | 6990 | (30, 58) | 58 | 0x80**3a**01d1 | 0x5c6/0x5c7 |

- **CONFIRMED**: the stall position moves from run to run (rows 58–65 here; the stock runs show rows 15
  and 59 in `VLC_MB_INFO`). The PCs are always the `mb_done_P` wait on `VLC_STATUS_CTRL` (patched
  1478–1481 = stock 1475–1478: the 1475–1477 poll loop and the word after it).
- `SCRATCH_N − debug` equals the stall row each time, which fits "ME has finished every row above the
  stall".
- Inferred from three matches: `VLC_MB_INFO[23:16]` is the MB row, and `[15:4]` is the column of the last
  MB VLC finished. With that reading, the stock runs stalled at (93, 15) here and (95, 59) in HW3.

## Commands

Build a patched blob:

```
python3 re/tools/fwpatch.py apply firmware/h264_enc_mc_gxl.bin re/patches/gxl-X.patch -o gxl-X.bin
```

On the stick, the harness loaded each blob with `load.sh` and ran each encode through `run.sh` with the
expected firmware name, QP, register overrides and frame count. `vmaf_mac.sh` rescored the outputs,
`analyze.py` joined the two records and `dumpchk.py` walked the per-MB dumps.

## Not done / limits

- `gxl-nop-sadctl0-w2482` was not run, as an independent review recommended.
- No VB-full forced timeout. The heartbeat was tested on the `ME_SKIP_LINE = 0` stall only.
- ME_SUB: one field at a time, one QP (40), 120 frames, two values per field at most. Combinations, other
  QPs and other content were not tried. The field meanings are unknown.
- R2 is not an ISA result (see §1).
- Equal-VMAF rates are interpolations between measured points. The 120-frame curves use the mean of
  paired stock runs, and there is a single SAD point above q38 (marked in §7).
- henc changed between chains in options that only act when passed, not in default behaviour.
  Binaries: chain 1 `1aea946d…`, chain 2 `4dad7a08…`, chain 3 `5971f810…`.
- The h264 outputs and VMAF JSONs are not kept. The metrics manifest (not published) holds their
  sha256 and pooled metrics, and analyze.py checked every sha256 against the stick's record.
