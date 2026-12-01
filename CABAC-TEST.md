# CABAC encoder ucode on the S905L (GXL) stick: PROFILES.md test 1 (2026-11-27)

## Result

**FAIL: the GXL HCODEC has no working CABAC entropy engine.** The G12A ucode `ga_h264_enc_cabac.bin`, loaded with `fw_iface=1`,
writes a CABAC header around CAVLC data, and its P frames hang:

- **IDR frame:** the SPS says Main (`profile_idc` 77) and the PPS says `entropy_coding_mode_flag` = 1. The macroblock data
  that follows is **bit for bit the CAVLC data** of the TXL CAVLC ucode that the CABAC ucode was built from. ffmpeg cannot
  decode it as CABAC: it fails at MB 0 and conceals the whole frame as grey.
- **First P frame:** it times out every time (3 of 3 runs that reached a P frame). The driver recovers with its light reset, and the module unloads.
- Registers 0x1d60–0x1d64 read **0** after the ucode has written them, before and after the frame.
- Both of PROFILES.md's fail modes happened (timeout, and decode errors with 1 of 30 frames). Following the test plan, I stopped
  there and ran no CBR/VMAF comparison.

Rollback is complete. The module is unloaded, `/lib/firmware/amvenc/` holds only the stock blob, and the test blobs, media
and outputs are gone. The stick did not reboot and needed no replug. Details are in "Rollback evidence" below.

**CONFIRMED** = measured in this run. **Inferred** = my reading of the measurements.

## Setup (CONFIRMED)

- Stick (S905L). `<workdir>/kmod/amvenc.ko` sha256 `e08f8023…` (the build of the static analysis and stick experiments, RE-REPORT.md and STICK-REPORT.md;
  `modinfo -p` lists `fw_name`, `fw_iface`, `rb_regs`, `rb_frame`, `fw_crc`). `<workdir>/tool/henc` sha256 `5971f810…`. Neither was changed.
- Input: the first 30 frames of the CS:GO 1080p mezzanine as raw NV12, `c30.nv12` (sha256 `392e0e37…`). It is the first
  93,312,000 bytes of `c120.nv12`, which I regenerated on the Mac with `ffmpeg -i csgo_1080.mkv -frames:v 120 -pix_fmt nv12 -f rawvideo`.
  Its sha256 `8528f748…` matches STICK-REPORT.md, and the mkv sha256 `1a6c19c7…` matches too.
- Ucodes, checked on the stick before every run by `cabac_try.sh` and confirmed loaded by the module's `fw_crc`:

| id | file | fw_iface | sha256 | fw_crc = file crc32 |
|---|---|---|---|---|
| base | `h264_enc_mc_gxl.bin` (stock, default) | 0 | `9a2a1e62…6684` | 3023311828 |
| txl (control) | `txl_h264_enc_cavlc.bin` (FIRMWARE2.md ucode B) | 1 | `47f66437…8b56` | 3334483207 |
| cabac | `ga_h264_enc_cabac.bin` (FIRMWARE2.md ucode C) | 1 | `b3f1c3c8…deab` | 2061635588 |

- I added the TXL control because PROFILES.md says the CABAC ucode is ucode B plus about 70 words. With B working under
  `fw_iface=1` in the same session, any CABAC difference comes from those words.
- The test script `cabac_try.sh` (not published) was changed to fit that kmod and the test plan. It reloads the module for every encode (a stuck
  ucode cannot carry into the next run), adds the TXL control, uses `timeout 90`, and skips a ucode's other QP after its
  first failure. It only encodes on the stick. The decode checks, header parsing and PSNR run on the Mac (ffmpeg 8.0.1)
  on the rsynced outputs.
- A detached root dead-man script (not published) was armed for 2400 s before the CABAC blob was first loaded. If the
  marker was missing when it fired, it would unload amvenc (rebooting if that failed) and remove the two test blobs. It
  never fired: I set the marker and stopped it after the last run.

## 1. Stock vs CABAC at QP 30 and 38, 30 frames, GOP 60 (CONFIRMED)

Stick logs: not published. Mac checks: `ffprobe` profile and frame count,
`ffmpeg -bsf:v trace_headers` for `profile_idc` and `entropy_coding_mode_flag`, `ffmpeg -v error … -f null -` line count,
and PSNR (6Y+U+V)/8 against `c30.nv12`.

| run | rc | bytes | profile_idc | entropy flag | frames decoded | decode error lines | PSNR dB | timeouts |
|---|---|---|---|---|---|---|---|---|
| base q30 | 0 | 2,485,185 | 66 Baseline | 0 | 30 | 0 | 37.947 | 0 |
| txl q30 | 0 | 2,485,518 | 66 | 0 | 30 | 0 | 37.948 | 0 |
| **cabac q30** | 1 (`frame 1 failed`) | 123,815 (frame 0 only) | **77 Main** | **1** | 1, fully concealed (Y = 128 grey) | 4 | frame 0 only: 14.85 (base frame 0: 39.18) | **1, on frame 1 (P)** |
| base q38 | 0 | 1,314,931 | 66 | 0 | 30 | 0 | 33.573 | 0 |
| txl q38 | 0 | 1,314,943 | 66 | 0 | 30 | 0 | 33.571 | 0 |
| **cabac q38** | 1 (`frame 1 failed`) | 65,870 (frame 0 only) | **77**¹ | **1**¹ | 1, concealed¹ | 4¹ | n/a | **1, on frame 1** |

¹ The Mac checks for cabac q38 are from the single-frame repeat `rep_cabac_q38.h264` (65,856 bytes, §2). I deleted the
30-frame run's output in the rollback before copying it to the Mac. Its stick log line and dmesg are in the stick log (not published).

- The decode errors are the same each time: `top block unavailable for requested intra mode -1` and
  `error while decoding MB 0 0, bytestream 123775` (65820 at QP 38). Each line appears twice because ffmpeg decodes twice
  (probe and decode).
- amvenc dmesg for the CABAC runs (QP 30 run and the `-n 2` repeat):

```
amvenc: ucode amvenc/ga_h264_enc_cabac.bin (vendor name h264_enc_mc_gxl) 24576 bytes, w0=06810001, fw_iface 1
amvenc: encode failed/timeout (left=0) cmd 4 1920x1080
amvenc: mb info 0x10000001 status 0x5 dct 0x0 vlc 0xb00000ef me 0x21120777 pc 0xa21 debug 0x0
amvenc: scratch_n 0x0 pc 0xa58 0xa0b 0xa1b
amvenc: ucode amvenc/ga_h264_enc_cabac.bin (vendor name h264_enc_mc_gxl) 24576 bytes, w0=06810001, fw_iface 1
amvenc_avc_light_reset finish, wq:… ret=0
amvenc: release
```

- Timeout PCs (`MPC_E`, in words): q30 run 0xa21, then 0xa58 0xa0b 0xa1b; q38 run 0x959, then 0x943 0xa56 0xa54;
  repeat run 0xa0b, then 0x943 0xa56 0xa53. `ENCODER_STATUS` read 0x5 every time, `SCRATCH_N` 0.
  Base and TXL had no timeouts and no amvenc error lines.

## 2. The CABAC IDR slice holds CAVLC data (CONFIRMED)

I re-ran single frames for a clean IDR (readback and repeat scripts, not published):

- At QP 30 the CABAC ucode gave the same file three times (sha256 `ec2ce4db…`, 123,575 bytes). The `-n 2` run gave the
  same file again, then timed out on frame 1. The TXL ucode's IDR is also 123,575 bytes. At QP 38, both are 65,856 bytes.
- Bit comparison of the IDR slice RBSP (bit-comparison helpers, not published):
  - The CABAC slice is the TXL slice header (bits 0–34 at QP 30, 0–36 at QP 38), then the `cabac_alignment_one_bit`s
    up to the byte boundary (5 at QP 30, 3 at QP 38), then the TXL ucode's CAVLC macroblock data, bit for bit
    (988,351 bits at QP 30). The CABAC slice ends without an rbsp stop bit.
  - I rewrote the stream as CAVLC on the Mac: PPS flag cleared, alignment bits dropped, stop bit restored. The IDR slice
    NAL is then **byte-identical** to the TXL ucode's at both QPs. It decodes with 0 error lines and 0 concealment, to
    the same frame as TXL (md5 `536c4e3b…` at QP 30, `69e95804…` at QP 38).
  - Only clearing the PPS flag is not enough: the alignment bits still break MB 0.
- So the CABAC ucode's slice-start writes to 0x1d60 (QP, slice type, init pulse) and its per-MB writes to 0x1d61–0x1d64
  **changed zero bits** of the entropy-coded data. Real CABAC would also have made the IDR about 9–14% smaller. It came
  out the same size as CAVLC.
- One anomaly: in the first two 30-frame runs, frame 0 came out 240 bytes (QP 30) and 14 bytes (QP 38)
  larger than in every later run. Its MB data differs from TXL's from bit 388 on and does not decode as CAVLC either.
  The later `-n 1` and `-n 2` runs were all identical to TXL. Inferred: henc's 30-frame path queues the next input before
  frame 0 finishes, and that interacts with the CABAC ucode's extra DMA of neighbour words. I did not chase this, because
  it does not change the result: neither form is decodable CABAC.

## 3. Register readback 0x1d60–0x1d64 (CONFIRMED values; meaning Inferred)

Done through the kmod (`insmod … rb_frame=0 rb_regs=0x1d5c,0x1d5d,0x1d60,…,0x1d65`), not `/dev/mem`. The snapshot is
taken right before the IDR frame starts and again after it is done:

| reg | TXL before | TXL after | CABAC before | CABAC after |
|---|---|---|---|---|
| 0x1d5c `VLC_ENC_MV_BITS` | 0 | 0 | 0 | 0 |
| 0x1d5d `VLC_ENC_COEFF_BITS` | 0 | 717735 | 0 | 717735 |
| 0x1d60 | 0 | 0 | 0 | **0** |
| 0x1d61–0x1d64 | 0 | 0 | 0 | **0** |
| 0x1d65 | 0 | 0 | 0 | 0 |

The ucode writes the slice QP into bits 5:0 of 0x1d60 at slice start and sets bits 12 and 13 at the slice-end flush
(ga.lst @1336–1339). The code I read clears only bit 6 afterwards (@1348–1350). A register that latched those writes would
read back non-zero after the frame, unless bits 12/13 are self-clearing pulses and something else cleared the QP field. It reads 0, the same as under
the TXL ucode, which never writes it. The live neighbour 0x1d5d shows the readback path works. Inferred: 0x1d60–0x1d64 are
not implemented on GXL (writes are dropped and reads return 0). Together with §2, I read this as "the CABAC engine is absent".

## 4. Why the P frame hangs (Inferred)

The timeout PCs are not in the VLC-command-0x0a wait at @1336–1347 that PROFILES.md predicted. They are in the CABAC
ucode's main loop, which polls `HENC_SCRATCH_0` (`ENCODER_STATUS`) for commands 1–4 (ga.lst @2644–2648), and in the RC
helper at @2370–2393 that returns into it. `ENCODER_STATUS` holds 5, which that loop does not dispatch. So the ucode
looks idle without ever signalling `NON_IDR_DONE`. It is not stuck on the VLC. The P path also drops the `MB_SKIP_RUN`
CAVLC pushes because it expects the CABAC engine to code skip flags. I did not trace further, because the IDR result
already answers the question. A host-interface gap on P frames could not make a CAVLC VLC write CABAC.

## Not done / limits

- No CBR/VMAF comparison: the test failed, and the test plan stops there.
- The kmod skips the TXL-gated host writes of the vendor driver (`V5_SIMPLE_MB_CTL` and similar), because the chip is GXL.
  They are mode-decision settings, not entropy settings (CoreELEC media_modules-aml @60561618 `drivers/frame_sink/encoder/h264/encoder.c:2276-2290`). Inferred: they cannot
  turn on an entropy engine.
- The labels in `ga.lst` (main loop, RC helpers) come from PROFILES.md's disassembly of the CABAC ucode. I read the
  instructions at the PCs, not a full trace.

## Rollback evidence (CONFIRMED)

Afterwards: amvenc not loaded, `/lib/firmware/amvenc/` holds only the stock `h264_enc_mc_gxl.bin` (sha256
`9a2a1e62…6684`), `ga_h264_enc_cabac.bin`, `txl_h264_enc_cavlc.bin`, `c30.nv12` and the outputs deleted, no autoload
installed, no reboot needed.

## Files

- Scripts (not published): the test, dead-man, rollback, readback and repeat shell scripts, and the Python helpers that
  flip the PPS flag, convert the CABAC slice to CAVLC, align bits, compute frame-0 PSNR and compare slices.
- Stick logs, dmesg per run, per-frame csv, the sha256 list of the inputs and every output, and the encoded outputs are
  not published.
