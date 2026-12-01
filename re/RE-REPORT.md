# Static RE of the GXL AMRISC H.264 encoder ucode, and where the intra/inter MB decision lives (2026-11-27)

**Scope.** Static reverse engineering only; no hardware access in this phase. Nothing here is
confirmed on hardware yet; the one-word patch proposed at the end is what a stick test would need.

**Headline result (static, not yet stick-proven).** The AMRISC ucode does **not** make the
per-macroblock intra-vs-inter choice. It is a sequencer + syntax emitter + stats mover. The
decision is made by the fixed-function IE (intra estimation) and ME (motion estimation) blocks
and the "mixed result" selection logic, parameterised by a handful of HCODEC comparator registers
(`IE_WEIGHT`, `SAD_CONTROL_0/1`, `ME_WEIGHT`, `V3_F_ZERO_CTL_0/1`, `V4_FORCE_SKIP_CFG`). The ucode
only *forwards* those comparator values from host-filled local memory into the registers; it never
branches on an IE-SAD-vs-ME-SAD comparison. So the bitrate floor is set by those registers and the
host `ADV_CONFIG` enable bits, and the decisive experiment is the host-side tuning's one-field host register sweep,
which is equivalent to any ucode-side weight change. See **"Where the decision is"** and
**"What this means for the floor"** below.

Credit: the ISA framing and the 0BSD disassembler skeleton are from Forest Crossman's
[cyrozap/amlogic-video-codec-re](https://github.com/cyrozap/amlogic-video-codec-re) (0BSD for code,
CC-BY-SA 4.0 for notes). His notes/code are cloned under `re/ext/` and are the starting point for
the opcode layout. Observations about that work are paraphrased, not quoted.

---

## 1. Exact blob accounting

| File | Bytes | LE words | Last non-zero word | Non-zero span | sha256 (data) |
|---|---|---|---|---|---|
| `firmware/h264_enc_mc_gxl.bin` (the stick's live ucode) | 10520 | 2630 | index 2603 | **2604 words** (0..2603), then 26 zero words | `9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684` |
| `firmware/h264_enc_mc_gxtv.bin` | 10480 | 2620 | 2594 | 2595 | control |
| `firmware/h264_enc_mc_txl.bin` | 10480 | 2620 | 2588 | 2589 | control |
| `firmware/h264_enc_mc_gx.bin` | 8280 | 2070 | 2049 | 2050 | older, large deltas |
| `firmware/ce_gxl_h264_enc_edc596f8.bin` | 24576 | — | — | `KCAP` container (one 16 KB entry, rest zero) | `edc596f8…` |
| `firmware/ce_txl_h264_enc_cavlc_47f66437.bin` | 24576 | — | — | `KCAP` container | `47f66437…` |

The `ce_*.bin` files are `PACK`/`KCAP` containers (`tool/fwpack.py` lists/extracts entries; the
encoder ucode is the first 16 KB of a 24 KB entry, the tail zero). `FIRMWARE2.md` already proved all
public GXL-capable encoder ucodes are ~97–99.5% word-identical and give the same numbers on the
stick, so the floor is not a ucode-revision artefact. This report works on the live GXL blob.

## 2. ISA, as far as it is validated

Every instruction is a 32-bit LE word with **bits 31:28 == 0** (28-bit ISA, matching cyrozap).
Opcode is **bits 27:22** (6 bits). This is a refinement over the "bits 31:26 = 4 classes" framing in
`FIRMWARE2.md`: the four observed top-byte values are just the high bits of this 6-bit opcode.

Operand fields that decode consistently across the blob:
- a destination/source GP-register index in **bits 5:0** (`r0..r56` are used; the vendor
  `encoder.h:420-556` AMRISC register aliases map onto these),
- a second register / small field in **bits 11:6**,
- a 12-bit immediate in **bits 19:8** used as the **special-register (HCODEC) address** for the
  move family (see below), and a 16-bit immediate in **bits 21:6** for the move-immediate op.

Opcode histogram (non-zero words, op:count):
`1:6 2:4 8:38 9:31 13:8 14:2 16:182 17:27 18:6 21:20 22:41 24:298 25:215 26:247 27:55 28:77 29:98
30:139 31:128 32:118 36:105 37:114 38:108 39:47 40:3 41:25 42:46 43:12 44:10 45:16 46:17 47:30
48:80 49:55 50:2 51:32 52:2 56:2 60:2`.

**Decoded opcodes (high confidence, evidence in parentheses):**

| op (dec/hex) | mnemonic | meaning | evidence |
|---|---|---|---|
| 26 / 0x1a | `movi rD, #imm16` | load 16-bit immediate (bits 21:6) into rD | `6810001`→r1=0x0400; immediates match later register uses |
| 24 / 0x18 | `mtsp SPR[addr], rS` | write GP reg to HCODEC special reg at addr=bits19:8 | addresses resolve to the exact `hcodec_regs.h` map (e.g. `6030400`→`MCPU_INTR_MSK`, `60f3a00`→`SAD_CONTROL_0`) |
| 25 / 0x19 | `mfsp rD, SPR[addr]` | read HCODEC special reg into GP reg | `64d3008`→`VLC_INT_CONTROL`, `64f6809`→`IE_SAD_3` |
| 32 / 0x20 | `mtspi SPR[addr], #imm8` | write 8-bit immediate (bits 7:0) to special reg | `80ad600`→`HENC_SCRATCH_M`=0, `8030504`→`MCPU_INTR_REQ`=4 |
| 48 / 0x30 | `jmp rel13` | unconditional PC-relative branch, signed 13-bit (bits 18:6) | all 80 targets land on instruction boundaries |
| 49 / 0x31 | `jcc rel13` | conditional PC-relative branch (condition in bits 21:19, always 0x7 here) | all 55 targets in range; used as loop/guard back-edges |
| 51 / 0x33 | `sync`/wait (`0xcc00000`) | zero-operand barrier/return; always `cc00000`, ends basic blocks, never a branch | 32 occurrences, each immediately preceding a new block head |
| 30 / 0x1e, 31 / 0x1f | `ld`/`st` local-memory slot | op30 reads a local-data slot into a reg, op31 writes a reg to the same slot (slot = bits 21:6) | paired load/store on the same slot (e.g. 2529 ld slot0x33 → 2533 st slot0x33); slot numbers match the commented LMEM map in `encoder.h:697-760` |

**Partly decoded (ALU family, operate on GP regs; exact function per-opcode not separated):**
ops 8,9,16,17,18,21,22,27,28,29,36,37,38,39,40,41,42,43,44,45,46,47 — register/immediate
arithmetic and logic (add/sub/and/or/shift/compare). Their register fields decode cleanly; which is
which is not needed to locate the mode decision, so it is left as future work.

**Control (low count, not separated):** ops 1,2,13,14,50,52,56,60. Note op13 is the only truly
unexplained word: it appears 8 times and is always the identical word `0x3409289` — a single fixed
instruction, not random data.

**Classification of the 2604 non-zero words:** 156 `nop` (0x0), 1045 fully decoded
(move/branch/sync/ld-st), 1375 partly-decoded ALU, 20 low-count control, **8 unknown** — and those
8 are all the one repeated `0x3409289`. So >99.6% of words are accounted for as code (no word
decodes as out-of-range garbage), and **every one of the 135 branch targets is in range** and lands
on a block boundary.

## 3. Validated CFG landmarks

- **0–41 reset/boot:** mask interrupts (`MCPU_INTR_MSK`), `jmp`s to the main dispatch; index **40**
  (`sync` + a small block at 41–56) is the **error/re-init handler** — the per-MB loop branches here
  only on a guard condition, it is not the mode path.
- **42–111 slice/stream setup:** clears `HENC_SCRATCH_M`, `VLC_TOTAL_BYTES`, pushes the VLC stream
  buffer; reads the host command words out of `HENC_SCRATCH_*`.
- **~845–1050 MB sequencing core:** `LMEM_DMA` transfers of top/left MB info; `VLC_MB_INFO` /
  `VLC_MB_HEADER_INFO` reads.
- **1156–1237 SAD/MV read-out:** reads `IE_SAD_0..3` and `ME_SAD_0..3` and the top/left intra info,
  shuffles them into the MB info dump — **this is a stats/dump path, not a decision branch** (see §4).
- **2253–2438 LMEM/CBR + quant-table load:** `LMEM_DMA` from `HENC_SCRATCH_4`/`_3` (the CBR table and
  MB-size addresses), then 17× `QUANT_TABLE_DATA` writes — the per-MB QP table the `henc` tool fills
  (`tool/henc.c:81-87`).
- **2473–2498 comparator-weight programming (the levers):** reads local slots 0xf0..0xf5 and writes
  `V4_FORCE_SKIP_CFG`, `IE_WEIGHT`, `SAD_CONTROL_0`, `ME_WEIGHT`, `SAD_CONTROL_1`, `V3_F_ZERO_CTL_0`,
  `V3_F_ZERO_CTL_1`. These local slots are DMA'd in from host DRAM, i.e. the ucode forwards the
  host-chosen weights verbatim.
- **2569–2603 per-MB main loop + done:** reads `VLC_MB_INFO`, writes `ME_STATUS`, `MB_SKIP_RUN`,
  raises `ASSIST_MBOX2_IRQ_REG` / `MCPU_INTR_REQ` to signal the host.

A full annotated listing is produced by `re/tools/dis1.py` from the fetched blob (not published). Register map used: `re/hcodec_regmap.txt`.

## 4. Where the intra/inter decision is, tied to vendor source

The decision is **fixed-function hardware (IE + ME + "mixed result" selection)**, not ucode logic.
Four independent lines of evidence:

1. **The host asks the hardware to auto-pick.** For P frames the host sets
   `ie_me_mb_type = (AUTO<<4)|(AUTO<<0)` (khadas/linux @1bd6972c `drivers/amlogic/amports/encoder.c:3177-3180`, `HENC_MB_Type_AUTO=0xf`
   in `encoder.h:826`), then writes it to `IE_ME_MB_TYPE` (`HENC_SCRATCH_D`) via
   `avc_init_ie_me_parameter` (`encoder.c:1069`). The ucode reads `HENC_SCRATCH_D` and forwards it to
   `IE_ME_MB_INFO` (ucode idx 411-412 and 791-792). It does not override it.
2. **The host enables hardware mixed-mode selection.** `avc_prot_init` programs `QDCT_ADV_CONFIG`
   with `mb_type_use_ie_result`, `detect_I16_from_I4`, `ie_I16_enable`, `me_cb_ie_read_enable`,
   `ie_cur_data_from_me`, `mb_type_use_mix_result`, and `VLC_ADV_CONFIG` with the mix bits
   (`kmod/vendor_encoder.inc:1214-1248`; the P-picture path flips the "…will enable in P Picture"
   bits on). These bits make the IE/ME comparator pick the MB type in silicon.
3. **The ucode reads the SADs only to dump them.** At ucode idx 1156-1166 it reads `IE_SAD_3`,
   `ME_SAD_3`, `IE_SAD_0`, `ME_SAD_0`, `IE_SAD_1`, `ME_SAD_1`, `IE_SAD_2`, `ME_SAD_2` into r9/r11,
   with the GP regs immediately reused and the values moved into the MB info buffer. There is **no
   compare-and-branch that selects the MB type** from these; the conditional branches in this region
   (idx 1215/1229/1237) target the error/re-init handler at idx 40, i.e. they are guards, not the
   mode choice. The per-MB `mb_type` the ucode emits as syntax is read back from `VLC_MB_INFO`
   (idx 1066/1073/1426/1442/2035/2108), which the hardware has already filled.
4. **The ucode's only mode-relevant writes are the comparator weights, and it forwards them from
   the host.** Block 2473-2498 writes `IE_WEIGHT`, `SAD_CONTROL_0` (`ie_sad_offset_I16/I4`),
   `ME_WEIGHT`, `SAD_CONTROL_1` (`me_sad_offset_INTER` + the SAD shifts), `V3_F_ZERO_CTL_0/1`,
   `V4_FORCE_SKIP_CFG` from local slots that are DMA'd in from host DRAM. The host sets the same
   registers directly in `avc_prot_init` (`vendor_encoder.inc:1268-1310`) from
   `request->i4_weight / i16_weight / me_weight` (defaults `I4MB_WEIGHT_OFFSET=0x655`,
   `I16MB_WEIGHT_OFFSET=0x560` in `encoder.c:219-220`). So ucode and host are the **same lever**.

Cross-variant alignment supports this: gxl vs gxtv differs in only 9 words (8 are branch-offset
shifts, 1 is the boot `jcc`), gxl vs txl in 33 (all branch-offset shifts), and the whole SAD-read and
comparator-weight blocks are byte-identical modulo branch offsets. The one real functional delta is
that gxtv omits the `V3_F_ZERO_CTL_1` sub-block (gxl idx 2490-2498) — and `FIRMWARE2.md` already
measured gxtv as giving the same floor, which tells us `V3_F_ZERO_CTL` alone does not set it.

## 5. Ranked mode-decision candidates (the registers that bias intra vs inter)

All are programmed by both the host (`avc_prot_init`) and the ucode (block 2473-2498); sweeping them
host-side (TUNING.md) is equivalent to patching the ucode's forwarded value. The floor problem is *too much
intra in P frames*, so the win direction is to make intra costlier or inter/skip cheaper.

1. **`SAD_CONTROL_1` me_sad_offset_INTER (bits 15:0) and `ME_WEIGHT`** — the inter cost offset. Lower
   it to favour inter. Note the CBR path zeroes the SAD-shift fields of `SAD_CONTROL_1`
   (`vendor_encoder.inc:1343-1346`), so only the offset is live under CBR.
2. **`SAD_CONTROL_0` (ie_sad_offset_I16/I4) and `IE_WEIGHT`** — the intra penalty. Raise it to reduce
   intra. Defaults are already large (0x560/0x655), which is why on fast motion the problem is more
   likely a poor inter SAD than too-cheap intra.
3. **`V3_F_ZERO_CTL_0/1` and `V4_FORCE_SKIP_CFG`** — the force-zero / skip thresholds
   (`V3_IE_F_ZERO_SAD_I16/I4` at `encoder.c:271-272`). Govern when a block becomes skip/zero-residual.
4. **ME search quality:** `ME_SAD_ENOUGH_01/23`, `ME_MV_MERGE_CTL`, `ME_STEP0_CLOSE_MV`,
   `ADV_MV_CTL0/1`. These do not set the final cost but a bad inter candidate inflates the inter SAD,
   which then loses to intra. On fast motion this is the most likely real culprit.

## 6. What this means for the floor, stated plainly

Static RE **located the machinery** of the mode decision and **ruled out** a ucode-internal
comparator: the ucode does not decide intra vs inter, so **no single-word ucode patch can
independently force the mode**. The lever is the set of HCODEC comparator registers in §5, and the
ucode writes exactly what the host puts in them. Therefore:

- By the bar set for this work, **no candidate is "located" yet** — that needs a stick test showing the
  predicted P-frame intra/inter/skip-mix change plus a clean known-good recovery. This report is
  static progress only; it does not claim a fix.

> **Correction, see §8.** A follow-up trace shows the ucode does **not** simply write what the host
> put in these registers. For the cost registers (`IE_WEIGHT`, `SAD_CONTROL_0/1`, `ME_WEIGHT`,
> `V3_F_ZERO_CTL_0/1`) the ucode **overwrites** the host's `avc_prot_init` values each picture from
> local memory that the host does not populate with the request weights. So a host-side sweep of
> those specific registers will likely show no effect (matching REPORT.md's null adjusted-QP result);
> the registers that a host sweep *can* move are the ones the ucode never touches. §8 gives the exact
> split and what the host-side tuning must change.

## 7. Proposed stick test (one-word ucode patch)

To confirm on hardware that the ucode's comparator-weight forwarding is live and redundant with the
host write, patch one word and load it via the module's `fw_name` parameter (never overwriting the
known-good blob):

- **Patch:** `re/patches/gxl-nop-sadctl0-w2482.patch` — word index **2482** (byte offset 9928)
  changed from `0x060f3a00` (`mtsp SAD_CONTROL_0, r0`) to `0x00000000` (nop). One word only.
- **sha256 (patched blob):** `7f45ddaa52115f6eaad4df2c1be890940ad473c9e747f7643017c3290fbe8e29`
- **sha256 (known-good gxl):** `9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684`
- **Prediction (updated by §8):** the ucode stops re-writing `SAD_CONTROL_0`, so the value the host
  wrote in `avc_prot_init` (the real i16/i4 intra penalty) survives instead of being overwritten from
  LMEM. If §8's hypothesis is right (the ucode currently overwrites `SAD_CONTROL_0` with a value the
  host does not control, plausibly near-zero → intra too cheap), then NOPing the overwrite should
  **raise the intra cost, cut the intra-MB share in P frames, and lower the fixed-QP bitrate**;
  known-good recovery passes. A null result instead means the LMEM value already equalled the host
  write. Either outcome is diagnostic; this is still **not** a located fix on its own.
- **Safety:** drops a single SPR write of an already-initialised register; it cannot change control
  flow and should not hang. Standard recovery applies (close, unload, reload
  known-good, one-frame encode).

## 8. How the comparator registers are programmed: host vs ucode, and what the host-side tuning must change

This section answers the three questions about block 2473-2498 and the local-memory slots 0xf0-0xf5.
Everything here is static; none of it is stick-confirmed. Confidence is marked per claim.

### 8.1 What the ucode does to each cost register, per picture (CONFIRMED by dataflow decode)

Block 2463-2498 runs **once per picture**, not per MB: it is the straight-line tail (no branches)
of the per-picture routine that also reloads the CBR quant table (2343-2462), and that routine sits
in the main command-processing path (boot `jcc`→2569→`jmp`2300→`jmp`2343→fall-through→2498), not in
the tight per-MB VLC loop. For henc, one slice per picture, so per-picture == per-slice.

Decoded operand dataflow (`r1`=LMEM load, `r0`=accumulator; op37 c=0 writes the low 16 bits, c=8 ORs
the operand into the high 16 bits — exactly how the host builds these words):

| Register | ucode idx | How the ucode computes it | Host write survives? |
|---|---|---|---|
| `IE_WEIGHT` (0xf35) | 2477-2481 | `= (LMEM[0xf1]<<16) \| LMEM[0xf0]` — no read of the reg | **No — overwritten** |
| `SAD_CONTROL_0` (0xf3a) | 2482 | same `r0` as IE_WEIGHT | **No — overwritten** |
| `ME_WEIGHT` (0xf60) | 2483-2486 | read reg, replace low16 ← `LMEM[0xf2]` | No (meaningful low16 replaced) |
| `SAD_CONTROL_1` (0xf3b) | 2487-2489 | read reg, replace low16 ← `LMEM[0xf2]`; high (SAD shifts) kept | me-offset overwritten; shifts kept |
| `V3_F_ZERO_CTL_0` (0xf74) | 2490-2494 | `= (LMEM[0xf4]<<16) \| LMEM[0xf3]` | **No — overwritten** |
| `V3_F_ZERO_CTL_1` (0xf75) | 2495-2498 | read reg, replace low16 ← `LMEM[0xf5]` | low16 overwritten; high kept |
| `V4_FORCE_SKIP_CFG` (0xf7b) | 2473-2476 | read reg, insert bits from a computed reg (no LMEM) | partially (host bits kept except inserted field) |
| `IE_CONTROL` (0xf40), `ME_CONTROL` (0xf49) | 466-528, 597-615 | read-modify-write (force specific bits) | mostly (host bits kept except forced) |

Because `amvenc_start` kicks the AMRISC **after** `avc_prot_init` has written these registers
(call order confirmed: `avc_init_encoder`→`avc_prot_init`→`avc_init_ie_me_parameter`→…→`amvenc_start`,
`vendor_encoder.inc:2301-2359`), **the ucode's write wins** for every row above.

### 8.2 Registers the ucode never writes — host write persists (CONFIRMED by full mtsp scan)

A scan of every `mtsp`/`mtspi` in the blob shows these mode-relevant registers are **never written by
the ucode**, so whatever `avc_prot_init` / `InitEncodeWeight` set stays live during encode:
`ME_SAD_ENOUGH_01/23` (0xf50/51), `ME_STEP0_CLOSE_MV` (0xf52), `ME_F_SKIP_SAD/WEIGHT` (0xf53/54),
`ME_MV_MERGE_CTL` (0xf55), `ME_MV_WEIGHT_01/23` (0xf56/57), `ME_SAD_RANGE_INC` (0xf58),
`ADV_MV_CTL0/1/2` (0xf69-6b), `ME_SKIP_LINE` (0xf4d), `V3_SKIP_CONTROL` (0xf6c),
`V3_SKIP_WEIGHT` (0xf70), `V3_L1_SKIP_MAX_SAD` (0xf71), `V3_L2_SKIP_WEIGHT` (0xf72).
(Caveat: this covers direct writes with a literal register address; no indirect-address write
mechanism was identified in the ISA, but one cannot be fully excluded.)

### 8.3 Where LMEM 0xf0-0xf5 come from (Q1)

- **Filled only by DMA, never by the ucode.** No `op31` store targets LMEM 0xc0-0xff anywhere in the
  blob; the slots are populated by the local-memory DMA engine. (CONFIRMED.)
- **Source = the CBR info DRAM buffer.** The two low-LMEM DMAs in the per-picture routine read from
  `HENC_SCRATCH_3` (`H264_ENC_CBR_TABLE_ADDR` = `cbr_info_ddr_start_addr`) and `HENC_SCRATCH_4`
  (`H264_ENC_CBR_MB_SIZE_ADDR` = `cbr_info_ddr_start_addr + 0x800`). The `0xc0c0` DMA (idx 2347-2355)
  writes LMEM word address `0x0c0`, count `0x40` words → LMEM[0xc0..0xff], which covers 0xf0-0xf5;
  its source is `HENC_SCRATCH_3` plus a small offset (op8 at 2345). (DMA destination from the ctrl
  low-12 bits, validated against the per-MB DMAs whose `0x8300`/`0x8200` ctrl = `HENC_TOP_LMEM_BEGIN`
  0x300 / 0x200. The exact DRAM **byte** offset within the CBR buffer is not fully decoded.)
- **Which request fields land there: none.** The host writes the request weights
  (`request->i4_weight/i16_weight/me_weight`) **only to registers** in `avc_prot_init`
  (`vendor_encoder.inc:1268-1310`) — grep confirms no code writes them to any DRAM buffer. The only
  host writes into the CBR DRAM buffer are the per-MB QP table (`memset(cbr_virt, qp, 0x800)`) and the
  hardware's MB-size feedback; `ConvertTable2Risc(vaddr, 0xa00)` only byte-swaps that region, and it
  is gated on `AMVENC_FLUSH_FLAG_CBR` (0x80), which henc does not set (`cmd[7]=0x3`). So the request
  weight fields **do not reach LMEM 0xf0-0xf5**. (CONFIRMED by grep + the flush-flag check.)

### 8.4 Consequence and the symptom-fit hypothesis

- **Certain:** tuning `IE_WEIGHT` / `SAD_CONTROL_0` / `SAD_CONTROL_1`(me) / `ME_WEIGHT` through the
  host request (which only reaches those registers) is **overwritten per picture** by the ucode from
  LMEM the host does not fill with those values. This is a concrete reason REPORT.md's adjusted-QP
  weight test "saw no effect."
- **Hypothesis (symptom-consistent, NOT proven):** since henc leaves the CBR-buffer region feeding
  LMEM 0xf0-0xf5 uninitialised beyond the QP table, the ucode may be writing near-zero (or QP-derived)
  values into `IE_WEIGHT`/`SAD_CONTROL_0`, i.e. a near-zero intra penalty → intra almost always wins →
  the observed intra-heavy P frames and the ~9-10 Mbit/s floor. A stick readback (below) settles it.

### 8.5 What the host-side tuning must change (Q3)

1. **First, read it back on the stick (cheap, decisive).** Read `IE_WEIGHT`, `SAD_CONTROL_0`,
   `SAD_CONTROL_1`, `ME_WEIGHT` **immediately after** a P-frame encode (not just after
   `avc_prot_init`). That one readback proves whether the ucode overwrote them and reveals the
   effective weights — resolving §8.3's residual offset uncertainty and §8.4's hypothesis directly.
2. **For the cost registers (`IE_WEIGHT`, `SAD_CONTROL_0/1`, `ME_WEIGHT`, `V3_F_ZERO_CTL_*`):** a
   host-side register write alone will **not** stick. To change them during encode, either
   (a) write the tuned value into the CBR-buffer DRAM slot the `0xc0c0` DMA reads (offset not yet
   pinned — needs the readback/one more trace), or (b) apply a ucode patch that stops the overwrite
   (the §7 patch is the `SAD_CONTROL_0` instance; the same idea NOPs the IE_WEIGHT/ME_WEIGHT stores),
   then set the register host-side.
3. **For traction without any ucode change, sweep the registers the ucode never touches (§8.2):**
   `ME_SAD_ENOUGH_01/23`, `ME_MV_MERGE_CTL`, `ME_STEP0_CLOSE_MV`, `ADV_MV_CTL0/1`, `ME_MV_WEIGHT_01/23`,
   `ME_F_SKIP_*`, and the `V3_SKIP_*` family. Host writes to these persist, so they are the levers a
   pure host sweep can actually move. On fast motion, improving the inter candidate here (so inter SAD
   stops losing to intra) is the most promising host-only path.

This updates the §5 ranking: the priority-1 registers of the tuning plan are exactly the ones the ucode
overwrites, and its priority-2/3 (`V3_SKIP_*`, `ME_SAD_ENOUGH`, `ME_MV_MERGE`, `ADV_MV`) are the ones
a host sweep can actually reach. Still static, not stick-proven.

## Not checked / limits

- The exact function of each ALU opcode (8,9,16,17,… 47) is not separated; not needed to locate the
  decision. `shortcut: ALU semantics left partial; revisit only if a ucode-side bias must be forced.`
- op13 (`0x3409289`, 8×) is unexplained.
- The hardware's internal IE/ME comparator and "mixed result" logic is not visible in the ucode or
  any public source; its behaviour is inferred from the register programming and the SAD read-out.
- §8.3: the exact DRAM byte offset within the CBR buffer that feeds LMEM 0xf0-0xf5 is not fully
  decoded (op8 source arithmetic left partial); the buffer and the DMA are identified, the precise
  offset is not. The stick readback in §8.5 resolves this without needing it.
- §8.4's near-zero-intra-penalty cause is a hypothesis consistent with the symptom, not proven.
- Nothing here is stick-confirmed. The §7 patch is proposed, not run.

## Artifacts
- `re/RE-REPORT.md` (this file)
- a full annotated disassembly (2604 words), made by `re/tools/dis1.py` (not published)
- `re/hcodec_regmap.txt` — HCODEC local-address → register-name map used by the disassembler
- `re/tools/dis0.py` — first-pass disassembler (builds on cyrozap's skeleton)
- `re/patches/gxl-nop-sadctl0-w2482.patch` — the proposed one-word patch (as a source patch)
- `re/ext/amlogic-video-codec-re/` — cyrozap's upstream (code 0BSD, notes CC-BY-SA-4.0), a copy for reference
