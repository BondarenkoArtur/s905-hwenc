# What else the S905L (GXL) encode hardware can do: H.264 tools, other encoders, helper blocks (2026-11-27)

Read-only study on the Mac. Nothing here was run on the stick in this phase; later results are listed in §4. Each answer is marked:
- **CONFIRMED**: shown by a file and line, a ucode word index, a register, a datasheet page or a parsed bitstream.
- **INFERRED**: my reading of that evidence, not proven on this chip.

Ucode word indices are decimal, as printed by `re/tools/dis1.py` (RE2-REPORT.md §1).
"live" is the ucode we run (`firmware/h264_enc_mc_gxl.bin`, sha256 `9a2a1e62…`).
Source trees were downloaded locally (not in this repository). The sources are listed at the end.

## Short answers

| Question | Answer | Label |
|---|---|---|
| CABAC | Amlogic has a CABAC ucode (`ga_h264_enc_cabac.bin`) for G12A and later. It drives an entropy engine through HCODEC registers 0x1d60–0x1d64. The vendor driver loads it only on G12A and newer. Nothing shows that GXL silicon has that engine. Test 1 settles it in about 15 minutes. | CONFIRMED for the ucode and driver; INFERRED "absent on GXL" |
| B-frames | No. Every encoder ucode writes only slice_type 7 (I) and 5 (P). Motion estimation takes one reference canvas, and the HCODEC has no co-located MV path. | CONFIRMED (ucode); INFERRED (hardware) |
| 8x8 transform / High profile | No. Quantisation tables exist only for I4x4, I16x16 and inter 4x4, and the VLC command set has no transform_size_8x8 element. Even the newest HCODEC ucode (G12A CABAC) writes Main, not High. | CONFIRMED (ucode, driver); INFERRED (hardware) |
| Field / MBAFF | No. The SPS says frame_mbs_only_flag=1, and no field controls exist in the encoder register map. It does not matter for progressive game capture. | CONFIRMED (SPS); INFERRED (hardware) |
| More than one reference frame | No. The SPS says max_num_ref_frames=1, and ME_PIC_INFO[31:24] holds one reference canvas. | CONFIRMED |
| JPEG encoder | **Yes.** It is the same HCODEC in JPEG mode, with its own small ucode `gxl_jpeg_enc.bin` (public, in the CoreELEC ucode pack). The S905X datasheet lists it. It cannot run at the same time as H.264. | CONFIRMED |
| HEVC encoder | No. The Wave420L HEVC encoder exists on GXM (S912), GXLX, G12A/G12B and SM1, not on GXL. | CONFIRMED |
| VP8/VP9 encoder | No. There is no ucode or driver for either on any Amlogic chip in these trees. | CONFIRMED |
| Helper blocks | The HCODEC's own input stage (MFDIN) already converts RGB→YUV, resamples chroma and has 3D noise reduction. GE2D exists on GXL, but mainline 6.12 drives GE2D only on AXG and only for RGB. VDIN1 (display loopback capture) has no mainline driver. | CONFIRMED |

Main finding: the profile tools are not where the bitrate goes. x264 ultrafast turns off CABAC, B-frames, the 8x8
transform, extra references and even deblocking, which leaves it with fewer tools than this hardware. Yet the hardware needs **1.3–1.8x
ultrafast's bitrate** on CS:GO for the same VMAF (REPORT.md). The loss is in mode decision, motion search and rate control,
which the host-side tuning (TUNING.md) and the ucode analysis (RE2-REPORT.md) target. CABAC, if it turns out to exist, would add about 9–14% on top of that.

---

## 1. H.264 profile features

### 1.1 What the stream says today (CONFIRMED, parsed with ffmpeg `trace_headers` from `test/hw_testsrc2_720p_60f_qp28.h264`)

- SPS: profile_idc 66, all constraint_set flags 0, level_idc 40, max_num_ref_frames 1, frame_mbs_only_flag 1,
  direct_8x8_inference_flag 1, pic_order_cnt_type 0, no VUI.
- PPS: entropy_coding_mode_flag 0 (CAVLC), num_ref_idx_l0/l1_default_active_minus1 0, weighted_pred_flag 0,
  weighted_bipred_idc 0, deblocking_filter_control_present_flag 0 (deblocking on, offsets 0).
- Slices: type 7 (I) on IDR and 5 (P) on the rest, one slice per picture.

### 1.2 Fixed hardware and ucode

The ucode (AMRISC, RE2-REPORT.md) writes every header bit itself through `VLC_PUSH_STREAM`. It then sequences the
per-MB pipeline: it issues VLC commands, does rate control and caches neighbour data. The per-pixel and per-coefficient
work happens in fixed blocks:

| Block | Does | Evidence |
|---|---|---|
| MFDIN | input fetch; RGB→YUV (`r2y`), 444/422→420 chroma resampling, spatial and temporal noise reduction | `kmod/vendor_encoder.inc:734-912` (`mfdin_basic`, `nr_mode` 0–3) |
| ME | motion search on **one** reference canvas | ucode @699–702 (live): `ANC0_CANVAS_ADDR` inserted into `ME_PIC_INFO[31:24]` |
| IE | intra 4x4 and 16x16 decision | `QDCT_ADV_CONFIG` bits `ie_I16_enable`, `detect_I16_from_I4` (`kh314_encoder.c:1762-1795`) |
| QDCT | 4x4 transform, quantiser, inverse path for reconstruction; separate JPEG 8x8 DCT mode | quant tables I4/I16/inter only (`vei:371-434`); `HCODEC_QDCT_JPEG_*` 0x1f25–0x1f2b (4.9 `hcodec_regs.h:609-615`) |
| VLC | CAVLC elements and residuals from commands 1–9 and 15 (mb_type, I4 modes, chroma mode, cbp, dqp, residual, skip run, B8 mode, MVD, MB done); Huffman for JPEG | `kh314_encoder.h:795-802`; `HCODEC_VLC_JPEG_CTRL`/`HUFFMAN_*` 0x1d58–0x1d5b (`hcodec_regs.h:578-581`) |
| DBLK | in-loop deblocking of the reconstruction | `HCODEC_DBLK_*` 0x1950–0x197f |

So a ucode patch can change any **header field** (profile_idc, level, constraint flags, VUI, slice header). It cannot add an
entropy mode, a transform size or a prediction structure that ME, QDCT and VLC do not compute.

### 1.3 Feature by feature

**CABAC: needs a hardware engine. GXL is not known to have one. INFERRED absent; test 1 decides.**
- CONFIRMED: the CoreELEC/Amlogic ucode pack has `ga_h264_enc_cabac.bin` (fmt `h264_enc_cabac`, cpu `ga`, sha256
  `b3f1c3c8e3d26b1b1a549ce51627ad9313c7f57d96fa23fdbc6484d976d2deab`; the same data in the 2019 `h264_enc.bin` @a4ceeb2f and
  the 2021 4.9.269 `video_ucode.bin`).
- CONFIRMED: the vendor 4.9 driver picks it only when `get_cpu_type() >= MESON_CPU_MAJOR_ID_G12A`
  (`ce49_encoder.c:517-535`, table at `:448-452`). It picks `txl_h264_enc_cavlc` for TXL and `gxl_h264_enc` for GXL.
  The TXL name says CAVLC explicitly.
- CONFIRMED by a mnemonic diff against ucode B (`txl_h264_enc_cavlc`, which runs on our GXL with `fw_iface=1`,
  FIRMWARE2.md): the CABAC ucode is ucode B plus about 70 words. All of the CABAC differences go through registers
  0x1d60–0x1d64, which are not named in any public `hcodec_regs.h` (4.9 and 5.4 end at `VLC_ENC_COEFF_BITS` 0x1d5d):
  - SPS word 118: profile byte `0x42` → `0x4d` (Main, 77). PPS word 206: `entropy_coding_mode_flag` pushed as 1.
  - Slice start (@394–411 I, @786–808 P): reg 0x1d60 = slice QP in bits 5:0, bit 6 set, bit 10 set on P slices;
    then pulse bit 15 and set bit 14. The QP, slice type and init pulse are the inputs of CABAC context initialisation (H.264 §9.3.1.1).
    Before the pulse it pushes `0xffff` through `VLC_PUSH_STREAM`, which fits cabac_alignment_one_bit (my reading).
  - P slice header: one extra ue(v) 0 between dec_ref_pic_marking and slice_qp_delta (@782–783). That is where
    `cabac_init_idc` sits, and the standard puts it only in P/B slices (my reading of position and value).
  - The 8-bit `mtspi VLC_PUSH_STREAM` form is `[7:5]` = bit count, value MSB-first from bit 4. So `#0x20` pushes one '0',
    `#0x30` one '1', and `#0x40` two '0's. This is consistent across the whole PPS (@202–231): pps_id, sps_id, entropy flag,
    bottom_field flag, three ue(0), weighted_pred, weighted_bipred '00', and so on.
  - Per MB: two extra top words (0x1d61, 0x1d63) and two extra left words (0x1d62, 0x1d64) of neighbour state,
    cached and DMA'd alongside `HENC_TOP_INFO_0/1` and `HENC_LEFT_INFO_0/1`. CABAC context selection needs neighbour
    mvd/cbp/skip data that CAVLC does not.
  - The `MB_SKIP_RUN` ue(v) pushes are removed (CABAC codes mb_skip_flag per MB). The new VLC command 0x0a is issued
    at slice end, and reg 0x1d60 bits 12/13 are set and then polled until the VLC is idle (@1336–1350).
- Conclusion: the arithmetic coder is fixed hardware inside the G12A VLC. The ucode only configures it.
  No public source names or describes 0x1d60–0x1d64 for GXL. The GXL ucode and driver never touch them.
  The S905X datasheet (§3.4, p.11) lists the H.264 encoder without a profile.
  INFERRED: GXL has no CABAC encoder, because Amlogic made a CAVLC-only ucode for TXL, a later chip than GXL, in the same 2021 build.
- Software CABAC in ucode: INFERRED not feasible in real time. 1080p30 is 244,800 MB/s. At the 667 MHz HCODEC clock
  that leaves about 2,700 cycles per MB, which the existing per-MB orchestration already spends (estimate). A software
  arithmetic coder needs tens to hundreds of bins per MB at several instructions each.
- Gain if present: 9–14% average bitrate saving over CAVLC at 30–38 dB on broadcast test material
  ([Marpe, Schwarz, Wiegand, IEEE TCSVT 2003](https://scispace.com/papers/context-based-adaptive-binary-arithmetic-coding-in-the-h-264-6rce4n2r0s)). Not measured here.
- Cost if present: no kmod work beyond what exists. `fw_iface=1` already provides the 4.9 host interface. ucode B
  needed nothing more on GXL, and the G12A host path differs from TXL only in power, clock and reset code
  (`ce49_encoder.c` `>= G12A` appears only at `:523`). henc already writes whatever SPS/PPS the ucode emits.

**B-frames: no.**
- CONFIRMED: slice_type is pushed only as `#7` (@336, @2051) and `#5` (@728, @2124) in live, and the same holds in the CABAC
  ucode (@325, @727, @2129, @2194). The host protocol has only `ENCODER_IDR` (3) and `ENCODER_NON_IDR` (4)
  (`ce49_encoder.h:454-470`). `HENC_B_PICTURE 2` and `HENC_MB_Type_BSKIP_DIRECT` exist only as unused constants in
  the 3.14 ucode header (`kh314_encoder.h:807-814`).
- CONFIRMED: ME gets one reference canvas per picture (`ME_PIC_INFO[31:24]` from `ANC0_CANVAS_ADDR`, live @699–702).
  The encoder ucodes read only ANC0 of the 32 `ANC0..31_CANVAS_ADDR` registers (0x1990–0x19af; CONFIRMED by `sprs.py`
  on live, A and the CABAC ucode). INFERRED: the 32-entry table is the motion-compensation block inherited from the
  decoder design, not a sign of multi-reference ME.
- INFERRED: B pictures would need a second reference in ME, bi-prediction averaging, stored co-located MVs for direct
  mode, and B mb_type/sub_mb_type coding in the VLC. None of these has a register in the GXL HCODEC map.
- Gain if it existed: estimate 10–20% for 2–3 B-frames on typical content (my estimate, no source checked). Live streams often run
  without B-frames for latency anyway.

**8x8 transform / High profile: no.**
- CONFIRMED: the quantiser takes three 32-entry tables: I4, I16 and inter (`hcodec_prog_qtbl`, `vei:371-434`;
  RE2 §3.1). There is no 8x8 table and no transform_size_8x8_flag in the VLC command list. The newest HCODEC ucode writes
  profile 77 (Main), not 100 (High) (CABAC ucode word 118).
- INFERRED: the QDCT's JPEG 8x8 DCT (`QDCT_JPEG_*`) cannot stand in for it. The H.264 8x8 transform is a specific
  integer transform that the decoder must match exactly, and intra 8x8 prediction and 8x8 CAVLC interleaving are missing
  as well. (`HENC_MB_Type_I8MB 0xd` in the ucode header is another unused constant.)
- Gain if it existed: about 10% average for HD from all FRExt tools together ([academia.edu summary of FRExt](https://www.academia.edu/90562842/Fast_2_Dimensional_8_x_8_Integer_Transform_Algorithm_Design_for_H_264_AVC_Fidelity_Range_Extensions);
  the primary source is Sullivan/Topiwala/Luthra, SPIE 2004, which I did not read).

**Field / MBAFF: no.** CONFIRMED frame_mbs_only_flag=1 in the SPS. INFERRED: the HCODEC register map has no field or MB-pair
controls (no such names in `hcodec_regs.h`). Game capture is progressive, so this has no use here.

**More than one reference frame: no.**
- CONFIRMED: max_num_ref_frames=1, one ME reference canvas.
- INFERRED: with a ucode change to the SPS and slice header (max_num_ref_frames 2, ref_pic_list_modification) and
  henc keeping a third reconstruction buffer, the host could pick *which* past frame is the single reference
  (long-term reference for error recovery, or temporal layers). That gives no compression gain per frame, and live
  streaming to a service does not need it. Not worth it here.

**Main profile without new tools**: legal (Main allows CAVLC with I/P only) and one ucode word (`movi r8,#0x8420` @129 →
`#0x84d0`; the CABAC ucode's own change at its word 118). It gains nothing; only the label changes.

**Header fixes that do help (host or ucode, not new tools):**
- Set constraint_set0/1 flags (byte 0x00 → 0xc0, live @131). This declares the stream Constrained Baseline. It already
  conforms: no FMO, ASO or redundant slices.
- Add VUI: timing (muxers then stop guessing 25 fps, REPORT.md), colour description and video_full_range_flag, and
  bitstream_restriction with max_dec_frame_buffering=1 for decoder latency.
- Both can be done in henc by rewriting the SPS that the ucode emits. No stick risk.

---

## 2. Other encoders on GXL

| Encoder | On GXL? | Evidence | Effort on our 6.12 module | Use for streaming |
|---|---|---|---|---|
| **JPEG** | **yes** | CONFIRMED. S905X datasheet §1 (p.10–11) and §3.4 (p.11) list JPEG and H.264 encoders up to 1080p60. 4.9 `jpegenc.c` loads `gxl_jpeg_enc` for every chip (`ce49_jpegenc.c:320-321`, `:2972-2973`) and has a GXL clock branch (`:3263`). It programs HCODEC JPEG registers (`QDCT_JPEG_*`, `VLC_JPEG_CTRL`, `VLC_HUFFMAN_*`). `gxl_jpeg_enc.bin` is in the 4.9.269 pack (16384 B, sha256 `4cbb8a9c25038d5d968f2e79de544a469aec820b470d91f0d3cd24d1e210223f`). It is a small ucode that touches 23 SPRs (`sprs.py`) and raises the same `ASSIST_MBOX2` IRQ. The H.264 driver refuses to start while JPEG holds the HCODEC (`ce49_encoder.c:3261-3264`). Buffer specs go up to 8192x8192 (`ce49_jpegenc.c:285-303`). The stick's stock Android kernel has the jpegenc driver built in (`jpegenc_*` in kallsyms, "amlogic, jpegenc" string), but there is no DT node and no JPEG ucode name string, so it was never usable there. The 3.14 khadas `jpegenc_mc.c` array is empty. | INFERRED 1–2 days. Reuse amvenc.c power, clock, canvas, IRQ and ucode loading, and port `init_jpeg_encoder`, the quant/Huffman table writes and MFDIN setup from the 4.9 `jpegenc.c` (3742 lines, much of it tables). It is a separate mode: a JPEG job and an H.264 stream cannot share the HCODEC. | Low. MJPEG is not an ingest codec for Twitch/YouTube. It could serve a local MJPEG preview or fast stills. An application that publishes H.264 video has no use for it. |
| **HEVC** | no | CONFIRMED. The Wave420L (Chips&Media) driver runs only on GXM, G12A, GXLX, G12B, SM1, SC2 (`ce49_vpu.c:2407-2414`) and prints "The chip is not support hevc encoder" otherwise. The stick's own 3.14 kernel carries that driver gated to GXM only (`kh314_vpu.c:1955-1957`) and that string, and its DTB has no `HevcEnc` node. GXLX is a different chip ID (0x26) from GXL (0x21) (mainline `meson-gx-socinfo.c:33,38`). The datasheet lists no HEVC encoder. | n/a | n/a |
| **VP8 / VP9** | no | CONFIRMED. The vendor encoder trees have only `h264`, `h265`, `jpeg` (4.9.269), plus `multi` (Wave521 H.264/HEVC, T7-era) and `vcenc` (VC8000E) in 5.15. The ucode packs have no `*vp8*enc*`/`*vp9*enc*` entries; the encoder formats are only h264_enc, h264_enc_cabac, h264_enc_cavlc and jpeg_enc. The `vp9` entries are decoders. | n/a | n/a |
| Multi-encoder (Wave521), VC8000E | no | CONFIRMED by the DT match (`cnm, MultiEnc`) and T7/SC2-era code in 5.15 `vpu_multi.c`; no such node in the stock GXL DTB. | n/a | n/a |

Decoders (context only): mainline 6.12 `meson_vdec` on GXL does H.264, VP9, MPEG-1/2 (`vdec_platform.c:54-100`). They share
`DOS_GCLK_EN0` with the encoder (REPORT.md "Not tested").

---

## 3. Helper blocks for an encode pipeline

| Block | On GXL | Mainline 6.12 | Notes |
|---|---|---|---|
| **MFDIN** (HCODEC input stage) | yes, CONFIRMED | ours (out-of-tree amvenc.ko) | Takes NV12, NV21, I420, YUV422/444 and RGB888/RGB565/RGBA8888 (`vendor_encoder.h:138-150`). Does RGB→YUV (`r2y_mode`, "Fixed to 1 (TODO)", `vei:796`; matrix not documented, INFERRED BT.601) and chroma resampling. Has spatial/temporal NR (`nr_mode` 0–3, forced to 0 on IDR, `vei:2196-2199`). The input buffer is sized for 1920x1088x4 (`vei:298-300`). It does **not** scale. henc always sends `FMT_NV12` and NR 0 (`tool/henc.c:91`). |
| **GE2D** (2D blitter: scale, rotate, colour convert) | yes, CONFIRMED: datasheet memory map 0xD0160000–0xD016FFFF "GE2D" (p.44–45). Stock DTB node `amlogic, ge2d`, IRQ SPI 150, clocks `clk_vapb_0`/`clk_ge2d` (`stock-dtb.dts:1023-1033`). The vendor encoder can use it to scale input (`use_ge2d`, `scale_enable`) | **no GX support**. `meson-ge2d` matches only `amlogic,axg-ge2d` (`ge2d.c:1039`); the only DT node is in `meson-axg.dtsi:1760`. It handles RGB formats only ("TOFIX Handle the YUV input formats", `ge2d.c:109`). Mainline has `RESET_GE2D` 70 for GX but no GE2D clock in `gxbb.c` | INFERRED effort several days: a DT overlay node, a clock-gate hack like the one for HCODEC, a check that the AXG register layout matches GX, and YUV support in the driver. The only gain is hardware scaling (for example 1080p→720p before encoding). |
| **VDIN1** (capture of the display output) | yes, CONFIRMED: `vdin0`/`vdin1` nodes and a `vdin1_cma` region in the stock DTB (`stock-dtb.dts:952,1127-1151`) | none: `drivers/gpu/drm/meson/` 6.12.114 has no vdin or writeback | INFERRED: the vendor's path for screen recording and Miracast. It would let the stick stream its own HDMI output without a CPU readback. Large port; worth it only if "stream what the stick displays" becomes a goal. |
| PSCALE | registers exist (`HCODEC_PSCALE_*` 0x1910–0x192e) | none | INFERRED: a decoder-side picture scaler copied into the HCODEC map. The encoder ucode never uses it. Unknown function, not worth chasing. |

---

## 4. Ranked: what is worth trying (none of this was run in this phase)

Later results: test 1 FAILED, the GXL HCODEC has no working CABAC engine (CABAC-TEST.md); test 2 works, RGB input is
converted as BT.601 limited range (HARDEN.md); test 3 is done on the host, `henc -X` (HEADERS.md); test 4 has no
result in these notes; test 5 works, JPEG and MJPEG encode (JPEG.md).

All tests run on the stick. They use the existing `amvenc.ko` `fw_name`/`fw_iface` parameters and
`henc`. Standard rollback after any test: `sudo rmmod amvenc` (reload with no parameters for the default ucode), and
delete any extra file under `/lib/firmware/amvenc/`. A hard hang means a replug.

**1. Try the G12A CABAC ucode on GXL (15 min; decisive; 9–14% if it works, expected to fail).**
- Mac: `python3 tool/fwpack.py video_ucode.bin ga_h264_enc_cabac.bin ga_h264_enc_cabac.bin` on the CoreELEC
  amlogic-4.9.269 `video_ucode.bin` (sha256 `b3f1c3c8…deab`), then rsync it to the stick and run `sudo cp ga_h264_enc_cabac.bin /lib/firmware/amvenc/`.
- Stick: `RAW=c120.nv12 bash <workdir>/profiles/cabac_try.sh` (test script, not published). It encodes 30 frames of 1080p CS:GO
  at QP 30 and 38 with the live ucode and then with the CABAC ucode (`fw_iface=1`). It logs bytes, profile, entropy flag,
  decoded frame count, decode errors, PSNR and the amvenc dmesg lines.
- Pass (CABAC present): profile `Main`, `entropy=1`, 30 frames, 0 decode errors, PSNR within 0.05 dB of base, and bytes
  9–14% lower at the same QP. Then repeat REPORT.md's CBR runs to get VMAF at equal bitrate.
- Fail modes:
  - timeout (`MPC_E` in the ucode's 1336–1347 wait, where it waits for VLC to accept command 0x0a);
  - decode errors or 0 frames (the VLC ignored 0x1d60 and wrote CAVLC under a CABAC PPS).
  Either is the "absent" answer.
- Risk: an encode timeout is handled by the driver. An unknown VLC command stalling the bus is unlikely but possible, so
  a replug is the worst case.
- If it is ambiguous: have the kmod read back regs 0x1d60–0x1d64 after a frame (the `rb_regs` list of the host-side tuning) and compare with
  a known R/W register. Do not poke them with `/dev/mem` while the HCODEC is powered down: DOS register access with the
  clock off can hang the bus (INFERRED).

**2. RGB input through MFDIN (CPU saving for RGB frames from another application or any RGB capture; about 1 h).**
- henc change: add `-f rgb24|rgba` that sets `cmd[3]` = `FMT_RGB888` (6) or `FMT_RGBA8888` (9) and the frame size
  3 or 4 bytes/pixel. Single-slot path only, since the two-slot fast path assumes NV12.
- Test: `ffmpeg -i csgo_1080.mkv -frames:v 120 -pix_fmt rgb24 -f rawvideo c120.rgb`, then
  `henc -f rgb24 -W 1920 -H 1080 -i c120.rgb -q 30 -o rgb.h264`.
- Measure:
  - colour accuracy: PSNR of the decode against both `-pix_fmt nv12` conversions (`-vf scale=out_color_matrix=bt601`
    and `bt709`, limited range). The matrix that gives > 45 dB is the one MFDIN uses;
  - `/usr/bin/time` CPU of `ffmpeg … -pix_fmt rgb24 - | henc -f rgb24` against `ffmpeg … -pix_fmt nv12 - | henc`.
    The RGB frame is twice as large, so the copy into the uncached buffer grows. Only a net CPU drop counts.
- Rollback: none needed; userspace only, default module.

**3. Header-only fixes: VUI and Constrained Baseline flags (host side, no stick risk; about 1 h).**
- Have henc rewrite the SPS (§1.3 "Header fixes"). Check with `ffprobe` (frame rate read from the stream, `Constrained Baseline`)
  and with an FLV mux. No bitrate change is expected.

**4. MFDIN noise reduction on noisy content (about 1 h; content-dependent, likely useless for game capture).**
- henc option to set `cmd[16]` = `nr_mode` (1 SNR, 2 TNR, 3 both). The kmod forces 0 on IDR frames.
- Test on a noisy clip (for example `ffmpeg … -vf noise=alls=8:allf=t`) and on CS:GO, at fixed QP 30 and in CBR 6000.
  Measure kbit/s and VMAF against the *clean* source.
- Expect lower bitrate on noisy input and some loss of fine detail on clean game footage (INFERRED).

**5. JPEG encoder bring-up (1–2 days; only if a JPEG/MJPEG use appears).** Port as in §2. Test: 1080p NV12 → JPEG,
decode with ffmpeg, PSNR against the source and frames per second. Then run an H.264 encode afterwards to check the
mode switch.

Not worth trying on GXL: HEVC, VP8/VP9, B-frames, 8x8 transform, field coding and multiple references (no hardware, §1–2),
Main-profile relabelling (no gain), GE2D (no mainline GX/YUV support; MFDIN covers conversion; scaling is its only gain), and
VDIN1 capture (large port, only for streaming the stick's own screen). The larger known levers are mode decision and
rate control: per-MB RC targets, ME_SUB tuning and intra/inter weights (RE2-REPORT.md §3, ASM-REPORT.md §5),
covered by the tuning work (TUNING.md, re/STICK-REPORT.md).

---

## Sources

- This repo: `kmod/vendor_encoder.inc` (`vei:`), `kmod/vendor_encoder.h`, `tool/henc.c`, `tool/fwpack.py`, REPORT.md,
  FIRMWARE2.md, `re/RE2-REPORT.md`, `re/ASM-REPORT.md`, `re/hcodec_regmap.txt`, `re/tools/dis1.py`, `re/tools/sprs.py`.
- The stick's stock Android 3.14 kernel: its DTB and kallsyms, dumped from the stick (not published).
- CoreELEC `video_ucode.bin` from branch amlogic-4.9.269 (FIRMWARE2.md ucode pack).
- [CoreELEC/media_modules-aml @60561618 (branch amlogic-4.9.269)](https://github.com/CoreELEC/media_modules-aml/tree/60561618f2bf154c1438d3c790b625ff01f215c3):
  `drivers/frame_sink/encoder/h264/encoder.{c,h}` (`ce49_encoder.{c,h}`),
  `…/jpeg/jpegenc.c`, `…/h265/vpu.c`. Branch `5.15.196_20260225` for the encoder directory list and `multi/vpu_multi.c`.
- [khadas/linux @1bd6972c](https://github.com/khadas/linux/tree/1bd6972cd0093725c0b1dc87f6546648bbb22452/drivers/amlogic/amports): `jpegenc.c`,
  `encoder.{c,h}` (`kh314_encoder.{c,h}`), `cnm/vpu.c` (`kh314_vpu.c`), `arch/ucode/jpegenc/jpegenc_mc.c`.
- Register headers: khadas `khadas-vims-4.9.y` and `khadas-vims-5.4.y`, CoreELEC `linux-amlogic` `amlogic-5.4.210`,
  hardkernel `odroidn2-4.9.y`, all `include/linux/amlogic/media/registers/regs/hcodec_regs.h`.
- Mainline stable v6.12.114 (git.kernel.org): `drivers/media/platform/amlogic/meson-ge2d/ge2d.c`, `arch/arm64/boot/dts/amlogic/meson-{gx,gxl,axg,g12-common}.dtsi`,
  `drivers/soc/amlogic/meson-gx-socinfo.c`, `drivers/staging/media/meson/vdec/vdec_platform.c`, `drivers/clk/meson/gxbb.c`,
  `include/dt-bindings/reset/amlogic,meson-gxbb-reset.h`, `drivers/gpu/drm/meson/`.
- [Amlogic S905X datasheet rev 0.2](https://www.scs.stanford.edu/~zyedidia/docs/amlogic/s905x.pdf). Text was pulled from the PDF streams.
  Page numbers come from the page footers and may be off by one. The datasheet does not document the HCODEC registers.
- x264 `common/base.c` (stable b35605ac): ultrafast at lines 496–516 turns off CABAC, B-frames, 8x8 and deblocking; the defaults at 384–454 turn them on.
- Marpe, Schwarz, Wiegand, "Context-based adaptive binary arithmetic coding in the H.264/AVC video compression standard",
  IEEE TCSVT 13(7), 2003: 9–14% average saving over CAVLC.

## Limits

- Nothing ran on hardware. Whether GXL silicon has the 0x1d60 CABAC block is the one open question that matters. Test 1 answers it.
- The roles of 0x1d60 bits (QP, enable, P-slice, init, start, flush) are read from how the ucode uses them. No document
  names them.
- The B-frame and 8x8 gain figures are estimates or secondary summaries. I did not read the primary FRExt paper.
- The datasheet's "H.264 up to 1080P@60fps" does not match the 30 fps measured on CS:GO 1080p (REPORT.md). I did not look into why.
