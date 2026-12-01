# A cheaper QDCT↔VLC throttle for the stock GXL encoder ucode (2026-11-27)

## Result

- **A safe, cheaper throttle exists: `gxl-throttle-ionly.patch`** (stock throttle on IDR pictures, none on P
  pictures; 13 inserted words). It has the speed of ucode A without A's hangs (CONFIRMED):
  - 0 timeouts on every ucode-A failure case, on 1080p all-IDR frames from 262 to 530 KB, on scene-cut P frames
    up to 450 KB, and in a 30-minute soak at henc's default CBR settings, the setting where A failed 6 of 6 runs
    (§3, §5).
  - Hearthstone (static): +5.1% at 1080p QP 30, +16.2% at 1080p CBR 6000, +4.0% at 720p QP 30, +18.5% at 720p
    CBR 6000. CS:GO: +0.3-0.7%. Ranges separate from stock in 7 of 8 comparisons (§4). THROTTLE.md measured A at +5.6%,
    (no completed run), +4.1% and +20.7% on the same Hearthstone cases.
  - On IDR pictures its output is byte-identical to stock; at fixed QP 30 on Hearthstone 1080p the whole stream
    is (sha256 `4be602ba4033…`, the same file THROTTLE.md got from stock and from A). Everywhere else it is within stock's
    own run-to-run variation (§6).
- **`lead2`** (QDCT may run 2 MBs ahead instead of 1) is equally fast and also passed every safety case, but it
  changes IDR pictures slightly (sizes up to +0.3% at 720p QP 30, PSNR equal), so it is the second choice.
- **Removing the throttle from the stock blob hangs it exactly like ucode A.** `none` (one word changed) and
  `lead4` failed 35 runs (CONFIRMED). So the throttle, not CoreELEC's other change to ucode A, is what keeps big
  IDRs safe (CONFIRMED by this A/B; THROTTLE.md had it as Inferred).
- **All 35 hangs stopped with VLC at MB x = 62 or 118**, one MB before the two points where the ucode swaps its
  64-MB top-neighbour cache at 1080p (x = 63 and the row end, x = 119). THROTTLE.md's 10 ucode-A hangs were all at x = 62
  too. INFERRED: the hazard is QDCT/intra running more than 2 MBs ahead of VLC into an IDR cache swap (lead 4
  fails, lead 3 untested). No P picture ever hung, even with no throttle.
- **Moving the hand-over into the interrupt handler alone (`fast1`) gains nothing** (within ±1% of stock
  everywhere). The cost is the 1-MB limit itself, not the main-loop round trip (CONFIRMED).
- **Recommendation:** keep the stock file as the default (no change). If static-content speed is wanted, ship
  `ionly` as an opt-in `fw_name` (§7). Not a default change yet: two clips, one soak.

Everything measured is on the stick: S905L, mainline 6.12.114, `kmod/amvenc.ko` `e08f8023…` and
`tool/henc` `5971f810…` (both unchanged), `fw_iface=0`. **CONFIRMED** = measured on the stick (stick logs, not
published) or read in the listing; **INFERRED** = consistent with the data and the listing, not proven by a probe.

## 1. How the stock throttle works (CONFIRMED from the listing, `dis1.py` word indices)

The ucode is `firmware/h264_enc_mc_gxl.bin` (sha256 `9a2a1e62…`). Source with `re/tools/fwpatch.py src`.

| words | what |
|---|---|
| vector 38 → 1852-1854 | QDCT interrupt: `Q_QUANT_CONTROL=1`, `jmpr r7` (r7 = 1855, set at 416 / 796) |
| 1855-1911 | QDCT MB-done (bit 1): ack, advance `qdct_mb_x/y` (LMEM 0x02/0x03), build the next `QDCT_TOP_CONTROL` value in r10: x in `[19:8]`, row/picture/slice flags 20-23, bit 31 |
| **1912** | `mtsp HENC_SCRATCH_M, r10`: the command is **parked**, not written to the hardware |
| 2574-2577 | main loop, every pass: if `HENC_SCRATCH_M ≠ 0`, `call 49` with `mfsp r1, VLC_MB_INFO` in the delay slot |
| **49-56** | `r0 = SCRATCH_M[19:8]` (next QDCT x), `r1 = VLC_MB_INFO[15:4] + 1` (VLC x + 1); `bgt r0, r1 → ret`; else `mtsp QDCT_TOP_CONTROL, r0` and clear `SCRATCH_M` |

- **Invariant:** the next QDCT MB command is written only while `next_qdct_x ≤ vlc_x + 1`. QDCT can be at most
  one MB ahead of VLC within a row.
- Only x is compared. At a row start (next x = 0 or 1) the test passes whatever VLC's row is. INFERRED: that is
  harmless because the intra/MV feed for the new row only starts after VLC finishes the old one (below).
- `VLC_MB_INFO` = `[27:16]` y, `[15:4]` x of VLC's current MB, `[3:0]` MB type (9 = I4, 10 = I16): the ucode reads
  x and y this way at 1239, 1280 and 1284 (CONFIRMED); the type nibble matches `veh:452-453` (INFERRED).
- Cost model: when QDCT finishes MB n and VLC is still on n−1, the command waits until VLC reaches n and the main
  loop next passes 2574. Ucode A (CoreELEC `edc596f8`) writes `QDCT_TOP_CONTROL` straight from the ISR (A 1908).

**The 64-MB top-neighbour cache** (CONFIRMED from the listing; its role in the hang is INFERRED):
- VLC keeps each MB's top-neighbour info (4 words) in LMEM 0x300-0x3ff, 64 MBs. `top_dma_begin`/`top_dma_end`
  (LMEM 0x0a/0x0b) = ⌊x/64⌋·64 and +63 (904-906).
- In the I-picture VLC MB-done path, when VLC's x reaches `top_dma_end` or the row end (1196-1199) it spins until
  VLC is drained (`VLC_STATUS_CTRL[31:28]`, `VLC_ENC_PEND_CMD`, 1245-1251), DMAs the 64 entries out (1264-1279),
  moves the window to x+1..x+64 (1361-1363) and DMAs the previous row's next 64 entries in (1372-1383).
- The top-intra FIFO feed (1209-1236) runs from the same handler: it tops `V3_TOP_INTRA_INFO` up to 4 entries
  ahead of the intra engine, checking the window once (1214) but not per entry. CoreELEC's ucode A adds the
  per-entry check (RE2 §2.4 delta 2).
- At 1080p (120 MBs) the swaps happen at x = 63 and x = 119. At 720p (80 MBs) at 63 and 79.

## 2. Candidates (`re/patches/gxl-throttle-*.patch`, built by `re/tools/mkthrottle.py`)

All apply to the stock blob only (Base-sha256 `9a2a1e62…`), keep the 10520-byte file size, and are tested
statically by `re/tools/test_throttle.py` (every stock word relocated with its branch targets, inserted words
disassemble as written, branch targets on the intended words, r21 unused in stock, r8/r9 dead after 1912).
`python3 re/tools/test_asm.py firmware` and `test_throttle.py firmware`: **0 failures** each (CONFIRMED, rerun after
every change).

| label | patch | change | words used | result sha256 |
|---|---|---|---|---|
| S0 | (stock) | | 2604 | `9a2a1e62…` |
| N0 | `gxl-throttle-none` | 1912 writes `QDCT_TOP_CONTROL` instead of `SCRATCH_M`: no throttle, as ucode A (diagnostic) | 2604 | `fddd40da…` |
| F1 | `gxl-throttle-fast1` | after 1911: the ISR does the @49 test itself (`ext r8,r10,8,12`; `VLC_MB_INFO[15:4]+1`) and writes `QDCT_TOP_CONTROL` when it passes, else parks the command as stock. Same invariant, 9 words | 2613 | `10ca8613…` |
| D2 | `gxl-throttle-lead2` | F1 with `+2` in the ISR test and at @51 (main-loop apply): QDCT ≤ VLC + 2 | 2613 | `4caa1e59…` |
| D4 | `gxl-throttle-lead4` | as D2 with `+4` | 2613 | `9899348d…` |
| IO | `gxl-throttle-ionly` | F1 for IDR pictures; P pictures skip the test (`beq r21,#0`). `r21 = 1` after 416 (IDR start), `0` after 796 (P start). 13 words | 2617 | `956499a8…` |
| NH | none + `gxl-heartbeat` | stacked, for hang location (not needed: the driver print sufficed) | | `1741d45f…` |

The patched binaries are not in the public repository: `firmware/fetch-and-verify.py` downloads and verifies the
stock blob, and `re/tools/fwpatch.py apply` builds each candidate from its patch (§7). The result hashes are in
the table.

## 3. Safety matrix (first hardware run; CONFIRMED)

Method (stick harness, not published): one module load per point, labels alternating inside each point so stock and
candidates run under the same conditions; 2 repeats (3 for the CBR case). The ucode file, `fw_name`, `fw_iface`
and `fw_crc` are checked before every run. Inputs are byte-identical to THROTTLE.md's (same sha256).
`hs30`/`cs30` = the first 30 frames of THROTTLE.md's 300-frame clips. `alt` = a
scene-cut clip: Hearthstone and CS:GO frames alternating, so every P frame is a full scene change
and codes like an I frame.

ok runs / runs per point (every run that did not time out also produced all its frames):

| clip, mode | mean frame | S0 | F1 | D2 | IO | D4 | N0 |
|---|---|---|---|---|---|---|---|
| hs30 1080p all-IDR QP 22 | 262 KB | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| hs30 QP 20 | 310 KB | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| hs30 QP 19 (A: timeout) | 346 KB | 2/2 | 2/2 | 2/2 | 2/2 | **0/2** | **0/2** |
| hs30 QP 18 (A: timeout) | 369 KB | 2/2 | 2/2 | 2/2 | 2/2 | **0/2** | **0/2** |
| hs30 QP 16 (A: timeout) | 428 KB | 2/2 | 2/2 | 2/2 | 2/2 | **0/2** | **0/2** |
| hs30 QP 14 | 478 KB | 2/2 | 2/2 | 2/2 | 2/2 | **0/2** | **0/2** |
| cs30 1080p all-IDR QP 22 | 277 KB | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| cs30 QP 20 (A: timeout) | 329 KB | 2/2 | 2/2 | 2/2 | 2/2 | **0/2** | **1/2** |
| cs30 QP 18 | 388 KB | 2/2 | 2/2 | 2/2 | 2/2 | **1/2** | **1/2** |
| cs30 QP 16 | 462 KB | 2/2 | 2/2 | 2/2 | 2/2 | **0/2** | **0/2** |
| cs30 QP 14 | 530 KB | 2/2 | 2/2 | 2/2 | 2/2 | **0/2** | **0/2** |
| **hs 1080p 300 frames CBR 6000 (A: 6/6 failed)** | 16 KB | 3/3 | 3/3 | 3/3 | 3/3 | - | - |
| alt 1080p QP 30, GOP 60 | 135 KB | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| alt QP 24 | 229 KB | 4/4 | 4/4 | 3/3 | 3/3 | 3/3 | 3/3 |
| alt QP 20 | 324 KB | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| alt QP 18 | 383 KB | 2/2 | 2/2 | 2/2 | 2/2 | **0/2** | **0/2** |
| alt QP 16 | 450 KB | 2/2 | 2/2 | 2/2 | 2/2 | **0/2** | 2/2 |

- Every ucode-A failure case from THROTTLE.md is in the table: Hearthstone all-IDR QP 19/18/16, CS:GO all-IDR
  QP 20, and the Hearthstone CBR 6000 run. **F1, D2 and IO: 0 timeouts on all of them; S0 too.**
- **D4 and N0 failed 35 runs between them** (D4 19, N0 16; the driver counted 34 timeouts; for one N0 failure (alt QP 18) the
  timeout line appeared in dmesg after the harness read the counter), all on 1080p IDR frames of 310 KB and up. Each was recovered by
  the driver's light reset and a module unload; no hang of the stick, no reboot.
- **No failure on a P frame**, even unthrottled. Every `alt` failure was at frame 0, its IDR. N0, with no throttle
  at all, encoded the 59 scene-cut P frames (up to 450 KB) of each `alt` QP 16, 20, 24 and 30 run that got past
  its IDR. That is the evidence for IO's unthrottled P pictures; it is not a proof for every P frame (INFERRED).
- Failure frames: mostly the first frames of a run, plus several at frame 21-22 of CS:GO (a more
  detailed frame), consistent with a per-frame hazard probability that grows with frame size.

### Where the hangs stopped (CONFIRMED, the driver's `mb info` line for each of the 35)

| ucode | VLC x = 62 | VLC x = 118 |
|---|---|---|
| D4 | 15 | 4 |
| N0 | 13 | 3 |

Rows (y) varied from 4 to 58. `MPC_E` was 2300-2601 in every case: the base-level main loop and the RC code it
calls (`rc_long_step` 2300), the same idle state THROTTLE.md saw for ucode A. INFERRED: VLC waits for an MB the QDCT/intra
pipeline never delivers. That happens only when QDCT is far enough ahead to make the intra engine need top-row
entries past the window before VLC (at x = 62) reaches the swap at 63 (or the row-end swap at 119). With lead 2
the engine never gets that far; with lead 4 it does. The exact silicon condition is not proven.

## 4. Speed (second hardware run; CONFIRMED)

Encoder-only fps (henc hw-wait fps), median and range of 3 alternating rounds (each round loads
every ucode once, in the order S0 F1 D2 IO), 300 frames from a file on eMMC, GOP 60. "sep" = the IO and S0 ranges
do not overlap. The last column is ucode A against stock on the same clips (THROTTLE.md).

| clip | mode | S0 stock | F1 | D2 | IO | IO/S0 | ranges | A/stock (THROTTLE.md) |
|---|---|---|---|---|---|---|---|---|
| Hearthstone 1080p | QP 30 | 37.6 (37.6-37.6) | 37.6 (37.6-37.6) | 39.5 (39.5-39.5) | 39.5 (39.5-39.5) | **1.051** | sep | 1.056 |
| Hearthstone 1080p | CBR 6000 | 50.1 (50.1-50.1) | 50.0 (50.0-50.0) | 58.1 (57.9-58.1) | 58.2 (58.2-58.2) | **1.162** | sep | A 0/3 completed |
| CS:GO 1080p | QP 30 | 30.9 (30.9-30.9) | 30.9 (30.8-30.9) | 31.1 (31.1-31.2) | 31.1 (31.1-31.1) | 1.006 | sep | 1.006 |
| CS:GO 1080p | CBR 6000 | 30.5 (30.5-30.5) | 30.5 (30.5-30.6) | 30.7 (30.7-30.8) | 30.7 (30.6-30.7) | 1.007 | sep | 1.007 |
| Hearthstone 720p | QP 30 | 80.6 (80.6-80.7) | 80.6 (80.6-80.6) | 83.9 (83.9-84.0) | 83.8 (83.7-83.9) | **1.040** | sep | 1.041 |
| Hearthstone 720p | CBR 6000 | 109.1 (109.0-109.5) | 108.1 (107.8-109.1) | 129.3 (128.9-129.3) | 129.3 (128.7-129.4) | **1.185** | sep | 1.207 |
| CS:GO 720p | QP 30 | 68.1 (68.0-68.1) | 68.1 (68.0-68.1) | 68.4 (68.4-68.4) | 68.4 (68.4-68.5) | 1.004 | sep | 1.006 |
| CS:GO 720p | CBR 6000 | 65.9 (65.8-66.3) | 66.1 (65.9-66.1) | 66.2 (66.2-66.4) | 66.1 (66.1-66.2) | 1.003 | overlap | 1.008 |

- IO and D2 are within 0.1 fps of each other everywhere, and IO recovers almost all of A's gain. The largest gap
  is Hearthstone 720p CBR (IO 1.185, A 1.207); 720p runs spread by up to 2.9 fps in THROTTLE.md, and IO's extra r4 run
  there measured 132.2 fps, A's median.
- F1 is within ±1% of stock everywhere, so the main-loop hand-over is not the cost.
- Stock reproduced THROTTLE.md's numbers (37.4/50.0/30.9/30.5/81.1/109.6/68.2/66.5) to within 1%.
- All-IDR sweeps (first run): 79.4-80.5 fps for every ucode: I pictures do not gain, as THROTTLE.md found for A. The `alt`
  scene-cut clip: 29.2-29.5 fps for every ucode (those P frames are ME-bound).
- The first run gave the same Hearthstone 1080p CBR picture: S0 50.2, F1 50.0, D2 58.1-58.2, IO 58.2.

## 5. Soak: `ionly`, 30 minutes (CONFIRMED)

Hearthstone 1080p looped, CBR 6000 with henc's **default qmin 18** (`-Q 18:51`), the setting where ucode A failed 6
of 6 runs and where THROTTLE.md could only soak A with qmin 22. Unpaced, chunks of 3000 frames, a niced 3-thread ffmpeg
decoding each chunk in the background, a 30 s monitor.

| | IO |
|---|---|
| chunks / failed | 22 / 0 |
| frames encoded / decoded / decode error lines | 66,000 / 66,000 / 0 |
| driver timeouts | **0** |
| encoder fps per chunk: first (no decoder yet) / median (range) | 58.8 / 49.2 (48.5-58.8) |
| henc CPU, median | 70% of one core |
| temperature | 62-86 °C, median 83 (CPU throttling at the 80 °C trip, as in THROTTLE.md) |
| MemAvailable / CmaFree / henc RSS | 396-690 MB / 5-57 MB / 4064-4084 kB, flat |

- **1,100 IDR pictures, 1,056 of them above 300 KB, the largest 347,269 bytes, down to QP 19** (henc's per-frame
  CSVs): the size band where ucode A hung within a few frames (THROTTLE.md: HS QP 19 IDR, about 347 KB).
- The fps are a stability record, not a speed comparison (background decode at 94% of 4 cores, thermal throttling).
- CmaFree fell to 5 MB at its lowest with the encoder's 20 MiB buffer allocated and ffmpeg decoding (THROTTLE.md's soak
  did not log CMA). Nothing failed, but the margin is thin; worth watching for the V4L2 work.

## 6. Output equivalence (CONFIRMED: PSNR against the raw input, decode check)

Every scored output (186 files) decoded with all its frames and no ffmpeg error lines.

- **IO and F1 keep stock's IDR pictures byte for byte**: identical sha256 to S0 wherever S0 itself repeated
  (hs30 QP 19/18/16/14, cs30 QP 20/18/16 and more).
- **IO at fixed QP 30 on Hearthstone 1080p: all 3 runs `4be602ba4033…`, 1,775,653 bytes**, the same file as F1,
  as 2 of 3 stock runs here and as THROTTLE.md's stock and ucode-A runs. So unthrottled P pictures produce the same
  bitstream as throttled ones on this clip.
- Elsewhere outputs vary run to run for every ucode, stock included (the known variation, FIRMWARE2.md). Across
  ucodes, PSNR medians agree within 0.007 dB on every clip and mode:
  - 1080p bench: Hearthstone 39.012 (QP 30), 46.189 (CBR); CS:GO 37.766 (QP 30), 32.829-32.830 (CBR).
  - 720p (extra round r4, below): Hearthstone 37.812-37.814 / 45.636-45.637; CS:GO 36.946-36.948 / 34.895-34.902.
  - Sizes: IO within stock's own spread on every clip (e.g. Hearthstone 720p QP 30: IO 991,470-992,686, stock
    991,224-993,403).
- **D2 changes IDR pictures**: sizes up to +0.002% in the IDR sweeps and +0.2-0.3% on Hearthstone 720p QP 30
  (994,096-995,093 against stock 991,224-993,403), never reproducible run to run, PSNR equal to 3 decimals.
  INFERRED: running 2 ahead changes which top-intra entries the intra engine sees near the cache swap (the stock
  feed reads past the window, §1), so some mode decisions change.
- Scene-cut P frames: all four within 23 bytes and equal PSNR to 3 decimals (QP 16: 27,029,838-27,029,841 bytes,
  48.727 dB).

## 7. Recommendation

1. **Keep `h264_enc_mc_gxl.bin` (stock) as the default.** Nothing here changes it.
2. **Use `ionly` as an opt-in where static content matters** (screen capture, card/strategy games): +4-19% encoder
   speed on Hearthstone, about +0.5% on fast motion, same output. Build and load it like this; the result must
   hash `956499a8…`:

   ```
   python3 re/tools/fwpatch.py apply firmware/h264_enc_mc_gxl.bin re/patches/gxl-throttle-ionly.patch -o h264_enc_mc_gxl_ionly.bin
   sudo install -m 644 h264_enc_mc_gxl_ionly.bin /lib/firmware/amvenc/
   sudo insmod amvenc.ko fw_name=amvenc/h264_enc_mc_gxl_ionly.bin
   ```
3. Why `ionly` over `lead2`: the same speed; IDR pictures are stock's bytes, which is where every hang happened;
   its P pictures run the same way as ucode A's (RE2 §2.4: A's only other GXL difference is in the I-picture
   feed), and P pictures never hung, not with A (63,000 frames in THROTTLE.md's soak) and not here with no throttle at all.
   `lead2` changes IDR decisions and sits one step from `lead4`, which hangs.
4. Why not a default change yet (INFERRED risk): two clips and their mix, one 30-minute soak, and the hang
   mechanism is located but not proven. A P picture with mostly intra MBs at very low QP is covered only by the
   scene-cut clip (2 runs per point).
5. Next, if wanted: a longer `ionly` soak on other content; a `lead3` data point; a register dump at the hazard
   (the timeout dump of the hardening build, HARDEN.md) to confirm the cache-swap mechanism; the same IDR sweep at 720p.

## 8. Stick changes and rollback (CONFIRMED)

- Each hardware run armed a detached dead-man (300 s stale heartbeat) before any candidate was installed. It never fired.
- Candidates were installed under their own firmware file names and loaded only through `fw_name`; `amvenc.ko` `e08f8023…` and henc
  `5971f810…` were not changed. The second run installed only fast1, lead2 and ionly.
- **Disk full, first run:** the root filesystem filled to 100% with sweep outputs (1.4 GB) for about two minutes.
  Seven runs from that window wrote truncated or empty outputs and are voided; every point was rerun.
  systemd-journald logged "Failed to open system journal: No space left on device" during that window; it was
  `active` at the end of the second run. The sweep now keeps only first-repeat outputs.
- **Lost outputs, second run:** the 48 720p bench outputs were deleted on the stick before they were scored (their
  sizes and sha256 were logged). One extra 720p round (`r4`, 16 runs) was run only to score PSNR; it is not
  counted in the speed table.
- One stock run (`csgo_1080__S0__r2__cbr6000`) is logged `ok: false` with `timeouts: -1`: the dmesg ring buffer
  rotated and the harness counts lines. henc exited 0 with all 300 frames, and the analysis counts it as good.
- Afterwards: test modules unloaded (`meson_vdec` loaded with refcount 0, as before), `/lib/firmware/amvenc/`
  holds only the stock `h264_enc_mc_gxl.bin` `9a2a1e62…`, no autoload installed, no reboot needed.

## Not checked / limits

- No register beyond the driver's print was read at a hang; the cache-swap explanation is INFERRED.
- Large P frames are covered only by the scene-cut clip; no P frame failed even unthrottled, but that is 2 runs
  per point.
- Two clips plus their mix. IDR sweeps at 1080p only (720p never hung for ucode A).
- 720p PSNR comes from one extra round (r4), not from the three bench rounds.
- `lead3` and an `ionly`+`lead2` combination were not built; `ionly` already matches A's speed, so neither can
  gain much.
