<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
# Stabilising ffmpeg HW decode (meson_vdec) -> HW encode (amvenc_v4l2) on the S905L stick

Stick: the S905L stick, Linux **6.12.114-ophub**, Debian ffmpeg 5.1.9, stock encoder ucode
`h264_enc_mc_gxl.bin` (sha256 `9a2a1e62…`). The decoder under test is an out-of-tree rebuild of the stick kernel's
own `meson_vdec`; the stock in-tree `meson_vdec` stays the boot default and was never replaced on disk.

Labels: **CONFIRMED** = measured on the stick or read in the exact source, with the file/log named. **INFERRED** =
reasoned, not directly measured.

> **Update from the source-change race fix (2026-11-28).** The first pass had real defects; the fixes, the reruns and the evidence are in **`DECODER-RACE-FIX.md`**, which supersedes this file where they differ.
> In short:
> - **Withdrawn:** this file's exact-100 and mixed-100 *decode* results, including the claim that every post-stall
>   decode canary was 120/120 bit-exact. The harness reused one stale framemd5 file (`rep.sh` `decode_check()`), so
>   those decode columns proved nothing. The encode columns and the 30-min soak counters were fresh and stand.
> - **Corrected:** the #19 stall is **not** a firmware defect. The dumps show `status 3` = `STATUS_NEEDS_RESUME` (this
>   file wrongly read it as RUNNING). The root cause is a race in the decoder's source-change handling against capture
>   REQBUFS/STREAMON, present in the stock driver; it is fixed by a per-session source-change lock (A/B on one binary: 17/20 → 0/20 with the
>   trace widening the window, 2/40 → 0/40 without). The stock-vs-ours table below stays valid and is now explained.
> - **Changed code:** teardown now synchronizes the IRQ and cancels the parser work and watchdog before freeing; the
>   watchdog no longer aborts healthy finite or slow-consumer streams; `DOS_GCLK_EN0`/`DOS_GEN_CTRL0` RMWs are
>   serialized with the encoder; `DOS_GEN_CTRL0` ownership was established (`[2:1]` rp_sel vs encoder bit 0) and is
>   no longer left as a whole-word write; encoder AO uses `regmap_update_bits`, HHI mask `26:16`.
> - **New pass bar** with a fail-closed harness (`DECODER-RACE-FIX.md` "Pass bar"): exact trigger 100/100 (run twice), mixed
>   100/100 with 0 #19 stalls in 20 early kills, short soak to a file 1000/1000 frames decoded clean, 30-min soak
>   40,242 frames with 0 errors, timeouts, watchdog fires or flagged kernel lines.
> - **STREAMOFF deadlock fix: the race fix's teardown could deadlock**, and its
>   lock analysis was wrong: VIDIOC_STREAMOFF holds `sess->lock` (the m2m `q_lock`), and teardown then waited in
>   `cancel_work_sync()` for a parser worker sleeping on that same mutex. Reproduced on the stick (hung-task panic on
>   iteration 1 with a test-only delay hook; this test-only parameter is not in the published source), fixed (no synchronous parser cancel under `sess->lock`; the
>   worker re-checks `stopping` under the lock; close releases the context under `sess->lock` and waits for the worker
>   after dropping it), and re-gated: STREAMOFF stress 120/120 + 120/120 + 30/30 with no hang, exact 100/100, mixed
>   100/100, 10-min HW->HW soak. Details in **`DECODER-STREAMOFF-FIX.md`**, which supersedes `DECODER-RACE-FIX.md` §2's lock analysis.

## Verdict (initial decoder-stability pass, superseded in part: see the box above)

**The instability that rebooted the stick in the decode-to-encode soak (DECODE-ENCODE-SOAK.md) is a kernel NULL-pointer oops in the decoder's IRQ handler, and it
is fixed.** When `meson_vdec` is loaded and a decode has run, opening the HCODEC encoder (`amvenc_v4l2`) makes the
idle VDEC hardware raise its own mailbox interrupt; upstream `vdec_isr()` dereferences `core->cur_sess`, which is
`NULL` with no active decode session, and panics. The fix is a NULL guard in the two VDEC IRQ handlers, plus
register-ownership fixes so the encoder stops perturbing the VDEC block, plus the decoder teardown hardening and a
no-progress watchdog.

- **Pre-fix, CONFIRMED with a full netconsole trace:** the minimal trigger "load our `meson_vdec`, run one decode,
  then open the encoder" oopses in `vdec_isr+0x18` 100% of the time (2/2 here, plus soak reboot 2). `K = 1`.
- **Post-fix, CONFIRMED:** `max(100, 10·K) = 100` exact-trigger cycles ran with **0 reboots, 0 oopses, 0 encoder
  timeouts, 0 bad outputs**; every cycle decoded 120/120 frames bit-exact against software and encoded 60/60 frames
  that decode clean, with no leaked `/dev/video` fds, decoder refcount back to 0 and CMA returned. 95% upper bound on
  the failure rate ≈ 3/100 = **3%** (one device, correlated cycles, so optimistic).
- **A second, separate bug is a pre-existing stock-driver/firmware defect, not something this item can fix: the soak's
  #19 decoder stall. The "zero decoder stalls" bar is NOT met as written.** After an *abnormally torn-down* decode
  (specifically SIGKILL *before the first frame*), the next decode can wedge in the AMRISC firmware and never produce
  a frame. Rate ~2.5–10% (small, noisy samples). **It reproduces at the same rate on the untouched stock in-tree
  `meson_vdec` (2/40) as on our build (1/40 with the DMA-idle wait)** — so it is not introduced by the encoder work or
  our patches. It is **not** a kernel hang or reboot: the stick stays healthy, ffmpeg busy-loops in userspace (task
  state `R`), killing it recovers, and the next session works. Driver-side quiesce changes we tried (stop the parser,
  wait for IMEM/LMEM DMA idle before the reset) only lower the rate marginally. Our added no-progress watchdog is the
  **mitigation stock lacks**: it detects the stall in 3 s, dumps the firmware state, and errors the V4L2 queues. See
  "#19" for the rate table, the trace and why no driver-side change avoids it.

Net: **HW decode -> HW encode is stable in the sense that mattered (no more reboots/oopses).** The residual #19
decoder stall is characterised, detected, and bounded to a single recoverable ffmpeg process.

## Why an encoder open fires the VDEC interrupt

**It is not a shared IRQ line; it is the VDEC block's own DOS mailbox.** CONFIRMED from the hardware:
- The encoder requests **GIC SPI 45** (`amvenc: ready … irq 50 (SPI 45)`, HCODEC `ASSIST_MBOX2`).
- The decoder requests **GIC SPI 76** (`/proc/interrupts`: `vdec … GICv2 76 Edge`), its `ASSIST_MBOX1`.
- The captured oops ran in **`vdec_isr`** (the SPI-76 handler), not in the encoder's handler.

So the two blocks have distinct interrupt lines. The encoder's power-up writes registers in the **shared DOS block**
(`avc_poweron()` in `kmod/vendor_encoder.inc`: `DOS_SW_RESET1=0xffffffff`, `hvdec_clock_enable` sets `DOS_GCLK_EN0`
bits [26:12], `DOS_GEN_CTRL0` bit 0, and clears the HCODEC bits of `AO_RTI_GEN_PWR_ISO0`). Re-clocking/reset of the
DOS block while the VDEC half is loaded-but-idle makes the VDEC mailbox assert an edge on SPI 76. With no decode
session, `core->cur_sess == NULL`, and upstream `vdec_isr()` dereferences it immediately. INFERRED (from the register
writes) that the trigger is specifically the DOS clock/reset path; CONFIRMED that the result is a VDEC-mailbox IRQ
with `cur_sess == NULL`. The IRQ is **edge-triggered**, so the guarded handler simply claims it and returns — no storm.

A prior decode is required (CONFIRMED by controls): with the decoder loaded but never used, or unloaded entirely, the
encoder open is clean. The decode leaves the VDEC block in the state from which the encoder's DOS writes raise the
mailbox.

## Phase 0 — Crash capture (CONFIRMED)

- **netconsole** captured kernel messages off the stick.
- **Positive controls, CONFIRMED:** an info-level `/dev/kmsg` line was **not** captured at console loglevel 1 and **was**
  at 8; then `echo c > /proc/sysrq-trigger` produced a complete panic backtrace in the netconsole capture and the stick rebooted
  itself in 10 s (`kernel.panic=10`). So netconsole captures a real oops and `panic_on_oops=1`/`panic=10` turn it
  into an automatic reboot.
- Runtime knobs (reset by any reboot; set and cleared by the arm/disarm scripts, not published): `printk` `1 4 1 7`→`8 4 1 7`,
  `kernel.panic` 0→10, `kernel.panic_on_oops` 0→1, `kernel.hung_task_timeout_secs` 0→120, `kernel.hung_task_panic`
  0→1. Hardware watchdog left on. `CONFIG_SOFTLOCKUP_DETECTOR`/`HARDLOCKUP_DETECTOR` are **off** in this kernel, so a
  pure CPU lockup is caught only by the hardware watchdog; `DETECT_HUNG_TASK` is on, so a D-state hang panics.
  `CONFIG_PSTORE_RAM` is off (unchanged from the soak), so there is still no ramoops.

## Phase 1 — Exact-source rebuild, proven equivalent to stock (CONFIRMED)

- The stock `meson_vdec` is **not** plain mainline `v6.12.114`: it is the ophub/unifreq tree
  (`unifreq/linux-6.12.y` commit `04f592a3…`, "up to 6.12.114", built the same day as `6.12.114-ophub`). Plain
  mainline lacks `codec_hevc.c` and advertises MPEG-1/2 instead of HEVC on GXL. `dec/` is that exact tree
  (`dec/UPSTREAM.sha256`), committed unmodified first, then patched.
- Built one out-of-tree `dec/meson-vdec.ko` against the running kernel's headers + the repo's `gcc-wrap`/`modpost`.
  Unpatched build: **vermagic, modinfo, firmware list and symbol set match the stock module**; `/dev/video0`
  capabilities are byte-identical to stock (stick log, not published); HW decode is
  **bit-exact** vs software on all four soak clips — **2,400 / 2,400 frames** identical. So the rebuild behaves as stock before any change.

## Phase 2 / Phase B — The two bugs, reproduced on the unguarded build (CONFIRMED)

Controls (fixed build, one encoder canary each):
- `meson_vdec` **unloaded** + encoder → clean. CONFIRMED.
- `meson_vdec` loaded, **no decode** + encoder → clean. CONFIRMED.
- `meson_vdec` loaded, **one decode**, then encoder → **oops** (below). CONFIRMED.

**Bug 1 — `vdec_isr` NULL deref (the reboot cause).** Trigger: one decode then one encoder open. Unguarded build:
100% oops (netconsole traces, not published):
```
pc : vdec_isr+0x18/0x38 [meson_vdec]      Workqueue: events amvl_work [amvenc_v4l2]
Unable to handle kernel ... fault at 0x198 (=408 = offsetof sess->fmt_out), x0=0  (cur_sess==NULL)
 vdec_isr  <- el1h_64_irq  <- amvl_start_hw [amvenc_v4l2]  <- amvl_work  -> Kernel panic ... in interrupt
```
This is soak reboot 2 exactly (that one faulted on the write at `0x2d8`=728=`last_irq_jiffies`; the stock build's
instruction order faults on the write first, our build on the read — same handler, same NULL `cur_sess`).

**Bug 2 — soak #19 decoder stall.** Decoder-only, unguarded: SIGKILL the decode **before the first frame**, then run
a clean decode. The clean decode intermittently wedges — ffmpeg sits forever, the stuck task is in state **R**
(busy-looping in userspace), `vfds`/refcount already clean, the stick does **not** reboot. Rate ≈ **1/10** unguarded. Killing ffmpeg recovers; the next decode works. The SIGKILL during parser feeding leaves
the VDEC firmware/VIFIFO so the *next* session never emits a frame. INFERRED mechanism; CONFIRMED symptom and that it
is not a kernel hang.

Phase B on the **fixed** build: every abnormal mode (SIGKILL before first frame / during parser queueing / after N
frames / back-to-back / malformed no-frame blob) followed by a decoder canary and an encoder canary → **all pass, no
oops, no reboot** (`spurious_irqs` incremented and was absorbed by the guard; `watchdog_fires` as expected on a
stall).

## Phase 3 — Fixes (separate commits so effects are distinguishable)

Patches: `patches/decoder-stability.patch` (the `meson_vdec` changes vs the unmodified upstream import) and
`patches/encoder-shared-registers.patch` (`amvenc`). All under GPL-2.0, matching the upstream files.

1. **`vdec_isr`/`vdec_threaded_isr` tolerate `NULL cur_sess`.** The direct, proven fix for bug 1: if no
   session is active, claim the (edge) IRQ and return. A `spurious_irqs` counter
   (`/sys/module/meson_vdec/parameters/spurious_irqs`) records how often this path runs. This is a genuine upstream
   bug (the handlers deref `cur_sess` with no check). **CONFIRMED essential:** unguarded = 100% oops, guarded = 100/100
   clean.

2. **Decoder register ownership.** `vdec_1_start()` wrote the whole word of `DOS_GCLK_EN0` (0x3ff) and
   `AO_RTI_GEN_PWR_ISO0` (0), clobbering the encoder's clock-gate bits [26:12] and isolation bits [5:4]. Now it sets
   only VDEC's `DOS_GCLK_EN0[9:0]` (RMW) and uses `regmap_update_bits(AO…, 0xc0, …)` for VDEC's isolation bits [7:6].
   `__vdec_1_stop()` likewise. Decode stays **bit-exact** after this change (600/600). `DOS_SW_RESET0` (VDEC-only
   reset, not shared with HCODEC per the mainline split) and `DOS_GEN_CTRL0` are left as-is — see "DOS_GEN_CTRL0"
   below.

3. **Teardown hardening + no-progress watchdog.** (a) `vdec_close()` now `cancel_work_sync()`s
   `esparser_queue_work` (and the watchdog) with no lock held, before freeing the session — closing the staging
   teardown UAF where the freed session is dereferenced by a still-pending parser worker. (b) a `stopping` flag set in
   `stop_streaming()` stops `buf_queue`/`device_run`/the worker from queuing new work during teardown (idempotent
   close). (c) a delayed-work **no-progress watchdog** armed at stream start and pushed forward by
   `amvdec_src_change()` and `amvdec_dst_buf_done*()`; if no progress for `watchdog_ms` (default 3000, module param,
   0=off) it dumps `status/seq/queued/MPSR/CPSR/VIFIFO_LEVEL/DOS_GEN_CTRL0` and calls `amvdec_abort()`
   (`vb2_queue_error` on both queues). The cancel is in `close` (no lock); the cancel of the watchdog is in
   `stop_streaming` (safe — the watchdog callback never takes `sess->lock`), avoiding the `cancel_work_sync`-under-
   `sess->lock` deadlock.

4. **ESPARSER stop + the IMEM/LMEM DMA-idle wait — teardown quiesce.** Upstream never stops the ESPARSER and resets the
   VDEC immediately. Now `vdec_poweroff()` calls `esparser_stop()` (stop the fetch, disable the parser IRQ, settle),
   and `__vdec_1_stop()` waits, bounded, for `IMEM_DMA_CTRL[15]`/`LMEM_DMA_CTRL[15]` to clear before `DOS_SW_RESET0`
   (the vendor `amvdec_stop()` did this; mainline does not). These are correct hygiene and **reduce** the #19 stall
   but do not eliminate it — see "#19". Kept because they are low-risk and the right behaviour, and decode stays
   bit-exact with them in.

5. **Encoder `HHI_VDEC_CLK_CNTL` via the HHI syscon regmap.** The encoder owns [26:16], the clock
   framework owns [15:0]. The vendor macros did a non-atomic RMW over a private ioremap; now they use
   `regmap_update_bits()` on `amlogic,meson-gx-hhi-sysctrl` (offset 0x1e0), taking the same lock CCF takes. Same final
   bits, now atomic. Falls back to the ioremap RMW if the syscon is absent. Encoder-alone behaviour unchanged
   (canary passes; concurrent HW->HW passes).

A separate commit adds an optional shared-register snapshot (`shared_dump` param) used for Phase C.

**No broad exported cross-module lock was added** (the preferred option): the forced interleavings
below did not prove one necessary.

### DOS_GEN_CTRL0 ownership — evidence for leaving it unchanged (SUPERSEDED by the source-change race fix)

> Source-change race fix: this reasoning was unjustified. The field is now known (`[2:1]` = `vififo_vbuf_rp_sel`,
> vendor 3.14 `esparser.c`; the encoder pulses bit 0) and both drivers update only their bits under a shared lock
> (`DECODER-RACE-FIX.md` §4). The text below is this pass's original reasoning.
The decoder writes the whole word to 0 in `vdec_1_conf_esparser()` (decode start); the encoder toggles bit 0 in
`avc_poweron()`. Evidence it is not a live conflict here: (a) the Phase C snapshot during a concurrent HW->HW session
reads `DOS_GEN_CTRL0 = 0x00000000` with **both** blocks active — both drivers drive it to 0, no disagreement; (b)
`conf_esparser` runs at decode *start*, which in the real pipeline and in the forced interleave is not concurrent with
encoder ucode load; (c) the forced-interleave test (decoder open/close churn + concurrent encoder) saw zero failures.
The GXL per-bit map for `DOS_GEN_CTRL0` is not in the sources at hand, so a masked write would be a guess that risks
regressing decode for no measured benefit. Left as-is and flagged.

## Phase C — Concurrent register edges (CONFIRMED)

- **Single-ffmpeg HW decode -> HW encode** (decoder session stays open, `cur_sess` valid), csgo_1080 6 Mbit/s: 3/3
  clean, 0 timeouts, `spurious_irqs` 0 (no NULL-session window).
- **Forced interleave:** 70 s of decoder open/close churn with a concurrent encoder, 6/6 encoder canaries clean, 0
  reboots, refcount back to 0.
- **Shared-register snapshot** during concurrent HW->HW (`shared_dump=1`): `DOS_GCLK_EN0 = 0x07fff3ff` — the decoder's
  [9:0]=0x3ff and the encoder's [26:12]=0x7fff gates **coexist** (the ownership fix at work; the old whole-word write
  would have cleared [26:12]); `HHI_VDEC_CLK_CNTL = 0x03000300` — encoder [26:16] and CCF [15:0] coexist;
  `AO_PWR_ISO0 = 0`, `DOS_GEN_CTRL0 = 0`.
- **Spurious VDEC IRQs after the full fix:** 0 over 10 sequential decode->encoder cycles — the register-ownership +
  HHI-regmap changes reduce the spurious interrupt to zero at its source; the NULL guard remains the proven backstop.

## Phase 5 — Pass bar (post-fix) (decode columns WITHDRAWN)

> Source-change race fix: the decode gate below reused a stale framemd5 file, so its "120/120 bit-exact" results, the exact-100
> decode column and every mixed-run decode canary are **not proven** and are withdrawn. The encode columns were
> fresh. The rerun with a fail-closed harness is in `DECODER-RACE-FIX.md` "Pass bar".

- **Exact trigger (decode -> encoder), 100 cycles:** 100/100 — each decode 120/120 bit-exact, each encode 60/60
  decode-clean, invariants OK (no open fds, refcount 0, CMA back), **0 reboots, 0 oopses, 0 encoder timeouts, 0 bad
  outputs**. `K=1` ⇒ required `max(100,10)=100`; done. 95% upper failure-rate bound ≈
  **3/100 = 3%** (one device, correlated — optimistic).
- **100 mixed clean/abnormal cycles** (each: an abnormal step — clean / SIGKILL-early / -mid / -after-N / back-to-back,
  rotating — then a decode canary + an encode canary + invariants): **100/100 with 0 reboots, 0 oopses, 0 encoder
  timeouts, 0 bad outputs, 0 leaked fds, refcount 0.** 8 of the abnormal steps hit the #19 stall; each was detected by
  the watchdog and bounded by the harness cap, and the following decode canary always recovered to 120/120 bit-exact
  and the encode canary to 60/60 clean (`stall19=0`, `watchdog_fires=8`).
- **30-minute clean HW->HW run** (single ffmpeg, csgo_1080 fed continuously via the concat demuxer -> HW encoder,
  discarded output): **clean for the full 1800 s — 39,940 frames, frame_errors 0, hw_restarts 0, 0 encoder timeouts,
  0 watchdog fires, 0 spurious IRQs, 0 oopses/reboots;** MemAvailable 493–685 MiB, CmaFree 21–163 MiB (page cache),
  max 71 °C, refcount back to 0. ~22 fps (0.74x of 30 fps real time — the known ffmpeg-CPU-copy limit, DECODE-ENCODE-SOAK.md). An
  earlier attempt with `-stream_loop -1` wedged at the first loop boundary because ffmpeg 5.1's v4l2m2m decode does
  not flush cleanly on a seek; the concat demuxer (one continuous stream, the soak's method) runs clean.

## #19 decoder stall — this pass's reading (SUPERSEDED: root-caused and fixed in the source-change race fix)

> Source-change race fix: `status 3` below is `STATUS_NEEDS_RESUME`, not RUNNING. The firmware had signalled the source change; a
> race between the source-change IRQ thread and capture REQBUFS/STREAMON in the stock driver left the session
> waiting for a resume that never came. Fixed by a per-session source-change lock; A/B and trace in `DECODER-RACE-FIX.md` §5. The rate table below
> stays valid; the conclusion "not a driver bug we can fix" is withdrawn.

The mixed-100 run hit 8 #19 stalls; the watchdog recovered all 8, but a recovered stall is still a stall. Here is
the evidence that #19 is a pre-existing stock-driver/firmware defect, not a bug this item can fix.

**Trigger (CONFIRMED).** Only after an *abnormal* decode teardown, and specifically **SIGKILL before the first
frame** (the "early" step). SIGKILL mid-decode ("mid"/"after-N") and back-to-back did not reproduce it in testing; a
clean decode never stalls (0 stalls in the 100 exact cycles, the 30-min soak, and every clean canary). It is the
*next* session after an early-killed one that wedges.

**It is the firmware, not the driver, and it is not a kernel hang (CONFIRMED).** Watchdog dumps at the stall
(netconsole; the first line has the message prefix the current module prints):
```
meson-vdec watchdog: no progress for 3000 ms; status 3 (NEEDS_RESUME — this pass misread it as RUNNING) seq o/c 78..163 / 0  queued 78..163
  MPSR=00000005 CPSR=00020005 VIFIFO_LEVEL=00fdc86c (~16 MiB, full) DOS_GEN_CTRL0=00000000
```
The parser fills the 16 MiB VIFIFO with 78–163 input buffers, but the AMRISC — loaded and "running" (`MPSR=5`) —
decodes **0** frames and raises no source-change/frame interrupt. The stuck ffmpeg task is state `R` (userspace
busy-loop), `wchan 0`; the stick never reboots and stays reachable; killing ffmpeg recovers and the next session
works.

**Same stall, same rate, on the untouched stock driver (CONFIRMED).** 40-iteration early-kill stress:

| driver | stalls / 40 | watchdog | note |
|---|---|---|---|
| stock in-tree `meson-vdec.ko` (`c60695d7…`) | **2 / 40** | none → would hang indefinitely (capped externally here) | pre-existing upstream |
| our rebuild, unpatched | ~1 / 10 (earlier) | none | same source as stock, bit-exact |
| our fix, `esparser_stop` only, watchdog off | 3 / 40 | n/a | parser quiesce |
| our fix, + IMEM/LMEM DMA-idle wait, watchdog off | **1 / 40** | n/a | best |

The rates are statistically indistinguishable at these sample sizes. The stall exists in the stock driver at the same
rate, so it is not introduced by the encoder, by loading our decoder, or by our register/teardown changes.

**Why no driver-side change avoids it (CONFIRMED by measurement).** The candidate fixes were tried:
- *Wait for the parser to go idle / parser reset* — `esparser_stop()` stops the fetch, disables the parser IRQ and
  clears its status before the VDEC reset. Marginal effect.
- *Wait for DMA idle before reset / different teardown order* — bounded wait for `IMEM_DMA_CTRL[15]` and
  `LMEM_DMA_CTRL[15]` to clear before `DOS_SW_RESET0`, as the vendor `amvdec_stop()` did. Marginal effect (1/40).
- The next session already power-cycles VDEC (AO power off/on) and does the broad `DOS_SW_RESET0=0xfffffffc` plus a
  fresh firmware reload, so it does not inherit obvious register state; the residual wedge is inside the AMRISC
  firmware's own init, which the driver cannot deterministically repair. A full extra power-cycle or blind retry
  would be a guess with its own risk and still would not guarantee zero.

**Mitigation this item adds (CONFIRMED).** The no-progress watchdog — which the stock driver has no equivalent of —
detects the wedge within 3 s, dumps the state above, and calls `amvdec_abort()` (errors both V4L2 queues). That is the
correct kernel response and what a conformant client needs to exit. ffmpeg 5.1's `h264_v4l2m2m` ignores the queue
error and busy-loops, so that one process must still be killed; the kernel and the next session are unaffected.

**Conclusion.** The "zero decoder stalls" bar is **not met as written**: ~2.5–10% of decodes that immediately follow a
*before-first-frame* abnormal teardown wedge in the firmware, on both our build and the stock driver. It is bounded to
one recoverable userspace process (no reboot, no kernel hang, next session fine) and is now detected and reported by
the watchdog. Eliminating it, or making a wedged ffmpeg exit on the queue error, needs AMRISC-firmware RE and/or an
ffmpeg fix — recorded as a follow-up, out of scope for a driver change.

## Limits / not done

- One stick, one kernel (6.12.114-ophub), ffmpeg 5.1.9 only. GStreamer and newer ffmpeg not tried.
- #19 not eliminated (it is a stock-driver/firmware defect, see above); its rate is estimated from 40-iteration
  samples, not pinned precisely, and only the "before first frame" abnormal trigger reproduced it.
- `DOS_GEN_CTRL0` and `DOS_SW_RESET0` left as upstream (evidence above); no cross-module lock added (not proven
  necessary).
- The spurious-IRQ counter and `shared_dump`/`watchdog_ms` params are debug aids left in the module.
- DMABUF decode->encode (the real throughput fix) is still out of scope; this item is about stability, not the
  CPU-copy bottleneck.

## Files

| path | what |
|---|---|
| `dec/` | the stick kernel's own `meson_vdec` source (unifreq `04f592a3`), + the decoder-stability patches; `dec/build.sh`, `dec/README.md`, `dec/UPSTREAM.sha256` |
| `patches/decoder-stability.patch`, `patches/encoder-shared-registers.patch` | the decoder and encoder changes as diffs (GPL-2.0) |

The test scripts (netconsole capture, crash-capture arm/disarm, decoder load/probe/framemd5 check, the reproducer
and pass-bar driver `rep.sh`, the #19 stall-rate scripts and the memory/CMA/temperature sampler) and the run logs
are not published.

## Rollback

Afterwards (CONFIRMED on the stick): test modules unloaded and the stock `meson_vdec` reloaded
(`rmmod amvenc_v4l2; rmmod meson_vdec; modprobe meson_vdec`); no `amvenc`, `amvenc_v4l2`, `amvjpeg` or `netconsole`
loaded; stock firmware unchanged (`/lib/firmware/amvenc/` holds only `h264_enc_mc_gxl.bin`, `9a2a1e62…`); nothing
written under `/lib/modules` or to initramfs/boot config, so no autoload installed and stock stayed the boot default;
the debug sysctls back to the boot defaults; no reboot needed.

## Reproduce

On the stick, as root: arm crash capture, load the patched decoder built from `dec/`, then run the exact-trigger and
mixed pass bars (100 cycles each). Unguarded baseline: build the unmodified upstream import and run the early-kill
stall loop. Stock stays the boot default; a reboot restores it.
