<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
# STREAMOFF deadlock fix: the STREAMOFF vs parser-work deadlock in the source-change race fix, reproduced, fixed and re-gated

Starts from the source-change race fix (DECODER-RACE-FIX.md), whose teardown could deadlock. Stick: the S905L stick, Linux
6.12.114-ophub, Debian ffmpeg 5.1.9, stock encoder ucode `9a2a1e62…`. Framework sources read: ophub/unifreq
6.12.114 at `04f592a3` (files under `drivers/media/`).

Labels: **CONFIRMED** = measured on the stick or read in the exact source, with the file named. **INFERRED** =
reasoned, not measured.

## Verdict

**The deadlock was real and is fixed. On the race-fix module, an explicit VIDIOC_STREAMOFF deadlocked on the
first try once the window was widened; on the fixed module the same test passed 120/120 with every iteration hitting
the old window, and the gates pass.**

- **Blocker:** STREAMOFF holds `sess->lock` (the m2m `q_lock`); the race fix's teardown then waited in
  `cancel_work_sync()` for a parser worker sleeping on that mutex. Reproduced on the stick: both tasks in D state,
  hung-task panic, automatic reboot (§1).
- **Fix:** no synchronous cancel of the parser work while `sess->lock` is held; the worker re-checks
  `stopping` under the lock; `close()` releases the m2m context under `sess->lock` and waits for the worker after
  dropping it. The race fix's IRQ and free ordering is unchanged. The lock analysis is rewritten (§2).
- **Proof on the fixed module:** STREAMOFF stress (OUTPUT-first, CAPTURE-first, and early STREAMOFF right after
  STREAMON) 120/120 with the delay hook (`stale_passes` +120) and 120/120 without it, 0 hangs, longest STREAMOFF
  265 ms, 0 flagged kernel lines. Gate selftest PASS, exact 100/100, mixed 100/100 (0 #19 in 20 early kills), 10-min
  HW->HW soak 13,360 frames with 0 errors, timeouts or watchdog fires.
- **Watchdog comment and harness corrections done** (§3). The #19 A/B was not rerun: the fix touches neither `src_lock` nor the
  source-change path.

## 1. The deadlock

The deadlock is real (CONFIRMED in the 6.12.114 sources and on the stick):

- `dec/vdec.c` sets `src_vq->lock = dst_vq->lock = &sess->lock`. `v4l2_m2m_ctx_init()` copies the OUTPUT queue's lock
  into `m2m_ctx->q_lock` (`v4l2-core/v4l2-mem2mem.c:1285`). REQBUFS, QBUF, DQBUF, STREAMON and STREAMOFF are
  `INFO_FL_QUEUE` ioctls (`v4l2-core/v4l2-ioctl.c:2908-2917`), for which `v4l2_ioctl_get_lock()` returns and takes
  `m2m_ctx->q_lock` (`v4l2-core/v4l2-ioctl.c:3004-3009`). So VIDIOC_STREAMOFF runs with `sess->lock` held. The race fix's comment and `DECODER-RACE-FIX.md` §2
  said the opposite (that it held `core->lock`); that analysis was wrong.
- STREAMOFF → `v4l2_m2m_streamoff()` → `vb2_streamoff()` → `__vb2_queue_cancel()` → `vdec_stop_streaming()` →
  `vdec_poweroff()` → `cancel_work_sync(&sess->esparser_queue_work)`.
- The parser worker `esparser_queue_all_src()` checks `stopping` without a lock and then takes `sess->lock`. A worker
  that passed the check before STREAMOFF set `stopping` sleeps on `sess->lock`; STREAMOFF waits for it in
  `cancel_work_sync()`. Neither can proceed.

### Reproduction on the old teardown (CONFIRMED)

Module `2f2f9726…` = the race-fix source plus a test-only parameter `dbg_worker_delay_ms` (default 0) that
sleeps in the worker between its `stopping` check and `mutex_lock(&sess->lock)`, to widen the window. This test-only
parameter is not in the published source. Client
`soff.c` (a test client, not published): opens the decoder, queues 8 OUTPUT buffers (one H.264 access unit each), STREAMON(OUTPUT), and
3 ms later STREAMOFF(OUTPUT); it fsyncs a line before every STREAMOFF. Armed first: netconsole capture,
`hung_task_timeout_secs` 30, `hung_task_panic` 1, `panic` 10, `panic_on_oops` 1.

With `dbg_worker_delay_ms=50`, **iteration 1 hung**. 8 s in, `/proc/PID/stack` showed (abridged):

```
soff (D):    __flush_work <- __cancel_work_sync <- cancel_work_sync <- vdec_stop_streaming [meson_vdec]
             <- __vb2_queue_cancel <- vb2_core_streamoff <- vb2_streamoff <- v4l2_m2m_streamoff <- ... VIDIOC_STREAMOFF
kworker (D): esparser_queue_all_src+0x5c [meson_vdec] <- process_one_work   (waiting for sess->lock)
```

At +41 s the hung-task detector reported both tasks and panicked; "Rebooting in 10 seconds" appeared in the netconsole
capture, and the stick was back ~2 min after the run started, with no replug. Without the delay hook (natural
timing, `soff mix` with QBUF immediately before each STREAMOFF), the old module ran 90/90 iterations without a hang: the window is real but
narrow, which is why no race-fix run hit it.

## 2. Fix (and the `stale_passes` counter)

Rule: never synchronously cancel a worker that takes `sess->lock` while `sess->lock` is held.

- `vdec_poweroff()` (called only from `vdec_stop_streaming()`) now calls `cancel_work()` for the parser work: it
  drops a pending instance and does not wait for a running one. The watchdog keeps `cancel_delayed_work_sync()`: it
  takes no `sess->lock`.
- `esparser_queue_all_src()` re-checks `stopping` **after** taking `sess->lock` and returns if a teardown ran while it
  waited (counted in the read-only parameter `stale_passes`).
- `vdec_close()` now takes `sess->lock` around `v4l2_m2m_ctx_release()`, so `stop_streaming` runs under `sess->lock`
  on both paths (STREAMOFF and close), and `lockdep_assert_held()` documents it. Its `cancel_work_sync()` pairs stay
  outside the lock: the first before the release, the second after it and before `kfree(sess)`, so a worker that
  waited on the lock finishes (it sees `stopping` and returns) before the session is freed.
- The race fix's order is unchanged: `stopping = 1`; drain; `disable_irq()` (synchronize); cancel parser work / watchdog;
  `esparser_stop()`; VDEC stop; clocks off; free canvases, VIFIFO, timestamps, recycle list, priv; clear
  `cur_sess`; `enable_irq()`. The IRQ is still off until a new session is published.

### Lock analysis (replaces DECODER-RACE-FIX.md §2's)

- **Who holds `sess->lock`:** every queue ioctl (above), `vdec_close()` around the ctx release (new), and the parser
  worker for its whole pass. No IRQ handler, the watchdog, the recycle thread or any codec file takes it
  (CONFIRMED by grep of `dec/`: the only `mutex_lock(&sess->lock)` is in `esparser.c`).
- **Why freeing without waiting is safe:** the worker touches session state (m2m source list, VIFIFO, parser
  registers, codec priv) only between its `mutex_lock` and `mutex_unlock`. The teardown frees that state while
  holding `sess->lock`, so the worker is either not yet inside (it then sees `stopping` under the lock and returns, or,
  if a STREAMON ran in between, sees a fully set-up new session, also under the lock) or already done. Its unlocked
  prefix reads only `stopping` and the debug delay.
- **Why the session itself outlives the worker:** only `vdec_close()` frees `sess`, after `cancel_work_sync()` with no
  lock held. New work cannot be queued after `stopping = 1`: `buf_queue`, `device_run` and frame completion check it,
  and only `start_streaming` clears it, which needs a STREAMON ioctl and cannot run once `close()` has begun.
- **What still waits under `sess->lock`, and why it cannot deadlock:** `disable_irq()` (handlers take no
  `sess->lock`), `cancel_delayed_work_sync(watchdog)` (the watchdog reads counters and
  calls `vb2_queue_error()`, which takes no lock), `kthread_stop(recycle_thread)` (it takes only
  `bufs_recycle_lock`, never `sess->lock`; `buf_queue` already nests `bufs_recycle_lock` inside `sess->lock`),
  `vdec_wait_inactive()` (msleep), `v4l2_m2m_cancel_job()` in the release (our `job_abort` finishes the job
  synchronously), and `vb2_core_queue_release()` taking `mmap_lock` inside `sess->lock` (the same order REQBUFS
  already uses; `common/videobuf2/videobuf2-core.c:2675-2684`).
- INFERRED: `lockdep_assert_held()` is a no-op on this kernel (no lockdep), so the "held on every path" claim rests on
  reading the two call paths, not on a runtime check.

## 3. Watchdog comment and harness corrections (in the fix commit)

1. **Watchdog scope:** the comment above `vdec_watchdog_work()` now says it detects stalls with substantial
   outstanding input (an OUTPUT buffer waiting or more than 1 MiB in the VIFIFO) and a guaranteed-free CAPTURE
   buffer, and misses by design the ≤1 MiB / no-OUTPUT-buffer case and the all-CAPTURE-held case.
2. **`ab19.sh` fails closed:** rc 0 counts as ok, 137 as a stall; any other ffmpeg rc stops the run (restoring
   `trace_src`/`src_fix`). Not rerun: the fix does not touch `src_lock` or the source-change path, so the #19 A/B
   from the race fix stands.
3. **`gate.sh` CMA `ret: -4` exclusion** now requires the cycle's abnormal step to report `opened=1 rc=137`; without
   it the lines count as failures, also in the #19 reclassification. The selftest was rerun after the change.

## 4. Results on the fixed module

Module `dec/meson-vdec.ko` `af8583ea0824eb6f…` built on the stick from the fix plus the counter (source files checked by sha256
between the Mac and the stick before the build); `amvenc_v4l2.ko` `dabd26807e7dbd62…`, the same binary as the race fix. The
preliminary build `66d5c9d7…` (the fix without the counter) also passed a 120-iteration run;
it is not counted below. The run logs named in the evidence column are stick logs, not published.

| run | result | evidence |
|---|---|---|
| **STREAMOFF stress, delay hook 50 ms**, `soff mix` x120 (rotating early / OUTPUT-then-CAPTURE / CAPTURE-then-OUTPUT, 800 ms of decode before the STREAMOFFs, a QBUF right before them) | **120/120, no hang**, 0 SLOW (limit 2 s), 0 ioctl errors, longest STREAMOFF 265 ms; **`stale_passes` +120**: in every iteration a worker waited for `sess->lock` through a teardown, the exact state that deadlocked the old module; 0 flagged kernel lines; refcount 0 after | `soff/fixed_d50.{log,sum,dmesg}` |
| **STREAMOFF stress, natural timing**, same x120, delay 0 | **120/120, no hang**, longest 261 ms, `stale_passes` +0, 0 flagged kernel lines | `soff/fixed_d0.*` |
| extra STREAMOFF run, delay 50, x30 (to attribute `spurious_irqs`) | 30/30, `stale_passes` +30; `spurious_irqs` 3 → 4 | `soff/spur_d50.*` |
| **gate selftest** (rerun because `gate.sh` changed) | **PASS**: control passed; the stale file, bad hash and planted `WARNING:` each failed a cycle | `gate/selftest_c.log` |
| **exact trigger**, 100 cycles, tag `pcx` | **100/100 PASS**: every decode fresh, rc 0, 120/120 frames and 120/120 MD5 = software; every encode 60/60 clean; 0 flagged kernel lines; 0 leaked fds, refcounts 0; CmaFree 219-228 MiB against base 227 (tol 8) | `gate/exact_pcx.log`, `gate/pcx/c001…c100` |
| **mixed**, 100 cycles (20 each clean / early / mid / nfrm / b2b), tag `pcm` | **100/100 PASS, 0 #19 stalls in 20 early kills**, 0 hard fails; all 60 kill steps `opened=1 rc=137`; 17 kill cycles had 116 `cma_alloc … ret: -4` lines, all in cycles that met the new `opened=1 rc=137` condition; CmaFree 222-229 MiB against base 227 | `gate/mixed_pcm.log`, `gate/pcm/c001…c100` |
| **10-min soak**, HW decode → HW encode (null muxer) | **PASS**: ran the full 601 s, ffmpeg 13,360 frames, encoder `frames_done` +13,360, `frame_errors` 0, `hw_restarts` 0; 0 encoder timeouts, 0 watchdog fires, 0 flagged kernel lines; MemAvailable ≥ 481 MiB, max 68 °C; refcounts 0, no open video fds; CmaFree after dropping the page cache 224 MiB (base 227) | `soak/` |

Counters at the end (`gate/counters_after_c.txt`, after the stress runs, both gates and the extra run): decoder
`watchdog_fires` 0, `dma_idle_timeouts` 0, `spurious_irqs` 3 (4 after the extra run), `spurious_acked` 0; encoder
`frame_errors` 0, `timeouts` 0, `hw_restarts` 0, `shared_dos_locked` 13,056, `shared_dos_fallback` 0.

**No-session IRQs (new in this fix):** The race fix saw `spurious_irqs` 0 in every run and listed the no-session path as
unexercised. The STREAMOFF stress exercises it: the extra 30-iteration run alone added one (CONFIRMED). INFERRED
cause: a VDEC edge latched while teardown had the IRQ disabled is replayed by `enable_irq()` after `cur_sess` is
cleared, which is the path the race fix designed for. Every one found the DOS clock gated or VDEC_1 powered down and was
not acked (`spurious_acked` 0), with no kernel warning and no effect on the next session.

Statistics (Wilson 95%, one device, correlated cycles, so optimistic): STREAMOFF deadlock with the window forced
open: 1/1 on the old module, 0/150 on the fixed one (≤ 2.5%); exact and mixed 0/100 each (≤ 3.7%); #19 in early
kills 0/20 (≤ 16%).

## Limits

- One stick, one kernel, ffmpeg 5.1.9 and the `soff` client. `soff` covers explicit STREAMOFF of either queue in
  either order, before the first source change and while decoding; it does not cover STREAMOFF in the middle of a
  resolution change (capture reconfiguration), which takes no teardown branch and so never waited on the worker.
- The repro needs the test-only delay hook: without it the old module survived 90/90 natural-timing iterations. The
  deadlock is proven by stacks and the hung-task panic, not by a natural-timing rate.
- In the lab module, `dbg_worker_delay_ms` (default 0) cost one `READ_ONCE` per worker pass. It was removed from the
  published `dec/esparser.c` and `patches/decoder-stability.patch`; the read-only `stale_passes` counter stays.
- `lockdep_assert_held()` compiles to nothing on this kernel; "teardown always holds `sess->lock`" is from reading the
  two call paths (STREAMOFF ioctl, `vdec_close()`), not a runtime check.
- The `gate.sh` change in §3 item 3 (`opened=1 rc=137` required before excluding `ret: -4`) has no selftest plant; it was exercised
  only by real kill cycles, all of which met the condition.
- The soak was 10 minutes (the race fix ran 30); its output went to the null muxer.
- Pre-existing, unchanged: with the stock decoder (the boot default) none of this is active; the watchdog misses the
  low-input stall case by design (§3); ffmpeg 5.1 ignores the watchdog's queue error.

## Notes

- The STREAMOFF client first fed fixed 128 KiB chunks, which the parser rejects ("unable to pad start code") and
  which slowed STREAMOFF to 1.6 s; it now sends one access unit per buffer.

## Files

| path | what |
|---|---|
| `dec/vdec.c`, `dec/esparser.c` | the fix and the `stale_passes` counter (the test-only `dbg_worker_delay_ms` was in the lab build only) |
| `patches/decoder-stability.patch` | regenerated: `git diff` of `dec/` from the upstream import to the head of this fix |

The stick test scripts (`soff.c` STREAMOFF stress client and its run wrapper, `gate.sh`, `ab19.sh`) and the run logs
are not published.

## Stick rollback

Afterwards (CONFIRMED on the stick): test modules unloaded and the stock in-tree `meson_vdec` reloaded; no `amvenc`,
`amvenc_v4l2`, `amvjpeg` or `netconsole` loaded; stock firmware unchanged (`/lib/firmware/amvenc/` holds only
`h264_enc_mc_gxl.bin`, sha256 `9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684`); nothing written
under `/lib/modules`, initramfs or boot config, so no autoload installed; the debug sysctls back to the boot defaults.
The only reboot was the planned deadlock repro (hung-task panic, automatic reboot, no replug); no reboot was needed
for recovery.
