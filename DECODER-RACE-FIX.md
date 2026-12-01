<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
# Source-change race fix: fixes for the defects found in the first decoder-stability pass, and the pass bar rerun with fail-closed gates

Starts from the initial decoder-stability result (DECODER.md, "the first pass" below), which had the defects listed below. Stick: the S905L stick, Linux
6.12.114-ophub, Debian ffmpeg 5.1.9, stock encoder ucode `9a2a1e62…`.

Labels: **CONFIRMED** = measured on the stick or read in the exact source, with the file named. **INFERRED** =
reasoned, not measured.

## Verdict

**All five defect groups were real and are fixed; the pass bar now holds under a fail-closed harness, and #19 is
root-caused and fixed rather than "pre-existing and unresolved".**

- **Harness:** the first decoder pass's decode gate was vacuous (stale framemd5 file). `gate.sh` checks fresh outputs, rc, frame
  counts, per-frame hashes, new kernel lines, fds/refcounts and CMA return, and its selftest proves that a stale
  file, a bad hash and a planted kernel `WARNING:` each fail a cycle. The first pass's exact/mixed decode results are withdrawn.
- **Teardown:** stop queuing, `disable_irq` (synchronize), cancel the parser work and watchdog, then free, then clear
  `cur_sess`; the IRQ stays off until a new session is published. No lock deadlock (analysis in §2).
- **Watchdog:** it fired on healthy finite and slow-consumer streams in the first pass (reproduced twice on the old module);
  the new predicate does not, and still fires on a real #19 stall (positive control).
- **Shared registers:** `DOS_GCLK_EN0` and `DOS_GEN_CTRL0` RMWs serialized by one exported spinlock taken by the
  encoder through `symbol_get`; `DOS_GEN_CTRL0` ownership found (`[2:1]` decoder rp_sel, bit 0 encoder pulse);
  encoder AO via `regmap_update_bits`; HHI mask `26:16`. Forced interleave clean.
- **#19:** a race in the decoder's source-change handling against capture REQBUFS/STREAMON leaves the session in
  NEEDS_RESUME forever; ffmpeg's same-format `DEC_CMD_START` does not resume it. Present in the stock driver (stock
  2/40 in the first pass). Fixed with a per-session lock and a resume rule: A/B on one binary 17/20 → 0/20 (traced), 2/40 →
  0/40 (untraced); 0 stalls in every gated run after the fix.
- **Pass bar:** exact trigger 100/100, mixed 100/100 (0 #19 in 20 early kills), short soak to file 1000/1000 clean,
  30-min soak 40,242 frames with 0 errors, timeouts, watchdog fires or flagged kernel lines.

Not changed, by decision: the stock `meson_vdec` stays the boot default (so on a normal boot none of this is active);
with the stock decoder the encoder's shared DOS writes fall back to a private lock and the stock decoder's whole-word
writes and #19 race remain. ffmpeg 5.1 still ignores the watchdog's queue error.

## The defects, one by one

| # | suspected defect | verdict | what changed | evidence |
|---|---|---|---|---|
| 1 | decode gate reused one stale `_hw.md5` (no `-y`, rc ignored) | **correct** | new fail-closed harness `gate.sh`; `rep.sh` kept unchanged for history | selftest, below |
| 1a | `check()` never read dmesg; CMA "check" could not fail | **correct** | dmesg gate by timestamp; CMA gate after `drop_caches`, tolerance 8 MiB | selftest; every gate row |
| 2 | teardown: no `synchronize_irq`, frees before clearing `cur_sess`, parser work cancelled after ctx release, plain `stopping` | **correct** | ordered teardown, IRQ held off until `cur_sess` is published, `READ_ONCE`/`WRITE_ONCE` | abnormal-teardown matrix in the mixed bar; lock analysis below |
| 2a | NULL-session IRQ path does not clear the mailbox | **correct** | deliberate `ASSIST_MBOX1_CLR_REG` ack when the block is clocked and powered, counted | `spurious_irqs` / `spurious_acked` |
| 2b | startup IRQ before `cur_sess` is published is dropped | **correct** | `disable_irq` around power-on, publish, `enable_irq` replays a latched edge | — |
| 2c | The first pass set `stopping` on every `stop_streaming`, even a capture-only STREAMOFF for a resolution change | **found during this fix** | `stopping` only in the real teardown branch | — |
| 3 | watchdog aborts healthy finite streams | **correct**, and wider than reported: it also fired mid-stream behind a slow consumer | watchdog predicate (four commits) | old module false-fired twice; final module: fire control fires, EOS and slow-consumer controls do not |
| 4 | DOS RMWs not serialized | **correct** | exported `amvdec_shared_dos_lock`, taken by the encoder through `symbol_get` | forced interleave, 306 locked RMWs, 0 fallbacks |
| 4a | encoder AO isolation is read+write | **correct** | encoder AO sleep, isolation and power-control writes via `regmap_update_bits` | AO_ISO0 snapshots `0xc0` with the encoder running |
| 4b | HHI mask `0xffff0000` | **correct** | `GENMASK(26,16)` | snapshots `0x03000200`/`0x03000300` |
| 4c | `DOS_GEN_CTRL0` whole-word write unjustified | **correct** | field found: `[2:1]` = `vififo_vbuf_rp_sel` (vendor 3.14 amports `esparser.c`; also the upstream `vdec_hevc.c` comment); decoder writes only `[2:1]`, encoder pulses only bit 0, both under the shared lock | — |
| 4d | `DOS_SW_RESET0` is not shared with HCODEC | agreed | none | — |
| 5 | #19 wording overstated | **correct**, and the root cause turned out to be a driver race | per-session source-change lock and resume rule, plus a `trace_src` trace | #19 section |
| 6 | `esparser_stop` comment claims an idle wait; DMA waits time out silently | **correct** | comment corrected; timeouts counted and logged | `dma_idle_timeouts` |
| 7 | the 30-min soak used the null muxer | **correct** | added a short soak written to a file and decoded (`shortsoak.sh`) | below |
| 8 | `arm.sh` hard-codes host-specific settings | **correct (publish hygiene)** | not changed: test-only script, not published | — |

## 1. Fail-closed harness (`gate.sh`; the stick test scripts are not published)

**The old harness was broken (CONFIRMED in my own code):** `rep.sh`'s `decode_check()` wrote `run/rep/_hw.md5` without
`-y` and never removed it; ffmpeg with `-nostdin` refuses to overwrite, exits 0, and the script then hashed the old
file. So the first pass's exact-100 decode column and every mixed-run decode canary (including the eight after watchdog
stalls) were not proven, and DECODER.md's claim that every post-stall canary was 120/120 bit-exact is **withdrawn**.

`gate.sh` replaces `rep.sh` for the pass bar (`rep.sh` stays unchanged so the first pass's logs stay reproducible). Each cycle
gets its own directory `run/gate/<tag>/cNNN/` with every ffmpeg's stderr, the dmesg slice and the outputs. A cycle
passes only if all hold:

| gate | rule |
|---|---|
| decode | output removed first; ffmpeg `-y`, rc 0; file present, non-empty, newer than the cycle's start marker; exactly 120 frames; 120/120 per-frame MD5s equal the software decode |
| encode | rc 0; fresh non-empty file; decodes with 0 error lines to exactly 60 frames |
| dmesg | no new line (selected by timestamp, so ring size does not matter) matching `Oops`, `BUG:`, `WARNING:`, `Unable to handle`, `Internal error`, `Kernel panic`, `Call trace:`, `Aborting decoding session`, `meson-vdec watchdog` (and its earlier prefix), `amvenc: encode timeout`, `hcodec load mc timeout`, `encoder start failed`, `blocked for more than`, `alloc failed`, `rcu…stall` |
| state | no ffmpeg left, no open `/dev/video*` fd, `meson_vdec` and `amvenc_v4l2` refcount 0 |
| CMA | after `drop_caches`, CmaFree ≥ run baseline − 8 MiB (baseline taken the same way at run start). Without the drop CmaFree moves by tens of MiB with page cache. 8 MiB is below the smallest leak that matters: the 16 MiB VIFIFO, the 28 MiB encoder buffer, or six 1.5 MiB 720p CAPTURE buffers |
| #19 | only in a mixed cycle whose abnormal step is `early`: a failed decode whose only flagged kernel lines are the watchdog dump and the abort, with every other gate passing, is counted as STALL19 (not a pass). A watchdog line with a good decode stays a hard FAIL (a false fire). Anything else stops the run |

**Negative controls (CONFIRMED, stick log, not published):** with the same module and gates, an unplanted cycle
PASSES, and each plant FAILS its cycle:

| plant | result |
|---|---|
| none | `PASS … DEC-OK 120/120 match 120 … dmesg-fail-lines=0 … CmaFree 224 (base 222 tol 8)` |
| stale file (a good md5 from an earlier run, aged 1 h, and a decoder "run" that exits 0 without writing: the original bug's exact shape) | `FAIL … DEC-FAIL output not newer than cycle start (stale)` |
| bad hash (one frame's MD5 replaced) | `FAIL … DEC-FAIL frames 120 match 119` |
| planted `WARNING:` line in `/dev/kmsg` | `FAIL … dmesg-fail-lines=1` |

The selftest's first attempt itself hit a #19 stall on its reference decode and the harness refused to continue; that stall is what led to the root cause in §5.

For the mixed bar the abnormal kills are timed from the moment ffmpeg has the decoder node open (`kill_after_open`:
early = 50 ms, mid = 0.4 s, nfrm = 1.8 s after open), not from process start: with a cold page cache ffmpeg can take
more than 0.2 s to reach `open()`, so the first pass's wall-clock "early" kill sometimes never reached the driver (CONFIRMED by
`trace_src`: no driver call for that session). Each mixed row records `opened=1|0`.

## 2. Teardown lifetime

Order now, in `vdec_stop_streaming()` (the teardown branch) and `vdec_poweroff()`:

1. `WRITE_ONCE(sess->stopping, 1)`: `buf_queue`, `device_run`, frame completion (`dst_buf_done`), the parser worker
   and the watchdog stop queuing parser work / re-arming (all read it with `READ_ONCE`).
2. drain (IRQ still live), then `disable_irq(core->irq)`: masks the VDEC line and waits for any running hard or
   threaded handler (`synchronize_irq`).
3. `cancel_work_sync(esparser_queue_work)`, `cancel_delayed_work_sync(watchdog_work)`.
4. `esparser_stop()`, `vdec_ops->stop()` (firmware off, DMA-idle waits, reset, isolation, power, codec stop frees its
   buffers), clocks off.
5. free canvases, VIFIFO, timestamps, recycle list, `sess->priv`.
6. `WRITE_ONCE(core->cur_sess, NULL)`, then `enable_irq()`: an edge latched while disabled is replayed into the
   no-session path.

`vdec_close()` sets `stopping` and cancels both works **before** `v4l2_m2m_ctx_release()`, then again after (no-op
normally). At start, the IRQ is disabled across `vdec_poweron()` (which unmasks the mailbox and starts the firmware)
and enabled only after the session is fully set up and published in `cur_sess`, so a startup IRQ is replayed, not
dropped. The first pass also set `stopping` on every `stop_streaming`, including a capture-only STREAMOFF during a resolution
change, which would have stopped parser work for the rest of a resumed session; it is now set only in the real
teardown branch.

> STREAMOFF deadlock fix: the lock analysis below is **wrong** (STREAMOFF holds `sess->lock` through `m2m_ctx->q_lock`) and the
> `cancel_work_sync()` it defends could deadlock; reproduced and fixed in `DECODER-STREAMOFF-FIX.md`.

**Lock analysis (SUPERSEDED, see the note above):** the vb2 queues' `->lock` is `sess->lock`, but this driver
sets no `m2m_ctx->q_lock` and no `vdev->queue`, so `v4l2_ioctl_get_lock()` (`drivers/media/v4l2-core/v4l2-ioctl.c`)
serializes every queue ioctl, STREAMOFF included, with `vdev->lock` = `core->lock`, not `sess->lock`. `vdec_close()`
runs `v4l2_m2m_ctx_release()` → `vb2_core_queue_release()` → `stop_streaming` with no lock held. The only taker of
`sess->lock` is the parser worker (`esparser_queue_all_src`), which takes no other lock and never `core->lock`. So
`cancel_work_sync()` from either path waits at most one worker pass (bounded by its HZ/5 parser wait) and cannot
deadlock; the threaded IRQ takes neither lock, so `disable_irq()`'s wait cannot deadlock either. (Side note: the
vb2 `wait_prepare` op unlocks `sess->lock`, which is never held on the ioctl path; ffmpeg opens non-blocking, so the
blocking-DQBUF path is not exercised. Pre-existing upstream, left alone.)

**No-session IRQ:** `vdec_isr()` with `cur_sess == NULL` now clears `ASSIST_MBOX1_CLR_REG` deliberately, but only when
it is safe to touch the block: the DOS clock is enabled (`__clk_is_enabled`) and VDEC_1 is powered
(`AO_RTI_GEN_PWR_SLEEP0[3:2] == 0`). MMIO to a gated DOS block can hang the bus. Counted in `spurious_irqs` /
`spurious_acked`.

## 3. Watchdog

It now fires only when the session should be progressing: both queues streaming; **input outstanding** (OUTPUT
buffers the parser has not taken, or more than 1 MiB of unconsumed VIFIFO); and, after the first source change,
**more driver-owned CAPTURE buffers than the DPB** the firmware reported (`min_buf_capture`). Otherwise an expiry is
counted as `watchdog_idle` and the watchdog re-arms. Each rule came from a control that failed on the stick:

| control (`wdctl.sh`) | first-pass module | intermediate | final |
|---|---|---|---|
| **EOS idle**: 60-frame clip, consumer 0.33 s/frame, input exhausted ~7 s before the last frame is taken | **false fire, twice** (`status 2 seq o/c 22/15 queued 7`), ffmpeg then spun to the cap | — | 60/60 bit-exact, **0 fires**, 2 declined expiries |
| **slow consumer**: 26 frames at 4.2 s/frame | — | fired with `dst_ready 5` (15 of 20 buffers with the consumer) → DPB rule; then fired with `queued 5, VIFIFO 232 B, src_ready 0` (the parser count stays > 0 while the firmware waits for the next start code) → input rule | 26/26 bit-exact, **0 fires**, 31 declined expiries |
| **fire**: the upstream #19 race (`src_fix=0`, `trace_src=1`), early kill then decode | — | did not fire: the 60-frame clip had sent `DEC_CMD_STOP` (`should_stop`) → drain disarms through the input rule, not `should_stop` | **fired**: `status 3 seq o/c 60/0 queued 60 src_ready 0 dst_ready 20 dpb 10 vififo 6114643` |

Also CONFIRMED: a finite 1080p HW→HW decode→encode (600 frames, 30 s) and a `realtime`-paced 720p decode (300 frames)
ran with 0 fires and 600/600, 300/300 frames. "Disarm on EOS/drain" is implemented as "input consumed", not as
"`should_stop` set": a drain whose input never decodes is itself the stall, and the fire control is exactly that case.
The watchdog still only errors the queues; ffmpeg 5.1 ignores the error and spins (seen in the first pass), so it is a detector, not a
process recovery.

## 4. Shared registers

- **One small shared spinlock**, `amvdec_shared_dos_lock`, defined and exported (GPL) by our `meson_vdec`, held only
  around the read-modify-write of `DOS_GCLK_EN0` and `DOS_GEN_CTRL0`. The encoder takes it through `symbol_get()` /
  `symbol_put()` per RMW: a soft reference, so neither module depends on the other or on load order, and the decoder
  cannot unload while the encoder holds it. Why not a single owner: both drivers must change these words at their own
  power-up, and a register write cannot be delegated without a call interface between the modules, which is a wider
  coupling than one lock. Why not a broader lock: nothing else is shared at word level (a shared block, not
  the same register); the AO and HHI words already have a common lock in their syscon regmaps.
- With the **stock** `meson_vdec` (no such symbol, and it writes whole words anyway) the encoder falls back to a
  private lock and counts it (`shared_dos_fallback`); that case cannot be serialized without replacing the decoder.
- `DOS_GEN_CTRL0`: `[2:1]` is `vififo_vbuf_rp_sel` (0 = VDEC, 3 = HEVC reads the VIFIFO; vendor 3.14
  `drivers/amlogic/amports/esparser.c:476-509`, and upstream's own comment in `vdec_hevc.c`). Bit 0 is the encoder's
  power-up pulse ("disable auto-clock gate", `kmod/vendor_encoder.inc`). The decoder now writes only `[2:1]`, the
  encoder only bit 0, both under the lock.
- Encoder AO: sleep `[1:0]`, isolation `[5:4]` and `AO_RTI_PWR_CNTL_REG0` `0x18` via `regmap_update_bits` on the AO
  syscon, whose lock the decoder's `regmap_update_bits` also takes. HHI: `GENMASK(26,16)`.

**Forced interleave (CONFIRMED, `interleave.sh`):** 60 s of decoder
open/decode/close churn (27 sessions, 0 failures) while the encoder was started back to back: 9/9 encoder runs
produced 30/30 frames with 0 decode errors; all 9 "after encoder poweron" snapshots show the HCODEC gates intact
(`DOS_GCLK_EN0=07fff3ff`; `AO_PWR_ISO0=000000c0` with the decoder isolated and the encoder not; `HHI_VDEC_CLK_CNTL`
`03000200`/`03000300`); 306 shared RMWs ran under the decoder's lock, 0 on the fallback; 0 flagged kernel lines; then
3/3 single-ffmpeg HW decode → HW encode runs of 600 frames to a file, 600/600 frames, 0 decode errors. With no decoder
loaded, an encode used the fallback lock 34 times and produced 30/30 frames. These ran on the module
one commit before the final one (which only adds the DMA-timeout counter and corrects comments).

## 5. #19: the root cause is a driver race, now fixed

The first pass (DECODER.md) misread the stall dumps: `status 3` is `STATUS_NEEDS_RESUME`, not `RUNNING` (`enum amvdec_status` in
`vdec.h`). So in every #19 stall the firmware **had** signalled the source change; the session was waiting to be
resumed. With `trace_src=1` the sequence of a stalled session is (CONFIRMED):

```
queue_setup out bufs 0 status 0
start_streaming out status 0 changed_format 1 bufs 0
src_change 1280x720 dpb 10: cap 1280x720 bufs 0 streamon_cap 0 changed_format 1     <- IRQ thread reads state
queue_setup cap bufs 20 status 1                                                     <- REQBUFS(CAPTURE) sets changed_format = 1
start_streaming cap status 3 changed_format 0 bufs 20                                <- IRQ thread had written 0 / NEEDS_RESUME
DEC_CMD_START status 3 changed_format 0                                              <- ffmpeg: same resolution, so it only sends START
watchdog: ... status 3 seq o/c 163/0 ... changed_format 0 num_dst_bufs 20
```

`amvdec_src_change()` runs in the VDEC threaded IRQ with no lock; ffmpeg's `REQBUFS(CAPTURE)` and `STREAMON(CAPTURE)`
run in ioctl context under `core->lock`. If the source change reads the capture state before REQBUFS and writes
`changed_format = 0` after it, STREAMON(CAPTURE) does not resume (it requires `changed_format`). ffmpeg 5.1 then gets
a SOURCE_CHANGE with an unchanged format, keeps its buffers and sends `V4L2_DEC_CMD_START` (`v4l2_handle_event()` in
`libavcodec/v4l2_context.c`), which this driver does not treat as a resume. Both sides wait forever. A second,
narrower window has the same end: the source change landing after REQBUFS but before STREAMON, where upstream clears
`changed_format` even though the buffers already fit. The early kill does not cause it; it only shifts ffmpeg's timing
(the stall also hit clean sessions here: a b2b step and the selftest's reference decode).

Fix: a per-session `src_lock` makes the source-change decision atomic with capture `queue_setup` and
`STREAMON(CAPTURE)`; and when the capture queue is already set up at this geometry with enough buffers but not yet
streaming, `changed_format` is kept so STREAMON resumes. The module parameter `src_fix` (default 1) switches the whole
fix off at run time, for A/B on one binary.

**A/B, one binary, alternating arms (CONFIRMED, `ab19.sh`):**

| arm | trace on (wide window) | trace off |
|---|---|---|
| `src_fix=0` (upstream behaviour) | **17 / 20 stalled** | **2 / 40 stalled** (the stock rate: stock driver 2/40 in the first pass) |
| `src_fix=1` | **0 / 20** | **0 / 40** |

With the trace on, `printk` to netconsole widens the race window, which is why the upstream arm stalls 85% of the time;
the fix arm is unaffected. In the **stock** driver this is a pre-existing stall in the stock driver/firmware path, and
given the trace and the A/B its root component is now resolved: it is the stock driver's source-change handling, not
the firmware. The stock-vs-ours table from the first pass stays valid (stock 2/40, unpatched rebuild ~1/10, first-pass builds 1-3/40,
all statistically indistinguishable), and is now explained.

## Pass bar (rerun with `gate.sh`, module `dec/meson-vdec.ko` `16da03d4…` built from this fix's final decoder source, `amvenc_v4l2.ko` `dabd2680…` from this fix's final encoder source; source files checked by sha256 between the Mac and the stick before the build)

| run | result | evidence |
|---|---|---|
| **exact trigger** (one clean decode then one encoder open), 100 cycles | **100/100 PASS**: every decode fresh, rc 0, 120/120 frames, 120/120 MD5 = software; every encode 60/60 decoded clean; 0 flagged kernel lines; 0 leaked fds, refcounts 0; CmaFree 220-226 MiB against base 225 (tol 8, single sample) | gate log and module counters (stick log, not published): 0 watchdog fires, 0 spurious IRQs, 0 DMA-idle timeouts, 6400 locked shared RMWs, 0 fallbacks, 0 encoder frame errors, 0 encoder timeouts. **Rerun with its own tag** `pbx` for per-cycle evidence: **100/100 PASS** again, CmaFree 217-224 MiB against base 217, per-cycle dirs `pbx/c001…c100` |
| **mixed**, 100 cycles, 20 each of clean / early / mid / nfrm / b2b | **100/100 PASS**, **0 #19 stalls in the 20 early-kill cycles**, 0 hard fails; all 60 kill steps had the decoder open when killed (`opened=1`); 11 kills landed inside `REQBUFS(CAPTURE)` and made `cma_alloc` give up with `-EINTR` (counted, see below); CmaFree 223-228 MiB against base 228 | gate log, per-cycle dirs `pb/c001…c100` (stderr, dmesg slice, outputs' hashes) and module counters: 0 watchdog fires, 0 spurious IRQs, 14528 locked RMWs, 0 fallbacks, 0 encoder frame errors |
| **short soak to a file**, HW decode → HW encode, 1000 frames 1080p | **PASS**: rc 0, 48.0 s, 36.7 MB, decodes to 1000/1000 frames, 0 error lines, IDR every 60 frames, module frame_errors +0, 0 flagged kernel lines | stick log, not published |
| **30-min soak**, HW decode → HW encode (null muxer) | **PASS**: ran the full 1801 s, ffmpeg 40,242 frames, module frames_done +40,242, frame_errors 0, hw_restarts 0, one stream; 0 encoder timeouts, 0 watchdog fires, 0 spurious IRQs, 0 flagged kernel lines (ring buffer kept, slice by timestamp); MemAvailable 485-666 MiB, CmaFree 85-210 MiB (page cache, not dropped during the run), max 71 °C; refcounts 0, no open video fds after. ~22 fps (the known ffmpeg CPU-copy limit). Output went to the null muxer; the short soak above covers bitstream decode | stick log, not published |

Statistics (Wilson 95% intervals; one device and correlated cycles, so optimistic):

- exact trigger: 0 failures in 100 → failure rate ≤ **3.7%** (the "3/N" rule gives 3%).
- mixed: 0 failures in 100 → ≤ 3.7%; #19 in the early-kill cycles: 0/20 → ≤ 16%.
- #19 A/B on one binary, `src_fix=1`: 0/20 traced + 0/40 untraced = 0/60 → ≤ **6.0%**; `src_fix=0`: 17/20 traced
  (85%, [64, 95]%) and 2/40 untraced (5%, [1.4, 16.5]%). Fisher exact, pooled 19/60 vs 0/60: p = 7×10⁻⁷; traced
  17/20 vs 0/20: p = 3×10⁻⁸. The untraced pair alone (2/40 vs 0/40) is not significant (p = 0.49); its rate matches
  the stock driver's 2/40 from the first pass.
- #19 across every gated decode after the fix: 0 in 100 exact + 100 mixed canaries + 60 A/B fix-arm decodes + 2
  short controls.

### Harness changes made while the bar ran (each one stopped a run fail-closed; the aborted runs are kept)

| run stopped | cause | change | kept as |
|---|---|---|---|
| exact, cycle 10 | I rebuilt the module to add the DMA-timeout counter and fix comments | restarted on the new binary | `exact_pb_aborted_for_rebuild.log` (9 PASS) |
| mixed #2 (`early`) | 10 lines `cma: __cma_alloc: … alloc failed, … ret: -4`: the SIGKILL landed inside `REQBUFS(CAPTURE)`, and `cma_alloc()` gives up with `-EINTR` when a fatal signal is pending. The process died, the fds closed, CMA came back and the canaries passed | in kill cycles only, `ret: -4` CMA lines are counted (`cma-eintr`), not failed; any other CMA failure still fails | `mixed_pb_aborted1.log`, `pb_aborted1/` |
| mixed #1 | restart after tightening the rule above to kill cycles only | — | `mixed_pb_aborted2.log` |
| mixed #24 (`nfrm`) | CmaFree 219 MiB against base 228 (tol 8) once, with nothing open; 226-227 MiB on five re-reads a minute later | the CMA gate re-reads up to 5 times over ~10 s before failing; a leak persists, this did not | `mixed_pb_aborted3_cma.log`, `pb_aborted3/` (23 PASS before it) |

Also found: the exact and mixed runs both used the tag `pb`, so the mixed run overwrote the exact run's per-cycle
directories; only the exact run's log survived. The gate now refuses an existing tag. The exact bar was therefore rerun under the tag `pbx`, with the same result (100/100).

## Limits

- One stick, one kernel (6.12.114-ophub), ffmpeg 5.1.9 only. The #19 fix is checked against ffmpeg's call order
  (STREAMON(OUTPUT), REQBUFS(CAPTURE), STREAMON(CAPTURE)); other clients were not tried.
- The DMA-idle waits and `esparser_stop()` are hygiene; no busy bit for the parser is known, so its stop is a timed
  settle. `dma_idle_timeouts` stayed 0 in every run.
- The watchdog thresholds (DPB from `min_buf_capture`, 1 MiB VIFIFO) are derived from the controls above, not from a
  specification. A stall with a nearly empty VIFIFO and no queued OUTPUT buffer is not detected by design.
- `spurious_irqs` stayed 0 in every run of this fix: with the register-ownership fixes the encoder no longer makes VDEC raise
  its mailbox, so the no-session ack path is guarded code that the bar did not exercise. The guard itself was proven
  necessary on the unguarded build in the first pass (2/2 oopses).
- No CMA plant was run in the selftest (the three requested plants were); the CMA gate's arithmetic is visible in
  every row.
- The interleave and watchdog controls ran on the module one commit before the final one (which adds only the
  DMA-timeout counter and corrects comments); the pass bar ran on the final module.

## Files

| path | what |
|---|---|
| `dec/` | the decoder module source with every change of the first pass and of this fix (each in its own commit) |
| `kmod/amvenc.c`, `kmod/vendor_encoder.h`, `kmod/vendor_encoder.inc`, `v4l2/amvenc_v4l2.c` | encoder side: shared DOS lock, AO `regmap_update_bits`, HHI mask |

The stick test scripts named above (`gate.sh` fail-closed pass-bar harness and selftest, `ab19.sh` #19 A/B on one
binary, `wdctl.sh` watchdog fire / non-fire controls, `interleave.sh` forced interleave of the shared registers,
`shortsoak.sh` / `soak.sh` short soak to a file and 30-min soak, and the first pass's `rep.sh`, superseded by `gate.sh`) and the
run logs are not published.

## Stick rollback

Afterwards (CONFIRMED on the stick): test modules unloaded and the stock in-tree `meson_vdec` reloaded (no module
parameters); no `amvenc`, `amvenc_v4l2`, `amvjpeg` or `netconsole` loaded; stock firmware unchanged
(`/lib/firmware/amvenc/` holds only `h264_enc_mc_gxl.bin`, sha256 `9a2a1e62a81fb60f…`); nothing written under
`/lib/modules`, initramfs or boot config, so no autoload installed; the debug sysctls (`printk`, `kernel.panic`,
`panic_on_oops`, `hung_task_*`) back to the boot defaults; no reboot needed, and no hang or oops in `dmesg` or the
netconsole log.
