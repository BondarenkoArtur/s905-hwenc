# Host-side tuning of the GXL encoder's intra/inter and skip decisions (2026-11-27)

**Result: the win bar is not met. There is a real improvement, and the matrix is reproducible.**

The two changes below lower the bitrate needed for the same quality on fast-motion 1080p by **about 21%**:
- fill the CBR table in the vendor layout;
- raise one skip threshold and one motion-search early-stop threshold.

Measured on the full 600-frame CS:GO 1080p clip, QP curve, VMAF 73.9: **8.24 Mbit/s instead of 10.43**.
The encoder also gets about 6% faster (31.4-31.8 fps instead of 29.7-29.8).

At a **6000 kbit/s CBR target**, the best setting still sends **7203 kbit/s, at VMAF 63.1**.
The bar was ≤6300 kbit/s and VMAF ≥73.9. The old path sends 10266 kbit/s at VMAF 73.9.
So on this clip the hardware still cannot reach 6 Mbit/s at the old quality.

No setting gave a decode error. One setting caused a frame timeout (`ME_SKIP_LINE` = 0), and the known-good recovery passed.

All numbers are measured on the stick (S905L, Linux 6.12.114-ophub, stock ucode `h264_enc_mc_gxl.bin` sha256 `9a2a1e62…`).
VMAF v0.6.1, PSNR (6Y+U+V)/8 and SSIM were computed on the Mac (libvmaf 3.2.1) against the decoded x264 mezzanine.

## What was found

1. **The mode decision is hardware.** The IE/ME comparator decides, using six per-MB costs: I4, I16, ME, and the three F-zero thresholds.
   The ucode copies these from the host's CBR table in DRAM into `IE_WEIGHT`, `SAD_CONTROL_0/1`, `ME_WEIGHT` and `V3_F_ZERO_CTL_0/1`.
   - The copy happens during the frame, so host writes to those registers are overwritten.
   - Opposite cost changes move P-frame intra from 0% to 98%.
   - See the discriminator sweep below. The firmware RE (RE-REPORT §8, RE2-REPORT §3) reached the same conclusion statically.
2. **henc's table was wrong.** It, like devkeviny/meson-gxl-codecs, filled the whole table with the QP byte.
   That made every cost `QP·0x0101`, which is `0x2a2a` at QP 42, so the vendor's bias towards inter was lost.
   The vendor layout (`-T 1`) cuts fixed-QP-42 bitrate by 16% on the 120-frame clip and by 16% on the full clip, at about −1 VMAF.
3. **Skip is the real floor.** Forcing all-inter does not lower the bitrate: 7.9-8.0 Mbit/s against 7.55 for the mixed vendor default.
   The old path skips only 7-10% of MBs at QP 42. The lever that moves skip is `V3_SKIP_CONTROL[11:0]` (v3 force_skip_sad_0, vendor 0x10):
   at 0x40, skip goes from 10% to 40% at QP 42.
4. **One ME early-stop threshold improves quality at equal bits.** `ME_SAD_ENOUGH_01` (vendor 0x4000, i.e. enough_1=4, enough_0=0) set to `0x00080040`
   (enough_1=0x80, enough_0=0x40) gives +0.5…+1.5 VMAF at the same bitrate.
5. **Everything else tested is neutral or worse.** This includes:
   - the F-zero thresholds (no effect up to +0x3000);
   - the `V4_FORCE_SKIP_CFG` skip SAD (neutral; 0xfff is slightly worse);
   - `V3_SKIP_CONTROL[23:12]`, `V3_L2_SKIP_WEIGHT`, `V3_L1_SKIP_MAX_SAD`;
   - `ME_MV_MERGE_CTL`, `ME_STEP0_CLOSE_MV` and `ADV_MV_CTL0/1`;
   - relative I/ME cost shifts on top of the skip change: they move the mix, but the RD points sit on or below the reference curve.
   - `ME_SAD_ENOUGH_23` = `0x00200100` gives **50 fps instead of 35** at QP 38, for +1.6% bits and +0.4 VMAF. It is useful if speed matters.
6. **The ucode's MB-level CBR (RE2 idea 1) works but doesn't help.** It is now on, with `mkcbr.py` tables and region targets.
   - The RE2 R3 readback shows it running: `SCRATCH_H` accumulates the target, 0x61ba00 >> 8 = 25,018 B/frame.
   - It pegs at table 15 (QP 45, `V4_FORCE_SKIP_CFG[31:26]` = 45), because the target is below the floor.
   - The result is worse RD than fixed QP: 7958 kbit/s at VMAF 61.6.
   - Idea 4 (higher costs on tables 12-15) reaches 6589 kbit/s at VMAF 61.3, combined with the best registers. That is also below the frame-level curve (VMAF 65 at 6337 kbit/s).

## Win-bar check (full 600-frame CS:GO 1080p)

| Setting | CBR 6000: actual kbit/s | VMAF | enc fps | QP curve: kbit/s for VMAF 73.9 (interpolated q38-q42) | for VMAF 70 |
|---|---|---|---|---|---|
| T0: old table (REPORT.md baseline) | 10266 | 73.87 | 29.8 | 10432 | 10023 |
| T1: vendor table | 7673 | 57.88 | 29.6 | 9409 | 8730 |
| T1 + skip0 0x40 | 7273 | 61.88 | 32.3 | 8684 | 8003 |
| **T1 + skip0 0x40 + SAD_ENOUGH_01 0x00080040** | **7203** | **63.11** | **31.6** | **8243 (−21%)** | **7585 (−24%)** |
| win bar | ≤ 6300 | ≥ 73.9 | ≥ 27 | | |

- CBR runs: `henc -b 6000 -g 60`, QP range 18..40 for T0 (the REPORT setting) and 18..46 for the others.
- The new settings pin at QP 46 on most frames, because the target is below what the encoder can reach at that QP.
- Zero decode errors and zero timeouts in all 12 runs. P-frame skip goes from 6.9% (T0) to 28.3% (best).

How to use the best setting (old behaviour is the default for every knob):

```
sudo insmod kmod/amvenc.ko ovr_reg=0x1f6c,0x1f50 ovr_val=0x40,0x00080040 ovr_mask=0xfff,0xffffffff
sudo tool/henc ... -T 1 -Q 18:46
```

`ovr_on` = 1 (the default) applies the overrides to P frames only.

## Method

- **Input**:
  - 120-frame sweeps: the first 120 frames of the CS:GO 1080p30 mezzanine as raw NV12 (sha256 `8528f748…`).
  - Confirmation: the full 600 frames, decoded from `csgo_1080.mkv` (`1a6c19c7…`) and piped in.
  - GOP 60 (2 s). Fixed QP unless the run says `-b`.
- **Module**: `amvenc.ko` with the tuning hook (the tuning-hook build; a later change adds four readback registers for the idea-1 runs).
  - `ovr_reg/ovr_val/ovr_mask` write registers right before `ENCODER_STATUS = cmd`, after all vendor per-frame programming.
  - `rb_before`/`rb_after` read 24 (later 28) registers just before start and just after the frame for frame `rb_frame` (1, the first P frame).
  - All defaults keep the old behaviour.
- **henc** (`tool/henc.c`):
  - `-T 1` fills the CBR table in the vendor layout. `-C i4,i16,me,fz_i4,fz_i16,fz_me` sets the six costs.
  - `-K file` loads a whole prebuilt CBR buffer (idea 1).
  - The vendor's `ConvertTable2Risc` u16 reversal is done in henc.
- **Harness** (shell scripts, not published): one script call is one run.
  - It writes the overrides through sysfs, then encodes under `timeout 10` (90 s for 600 frames). The driver's per-frame timeout is 2 s.
  - It logs one JSON line per run: bitrate, encoder fps, MB mix, readbacks, timeouts.
  - On any failure it unloads, reloads the known-good module, and passes a one-frame encode. If that fails, it stops with BLOCKED. There is no retry.
- **Measures**:
  - MB mix: P frames only, from ffmpeg `-debug mb_type` with single-threaded decode (`tool/mbstat.py`).
  - Decode errors: `ffmpeg -v error` lines.
  - fps: time inside the encode ioctl.
  - VMAF/PSNR/SSIM and RD interpolation: Mac-side scripts.
- **Repeatability**: three baseline repeats at QP 42.
  - T0: 9024-9032 kbit/s, VMAF 65.98-66.05.
  - T1: 7551-7558 kbit/s, VMAF 64.87-64.98.
  - So differences below about 0.2% in bitrate and 0.1 in VMAF are noise.

## Register manifest

"Default" is the readback just before the first P frame's start, on the vendor path.
"Owner" is who sets the value the hardware uses during the frame, from readback before and after the frame, and agreeing with the RE reports.

| Register (addr) | Default | Fields (vendor source) | Owner during the frame | Tested | Effect |
|---|---|---|---|---|---|
| IE_WEIGHT (0x1f35) | 0x05600655 | [31:16] I16 cost, [15:0] I4 cost | **ucode, from CBR table** u16 1/0 | via table: I4 0x655..0xf000, I16 0x560..0xf000 | strong: intra 0-54% |
| SAD_CONTROL_0 (0x1f3a) | 0x05600655 | same values as IE_WEIGHT | ucode, table | via table | (coupled with IE_WEIGHT) |
| ME_WEIGHT (0x1f60) | 0x00000520 | [15:0] ME cost | ucode, table u16 2 | via table: 0x100..0xf000 | strong: intra 3-98% |
| SAD_CONTROL_1 (0x1f3b) | 0x00000520 | [15:0] ME offset; shifts cleared by the CBR path | ucode, table | via table | (coupled with ME_WEIGHT) |
| V3_F_ZERO_CTL_0 (0x1f74) | 0x05700675 | [31:16] FZ_I16, [15:0] FZ_I4 | ucode, table u16 4/3 | +0x400..+0x1000 | none |
| V3_F_ZERO_CTL_1 (0x1f75) | 0x00030530 | [15:0] FZ_ME | ucode, table u16 5 | +0x100..+0x3000 | none |
| V4_FORCE_SKIP_CFG (0x1f7b) | 0xaaa56000 at QP 42 | [31:26]/[25:20] QP (ucode writes the table-average QP), [11:0] force_skip_sad | [31:20] ucode; [11:0] host (sticks) | [11:0] 0x40..0xfff | none; 0xfff +1% bits |
| **V3_SKIP_CONTROL (0x1f6c)** | 0x98060010 | [31] enable, [28] mv_sad_weight, [27] ipred_type, [23:12] force_skip_sad_1 (0x60), **[11:0] force_skip_sad_0 (0x10)** | host (sticks) | [11:0] 0x20..0xfff; [23:12] 0x180..0xfff | **[11:0]: strong** (skip 10→56%); [23:12]: none |
| V3_SKIP_WEIGHT (0x1f70) | 0x00080010 | weight_1, weight_0 | host | not swept (out of time) | — |
| V3_L1_SKIP_MAX_SAD (0x1f71) | 0x00000006 | [31:16] f_skip_max, [15:0] skip_max | host | 0x20, 0x100, 0x400 | ≤0.2% |
| V3_L2_SKIP_WEIGHT (0x1f72) | 0x02500003 | [27:16] force_skip_sad_2 (0x250), weight_2 | host | 0x940, 0xfff | none |
| ME_MV_MERGE_CTL (0x1f55) | 0xff4ab080 | merge enables, mv_diff_16/8, [11:0] min_sad | host | 0, min_sad 0x200 | none |
| ME_STEP0_CLOSE_MV (0x1f52) | 0x00040042 | big_sad, close_mv_y/x | host | 0 | none |
| **ME_SAD_ENOUGH_01 (0x1f50)** | 0x00004000 | [23:12] enough_1 (4), [11:0] enough_0 (0) | host | 0x00080040, 0x00200100, 0x00800400 | **+0.5…+1.5 VMAF at equal bits** |
| ME_SAD_ENOUGH_23 (0x1f51) | 0x00020011 | [23:12] adv_mv_8x8_enough (0x20), [11:0] enough_2 (0x11) | host | 0x00200100 | **+40% fps**, +1.6% bits |
| ADV_MV_CTL0 (0x1f69) | 0xc2403000 | large_16x8/8x16, [27:16] 8x8 weight (0x240), [15:0] 4x4x4 weight | host | 8x8 weight 0xfff | none |
| ADV_MV_CTL1 (0x1f6a) | 0x008080e0 | [31:16] 16x16 weight (0x80), [15] large_16x16, [14:0] 16x8 weight (0xe0) | host | 16x16 w 0; 16x8 w 0x400 | ≤ −0.3 VMAF |
| ME_SKIP_LINE (0x1f4d) | 0x08202000 | step_3/2/1/0 skip lines | host | 0 | **timeout at frame 4** (recovered) |
| SCRATCH_D, IE_ME_MB_TYPE (0x1acd) | 0xffff00ff (P) | AUTO skip run / MB types | host | not needed (decision moved without it) | — |
| SCRATCH_G/J (0x1ad0/0x1ad3) | 0x8c020004 / 0x00100009 | CBR_CTL / region size | host → ucode RC state | mkcbr values | idea 1 below |
| QDCT_ADV_CONFIG, VLC_ADV_CONFIG, IE_CONTROL, ME_SUB_* | — | — | ucode rewrites per P picture (readback and RE) | not swept | — |

All 124 override readbacks were logged (not published). Every override of a host-owned register
read back unchanged after the frame. ME_SUB_* were not swept: per the RE (ASM-REPORT §5d), the stock ucode rewrites them from constants, so a null result there would not be evidence.

## Sweep tables

The columns are the same in every table:
- QP; overrides (`reg=val/mask`) and henc table arguments;
- the measured bitrate;
- VMAF mean and minimum, PSNR and SSIM (Mac, against the mezzanine);
- the P-frame MB mix;
- encoder fps;
- decode-error lines and driver timeouts.

`*` marks the base1-3 MB mix, which is from a re-run of `mbstat.py` after a parser fix. The jsonl has zeros from the first parse.

### Sweep 1 and discriminator (120 frames, QP 42 unless stated)

| Run | QP | Overrides / henc table | kbit/s | VMAF mean / min | intra % | inter % | skip % | PSNR | SSIM | enc fps | dec err / timeouts |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base1 | 42 | - (T0) | 9032 | 65.98 / 56.7 | 54.1* | 38.0* | 7.9* | 33.03 | 0.9118 | 30.1 | 0/0 |
| base2 | 42 | - (T0) | 9024 | 66.05 / 56.6 | 54.0* | 38.0* | 8.0* | 33.04 | 0.9119 | 30.2 | 0/0 |
| base3 | 42 | - (T0) | 9027 | 66.01 / 56.7 | 54.0* | 38.0* | 8.0* | 33.03 | 0.9118 | 30.2 | 0/0 |
| vend1 | 42 | - -T 1 | 7552 | 64.87 / 57.7 | 30.6 | 59.5 | 10.0 | 32.79 | 0.9092 | 30.1 | 0/0 |
| vend2 | 42 | - -T 1 | 7558 | 64.97 / 57.7 | 30.6 | 59.4 | 10.0 | 32.79 | 0.9093 | 30.1 | 0/0 |
| vend3 | 42 | - -T 1 | 7551 | 64.98 / 57.7 | 30.5 | 59.5 | 10.0 | 32.79 | 0.9093 | 30.1 | 0/0 |
| Ihigh | 42 | - -C 0x3000,0x3000,0x520,0x3020,0x3010,0x530 | 7911 | 59.19 / 54.0 | 0.2 | 92.3 | 7.5 | 31.72 | 0.8859 | 29.5 | 0/0 |
| Ivhigh | 42 | - -C 0xf000,0xf000,0x520,0xf020,0xf010,0x530 | 8015 | 59.01 / 53.9 | 0.0 | 92.6 | 7.4 | 31.69 | 0.8856 | 29.5 | 0/0 |
| MEhigh | 42 | - -C 0x655,0x560,0x3000,0x675,0x570,0x3010 | 11931 | 65.24 / 57.7 | 98.2 | 0.0 | 1.7 | 33.06 | 0.9058 | 30.0 | 0/0 |
| MEvhigh | 42 | - -C 0x655,0x560,0xf000,0x675,0x570,0xf010 | 11931 | 65.24 / 57.7 | 98.2 | 0.0 | 1.7 | 33.06 | 0.9058 | 30.1 | 0/0 |
| MElow | 42 | - -C 0x655,0x560,0x100,0x675,0x570,0x110 | 12085 | 62.94 / 57.7 | 2.8 | 89.1 | 8.1 | 32.15 | 0.9006 | 27.7 | 0/0 |
| vq30 | 30 | - -T 1 | 18082 | 95.82 / 87.1 | 22.2 | 65.0 | 12.8 | 38.46 | 0.9805 | 30.5 | 0/0 |
| vq34 | 34 | - -T 1 | 12423 | 86.79 / 79.9 | 23.6 | 64.4 | 12.0 | 36.36 | 0.9633 | 30.3 | 0/0 |
| vq38 | 38 | - -T 1 | 8992 | 75.30 / 69.2 | 26.5 | 62.6 | 10.9 | 34.37 | 0.9373 | 30.2 | 0/0 |
| vq46 | 46 | - -T 1 | 7151 | 54.80 / 46.2 | 37.6 | 53.5 | 8.9 | 31.34 | 0.8754 | 30.0 | 0/0 |
| vq51 | 51 | - -T 1 | 7195 | 41.38 / 33.8 | 47.2 | 44.8 | 8.0 | 29.53 | 0.8206 | 29.9 | 0/0 |
| fzme_0x100 | 42 | - -C 0x655,0x560,0x520,0x675,0x570,0x630 | 7554 | 64.90 / 57.7 | 30.5 | 59.5 | 10.0 | 32.79 | 0.9092 | 30.1 | 0/0 |
| fzme_0x400 | 42 | - -C 0x655,0x560,0x520,0x675,0x570,0x930 | 7559 | 64.98 / 57.7 | 30.6 | 59.4 | 10.0 | 32.80 | 0.9093 | 30.1 | 0/0 |
| fzme_0x1000 | 42 | - -C 0x655,0x560,0x520,0x675,0x570,0x1530 | 7551 | 64.98 / 57.7 | 30.6 | 59.4 | 10.0 | 32.79 | 0.9093 | 30.1 | 0/0 |
| fzme_0x3000 | 42 | - -C 0x655,0x560,0x520,0x675,0x570,0x3530 | 7558 | 64.97 / 57.7 | 30.6 | 59.4 | 10.0 | 32.80 | 0.9093 | 30.1 | 0/0 |
| fzi4_0x400 | 42 | - -C 0x655,0x560,0x520,0xa75,0x570,0x530 | 7562 | 64.97 / 57.7 | 30.5 | 59.5 | 10.0 | 32.79 | 0.9093 | 30.1 | 0/0 |
| fzi16_0x400 | 42 | - -C 0x655,0x560,0x520,0x675,0x970,0x530 | 7562 | 65.00 / 57.7 | 30.6 | 59.4 | 10.0 | 32.79 | 0.9092 | 30.1 | 0/0 |
| fzi4_0x1000 | 42 | - -C 0x655,0x560,0x520,0x1675,0x570,0x530 | 7553 | 64.93 / 57.7 | 30.6 | 59.5 | 10.0 | 32.79 | 0.9092 | 30.1 | 0/0 |
| fzi16_0x1000 | 42 | - -C 0x655,0x560,0x520,0x675,0x1570,0x530 | 7558 | 64.98 / 57.7 | 30.6 | 59.4 | 10.0 | 32.78 | 0.9093 | 30.1 | 0/0 |
| v4fs_0x40 | 42 | 0x1f7b=0x40/0xfff -T 1 | 7558 | 64.99 / 57.7 | 30.6 | 59.4 | 10.0 | 32.79 | 0.9092 | 30.1 | 0/0 |
| v4fs_0x100 | 42 | 0x1f7b=0x100/0xfff -T 1 | 7558 | 64.94 / 57.7 | 30.5 | 59.6 | 9.9 | 32.79 | 0.9093 | 30.1 | 0/0 |
| v4fs_0x400 | 42 | 0x1f7b=0x400/0xfff -T 1 | 7559 | 65.00 / 57.7 | 30.6 | 59.5 | 10.0 | 32.79 | 0.9093 | 30.1 | 0/0 |
| v4fs_0xfff | 42 | 0x1f7b=0xfff/0xfff -T 1 | 7628 | 64.93 / 57.7 | 32.7 | 59.6 | 7.7 | 32.79 | 0.9091 | 30.1 | 0/0 |
| v3s0_0x40 | 42 | 0x1f6c=0x40/0xfff -T 1 | 6533 | 64.15 / 57.7 | 23.0 | 36.7 | 40.3 | 32.67 | 0.8985 | 34.5 | 0/0 |
| v3s0_0x100 | 42 | 0x1f6c=0x100/0xfff -T 1 | 5245 | 58.74 / 53.9 | 9.9 | 35.5 | 54.5 | 31.21 | 0.8197 | 44.6 | 0/0 |
| v3s0_0x400 | 42 | 0x1f6c=0x400/0xfff -T 1 | 6625 | 56.95 / 52.2 | 0.9 | 46.9 | 52.2 | 30.55 | 0.8067 | 49.5 | 0/0 |
| v3s0_0xfff | 42 | 0x1f6c=0xfff/0xfff -T 1 | 7085 | 56.67 / 51.9 | 0.0 | 47.9 | 52.1 | 30.48 | 0.8044 | 50.1 | 0/0 |
| v3s1_0x180 | 42 | 0x1f6c=0x180000/0xfff000 -T 1 | 7560 | 64.97 / 57.7 | 30.6 | 59.5 | 9.9 | 32.80 | 0.9093 | 30.1 | 0/0 |
| v3s1_0x600 | 42 | 0x1f6c=0x600000/0xfff000 -T 1 | 7553 | 64.94 / 57.7 | 30.6 | 59.5 | 10.0 | 32.80 | 0.9093 | 30.1 | 0/0 |
| v3s1_0xfff | 42 | 0x1f6c=0xfff000/0xfff000 -T 1 | 7556 | 64.95 / 57.4 | 30.6 | 59.4 | 10.0 | 32.80 | 0.9093 | 30.1 | 0/0 |
| v3s2_0x940 | 42 | 0x1f72=0x9400000/0xfff0000 -T 1 | 7555 | 64.95 / 57.7 | 30.5 | 59.4 | 10.0 | 32.79 | 0.9092 | 30.1 | 0/0 |
| v3s2_0xfff | 42 | 0x1f72=0xfff0000/0xfff0000 -T 1 | 7559 | 64.94 / 57.7 | 30.5 | 59.5 | 10.0 | 32.79 | 0.9093 | 30.1 | 0/0 |
| v3l1_0x20 | 42 | 0x1f71=0x20/0xffff -T 1 | 7539 | 64.93 / 57.7 | 30.3 | 59.1 | 10.6 | 32.80 | 0.9093 | 30.1 | 0/0 |
| v3l1_0x100 | 42 | 0x1f71=0x100/0xffff -T 1 | 7405 | 65.02 / 57.7 | 29.6 | 54.9 | 15.5 | 32.79 | 0.9092 | 30.0 | 0/0 |
| v3l1_0x400 | 42 | 0x1f71=0x400/0xffff -T 1 | 7398 | 64.97 / 57.7 | 29.6 | 54.8 | 15.5 | 32.80 | 0.9093 | 29.9 | 0/0 |

### Sweeps 2 and 4: QP curves per configuration (120 frames)

Configuration names:
- `T0` is the old table and `T1` the vendor table.
- `s0xNN` is T1 plus `V3_SKIP_CONTROL[11:0]` = 0xNN.
- `s40e01` adds `ME_SAD_ENOUGH_01` = 0x00200100; `e01b` = 0x00800400; `e01c` = 0x00080040.
- `e23` adds `ME_SAD_ENOUGH_23` = 0x00200100.

The summary table at the end interpolates the bitrate each configuration needs for VMAF 65/70/74.

| Run | QP | Overrides / henc table | kbit/s | VMAF mean / min | intra % | inter % | skip % | PSNR | SSIM | enc fps | dec err / timeouts |
|---|---|---|---|---|---|---|---|---|---|---|---|
| g_T0_q30 | 30 | - -T 0 | 17776 | 96.53 / 87.4 | 34.0 | 53.1 | 12.9 | 38.69 | 0.9818 | 30.6 | 0/0 |
| g_T1_q30 | 30 | - -T 1 | 18074 | 95.81 / 87.1 | 22.2 | 65.0 | 12.8 | 38.46 | 0.9805 | 30.5 | 0/0 |
| g_s0x20_q30 | 30 | 0x1f6c=0x20/0xfff -T 1 | 17902 | 95.58 / 87.1 | 20.7 | 58.2 | 21.1 | 38.39 | 0.9793 | 33.2 | 0/0 |
| g_s0x30_q30 | 30 | 0x1f6c=0x30/0xfff -T 1 | 18434 | 95.13 / 87.1 | 19.1 | 61.4 | 19.5 | 38.27 | 0.9770 | 35.3 | 0/0 |
| g_s0x40_q30 | 30 | 0x1f6c=0x40/0xfff -T 1 | 19189 | 94.69 / 87.1 | 17.8 | 65.3 | 16.9 | 38.16 | 0.9751 | 36.7 | 0/0 |
| g_s0x60_q30 | 30 | 0x1f6c=0x60/0xfff -T 1 | 20578 | 93.84 / 87.1 | 15.8 | 69.7 | 14.5 | 38.02 | 0.9727 | 38.7 | 0/0 |
| g_s0x80_q30 | 30 | 0x1f6c=0x80/0xfff -T 1 | 21882 | 93.27 / 87.1 | 14.1 | 72.3 | 13.6 | 37.93 | 0.9711 | 40.2 | 0/0 |
| g_s0xc0_q30 | 30 | 0x1f6c=0xc0/0xfff -T 1 | 24024 | 92.61 / 87.1 | 11.3 | 75.9 | 12.8 | 37.79 | 0.9695 | 42.7 | 0/0 |
| g_T0_q34 | 34 | - -T 0 | 12596 | 87.98 / 79.8 | 37.8 | 50.6 | 11.6 | 36.62 | 0.9659 | 30.4 | 0/0 |
| g_T1_q34 | 34 | - -T 1 | 12417 | 86.78 / 79.9 | 23.6 | 64.4 | 12.0 | 36.36 | 0.9633 | 30.3 | 0/0 |
| g_s0x20_q34 | 34 | 0x1f6c=0x20/0xfff -T 1 | 12109 | 86.65 / 79.9 | 21.7 | 55.5 | 22.7 | 36.33 | 0.9622 | 31.9 | 0/0 |
| g_s0x30_q34 | 34 | 0x1f6c=0x30/0xfff -T 1 | 11815 | 85.96 / 79.9 | 19.9 | 48.4 | 31.8 | 36.21 | 0.9582 | 34.6 | 0/0 |
| g_s0x40_q34 | 34 | 0x1f6c=0x40/0xfff -T 1 | 11943 | 85.09 / 79.5 | 18.4 | 50.5 | 31.2 | 36.07 | 0.9534 | 36.4 | 0/0 |
| g_s0x60_q34 | 34 | 0x1f6c=0x60/0xfff -T 1 | 12633 | 84.01 / 78.9 | 16.1 | 57.4 | 26.5 | 35.87 | 0.9475 | 38.6 | 0/0 |
| g_s0x80_q34 | 34 | 0x1f6c=0x80/0xfff -T 1 | 13340 | 83.23 / 78.2 | 14.3 | 61.5 | 24.2 | 35.74 | 0.9444 | 40.3 | 0/0 |
| g_s0xc0_q34 | 34 | 0x1f6c=0xc0/0xfff -T 1 | 14480 | 82.43 / 76.8 | 11.3 | 66.0 | 22.7 | 35.57 | 0.9412 | 42.8 | 0/0 |
| g_T0_q38 | 38 | - -T 0 | 9811 | 76.91 / 69.0 | 44.9 | 45.3 | 9.7 | 34.66 | 0.9420 | 30.2 | 0/0 |
| g_T1_q38 | 38 | - -T 1 | 9003 | 75.31 / 69.2 | 26.4 | 62.6 | 10.9 | 34.37 | 0.9373 | 30.2 | 0/0 |
| g_s0x20_q38 | 38 | 0x1f6c=0x20/0xfff -T 1 | 8753 | 75.16 / 69.2 | 24.4 | 55.8 | 19.9 | 34.34 | 0.9362 | 31.3 | 0/0 |
| g_s0x30_q38 | 38 | 0x1f6c=0x30/0xfff -T 1 | 8310 | 74.85 / 69.2 | 21.8 | 45.4 | 32.8 | 34.28 | 0.9325 | 33.3 | 0/0 |
| g_s0x40_q38 | 38 | 0x1f6c=0x40/0xfff -T 1 | 7921 | 73.97 / 69.0 | 20.1 | 37.9 | 42.0 | 34.16 | 0.9254 | 35.4 | 0/0 |
| g_s0x60_q38 | 38 | 0x1f6c=0x60/0xfff -T 1 | 7724 | 71.95 / 66.9 | 17.5 | 37.3 | 45.2 | 33.84 | 0.9086 | 38.2 | 0/0 |
| g_s0x80_q38 | 38 | 0x1f6c=0x80/0xfff -T 1 | 7901 | 70.81 / 65.6 | 15.5 | 42.2 | 42.3 | 33.59 | 0.8985 | 40.3 | 0/0 |
| g_s0xc0_q38 | 38 | 0x1f6c=0xc0/0xfff -T 1 | 8327 | 69.93 / 64.5 | 11.8 | 49.2 | 39.0 | 33.31 | 0.8909 | 42.9 | 0/0 |
| g_T0_q42 | 42 | - -T 0 | 9029 | 65.94 / 56.7 | 54.1 | 38.0 | 7.9 | 33.03 | 0.9118 | 30.2 | 0/0 |
| g_T1_q42 | 42 | - -T 1 | 7555 | 64.96 / 57.7 | 30.5 | 59.4 | 10.1 | 32.79 | 0.9094 | 30.2 | 0/0 |
| g_s0x20_q42 | 42 | 0x1f6c=0x20/0xfff -T 1 | 7338 | 64.86 / 57.7 | 28.5 | 53.8 | 17.7 | 32.78 | 0.9084 | 31.0 | 0/0 |
| g_s0x30_q42 | 42 | 0x1f6c=0x30/0xfff -T 1 | 6947 | 64.77 / 57.7 | 25.4 | 45.0 | 29.6 | 32.76 | 0.9053 | 32.7 | 0/0 |
| g_s0x40_q42 | 42 | 0x1f6c=0x40/0xfff -T 1 | 6526 | 64.10 / 57.7 | 22.9 | 36.7 | 40.4 | 32.67 | 0.8985 | 34.5 | 0/0 |
| g_s0x60_q42 | 42 | 0x1f6c=0x60/0xfff -T 1 | 5854 | 62.46 / 57.7 | 19.9 | 26.7 | 53.4 | 32.40 | 0.8774 | 37.5 | 0/0 |
| g_s0x80_q42 | 42 | 0x1f6c=0x80/0xfff -T 1 | 5476 | 60.93 / 56.1 | 17.4 | 25.0 | 57.6 | 32.05 | 0.8546 | 39.7 | 0/0 |
| g_s0xc0_q42 | 42 | 0x1f6c=0xc0/0xfff -T 1 | 5205 | 59.22 / 54.1 | 13.2 | 30.2 | 56.6 | 31.50 | 0.8275 | 42.4 | 0/0 |
| g_s40e01_q34 | 34 | 0x1f6c=0x40/0xfff 0x1f50=0x00200100 -T 1 | 11871 | 86.17 / 79.9 | 29.8 | 40.2 | 30.1 | 36.35 | 0.9558 | 35.3 | 0/0 |
| g_s40e01_q38 | 38 | 0x1f6c=0x40/0xfff 0x1f50=0x00200100 -T 1 | 7919 | 75.51 / 69.2 | 31.8 | 27.2 | 41.0 | 34.46 | 0.9302 | 34.6 | 0/0 |
| g_s40e01_q42 | 42 | 0x1f6c=0x40/0xfff 0x1f50=0x00200100 -T 1 | 6646 | 65.65 / 57.7 | 35.5 | 24.6 | 39.9 | 32.98 | 0.9049 | 33.8 | 0/0 |
| g_s40e01b_q34 | 34 | 0x1f6c=0x40/0xfff 0x1f50=0x00800400 -T 1 | 11998 | 86.23 / 79.9 | 30.9 | 39.1 | 30.0 | 36.38 | 0.9558 | 35.6 | 0/0 |
| g_s40e01b_q38 | 38 | 0x1f6c=0x40/0xfff 0x1f50=0x00800400 -T 1 | 8029 | 75.56 / 69.2 | 33.0 | 26.2 | 40.8 | 34.48 | 0.9303 | 34.7 | 0/0 |
| g_s40e01b_q42 | 42 | 0x1f6c=0x40/0xfff 0x1f50=0x00800400 -T 1 | 6750 | 65.58 / 57.7 | 36.6 | 23.6 | 39.8 | 32.99 | 0.9052 | 34.0 | 0/0 |
| g_s40e01c_q34 | 34 | 0x1f6c=0x40/0xfff 0x1f50=0x00080040 -T 1 | 11660 | 85.43 / 79.9 | 21.9 | 47.2 | 30.9 | 36.16 | 0.9545 | 35.2 | 0/0 |
| g_s40e01c_q38 | 38 | 0x1f6c=0x40/0xfff 0x1f50=0x00080040 -T 1 | 7646 | 74.53 / 69.2 | 23.8 | 34.2 | 42.0 | 34.27 | 0.9280 | 34.4 | 0/0 |
| g_s40e01c_q42 | 42 | 0x1f6c=0x40/0xfff 0x1f50=0x00080040 -T 1 | 6329 | 64.94 / 57.7 | 27.2 | 31.9 | 40.8 | 32.80 | 0.9033 | 33.7 | 0/0 |
| g_s40e23_q34 | 34 | 0x1f6c=0x40/0xfff 0x1f51=0x00200100 -T 1 | 12133 | 85.39 / 79.9 | 21.0 | 47.6 | 31.4 | 36.03 | 0.9539 | 49.5 | 0/0 |
| g_s40e23_q38 | 38 | 0x1f6c=0x40/0xfff 0x1f51=0x00200100 -T 1 | 8052 | 74.35 / 69.1 | 22.7 | 34.4 | 42.9 | 34.12 | 0.9262 | 50.0 | 0/0 |
| g_s40e23_q42 | 42 | 0x1f6c=0x40/0xfff 0x1f51=0x00200100 -T 1 | 6699 | 64.40 / 57.7 | 26.1 | 31.8 | 42.1 | 32.63 | 0.8996 | 50.2 | 0/0 |
| g_s40e0123_q34 | 34 | 0x1f6c=0x40/0xfff 0x1f50=0x00200100 0x1f51=0x00200100 -T 1 | 12144 | 86.41 / 79.8 | 32.0 | 37.8 | 30.2 | 36.31 | 0.9561 | 49.5 | 0/0 |
| g_s40e0123_q38 | 38 | 0x1f6c=0x40/0xfff 0x1f50=0x00200100 0x1f51=0x00200100 -T 1 | 8095 | 75.73 / 69.2 | 34.0 | 24.1 | 41.9 | 34.43 | 0.9306 | 49.5 | 0/0 |
| g_s40e0123_q42 | 42 | 0x1f6c=0x40/0xfff 0x1f50=0x00200100 0x1f51=0x00200100 -T 1 | 6841 | 65.90 / 57.7 | 38.1 | 19.9 | 41.9 | 32.94 | 0.9055 | 49.5 | 0/0 |
| g_s30e01_q34 | 34 | 0x1f6c=0x30/0xfff 0x1f50=0x00200100 -T 1 | 11654 | 87.05 / 79.9 | 31.9 | 37.6 | 30.5 | 36.50 | 0.9604 | 33.4 | 0/0 |
| g_s30e01_q38 | 38 | 0x1f6c=0x30/0xfff 0x1f50=0x00200100 -T 1 | 8177 | 76.33 / 69.2 | 34.3 | 33.3 | 32.5 | 34.59 | 0.9369 | 32.1 | 0/0 |
| g_s30e01_q42 | 42 | 0x1f6c=0x30/0xfff 0x1f50=0x00200100 -T 1 | 6955 | 66.20 / 57.7 | 38.5 | 31.8 | 29.8 | 33.05 | 0.9112 | 31.7 | 0/0 |
| g_s60e01_q34 | 34 | 0x1f6c=0x60/0xfff 0x1f50=0x00200100 -T 1 | 12682 | 84.88 / 79.3 | 26.3 | 48.0 | 25.8 | 36.12 | 0.9496 | 38.2 | 0/0 |
| g_s60e01_q38 | 38 | 0x1f6c=0x60/0xfff 0x1f50=0x00200100 -T 1 | 7896 | 73.41 / 68.4 | 28.1 | 28.0 | 44.0 | 34.13 | 0.9138 | 37.8 | 0/0 |
| g_s60e01_q42 | 42 | 0x1f6c=0x60/0xfff 0x1f50=0x00200100 -T 1 | 6142 | 63.85 / 57.7 | 30.9 | 16.9 | 52.2 | 32.69 | 0.8850 | 37.3 | 0/0 |

| Config | kbit/s for VMAF 65 | for 70 | for 74 |
|---|---|---|---|
| T0 | < 9029 | 9311 | 9597 |
| T1 | 7560 | 8229 | 8805 |
| s0x20 | 7355 | 8013 | 8581 |
| s0x30 | 6975 | 7623 | 8185 |
| s0x40 | 6642 | 7328 | 7931 |
| s0x60 | 6305 | 7296 | 8397 |
| s0x80 | 6368 | 7666 | 9038 |
| s0xc0 | 6707 | 8352 | 9971 |
| s40e01 | < 6646 | 7180 | 7709 |
| s40e01b | < 6750 | 7290 | 7815 |
| s40e01c | 6337 | 6993 | 7567 |
| s40e23 | 6773 | 7429 | 8000 |
| s40e0123 | < 6841 | 7339 | 7858 |
| s30e01 | < 6955 | 7390 | 7878 |
| s60e01 | 6331 | 7219 | 8090 |

### Sweep 3: one factor on top of T1 + skip0 0x40, QP 38 (120 frames)

The reference is `r_ref` (7923 kbit/s, VMAF 73.95). `r_skipline0` timed out at frame 4. Its VMAF covers only the 4 frames written, so ignore it.

| Run | QP | Overrides / henc table | kbit/s | VMAF mean / min | intra % | inter % | skip % | PSNR | SSIM | enc fps | dec err / timeouts |
|---|---|---|---|---|---|---|---|---|---|---|---|
| r_ref | 38 | 0x1f6c=0x40/0xfff -T 1 | 7923 | 73.95 / 68.8 | 20.0 | 38.0 | 42.0 | 34.16 | 0.9254 | 35.4 | 0/0 |
| r_i4p200 | 38 | 0x1f6c=0x40/0xfff -C 0x855,0x560,0x520,0x675,0x570,0x530 | 7751 | 72.73 / 68.4 | 13.9 | 44.1 | 42.0 | 33.93 | 0.9233 | 35.4 | 0/0 |
| r_i4p800 | 38 | 0x1f6c=0x40/0xfff -C 0xe55,0x560,0x520,0x675,0x570,0x530 | 7911 | 71.79 / 67.5 | 10.9 | 47.2 | 41.8 | 33.74 | 0.9224 | 35.3 | 0/0 |
| r_i16p200 | 38 | 0x1f6c=0x40/0xfff -C 0x655,0x760,0x520,0x675,0x570,0x530 | 8428 | 73.43 / 68.6 | 14.4 | 44.5 | 41.1 | 34.01 | 0.9197 | 34.9 | 0/0 |
| r_i16p800 | 38 | 0x1f6c=0x40/0xfff -C 0x655,0xd60,0x520,0x675,0x570,0x530 | 8526 | 73.37 / 68.7 | 14.4 | 44.9 | 40.6 | 33.99 | 0.9184 | 34.8 | 0/0 |
| r_bothp400 | 38 | 0x1f6c=0x40/0xfff -C 0xa55,0x960,0x520,0x675,0x570,0x530 | 8384 | 71.15 / 66.8 | 3.5 | 56.0 | 40.5 | 33.57 | 0.9153 | 34.7 | 0/0 |
| r_mem200 | 38 | 0x1f6c=0x40/0xfff -C 0x655,0x560,0x320,0x675,0x570,0x530 | 8229 | 71.94 / 67.6 | 6.8 | 52.2 | 41.0 | 33.73 | 0.9171 | 34.8 | 0/0 |
| r_mep200 | 38 | 0x1f6c=0x40/0xfff -C 0x655,0x560,0x720,0x675,0x570,0x530 | 9066 | 76.11 / 69.2 | 46.8 | 13.3 | 39.9 | 34.61 | 0.9338 | 35.8 | 0/0 |
| r_merge0 | 38 | 0x1f6c=0x40/0xfff 0x1f55=0 -T 1 | 7911 | 73.98 / 69.0 | 20.1 | 37.9 | 42.1 | 34.17 | 0.9255 | 35.4 | 0/0 |
| r_mergesad200 | 38 | 0x1f6c=0x40/0xfff 0x1f55=0x200/0xfff -T 1 | 7916 | 73.93 / 69.1 | 20.0 | 37.9 | 42.1 | 34.17 | 0.9254 | 35.4 | 0/0 |
| r_close0 | 38 | 0x1f6c=0x40/0xfff 0x1f52=0 -T 1 | 7911 | 74.07 / 68.9 | 20.7 | 37.3 | 42.0 | 34.19 | 0.9255 | 36.0 | 0/0 |
| r_enough01 | 38 | 0x1f6c=0x40/0xfff 0x1f50=0x00200100 -T 1 | 7925 | 75.45 / 69.2 | 31.9 | 27.2 | 40.9 | 34.46 | 0.9301 | 34.6 | 0/0 |
| r_enough23 | 38 | 0x1f6c=0x40/0xfff 0x1f51=0x00200100 -T 1 | 8052 | 74.35 / 69.1 | 22.7 | 34.4 | 42.9 | 34.12 | 0.9262 | 50.1 | 0/0 |
| r_adv16x16w0 | 38 | 0x1f6c=0x40/0xfff 0x1f6a=0/0xffff0000 -T 1 | 7955 | 73.63 / 68.3 | 20.6 | 37.4 | 41.9 | 34.15 | 0.9250 | 35.4 | 0/0 |
| r_adv16x8w400 | 38 | 0x1f6c=0x40/0xfff 0x1f6a=0x400/0x7fff -T 1 | 8098 | 73.82 / 69.0 | 21.5 | 36.6 | 41.9 | 34.15 | 0.9250 | 35.4 | 0/0 |
| r_adv8x8wfff | 38 | 0x1f6c=0x40/0xfff 0x1f69=0x0fff0000/0x0fff0000 -T 1 | 7920 | 73.95 / 69.1 | 20.0 | 37.9 | 42.0 | 34.16 | 0.9254 | 35.4 | 0/0 |
| r_skipline0 | 38 | 0x1f6c=0x40/0xfff 0x1f4d=0 -T 1 | None | 75.91 / 69.2 | 23.7 | 41.6 | 34.7 | 34.37 | 0.9363 | None | 0/1 |

### Full-clip confirmation (600 frames)

| Run | QP | Overrides / henc table | kbit/s | VMAF mean / min | intra % | inter % | skip % | PSNR | SSIM | enc fps | dec err / timeouts |
|---|---|---|---|---|---|---|---|---|---|---|---|
| f_T0_cbr6000 | 30 | - -b 6000 -r 30 -T 0 | 10266 | 73.87 / 60.7 | 50.3 | 42.8 | 6.9 | 33.73 | 0.9264 | 29.8 | 0/0 |
| f_T0_q38 | 38 | - -T 0 | 10991 | 78.99 / 65.6 | 46.8 | 45.7 | 7.5 | 34.43 | 0.9409 | 29.8 | 0/0 |
| f_T0_q42 | 42 | - -T 0 | 9804 | 67.85 / 56.4 | 55.0 | 38.8 | 6.3 | 32.86 | 0.9071 | 29.7 | 0/0 |
| f_T1_cbr6000 | 30 | - -b 6000 -r 30 -T 1 -Q 18:46 | 7673 | 57.88 / 48.1 | 38.4 | 54.8 | 6.7 | 31.36 | 0.8665 | 29.6 | 0/0 |
| f_T1_q38 | 38 | - -T 1 -Q 18:46 | 10077 | 77.47 / 63.2 | 29.3 | 62.5 | 8.2 | 34.16 | 0.9357 | 29.6 | 0/0 |
| f_T1_q42 | 42 | - -T 1 -Q 18:46 | 8235 | 66.96 / 56.0 | 32.9 | 59.6 | 7.5 | 32.63 | 0.9028 | 29.5 | 0/0 |
| f_s40_cbr6000 | 30 | 0x1f6c=0x40/0xfff -b 6000 -r 30 -T 1 -Q 18:46 | 7273 | 61.88 / 47.7 | 30.5 | 41.3 | 28.3 | 32.03 | 0.8731 | 32.3 | 0/0 |
| f_s40_q38 | 38 | 0x1f6c=0x40/0xfff -T 1 -Q 18:46 | 9159 | 76.44 / 62.5 | 24.2 | 43.3 | 32.5 | 34.00 | 0.9277 | 33.0 | 0/0 |
| f_s40_q42 | 42 | 0x1f6c=0x40/0xfff -T 1 -Q 18:46 | 7392 | 66.21 / 55.0 | 27.1 | 41.7 | 31.2 | 32.53 | 0.8954 | 32.2 | 0/0 |
| f_best_cbr6000 | 30 | 0x1f6c=0x40/0xfff 0x1f50=0x00080040 -b 6000 -r 30 -T 1 -Q 18:46 | 7203 | 63.11 / 48.6 | 35.1 | 36.6 | 28.3 | 32.26 | 0.8796 | 31.6 | 0/0 |
| f_best_q38 | 38 | 0x1f6c=0x40/0xfff 0x1f50=0x00080040 -T 1 -Q 18:46 | 8798 | 76.95 / 63.0 | 28.4 | 39.1 | 32.5 | 34.11 | 0.9301 | 31.8 | 0/0 |
| f_best_q42 | 42 | 0x1f6c=0x40/0xfff 0x1f50=0x00080040 -T 1 -Q 18:46 | 7117 | 67.02 / 56.2 | 31.6 | 36.6 | 31.9 | 32.67 | 0.9001 | 31.4 | 0/0 |

### RE2 ideas 1 and 4: the ucode's MB-level CBR (120 frames, base QP 38)

Setup:
- Buffer from `mkcbr.py` (not published), copied from `re/tools/mkcbr.py` of the first static analysis (RE-REPORT.md): table *t* QP = 38 + (t − 8), vendor costs, and 240 region targets for 6000 kbit/s (3.06 B/MB, about 25 KB/frame).
- `SCRATCH_G` = 0x8c020004 and `SCRATCH_J` = 0x00060006, written on every frame (`ovr_on=0`).
- `--flat` is the control (all tables at QP 38).
- `shape` adds tables 12-15 cost steps (+0x200 F-zero and I4, +0x100 ME per table).
- `best` adds the two best register overrides.

| Run | QP | Overrides / henc table | kbit/s | VMAF mean / min | intra % | inter % | skip % | PSNR | SSIM | enc fps | dec err / timeouts |
|---|---|---|---|---|---|---|---|---|---|---|---|
| k_flat | 38 | 0x1ad0=0x8c020004 0x1ad3=0x00060006 -K cbr_flat.bin | 9005 | 75.32 / 69.2 | 26.5 | 62.6 | 10.9 | 34.37 | 0.9373 | 30.5 | 0/0 |
| k_rc | 38 | 0x1ad0=0x8c020004 0x1ad3=0x00060006 -K cbr_rc.bin | 7958 | 61.64 / 48.8 | 30.7 | 58.6 | 10.7 | 32.38 | 0.9131 | 30.1 | 0/0 |
| k_rc_ss8 | 38 | 0x1ad0=0x88020004 0x1ad3=0x00060006 -K cbr_ss8.bin | 7960 | 61.52 / 48.6 | 30.6 | 58.6 | 10.8 | 32.40 | 0.9131 | 30.2 | 0/0 |
| k_rc_shape | 38 | 0x1ad0=0x8c020004 0x1ad3=0x00060006 -K cbr_shape.bin | 6795 | 59.02 / 50.6 | 51.9 | 40.1 | 8.0 | 32.25 | 0.9081 | 30.1 | 0/0 |
| k_rc_best | 38 | 0x1ad0=0x8c020004 0x1ad3=0x00060006 0x1f6c=0x40/0xfff 0x1f50=0x00080040 -K cbr_rc.bin | 7671 | 62.89 / 48.7 | 27.8 | 40.2 | 31.9 | 32.60 | 0.9133 | 34.0 | 0/0 |
| k_rc_shape_best | 38 | 0x1ad0=0x8c020004 0x1ad3=0x00060006 0x1f6c=0x40/0xfff 0x1f50=0x00080040 -K cbr_shape.bin | 6589 | 61.34 / 50.6 | 32.8 | 36.9 | 30.3 | 32.56 | 0.9124 | 34.6 | 0/0 |

Results:
- **R3 (read-only check):** after a frame, `SCRATCH_H` = 0x0061ba00. That is the target accumulator, 25,018 B ≈ the 25,000 B/frame target.
  `SCRATCH_J` = last total bytes (0x7ef4 against `VLC_TOTAL_BYTES` 0x7efc).
  `V4_FORCE_SKIP_CFG[31:26]` went from 38 to 45: the RC climbed to table 15. With the flat control it stayed at 38.
- **R4 (code reading, not a stick read):** the region-target area is zero under henc's own fills. henc writes only the first 0x800 bytes, and the module zeroes the DMA buffer at open.
- Frame bytes stayed above the target (32.5 KB against 25 KB on the readback frame), because the target is below the floor at QP 45.
- RD for the idea-1 runs is worse than fixed QP. k_rc_shape_best: 6589 kbit/s at VMAF 61.3, against VMAF 65 at 6337 kbit/s for s40e01c.
  So the MB-level RC does not lift the floor on this clip.

## Safety log

- Every run used `timeout 10` (600-frame runs: 90 s) plus the driver's 2 s per-frame timeout. There were no auto-retries.
- One failure: `r_skipline0` (`ME_SKIP_LINE` = 0) timed out at frame 4. The driver did its light reset, then the harness unloaded the module,
  reloaded the known-good one and passed a one-frame encode. The stick never hung.
- No patched ucode was loaded. Only the stock `h264_enc_mc_gxl.bin` is in `/lib/firmware/amvenc/`.

## Changes on the stick

- `<workdir>/kmod/amvenc.ko` was rebuilt with the tuning parameters (all off by default). `<workdir>/tool/henc` gained `-T`/`-C`/`-K`.
- The test media (`csgo_1080.mkv`, raw frames) and all encoded outputs were deleted at the end.
- **The module is unloaded.** Nothing loads it at boot, and the stock blob is the only firmware file.
- Undo is unchanged: `rm -r <workdir>`, `sudo rm -r /lib/firmware/amvenc`, `sudo apt-get purge lzop`.

## Not checked

Things not tested:
- `V3_SKIP_WEIGHT`, `ME_SAD_RANGE_INC`, `ME_F_SKIP_*` and `ME_MV_WEIGHT_*`;
- QP-dependent skip thresholds: one fixed value was used at all QPs, and the sweep 2 data suggests the best value grows with QP;
- the Hearthstone (static) clip and 720p;
- VMAF of the CBR runs against x264 at the same bitrate. REPORT.md already has x264 numbers on this clip: veryfast VMAF 86.4 at 6014 kbit/s;
- a long soak;
- ME_SUB_* (left to the firmware patch work, `gxl-mesub-*.patch`).
