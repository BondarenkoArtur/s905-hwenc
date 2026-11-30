# HW11: the QDCT↔VLC throttle on the stick: live GXL ucode vs ucode A (2026-11-27)

## Result

- **A is faster, by an amount that depends on QP and content.** The gap is real: across 3 alternating runs the A and live ranges
  do not overlap in 6 of the 7 comparisons where both completed.
  - Static content (Hearthstone): +4-6% at QP 30, +21% at CBR 6000 on 720p.
  - Fast motion (CS:GO): +0.6-1.2%.
  - The whole gain is on P frames, and it grows as QP drops. A Hearthstone P frame takes 4-5% less time at
    QP 30 and 13-17% less at QP 18-22. I frames take the same time.
- **A times out.** It is not a rare race. On 1080p IDR frames above about 300 KB it hangs within a few frames:
  - Hearthstone 1080p at CBR 6000 failed in 6 of 6 runs, at the first IDR whose QP fell to 19.
  - All-IDR sweeps fail from QP 19 down on Hearthstone and at QP 20 on CS:GO.
  - The live ucode encoded every one of those points.
  - Below that size A held up: 0 timeouts in a 30-minute soak (63,000 frames, CBR 6000 with qmin 22), the 720p
    runs, and every QP 30 run.
- **Recommendation: keep the live ucode as the default.** Do not switch to A, even for static content. The
  frames where A gains most (low QP) are the same frames where it hangs. If the speed matters, the next step is a
  patch to the live blob that makes its throttle cheaper, not a switch to A. A qmin floor of about
  22 at 1080p kept A alive in this test, but nothing here proves it safe on other content.
  - On FIRMWARE2.md's Hearthstone gap (40.4 vs 46.7 fps): the direction holds, and it came from low-QP P
    frames. That run used CBR 4500, and A happened not to hang in it.

Everything below is measured on the stick (S905L, mainline 6.12.114, amvenc.ko `e08f8023…`, henc `5971f810…`)
unless marked **Inferred**. **CONFIRMED** means measured in these runs (stick logs, not published).

## Setup

- Ucodes:
  - live = `h264_enc_mc_gxl.bin` (sha256 `9a2a1e62…`).
  - A = CoreELEC `gxl_h264_enc.bin`, sha256 `edc596f8…09f6` (not in the public repository;
    `firmware/fetch-and-verify.py` downloads and verifies it), loaded only through `fw_name`.
  - Configs:
    - L0 = live with `fw_iface=0`, the default.
    - A1 = A with `fw_iface=1`, as in FIRMWARE2.md.
    - A0 and L1 = interface controls.
  - Every run checked `fw_name`, `fw_iface` and `fw_crc` against the file before encoding.
- Input: the first 300 frames (10 s) of each mezzanine, converted to raw NV12 on the Mac and rsynced.
  henc read them from a file on eMMC with no decode in the loop. 300 frames because 1080p
  raw is 933 MB and the stick has 1.7 GB free.
- Speed is henc's **hw-wait fps**: frames divided by the time spent inside the encode ioctl. "Wall fps" also
  counts eMMC reads. CPU is henc's own (`getrusage`, % of one core) plus whole-system busy from `/proc/stat`
  (% of 4 cores).
- Modes: fixed QP 30, GOP 60; CBR 6000 (`-b 6000 -r 30 -q 30 -g 60`, henc's default qmin 18).
- Order: 3 rounds. Each round runs every config once, in a fixed order (L0 A1 L1 A0 for Hearthstone 1080p, L0 A1 A0
  for the rest). Each leg unloads amvenc, drops the page cache and loads it fresh (bench scripts, not published).
- Quality: PSNR against the raw input, a decode check (frame count and ffmpeg error lines), and sha256 of each
  output (computed on the Mac).
- Safety: a detached heartbeat dead-man (300 s stale with amvenc loaded, 3 h cap) was armed
  before the first non-stock load. It never fired. Every timeout was recovered by the driver's light reset and a
  module unload.

## Speed (CONFIRMED)

Encoder-only fps, median and range of 3 runs. "separate" means the A and live ranges do not overlap.

| clip | mode | live L0 | A1 | A1/L0 | A0 | A0/L0 | ranges |
|---|---|---|---|---|---|---|---|
| Hearthstone 1080p | QP 30 | 37.4 (37.4-37.6) | 39.5 (39.5-39.5) | 1.056 | 39.5 (39.2-39.5) | 1.056 | separate |
| Hearthstone 1080p | CBR 6000 | 50.0 (49.5-50.1) | **0/3 completed** (timeouts) | - | **0/3** | - | - |
| CS:GO 1080p | QP 30 | 30.9 (30.9-30.9) | 31.1 (31.1-31.2) | 1.006 | 31.1 (31.1-31.2) | 1.006 | separate |
| CS:GO 1080p | CBR 6000 | 30.5 (30.5-30.5) | 30.7 (30.7-30.8) | 1.007 | 30.7 (30.7-30.8) | 1.007 | separate |
| Hearthstone 720p | QP 30 | 81.1 (80.6-81.1) | 84.4 (83.8-84.5) | 1.041 | 84.5 (84.5-84.6) | 1.042 | separate |
| Hearthstone 720p | CBR 6000 | 109.6 (109.0-111.9) | 132.3 (132.2-132.3) | **1.207** | 132.6 (132.4-132.6) | 1.210 | separate |
| CS:GO 720p | QP 30 | 68.2 (68.1-68.3) | 68.6 (68.6-68.6) | 1.006 | 68.7 (68.6-68.8) | 1.007 | separate |
| CS:GO 720p | CBR 6000 | 66.5 (65.9-66.8) | 67.0 (66.8-67.2) | 1.008 | 67.3 (66.8-67.4) | 1.012 | overlap |

- The run-to-run spread within one config is 0-0.6 fps at 1080p and up to 2.9 fps at 720p. On Hearthstone the gap is
  2-23 fps, far outside it. On CS:GO it is 0.2-0.8 fps, just outside the spread at 1080p. Treat that one as
  real but negligible.
- `fw_iface` has no speed effect. The control L1 measured 37.6 against L0's 37.4 on Hearthstone 1080p QP 30, and
  A0 and A1 match within 0.3 fps everywhere. So the gap comes from the ucode, not from the host interface FIRMWARE2.md
  changed alongside it.
- CPU is about the same. henc used 43-60% of one core and the whole stick 14-23% of 4 cores, for both ucodes. The largest difference is Hearthstone 720p CBR: live henc 60%, A 53%, system 19% against 16%.
  The throttle's cost shows up as time waiting in the encode ioctl, not as CPU.

### Where the time goes (CONFIRMED, per-frame `enc_ms` from henc's CSV)

| clip, frame type, QP | live ms | A ms | A/live |
|---|---|---|---|
| Hearthstone 1080p I, QP 19-30 | 12.4-12.5 | 12.4-12.6 | 0.99-1.01 |
| Hearthstone 1080p P, QP 30 | 26.85 | 25.54 | 0.951 |
| Hearthstone 1080p P, QP 24-28 | 25.0-27.1 | 22.7-25.7 | 0.91-0.95 |
| Hearthstone 1080p P, QP 18-22 | 19.9-20.8 | 17.1-17.9 | 0.85-0.87 |
| Hearthstone 720p P, QP 18 | 9.07 | 7.49 | 0.826 |
| Hearthstone 720p P, QP 30 | 12.46 | 11.92 | 0.957 |
| CS:GO 1080p / 720p P, QP 30 | 32.79 / 14.85 | 32.55 / 14.75 | 0.993 |

**Inferred** (consistent with RE2 §2.1/§2.4, not proven by a probe):
- The throttle costs time on cheap P macroblocks: skip and near-skip MBs in static content. There, every
  QDCT→VLC hand-over waits for a main-loop pass (`HENC_SCRATCH_M` → `QDCT_TOP_CONTROL`, live words 49-57,
  2574-2577).
- In CS:GO the P frames are bound by something else (ME or real residual work), so the throttle barely shows.
- Live P frames get faster as QP drops (26.9 → 19.9 ms). That is a separate effect, probably in the mode
  decision, and it shows on both ucodes.

## Timeouts (CONFIRMED)

- **CBR 6000, Hearthstone 1080p: A failed 6 of 6 runs (A1 3/3, A0 3/3); live passed 6 of 6 (L0 3/3, L1 3/3).**
  - The failure is always at an IDR: frame 180 (5 runs) or 240 (1 run), at QP 19, about 347 KB.
  - The IDRs at QP 20-21 (281-308 KB) before it went through.
  - One A0 run encoded the QP 19 IDR at frame 180 and failed at the next one, at frame 240. So the failure is
    likely, not certain, at that size.
- **All-IDR sweeps (`-g 1`, 10 frames per point, one module load per point):**

  | clip | QP | mean IDR size | live | A |
  |---|---|---|---|---|
  | Hearthstone 1080p | 24 / 22 / 21 / 20 | 220 / 260 / 282 / 307 KB | ok | ok |
  | Hearthstone 1080p | 19 / 18 / 16 | 344 / 366 / 425 KB | ok | **timeout** at frame 3 / 0 / 4 |
  | CS:GO 1080p | 30 / 26 / 24 / 22 | 124 / 182 / 220 / 268 KB | ok | ok |
  | CS:GO 1080p | 20 | 318 KB | ok | **timeout** at frame 2 |

  The failure tracks frame size (more bits per MB) rather than QP. CS:GO fails at QP 20 while Hearthstone passes
  at QP 20, and both fail above roughly 310-320 KB.
- No failure in any 720p run. The largest 720p IDR, 207 KB at QP 18, is about 58 bytes per MB (3600 MBs), against
  about 37 for a 300 KB 1080p IDR (8160 MBs). So a per-MB bit count alone does not explain the failures. **Inferred**: the frame size
  or the number of busy MBs per row matters too. Not settled.
- What the driver printed (10 timeouts: 6 bench, 4 sweep):
  - Every one reads `encode failed/timeout (left=0) cmd 3 1920x1080`, then `status 0x5 dct 0x0 vlc 0x7 me 0x0`.
  - `mb info` was `0x803a03e9` (6 times), `0x800403e9` (3) and `0x801003ea` (1).
  - `MPC_E` sat between 0x8fa and 0xa16 (A word indices 2298-2582). In A's listing that is the base-level main loop
    (2569-2582) and the rate-control code it calls (2298-2312, 2498-2519) (`dis1.py` on the A blob). It is not in the
    VB-full spin, A 1841-1844, which is word for word the same as live 1845-1848.
- **Inferred**:
  - The ucode is idle at base level with the picture in progress (status 5), waiting for a QDCT or VLC MB
    interrupt that never comes, so the MB pipeline stalled in hardware.
  - That matches RE2's hypothesis: without the throttle, QDCT runs ahead of a VLC that is slow on bit-heavy
    intra MBs, and the pipeline loses an MB. It also fits devkeviny/meson-gxl-codecs' intermittent timeouts on
    the same blob.
  - Not proven: no register beyond the driver's existing print was read, and the 15-word throttle port into A
    was not tried.
- Recovery: each timeout was cleared by the driver's light reset and a module unload. There was no hard hang, no
  reboot and no replug. The dead-man never fired.

## Soak, 30 minutes each, Hearthstone 1080p looped (CONFIRMED)

Settings:
- CBR 6000 with `-Q 22:51`. A cannot finish a default (qmin 18) CBR run on this clip at all (above), so the soak
  tests whether A is stable once those IDRs are excluded. At qmin 22 the static clip undershoots, at 2660 kbit/s.
- Unpaced, in chunks of 3000 frames.
- A niced 3-thread ffmpeg decoded every chunk in the background, checking frame count and error lines.
- A 30 s monitor logged temperature, memory and timeouts.

| | A1 (run first) | live L0 (run right after) |
|---|---|---|
| chunks / failed | 21 / 0 | 22 / 0 |
| frames encoded / decoded / decode error lines | 63,000 / 63,000 / 0 | 66,000 / 66,000 / 0 |
| driver timeouts (dmesg) | **0** | **0** |
| encoder fps, first chunk (no decoder running) | 57.9 | 50.0 |
| encoder fps per chunk, median (range) | 50.3 (48.0-57.9) | 42.8 (42.4-50.0) |
| wall fps median (bound by the background decode) | 34.4 | 35.3 |
| henc CPU, median % of one core | 72 | 69 |
| temperature | 60-81 °C, median 80 | 75-88 °C, median 86 |
| MemAvailable | 398-684 MB | 430-680 MB |
| henc RSS | 4060-4076 kB, flat | 4060-4076 kB, flat |

- The soak is a stability test, and its fps are not a clean speed comparison. The background decode loaded all
  4 cores (median 96-98% busy), and the CPU throttled at the 80 °C passive trip (500 MHz seen during the A1 soak).
  - The L0 soak started on a stick still hot from the A1 soak, which is why it ran hotter.
  - Even so, the A/live ratio is about 1.16-1.18 both in the first, uncontended chunk and in the median. That
    matches the per-frame gain at QP 22 in the table above.
- No memory growth in henc: its RSS was flat. MemAvailable dipped by up to about 280 MB and recovered;
  **Inferred**: that is the decode backlog held in `/tmp` (tmpfs, up to 3 chunks of 33 MB) plus the background ffmpeg decoder.

## Output equivalence (CONFIRMED)

- With `fw_iface=0`, **A's output is byte-identical to live's** on Hearthstone 1080p at QP 30: all 6 L0 and A0
  runs have sha256 `4be602ba4033…`, 1,775,653 bytes, PSNR 39.012 dB.
- Everywhere else, outputs differ run to run even within one config. That includes live itself, on CS:GO at
  QP 30 and on every CBR run, and every `fw_iface=1` run. This is the known run-to-run variation (FIRMWARE2.md).
  Across configs:
  - bytes agree within 0.6% (largest spread: Hearthstone 720p QP 30, 991,224-996,568), e.g. CS:GO 1080p QP 30:
    21.999-22.008 MB for every config;
  - PSNR medians agree within 0.007 dB on every clip and mode, e.g. Hearthstone 720p 37.813-37.814 (QP 30) and
    45.637 (CBR), CS:GO 720p CBR 34.894-34.901;
  - every completed output decoded with its full 300 frames and no ffmpeg errors.
- So apart from the timeouts, A and live produce the same stream to within normal variation.

## Recommendation, with the reasoning

1. **Keep the live blob as the default** (no change). A's static-content gain (4-21%) comes from the same
   low-QP, bit-heavy frames where A hangs, and henc's default CBR (qmin 18) reaches those frames at 1080p.
2. Do not ship A with a qmin floor as a workaround. qmin 22 held for 63,000 frames of one static clip, but the
   failure tracks frame size, not QP. A detailed scene at QP 22-24, or a scene cut, could cross it. The margin
   seen here is small: CS:GO passed at QP 22 with 268 KB IDRs and failed at QP 20 with 318 KB.
3. If the speed is wanted, try a cheaper throttle in the live blob, not A without one (**Inferred**, untested).
   For example, let QDCT run up to N MBs ahead, or apply `HENC_SCRATCH_M` from the VLC MB-done ISR instead of the
   main loop. Each variant needs the same IDR-size sweep plus a soak. Porting the throttle into
   A (RE2's 15-word change) would show whether the throttle is what prevents the hang, which would turn the
   **Inferred** cause above into a confirmed one.

## Stick changes and rollback (CONFIRMED)

Afterwards: amvenc not loaded, `/lib/firmware/amvenc/` holds only the stock `h264_enc_mc_gxl.bin` (sha256
`9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684`; ucode A removed), the raw media and every encoded
output deleted, the dead-man stopped (it never fired), no autoload installed, no reboot needed.
`<workdir>/kmod/amvenc.ko` and `<workdir>/tool/henc` were not changed.

## Not checked / limits

- Large P frames on A: no P frame here exceeded about 75 KB. Every A failure was on an IDR.
- 300-frame (10 s) clips, not the full 20 s. Two clips only.
- No extra registers were read at timeout, and the throttle port into A was not built.
- The soak fps were measured under the decode load and thermal throttling, so the bench table is the speed
  evidence.
- One scripting slip with no effect on the requested data: an extra mode (CBR with qmin 22 in the bench) and a
  continue-after-failure option were added to the bench leg script but not copied to the stick before the CS:GO and 720p
  benches. Those benches ran the specified QP 30 and CBR 6000 only.
