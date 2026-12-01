# Deeper static RE of the GXL AMRISC H.264 encoder ucode (2026-11-27)

Static analysis only, no stick access. Blob: `firmware/h264_enc_mc_gxl.bin`
(sha256 `9a2a1e62…`, 2604 non-zero words). Everything below is marked **CONFIRMED** (with the
evidence) or **HYPOTHESIS**. "CONFIRMED" here means proven by static dataflow against an independent
source: vendor driver/library source, or the stick readback of the host-side tuning (TUNING.md; stick log, not published). Nothing in
this report was run on the stick. Ucode word indices are decimal, as printed by `re/tools/dis1.py`.

Vendor sources cited:
- `kmod/vendor_encoder.inc` (the 3.14-derived driver in this repo, cited as `vei:LINE`),
- `kmod/vendor_encoder.h` (`veh:LINE`),
- the m8-era ucode header of the 3.14 vendor driver, khadas/linux @1bd6972c
  `drivers/amlogic/amports/encoder.h` (cited as `encoder.h:LINE`),
- Amlogic libvpcodec `gxvenclib_fast.cpp` / `parser.cpp` / `gxvenclib_fast.h` from
  `libencoder/h264/bjunion_enc/enc/gx_enc_fast/` (numbqq/encoder_libs_aml @570c252f, which has no licence file;
  cited as `gxv:LINE`, `parser:LINE`, `gxvh:LINE`). That tree was only read, not modified.

## Summary

1. **The ISA is now fully decoded at the operand level.** Every one of the 2604 words disassembles,
   including op13 (`shl` by register). The new disassembler `re/tools/dis1.py` prints mnemonics,
   register and LMEM names, labels, cross-references and a function map (its annotated listing,
   `disasm2_gxl.txt`, is not published). Three of the host-tuning stick readbacks match the decoded bit-set sequences exactly.
   Two corrections to the first static analysis (RE-REPORT.md) matter. op48 is `call` and op49 is `jmp` (RE-REPORT.md had them the other way
   round). A conditional branch's delay slot **always executes**, except that a jump, call or return
   sitting in that slot is cancelled when the branch is taken.
2. **The ucode has an MB-level rate controller, and henc never feeds it.** It switches between 16
   QP/cost tables. One table up or down when the cumulative bytes drift more than `long_th` bytes
   from a per-region target (at most once per `long_mb_num` = 2 MBs), plus a per-MB step on sudden
   byte jumps (disabled by the vendor's `short_shift` = 12). The per-region targets are the 512 bytes
   at CBR buffer + 0x800. That area is a ucode *input*; the ucode never writes MB-size feedback there.
   henc fills all 16 tables the same and never writes the targets, so the controller runs but cannot
   change QP. This is the main unused lever for steadier CBR.
3. **The per-MB feedback the driver wants already exists.** For every MB the ucode DMAs a record to
   `INFO_DUMP_START_ADDR`: bits, QP, mb_type, cbp, intra SAD, inter SAD, prediction modes and MVs.
   The record layout matches Amlogic's own parser byte for byte.
4. **The per-MB pipeline runs on interrupts.** The main loop handles host commands and RC table
   switches. Four ISRs handle VB-full, VLC MB-done, the software command interrupt and QDCT. Of the 43
   polling loops (some nested), only 2 have a timeout. §2 gives a PC → state map for timeout diagnosis, and a
   reset order that waits for LMEM DMA write responses, which the vendor reset does not.
5. **The ucode rewrites more host registers than RE-REPORT.md listed.** It rebuilds IE_CONTROL from
   IE_ME_MODE every picture, sets the P-picture mix bits, and loads all seven `ME_SUB_*` registers
   with hard-coded constants on every P picture. The host never writes `ME_SUB_*`, so they can only
   be tuned with ucode patches.

---

## 1. ISA: opcode semantics, encodings, confidence

### 1.1 Word format (CONFIRMED)

28-bit words, little-endian. The opcode is bits 27:22 (cyrozap; RE-REPORT.md §2). Operand fields:
`D=[5:0]`, `B=[11:6]`, `A=[17:12]`, plus immediates as listed below. The destination field differs
by instruction class. This was the key error in RE-REPORT.md's partial table.

| class | layout | evidence |
|---|---|---|
| reg ALU (op8–15) | `rA = rD <op> rB` | 2345 `add r1,r1,r0` (CBR table address = SCRATCH_3 + id·128); 1009 `add r10,r9,r10` + 1010 `mtsp SCRATCH_H,r10` (target accumulator += region target) |
| imm ALU (op16–23) | `rB = rD <op> #imm10[21:12]` | 1020 `addi r11,r10,#0` (clamp default); 890 `addi r15,r15,#64` |
| ext/ins (op36/37) | `rB` dest/target, `rD` source, pos `[21:17]`, width `[16:12]` | §1.3 |
| bset/bclr (op38/39) | `rA = rD ± bit B` (A==D in every use) | §1.3 |
| cond branch (op40–47) | bit21=1: `rD ? #imm8[13:6]`, offset sx6`[19:14]`; bit21=0: `rD ? rB`, offset sx8`[19:12]`; target = PC+offset | 874 loop to 866; 899 loop exit; dispatcher at 2579–2582 |
| call/jmp (op48/49) | offset sx13`[18:6]` from PC; 1 delay slot | boot calls 4/6/8; loops 902, 2567, 2596 use op49 |

### 1.2 Delay-slot rule (CONFIRMED by four independent sites; it has no other consistent reading)

- `call`, `jmp`, `jmpr`, `ret` have one delay slot that always executes. Example: 135 `call 85` with
  136 `mtspi VLC_ELEMENT_DATA,#0` in the slot, so the argument is set before the call.
- A **conditional branch's** next word always executes. If that word is itself a jump, call or
  return, it is **cancelled when the branch is taken**.
  - It must execute when taken. The loop at 864–875 fills LMEM 0x300–0x3ff only if the decrement at
    875 runs on the taken path: 64 iterations × 4 words = 0x100 words, the same count as the DMA at
    882–885. In se(v) (849–856), `sub r9,r9,r8` (851) in the slot of the taken `ble` yields −2v at
    856; without it the result is 0. The I4 VLC command sequence 1084–1095 needs `VLC_ENC_PEND_CMD=1`
    from the slot (1085) on the taken path to give mb_type, I4 modes, chroma mode, cbp, qp, residual
    = 1,2,3,4,5,6, which is the H.264 I_NxN order. The I16 path gets 1,3,5,6 (no cbp), also correct.
  - A transfer in the slot must be cancelled when taken. 87/88 `bnz r8,#1,86` with `ret` in the slot
    is a correct busy-wait only under this rule. The same holds for the command dispatcher
    94/95/96 (`beq; bne; jmp 195`), the conditional call at 2575/2576, and the jumps at
    1214/1215 and 1228/1229.

### 1.3 Opcode table

Confidence: **H** = CONFIRMED against vendor source or host-tuning readback; **M** = consistent at every
use but with no independent check; **L** = guess.

| op | mnemonic | semantics | conf | evidence (ucode idx; vendor) |
|---|---|---|---|---|
| 0 (word 0) | nop | | H | filler in delay slots |
| 1 | `ei` | enable interrupts | M | 13 after mask set at boot; 41 in the delay slot of the ISR return at 40; 2285/2356 after a DMA critical section |
| 2 | `di` | disable interrupts | M | 845 (ISR exit path), 2270/2346 before a base-level LMEM DMA |
| 8 | `add rA,rD,rB` | add | H | 2345 table address (consistent with the host-tuning table→register mapping); 2045 first_mb_in_slice = y·w + x |
| 9 | `sub rA,rD,rB` | rA = rD − rB | H | 407 slice_qp_delta = QP_slice − QP_pic (QP_slice from `QDCT_Q_QUANT_I[21:16]`, vei:1698-1704); 387 `16 − log2_max_frame_num`; 1037 MB bits = total − previous |
| 13 | `shl rA,rD,rB` | shift left by register | H | 386–390, 394–400: frame_num / poc_lsb left-aligned to 16 bits by (16 − n), then pushed with nbits = n. This is RE-REPORT.md's "unknown" word `0x3409289` (8×) |
| 14 | `shr rA,rD,rB` | shift right by register | M | 2505/2521 `delta >> short_shift`; the vendor comment "CBR_SHORT_SHIFT 12 /* same as disable */" (vei:215) fits |
| 10 / 11 / 12 | `and` / `or` / `xor` rA,rD,rB | not used in the encoder | M | GXL **decoder** ucodes (`tools/ophist.py`): AVS 143 `and` with mask 0x3f7f then `or` into `DC_SCALER`; MVC 2118 `shl; movi 0xffff; xor; and` = clear one bit; xvid 1625 `xor 0xffff; addi 1` = negate |
| 19 / 20 / 23 | `ori` / `xori` / `sari` | not used in the encoder | M | decoders: `ori r8,r8,#128` (MVC 2201), `xori r7,r7,#1` flag toggles (xvid 2257/2283), `sari r9,r9,#1` before `mul` (real_v9 2122) |
| 15 | ? | unused anywhere checked | L | |
| 16 | `addi rB,rD,#imm10` | | H | counters; `addi rX,rY,#0` is the move idiom (1020, 1039) |
| 17 | `subi` | | H | 229 QP − 26 = pic_init_qp_minus26; 138/144 log2 − 4 |
| 18 | `andi` | | H | 1155 `&3` then dispatch on 0/1/2; 508/522 tests IE_ME_MODE bits 5 and 6 (meanings in encoder.h:570-577) |
| 21 | `shli` | | H | 2343 table_id << 7 (128-byte tables) |
| 22 | `shri` | logical shift right | H | 887 `LMEM_DMA_CTRL >> 15` busy bit (bit 15 busy, as in vei:2005 for IMEM DMA); 689 `(w+15)>>4` |
| 24 / 25 | `mtsp` / `mfsp` | write/read SPR at `[19:8]` (= HCODEC reg − 0x1000) | H | RE-REPORT.md §2 |
| 26 | `movi rD,#imm16[21:6]` | load immediate, **sign-extended** | H (value) / M (sign) | the s16 clamp at 1014–1020 works only if `movi #0x8000` = −32768. Under zero extension it would store 0x8000 for every deviation ≤ 32767 and pin the RC at table 0. Sign extension also explains the `VLC_PUSH_STREAM` formats: every 16-bit short push has nbits ≥ 8 (bit 15 set, so bits 31:16 = 0xffff mark the short form), long pushes are `(n<<16)\|v` built with `movhi` (bits 31:21 = 0), and 8-bit pushes come from zero-extended `mtspi`. The MVC decoder's `movi 0xffff; movhi 0xffff` is then merely redundant |
| 27 | `movhi rD,#imm16` | set bits 31:16 | H | 119–123: 00 00 00 01 start code as two 16-bit pushes `(16<<16)\|v`; 2361 `Q_QUANT_CONTROL = 1<<22` = quant_table_addr_update (vei:373-375) |
| 28 | `ld rD,[rB]` / `ld rD,[MINDEXn]+` (bit21) | LMEM load, indirect | H / M | [rB]: 1200–1207 reload the top-info cache. MINDEX: 2359 sets MINDEX0=0x100c0, then 48 sequential loads 2367–2461 feed 24 `QUANT_TABLE_DATA` writes |
| 29 | `st rD,[rB]` | LMEM store, indirect | H | 864–875 |
| 30 / 31 | `ld`/`lds` / `st` LMEM`[imm12 17:6]` | bit20 on op30 = sign-extend | H / M (`lds`) | 2477 `ld r1,LMEM[0xf0]` → IE_WEIGHT (host-tuning readback); `lds` at 2301/2501, each followed by `blt r0,#0` |
| 32 | `mtspi spr,#imm8` | | H | RE-REPORT.md |
| 36 | `ext rB,rD,pos,width` | rB = (rD >> pos) & mask | H | 404 `ext(QDCT_Q_QUANT_I,16,6)` = i_pic_qp (vei:1698-1704); 2291–2297 decode `H264_ENC_CBR_CTL` exactly as vei:1353-1357 packs it |
| 37 | `ins rB[pos+:w],rD` | bit-field insert | H | 2474/2475 average QP into `V4_FORCE_SKIP_CFG[31:26]` and `[25:20]` = v4_force_q_r_intra/inter (vei:1848-1854); 2478–2481 `IE_WEIGHT = I16<<16\|I4` (host-tuning readback) |
| 38 / 39 | `bset` / `bclr` | | H | 492–499 sets QDCT_ADV_CONFIG bits 23,20,17,16,15 and 487–491 sets VLC_ADV_CONFIG bits 6,7,10. These are exactly the host-tuning readback deltas `0x3f6c577f→0x3fffd77f` and `0x33e→0x7fe` |
| 40 | `bz?` | taken if `(rD & imm)==0` (or `rD < imm` unsigned) | L–M | 1993 MC idle wait; the two readings differ only at 2585, where the bit-test reading makes the deferred `ME_STATUS` write dead |
| 41 | `bne` | | H | dispatcher 95/102/105, command values from veh:418-422 |
| 42 | `beq` | | H | main-loop dispatch 2579–2582 (1,2 → software IRQ; 3,4 → picture start) |
| 43 | `bgt` | signed > | H | 874 iteration count (64); 1015 clamp > 0x7fff |
| 44 | `ble` | signed ≤ | H | se(v) 850: taken iff v ≤ 0 (v < 0 occurs, e.g. QP − 26) |
| 45 | `bge` | ≥ | H | 1444 `mb_type >= 9` (I4MB=9, I16MB=10, veh:452-453) selects the intra VLC sequence; 2312 table id ≥ 15 clamp |
| 46 | `blt` | < | H | 899–905 top_dma_begin = ⌊mb_x/64⌋·64 (64 MBs per DMA, encoder.h:403); 2302 deviation < 0 |
| 47 | `bnz` | taken if `(rD & imm)!=0` | H (bits used) | DMA busy (bit 15 after `shri 15`); `VLC_PUSH_ELEMENT` bit 0; `QDCT_INT_STATUS` bits 1/2, which the ISR then clears with `mtspi QDCT_INT_STATUS,#2` / `#4` |
| 48 | `call rel13` | | H | boot sequence 4/6/8 → 42/1936/83 and return to +2 |
| 49 | `jmp rel13` | `[21:19]`=111 | H | used for every loop back-edge |
| 50 | `jmpr rD` | indirect jump | H | only at 1041 (`r6`) and 1853 (`r7`). r6 is set to 1045 (I) / 1389 (P), r7 to 1855; set at 415/416 and 795/796 |
| 51 | `ret` | also returns from interrupt (40: `ret; ei`) | H | |
| 52 | `rpt? rD` | repeat next word rD times | L | 2/3 at reset (r1=0x400, then `st r0,[r1]`), 1940/1941 (192 writes to `MC_MPORT_DAT`) |
| 56 / 60 | `mul? rD,rB` / `mfmul? rB` | multiply, read product | M | 2039 + 2044/2045: first_mb_in_slice = mb_y · (w_m1+1) + mb_x |

The GXL decoder ucodes (MPEG-1/2, xvid, AVS, Real, H.264 MVC, JPEG encoder, all from the
Amlogic PACK `firmware/video_ucode.bin` of CoreELEC/media_modules-aml @60561618, branch `amlogic-4.9.269`) add only op58 (a second multiply form, followed by `mfmul`
in real_v9 2099–2100) and op62/op63. op63 sits before every bitstream-syntax branch in the decoders
(`op63 B=r10 A=8`, then a branch on r10), which suggests a "get A bits" instruction (HYPOTHESIS).
op62 is plausibly Exp-Golomb read. Neither is relevant to the encoder.
No other opcodes occur in the GXL, GXTV, TXL or GX encoder blobs. `dis1.py` decodes all four with zero
unknown words. Only the 14 nop padding words 18–31 are unreachable from the entry points: reset,
vectors 32/34/36/38, the ISR exit at 40, and the `jmpr` targets.

### 1.4 Corrections to RE-REPORT.md

- op48 is `call` and op49 is `jmp`. RE-REPORT.md called them jmp and jcc. Its "unconditional / conditional"
  reading of the control flow around 2569–2603 is therefore wrong.
- Index 40 is the common **ISR exit** (`ret` with `ei` in the slot), not an error handler. The
  "guards to 40" at 1215/1229/1237 are normal ISR returns.
- QUANT_TABLE_DATA is written **24** times (96 QP bytes = I4, I16 and inter tables of 32 entries
  each, vei:371-434), not 17.
- Block 2463–2498 is the tail of `rc_load_table` (2343). It runs on **every RC table switch** (at most
  once per MB), not once per picture. The table is **not** loaded at picture start. Until the first switch, the host's `avc_prot_init` values (QUANT_TABLE, IE_WEIGHT, …) are
  live. This is why the host-side tuning saw the values change *during* the frame.
- RE-REPORT.md §8.3 called the region at CBR + 0x800 "hardware MB-size feedback". It is a **read-only input**
  of per-region targets (DMA ctrl 0xc100 is the read direction; no LMEM→DRAM DMA touches it).
- RE-REPORT.md §8.4 hypothesised that LMEM 0xf0–0xf5 hold near-zero values. The host-side tuning disproved that: they hold
  whatever the host wrote into the table's cost area, which for old henc was QP·0x0101.

---

## 2. The per-MB machinery: states, waits, hang points

### 2.1 Structure (CONFIRMED by CFG; ISR roles by the registers each handler touches)

| entry | role | how entered |
|---|---|---|
| 0–16 | reset: `rpt?`, call 42 (VLC state), 1936 (MC port init), 83; `MCPU_INTR_MSK=0xfff1`; `ei`; `jmp 2569` | `MPSR=1` (vei:1996) |
| 2569–2603 `main_loop` | base level. If `pic_active`: call `rc_long_step` (2300). If `HENC_SCRATCH_M≠0`: call 49. Dispatch `ENCODER_STATUS`: 1/2 → `MCPU_INTR_REQ=4`; 3/4 → `pic_active=1`, call `rc_frame_init` (2253), `MCPU_INTR_REQ=4`. Apply deferred `ME_STATUS`. On `mb_done_flag`: clear flags, `ASSIST_MBOX2_IRQ_REG=1` (host IRQ) | |
| vector 32 → 1845 | **VB full**: spins until `VLC_VB_CONTROL[12:11]==0` | interrupt bit 0 (HYPOTHESIS: vector = 32 + 2·bit) |
| vector 34 → 1007 | **VLC MB done**: RC bookkeeping, then `jmpr r6` → `mb_done_I` 1045 / `mb_done_P` 1389 | bit 1; enabled by `VLC_INT_CONTROL=0x0f` at 417/797 |
| vector 36 → 90 | **command ISR**: 1 → SPS (113), 2 → PPS (195), 3 → IDR picture start (283), 4 → P picture start (470). Ends with `ENCODER_STATUS=5` (467/842) | software, `MCPU_INTR_REQ=4` from the main loop (bit 2: CONFIRMED by 2602 → 36 → 90) |
| vector 38 → 1852 | **QDCT**: `jmpr r7` → 1855. Bit 1: compute the next MB position and flags, put the next `QDCT_TOP_CONTROL` value in `HENC_SCRATCH_M`. Bit 2: when `ME_STATUS[31:28]==0`, advance `ME_START_POSITION` by one row | bit 3 |

Bit names match the m8 ucode header `VB_FULL_REQ 0x01 … QDCT_REQ 0x08` (encoder.h:413-417),
except that bit 1 / bit 2 are the VLC-MB and software-command ISRs in this build.

Per-MB flow (CONFIRMED by the dataflow; "the hardware does X" is HYPOTHESIS about silicon):

1. The QDCT ISR finishes MB *n*. It writes `QDCT_INT_STATUS=2` and builds the next MB command (x at
   `[19:8]`; flag bits 20–23 set at row, picture and slice edges, meaning HYPOTHESIS; bit 31 set) into `HENC_SCRATCH_M`.
2. `main_loop` → 49 applies it to `QDCT_TOP_CONTROL` only when its x ≤ VLC's current x + 1
   (`bgt r0,r1 → ret` at 52). **This is the QDCT↔VLC throttle**: QDCT can never run more than one
   MB ahead of VLC within a row.
3. The VLC MB-done ISR (1007) updates the RC state (§3), computes the bits of MB *n−1*
   (`VLC_TOTAL_BYTES·8 + VLC_STREAM_BUFF[2:0]`, 1035–1039), and issues the VLC syntax commands for
   the MB (`VLC_ENC_PEND_CMD` 7 skip-run, 1 mb_type, 2 I4 modes, 3 chroma mode, 8/9
   ref/MVD (P), 4 cbp, 5 mb_qp_delta, 6 residual, 0xf end). It also writes the MB's dump record
   (§3.4), advances the CBR region walk (2529), and caches top-neighbour info in LMEM 0x300
   (DMA'd to DRAM in 64-MB chunks).
4. After the last MB (x = w−1, y = h−1, 1280–1358): `VLC_INT_CONTROL=0`, trailing bits, VB flush,
   final dump DMA, `frame_num++`, `poc_lsb += 2`, `ENCODER_STATUS=9`, `mb_done_flag=1`. The main
   loop then raises `ASSIST_MBOX2_IRQ_REG`, which is the host's `enc_isr` (vei:2132).
   **CONFIRMED: the ucode writes `ENCODER_STATUS` only as 7, 8, 5 and 9** (190, 264, 467/842,
   1350). P frames also report 9 (IDR_DONE), as henc observed; 10 (NON_IDR_DONE) is never written.

### 2.2 Every polling loop (CONFIRMED list, `re/tools/waits.py`)

| PC range | where | polls | exits when | bounded? |
|---|---|---|---|---|
| 86–87, 1611–1612, 2087–2088 | push one ue/se element | `VLC_PUSH_ELEMENT` | bit 0 clear | no |
| 247–262, 1303–1323 | PPS / picture end: VB pre-buffer flush | `VLC_VB_CONTROL` | bit 2 clear | no |
| 432–438, 827–836 | picture start: preload top intra/MV FIFOs | `V3_TOP_LEFT_CTL` | FIFO level ≥ 4 / bit 0 | no |
| 886, 970, 1109, 1123, 1264, 1325, 1340, 1372, 1383, 1493, 1507, 1709, 1740, 1751, 2271, 2281, 2347, 2363 | before/after each LMEM DMA | `LMEM_DMA_CTRL` | bit 15 clear | no |
| 1376–1378, 1744–1746 | before re-reading top info from DRAM | `WRRSP_LMEM[11:0]` | outstanding DRAM write responses = 0 | no |
| 1245–1250, 1595–1600 | last MB: VLC drained | `VLC_STATUS_CTRL[31:28]`, `VLC_ENC_PEND_CMD` | both 0 | no |
| 1475–1477 | P MB: VLC state | `VLC_STATUS_CTRL` | ≠ 8 | no |
| 1845–1848 | **VB-full ISR** | `VLC_VB_CONTROL[12:11]` | 0 (space in the output buffer) | **no, with other interrupts masked** |
| 2144–2146 | slice QP delta | `QDCT_Q_STATUS[24:23]` | ≠ 0 | no |
| 2155–2157 | read 16 MVs | `VLC_INPUT_STATUS[14]` | set | no |
| 1992–1995 | picture start: MC idle | `MC_STATUS0` bit 0 | clear, or 4095 tries | **yes** |
| 2007–2014 | picture start: deblock idle | `DBLK_STATUS[0]` + `MCW_DBLK_WRRSP_CNT[27:16]` | 0, or 4095 tries | **yes** |

Apart from these loops, the encoder waits in `main_loop` (2569–2596) for the hardware interrupts
that drive each MB.

### 2.3 Where a stuck encoder sits, and what the driver should do (HYPOTHESIS for the causes; PC map CONFIRMED)

`kmod/amvenc.c:324-334` already prints `MPC_E` on timeout. With this listing (or
`re/tools/pcwhere.py <pc>`) that PC identifies the state:

| `MPC_E` (read 3–4 times, it cycles inside a loop) | meaning | likely cause |
|---|---|---|
| 2569–2596, `ENCODER_STATUS`=3/4 | the main loop sees the command every pass (2598–2602) but the command ISR never runs, so the status never becomes 5 | software interrupt bit 2 masked or not delivered (`MCPU_INTR_MSK` was left at a value other than 0xfff1) |
| not in 0–2603, or `MPSR`=0 | ucode not running | not (re)started after reset, or the firmware load failed |
| 2569–2596, status=5, `HENC_SCRATCH_M`≠0 | QDCT command waiting on the VLC throttle (49) | VLC MB-done interrupt not arriving: VLC stalled or `VLC_INT_CONTROL` cleared |
| 2569–2596, status=5, `HENC_SCRATCH_M`=0 | waiting for the QDCT or VLC interrupt | input DMA (MFDIN) or ME/QDCT stalled; wrong canvas/input address |
| 1845–1848 | output buffer full; the ISR spins with interrupts masked | frame larger than the bitstream buffer (e.g. QP ≈ 0, such as the all-zero CBR table that gave 66 dB) |
| one of the DMA loops in §2.2 | LMEM DMA never completes | bad DRAM address in `HENC_SCRATCH_1/3/4/I`, or the bus is held |
| 1376 / 1744 | DRAM write responses outstanding | DDR/bus contention |
| status=9 but the host timed out | the frame finished but the MBOX IRQ was lost or masked | IRQ wiring/mask (`HCODEC_IRQ_MBOX_MASK`, vei:1964) |

Driver changes this implies (§6 idea 3):

- On timeout, also dump `HENC_SCRATCH_M`, `LMEM_DMA_CTRL`, `WRRSP_LMEM`, `VLC_VB_CONTROL`,
  `QDCT_INT_STATUS`, `VLC_ENC_PEND_CMD`, `MCPU_INTR_REQ`/`MSK`, `VLC_MB_INFO`, and
  `MPC_P`/`MPC_D`/`MPC_W` (0x1306–0x1309).
- Reset order. `amvenc_stop` (vei:1999-2010) waits only for **IMEM** DMA idle before
  `DOS_SW_RESET1`. The ucode itself never re-reads DRAM while writes are outstanding (1376/1744).
  A reset should therefore set `MPSR=0`, then wait for `LMEM_DMA_CTRL[15]==0` and
  `WRRSP_LMEM[11:0]==0` (bounded), then reset. HYPOTHESIS: a reset with a DRAM write in flight is
  a plausible cause of the hard hangs and reboots devkeviny/meson-gxl-codecs reports. Not tested.
- Size the bitstream buffer for the worst frame at the lowest QP the driver allows. The ucode has
  no drain path for VB-full (it waits for `VLC_VB_CONTROL[12:11]==0` but never moves a pointer).
  henc's qmin 18 already keeps frames small.

### 2.4 Variant deltas: the QDCT↔VLC throttle is GXL-only (CONFIRMED by a semantic diff)

Diffing the `dis1.py` mnemonic streams (labels normalised) of the live GXL blob against the TXL
blob, the newer CoreELEC/Amlogic `gxl_h264_enc.bin` (edc596f8, "ucode A" in FIRMWARE2.md, the file
devkeviny/meson-gxl-codecs ships) and CoreELEC's `txl_h264_enc_cavlc.bin` shows only three
functional differences:

1. **Only the live GXL blob has the throttle.** Its QDCT ISR parks the next `QDCT_TOP_CONTROL` in
   `HENC_SCRATCH_M` (1912), and the main loop applies it once VLC has caught up (49–57,
   2574–2577). TXL, CE-GXL and CE-TXL write `QDCT_TOP_CONTROL` straight from the ISR. GXTV has the
   throttle too: its only delta is the missing `V3_F_ZERO_CTL_1` block, as RE-REPORT.md found.
2. In the I-frame top-intra feed (GXL 1228), CE-GXL and CE-TXL add a check against the 64-MB LMEM
   window and undo the counter increment when it would run past the window. HYPOTHESIS: a fix for
   feeding stale top-intra info for pictures wider than 64 MBs. It affects intra decisions, not
   syntax: the host-side tuning saw no decode errors.
3. CE-TXL reads the slice NAL header from `HENC_SCRATCH_K` instead of the constant 0x8410
   (vei:2317, the port's fw_iface=1 path).

What this means (HYPOTHESIS, needs a stick test):
- **Speed:** with the throttle, QDCT never runs more than one MB ahead of VLC, and every hand-over
  goes through a main-loop pass. FIRMWARE2.md measured Hearthstone (static) at 40.4 fps on the live
  blob against 46.7–47.0 on A and B (one run each). CS:GO was equal. This is consistent with the
  throttle costing time when MBs are cheap.
- **Stability:** the throttle may be Amlogic's workaround for a QDCT-overrun race on GXL silicon.
  devkeviny reports encoder timeouts on ucode A, which lacks it. That fits, but proves nothing.
- **Stick test:** live blob vs A, Hearthstone and CS:GO 1080p, 3 runs each, encoder-only fps, plus a
  30-minute soak of each counting timeouts. If A is faster with no timeouts, prefer A for static
  content. If A times out, keep the throttle (or port it into A: a 15-word change).

---

## 3. Rate control dataflow

### 3.1 DRAM layout the ucode reads (CONFIRMED)

The CBR buffer is `cbr_info`, 0x2000 bytes (vei:326-329). `HENC_SCRATCH_3` = its start and
`HENC_SCRATCH_4` = start + 0x800 (vei:1348-1352).

- **16 tables × 128 bytes** at `SCRATCH_3 + id·128`. `rc_load_table` (2343) DMAs one table
  (0x40 16-bit words, ctrl 0xc0c0) to LMEM 0xc0–0xff.
- **LMEM DMA word order (CONFIRMED via the host-tuning readback):** `LMEM[base + 4k + j]` ← the DRAM u16 at
  byte `8k + 2·(3−j)`. Each 64-bit DRAM word lands highest u16 first. The vendor's
  `ConvertTable2Risc` (vei:1167), which reverses every group of four u16, exists to undo this. With
  the table written in natural order and then converted, `LMEM[0xc0+n]` = natural u16 *n*.
- **Exact answer to RE-REPORT.md §8.3:** LMEM 0xf0–0xf5 = table u16 indices 48–53 = bytes 96–107 of the
  selected table, natural order. In raw DRAM, without the conversion: `0xf0`(I4) ← bytes 102–103,
  `0xf1`(I16) ← 100–101, `0xf2`(ME) ← 98–99, `0xf3`(FZ_I4) ← 96–97, `0xf4`(FZ_I16) ← 110–111,
  `0xf5`(FZ_ME) ← 108–109. This is exactly where henc `-T 1` puts them (`tool/henc.c:92-112` of the host-tuning build).
  The markers 0x55aa/0xaa55 (LMEM 0xf6/0xf7) are **never read** by the ucode (no access to
  0xf6/0xf7 anywhere).
- **The 96 QP bytes** (LMEM 0xc0–0xef) go to `QUANT_TABLE_DATA` as 24 words, after
  `Q_QUANT_CONTROL = 1<<22` (address 0, update). They fill the I4 table (addr 0), the I16 table (8)
  and the inter table (16) exactly as the host's `hcodec_prog_qtbl` does (vei:371-434).
  `QDCT_ADV_CONFIG.q_use_table` = 1 (vei:1255). HYPOTHESIS, from the vendor's own statistics model
  (`parser:395-410`, `gxvh:88`): the hardware picks entry `min(31, (SAD − cost_offset) >> 5)` for
  each MB from the table of its chosen type. That makes per-MB QP **SAD-adaptive inside a table**.
- **The average QP** `(I4[0] + I16[0] + 2·inter[0]) / 4` is computed from LMEM 0xc0/0xd0/0xe0 at
  2463–2472 and written into `V4_FORCE_SKIP_CFG[31:26]` and `[25:20]`. That register only stays
  unchanged (as the host-side tuning saw) while the tables are uniform at the host's QP.
- **256 region targets** (u16, the same four-u16 order rule) at `SCRATCH_4`, DMA'd once per picture
  to LMEM 0x100–0x1ff (2275–2283, ctrl 0xc100). 256 = `TARGET_BITS_TABLE_SIZE` (gxvh:23). Units:
  bytes per MB × 256 (8.8 fixed point). The library writes `size = target<<5` bits per region-MB,
  and the ucode compares `acc >> 8` with `VLC_TOTAL_BYTES` (gxv:463-490; ucode 1011–1013).
  Non-RC library mode writes 0xffff, meaning "never over budget".

### 3.2 The algorithm (CONFIRMED by decode; vendor constants vei:214-218 fit every branch)

Per-picture init `rc_frame_init` (2253–2299, called by the main loop for status 3/4):
- `LMEM[0x31]` = `SCRATCH_J[15:0]`, `LMEM[0x32]` = `SCRATCH_J[31:16]` (region size), then
  `SCRATCH_J` = 0x1c and `SCRATCH_H` = 0x1c00. A 28-byte allowance for the slice header, and from
  here on `SCRATCH_J` holds "previous total bytes".
- Clear the deviation, delta and hold-off state. `cbr_tbl_id` (LMEM 0x2c) = `CBR_CTL[31:28]`,
  `short_shift` = `[27:24]`, `long_mb_num` = `[23:16]`, `long_th` = `[15:0]`.
- DMA the 256 region targets. `LMEM[0x34]` = the first one.
- **No table is loaded here.** The first MBs use the QP tables and costs the host programmed in
  `avc_prot_init`.

Per MB, in the VLC MB-done ISR (1007–1032):
```
acc_old = SCRATCH_H;  SCRATCH_H = acc_old + region_target          (target bytes, 8.8)
dev     = clamp_s16(VLC_TOTAL_BYTES - (acc_old >> 8))   -> LMEM[0x27]
mb_bytes = VLC_TOTAL_BYTES - SCRATCH_J;  SCRATCH_J = VLC_TOTAL_BYTES
delta   = mb_bytes - last_mb_bytes   -> LMEM[0x26];  last_mb_bytes = mb_bytes
if (holdoff) holdoff--
```
Region walk (2529, called per MB after the VLC commands): it steps through `cbr_reg_w` (=
`J[15:0]`) MBs horizontally and `cbr_reg_h` (= `J[31:16]`) rows vertically. Row-major index
→ `LMEM[0x34] = LMEM[0x100 + rowbase + col]`.

In the main loop, every pass while the picture is active (`rc_long_step` 2300 → `rc_short_step` 2501):
```
long step (skipped while holdoff != 0):
  if dev > long_th, or (last move was up and dev >= 0.75*long_th):   id = min(id+1, 15), reload table, holdoff = long_mb_num, last=up
  if -dev > long_th, or (last move was down and -dev >= 0.75*long_th): id = max(id-1, 0),  reload table, holdoff = long_mb_num, last=down
  otherwise last = none
short step:
  if (delta >> short_shift) != 0: id = clamp(id +/- (|delta| >> short_shift), 0, 15), reload table, delta = 0
```
Vendor defaults: `long_th`=4 bytes, `long_mb_num`=2, `short_shift`=12 ("same as disable", vei:215),
`start_tbl_id`=8. The vendor library builds table *t* with QP = frame QP + (t − 8) plus a per-entry
SAD offset (`qp_tbl_default`, gxv:48-53). Tables 13–15 add I4/ME/F-zero cost (gxv:605-617), which
biases them toward skip and inter. So the stock design is a **±8-QP, MB-granular CBR** that moves
one QP step at most every 2 MBs.

### 3.3 What henc does today (CONFIRMED by reading `tool/henc.c:81-130` of the host-tuning build)

- All 16 tables are identical (QP bytes = frame QP; costs either QP·0x0101 with `-T 0` or the
  `-C` values with `-T 1`). The region-target area at +0x800 is never written, so it stays at the
  buffer's initial contents (HYPOTHESIS: zero).
- With target 0, `acc` stays at 0x1c00 and `dev` = bytes − 28. Starting from henc's start table 8
  (`cmd[47]`), the ucode walks the table id up to 15 in about 7 × `long_mb_num` = 14 MBs. Because the tables are identical, QP and costs do not change. The host's
  `avc_prot_init` values hold only until the first reload. That matches the host-side tuning's finding that host
  writes to the cost registers are overwritten *during* the frame.
- **Risk if the host-side tuning starts using non-uniform tables without writing the targets:** every frame pegs at
  table 15 (maximum QP, maximum costs) within about 14 MBs.

### 3.4 Feedback the ucode writes back (CONFIRMED)

| what | where | when |
|---|---|---|
| per-MB record: **24 B**, except **80 B for P8×8** (1512–1585; 2177 adds MV_1..MV_15) | DMA to `HENC_SCRATCH_I`, which the ucode **advances** (1122/1506) | flushed from LMEM 0x200–0x2f2 when the buffer fills, and at picture end |
| record bytes (raw DRAM): 7 = mb_x, 6 = mb_y, 5 = mb_type, 4 = chroma pred, 0–3 and 12–15 = I4 modes, 10 = cbp, 11 = QP, 8–9 = intra SAD, 22–23 = inter SAD, 16–17 = **MB bits** | layout identical to the vendor parser (`parser:15-86`) after the §3.1 word-order rule; bits are written one MB late (1105). Inter MVs: MV_0 at 0–3; the second partition (MV_8 for 16×8, MV_4 for 8×16) at 12–15. 8×8 records put QP/cbp at 66–67, intra SAD at 64, inter SAD at 78 and bits at 72, which is exactly the parser's `_ex` offsets | |
| `SCRATCH_H` = target accumulator, `SCRATCH_J` = total bytes at the last MB | registers | end of frame |
| `VLC_TOTAL_BYTES` | register | |

The vendor sizes the dump at 80 B per MB worst case (vei:322-324, "(1920x1088/256)x80").
`avc_prot_init` resets `INFO_DUMP_START_ADDR` every frame (vei:1957). Per-row or per-region bits
and QPs are therefore available to the driver for free, with no ffmpeg decode.

### 3.5 What a driver can do with it

- **Turn the MB-level CBR on** (idea 1 in §6): tables with QP offsets, region targets = frame
  budget/MB, start 8. `re/tools/mkcbr.py` builds the 0xa00-byte buffer, already converted, and
  prints the `SCRATCH_G`/`SCRATCH_J` values. Two requirements. The host's `avc_prot_init` QP/costs
  must equal table 8, because the first MBs run on them. Use square regions, or put the region
  *height* in `J[31:16]`: the ucode treats `J[15:0]` as width, while the vendor driver packs
  `block_w<<16 | block_h` (vei:1358-1360) and the library indexes `y/block_height*block_width_n +
  x/block_width` (parser:556). The vendor chooses near-square regions (gxv:1609-1628), which hides
  the swap.
- **Per-row QP adjust for steadier CBR:** this already exists in the ucode at MB granularity. The
  host-side equivalent is to shape the region targets: weight them by each region's SAD from the
  previous frame's dump, as the vendor's `Prepare_CBR_BitsTable` does (gxv:463-490). Per-row
  shaping means a uniform target within a region row and a different target across rows.
- **Faster reaction to scene cuts:** `short_shift` 6–8 (instead of 12) lets the delta path jump
  several tables in one step when an MB's bytes rise sharply.

---

## 4. Host ↔ ucode interface

Full SPR read/write list with indices: produced by `re/tools/sprs.py`.

### 4.1 HENC_SCRATCH registers (CONFIRMED: every access in the blob)

| reg | vendor name (veh) | host writes (vei) | ucode reads | ucode writes | meaning to the ucode |
|---|---|---|---|---|---|
| 0 | ENCODER_STATUS (372) | 2351 (cmd), 2429 (IDLE) | 93, 2578 | 190 (=7), 264 (=8), 467/842 (=5), 1350 (=9) | command in; progress and done out |
| 1 | MEM_OFFSET_REG (373) | 558 (assist buffer) | 356, 878, 962, 1270, 1367, 1715, 1735, 1972 | – | assist DRAM base: +0x4000 top-MB info, +0x5000 `QDCT_TOP_BASE_MEM`, +0x6000/+0x8000 MB-bottom even/odd for MC |
| 2 | DEBUG_REG | – | – | – | unused by this ucode |
| 3 | CBR_TABLE_ADDR (402) | 1348 | 2344 | – | 16 × 128 B tables |
| 4 | CBR_MB_SIZE_ADDR (403) | 1350 | 2275 | – | 256 u16 region **targets** (input) |
| 5 | IDR_PIC_ID (375) | 579 | 71 → LMEM 7 | – | |
| 6 | FRAME_NUMBER (376) | 580 | 69 → LMEM 6 | – | the ucode increments its LMEM copy at frame end (1346) |
| 7 | PIC_ORDER_CNT_LSB (377) | 582 | 73 → LMEM 8 | – | +2 at frame end (1349) |
| 8 | LOG2_MAX_PIC_ORDER_CNT_LSB (378) | 585 | 65 → LMEM 4 | – | |
| 9 | LOG2_MAX_FRAME_NUM (379) | 587 | 67 → LMEM 5 | – | |
| A | ANC0_BUFFER_ID (380) | 589 | 75 → LMEM 0xe | – | |
| B | QPPICTURE (381) | 590 | 77 → LMEM 1 | – | PPS `pic_init_qp` and the base of `slice_qp_delta` |
| C | – | – | – | – | unused |
| D | IE_ME_MB_TYPE (383) | 705 | 411, 791 | – | copied to `IE_ME_MB_INFO` once per picture |
| E | IE_ME_MODE (391) | 703 | 79 → LMEM 0x14 | – | bits 4:0 → `IE_CONTROL[8:4]` (IE pipeline block); bit 5 sets `IE_CONTROL` bits 10–18, bit 6 sets bits 19–21 ("disable i4x4 / i16x16", encoder.h:570-577). Host-tuning readback `IE_CONTROL=0x400002c2` = `0x40000202 \| 12<<4` (CONFIRMED) |
| F | IE_REF_SEL (392) | 704 | 440, 501 | – | copied to `IE_CUR_REF_SEL` |
| G | CBR_CTL (405) | 1353 | 2290 | – | `[31:28]` start table, `[27:24]` short_shift, `[23:16]` long_mb_num, `[15:0]` long_th |
| H | CBR_TARGET_SIZE (410) | – | 1007 | 1010, 2258 | ucode-owned target accumulator (bytes × 256) |
| I | INFO_DUMP_START_ADDR (399) | 1957 | 1116, 1336, 1500 | 1122, 1506 | MB-info dump pointer, advanced by the ucode |
| J | CBR_REGION_SIZE / PREV_BYTES (412-413) | 1358 | 2253, 1022 | 2259, 1023 | read once as the region size (low = width!), then ucode-owned "previous total bytes" |
| K | (4.9 SVC ref type) | amvenc fw_iface=1 path (vei:2317) | – | – | **not read** by this ucode |
| L | FIXED_SLICE_CFG (396) | 708-717, 2337-2346 | 367, 743, 1061, 1412, 1907 | – | MBs per slice (0 = one slice) |
| M | (old: BITS_INFO_DDR_START) | – | 53, 2574 | 42/55/58 (=0), 1912 | **ucode-owned**: deferred `QDCT_TOP_CONTROL` from the QDCT ISR to the main loop. The host must not use it |
| N | – | – | – | – | unused |

Accepted commands (CONFIRMED by the only two dispatchers, 2579–2582 and 93–109): 1 SEQUENCE, 2
PICTURE, 3 IDR, 4 NON_IDR. Every other value (0, 5–14) is ignored, so the main loop just keeps
polling. `ENCODER_NON_IDR_INTRA/INTER` (13/14, veh:433-434) are **not** supported by this ucode.

Host ioctl fields that reach the ucode (vei:2172-2259 → the registers above): `cmd[0]` →
SCRATCH_0; `cmd[6]` quant → QPPICTURE plus the host's QUANT_TABLE/QDCT_Q_QUANT_I (used until
the first RC reload); the adjusted-QP tables in `cmd[17..40]` → the host QUANT_TABLE only; the
weight deltas `cmd[41..43]` → host IE/ME/SAD registers only (overwritten at the first reload);
`cmd[44..47]` → CBR region size, `long_th` and start table via SCRATCH_J/G. `short_shift` (12) and
`long_mb_num` (2) are fixed in the driver (vei:2258-2259).

### 4.2 Registers the ucode (re)programs every picture: host values do not survive (CONFIRMED)

| register | ucode idx | what it does |
|---|---|---|
| `IE_WEIGHT`, `SAD_CONTROL_0`, `ME_WEIGHT[15:0]`, `SAD_CONTROL_1[15:0]`, `V3_F_ZERO_CTL_0`, `V3_F_ZERO_CTL_1[15:0]` | 2477–2498 | from the CBR table, on every RC reload (host-tuning readback) |
| `V4_FORCE_SKIP_CFG[31:20]` | 2473–2476 | average QP of the loaded table |
| `QUANT_TABLE` (all 96 entries) | 2359–2462 | from the CBR table, on every reload |
| `IE_CONTROL` | 466 (I), 528 (P) | rebuilt from scratch: `0x40000202 \| (IE_ME_MODE&0x1f)<<4 \| disable bits` |
| `QDCT_ADV_CONFIG`, `VLC_ADV_CONFIG` | 492–499, 487–491 (P) | set the "enable in P picture" bits (host-tuning readback) |
| `SAD_CONTROL` (0xf43) | 553–563 (P) | pulses bits 0–3 |
| `SAD_CONTROL_1[31]` | 564–568 (P) | pulse |
| `QDCT_MB_CONTROL` | 569–596 (P) | read-modify-write of bits 0, 9, 12–13, 17–20, 23–27, 29 |
| `ME_CONTROL` | 597–615 (P), 308–310 (I) | read-modify-write |
| **`ME_SUB_MERGE_CTL`, `ME_SUB_REF_MV_CTL`, `ME_SUB_ANY_WEIGHT_SAD`, `ME_SUB_FIX_SAD`, `ME_SUB_FIX_MIN_SAD`, `ME_SUB_SNAP_GLITCH`, `ME_SUB_ACT_CTL`** | 616–685 (P) | **constants built from `movi` immediates**; the host never writes them. `ME_SUB_REF_MV_CTL[27:24]` is inserted twice (4, then 2, at 636–638), so the 4 is dead: possibly a slip |
| `ME_PIC_INFO` | 686–702 | from `VLC_PIC_SIZE` and `ANC0_CANVAS_ADDR` |
| `QDCT_TOP_CONTROL`, `QDCT_PIC_INFO`, `VLC_PIC_INFO`, `QDCT_MB_PAUSE_CTL`, `QDCT_TOP_BASE_MEM`, `VLC_INT_CONTROL`, `VLC_STATUS_CTRL`, `ME_START_POSITION`, `IE_ME_MB_INFO`, `IE_CUR_REF_SEL`, MC/DBLK geometry (1948–1980) | picture start | per-picture setup |

Registers relevant to mode decision that the ucode **never writes**, so host values persist (agrees
with RE-REPORT.md §8.2 and the host-tuning readback): `ME_SAD_ENOUGH_01/23`, `ME_STEP0_CLOSE_MV`, `ME_F_SKIP_SAD/WEIGHT`,
`ME_MV_MERGE_CTL`, `ME_MV_WEIGHT_01/23`, `ME_SAD_RANGE_INC`, `ADV_MV_CTL0/1/2`, `ME_SKIP_LINE`,
`V3_SKIP_CONTROL`, `V3_SKIP_WEIGHT`, `V3_L1_SKIP_MAX_SAD`, `V3_L2_SKIP_WEIGHT`, the
`V3_IPRED_TYPE_WEIGHT_*` family, `V3_LEFT_SMALL_MAX_SAD`.

### 4.3 LMEM layout (16-bit words; CONFIRMED by use unless marked)

| addr | name | notes |
|---|---|---|
| 0x000 | intr_msk_save | 0xfff1, restored at ISR exit (845–848) |
| 0x001 | qp_picture | SCRATCH_B |
| 0x002/0x003 | qdct_mb_x/y | next MB for QDCT (1870–1889) |
| 0x004–0x008 | log2_max_poc, log2_max_fn, frame_num, idr_pic_id, poc_lsb | from SCRATCH_8/9/6/5/7 |
| 0x009 | picture_type | 0 = I |
| 0x00a/0x00b | top_dma_begin/end | 64-MB window of the top-info cache |
| 0x00c/0x00d | pic_w/h_mbs_m1 | from `VLC_PIC_SIZE` |
| 0x00e | anc0_buffer_id | |
| 0x00f | enc_header_ready | only ever written 0 (dead flag) |
| 0x010 | qdct_slice_mb_cnt | |
| 0x011/0x012 | fixed_slice_cfg / slice_mb_left | |
| 0x013 | mbs_left_in_row | |
| 0x014 | ie_me_mode | |
| 0x015 | top_intra_cnt | |
| 0x016 | deferred_me_status | written to `ME_STATUS` by the main loop |
| 0x020/0x021 | dump write pointer / last MB bits | dump buffer at 0x200–0x2f2 |
| 0x023 | sad_fifo_idx | selects `IE_SAD_n`/`ME_SAD_n` (n = idx & 3): HYPOTHESIS, a 4-deep SAD FIFO |
| 0x024 | cbr_last_dir | 0/1 up/2 down |
| 0x025–0x028 | last MB bytes, MB-bytes delta, deviation (s16), hold-off | |
| 0x029–0x02c | short_shift, long_mb_num, long_th, table id | |
| 0x02d–0x033 | region walk state (column, row base, x/y in region, region w/h, MB x) | |
| 0x034 | current region target | |
| 0x035/0x036 | mb_done_flag / pic_active | main-loop handshake |
| 0x0c0–0x0ef | QP tables (I4, I16, inter) of the loaded CBR table | |
| 0x0f0–0x0f7 | 6 costs + 2 markers | markers unused |
| 0x100–0x1ff | 256 region targets | |
| 0x200–0x2f2 | MB-info dump staging | |
| 0x300–0x3ff | top-MB info / MV cache (64 MBs) | DMA'd to assist + 0x4000 |

---

## 5. Features: what the ucode does, what the driver leaves unused, what the hardware might allow

| feature | status | evidence |
|---|---|---|
| Baseline profile, CAVLC only | **evidenced** | SPS writes profile_idc 0x42 (129), constraint flags 0x00 (131), level_idc **0x28 = 4.0 hard-coded** (133); PPS entropy_coding_mode = 0 (217) |
| 1 reference frame, POC type 0, sliding window | **evidenced** | SPS num_ref_frames ue(1) (148), poc_type ue(0); P slice header: override/reordering/MMCO flags all 0 (776–778) |
| Frame cropping | **evidenced** (bottom only) | 167–185: if `height % 16`, crop_bottom = (16 − h%16)/2 |
| No VUI | **evidenced** | 186 |
| Deblocking always on, default offsets | **evidenced** | PPS deblocking_filter_control_present = 0 (238); no deblock fields in slice headers |
| Multi-slice by MB count | **evidenced, unused** by henc | `FIXED_SLICE_CFG` drives new slice headers (2018 for I, 2082 for P) with first_mb_in_slice = y·w + x and neighbour reset. Slices carry no per-slice IRQ: the host is still interrupted only at frame end. Vendor bug: `mb_per_slice = mb_height × rows_per_slice` uses the height where the width belongs (vei:711-712, 2340-2341, 2436-2437) |
| MB-level CBR (16 tables, region targets) | **evidenced, unused** | §3 |
| Per-MB SAD-adaptive QP from a 32-entry table per MB type | **mechanism evidenced** (q_use_table, 3×32 tables), **indexing HYPOTHESIS** | §3.1 |
| Per-MB info dump (bits, QP, type, SAD, modes, MVs) | **evidenced, unused** by henc | §3.4 |
| Skip: hardware P-skip with mb_skip_run | **evidenced** | `VLC_ENC_PEND_CMD 7`; `MB_SKIP_RUN` flushed at slice end (1606–1612, 2082–2090); `V4_FORCE_SKIP_CFG` QP fields set from the table |
| Inter partitions 16×16, 16×8, 8×16, 8×8 | **evidenced** | dump path by mb_type 1/2/3/8 (1523–1545, 2177 for 8×8 MVs); the host-side tuning saw 62% 8×8 with MElow |
| Sub-8×8 (8×4, 4×8, 4×4) | **speculative** | types 5–7 exist in veh:448-450 and `ADV_MV_4x4x4_WEIGHT` exists on the host side; no ucode path singles them out |
| I4×4 and I16×16, per-picture disable | **evidenced** | IE_ME_MODE bits 5/6 → `IE_CONTROL` bits 10–18 / 19–21 (505–528) |
| Intra in P (hardware mix) | **evidenced** | QDCT/VLC ADV_CONFIG mix bits set per P picture (host-tuning readback) |
| Forced MB type per picture | **evidenced** | `SCRATCH_D → IE_ME_MB_INFO` once per picture (no per-MB override) |
| Intra refresh / `NON_IDR_INTRA` commands | **not supported** | only commands 1–4 are dispatched |
| I8×8, High profile, CABAC | **not in this ucode**; hardware support **speculative/unlikely** | no 8×8-transform or CABAC syntax path. A CABAC encoder ucode exists for G12A (`ga_h264_enc_cabac.bin` in the CoreELEC packs, FIRMWARE2.md ucode C), a later SoC |
| Output buffer wrap / drain | **not supported** | VB-full ISR only waits (§2.2) |

---

## 6. Ranked driver and tuning ideas

The ranking weighs expected effect against risk. Every stick test below is a **proposal** for after
the host-side tuning. None was run.

### 0. Read-only stick checks that settle open static points (no risk, a few minutes)

| check | how | expected if this report is right |
|---|---|---|
| R1: `MPC_E` units and idle PC | read `HCODEC_MPC_E` 4× while the encoder is idle | values in 2569–2603 (0xa09–0xa2b), i.e. word indices |
| R2: `movi` sign extension | read `HCODEC_MCPU_INTR_MSK` after load (written from `movi r0,#0xfff1` at 10–12) | `0xfffffff1` if the register is 32 bits wide; `0x0000fff1` would mean zero extension |
| R3: the RC runs with henc today | read `HENC_SCRATCH_H` and `HENC_SCRATCH_J` after a frame | `SCRATCH_H` = 0x1c00 (all targets 0) and `SCRATCH_J` = `VLC_TOTAL_BYTES` |
| R4: region targets are zero in henc | read `buf + info[9] + 0x800`, 512 bytes, from the mmap | all zero |
| R5: dump layout | after one IDR, read the dump buffer; byte 7/6 of record *k* | mb_x/mb_y walk the picture in raster order, records 24 B apart |

### 1. Turn on the ucode's MB-level CBR (largest expected effect, data-only change)
- **What:** fill the CBR buffer as the vendor does: table *t* QP = base + (t − 8), vendor costs,
  region targets = frame budget / MBs × 256. Apply the ConvertTable2Risc order to the whole 0xa00
  bytes. `SCRATCH_G` = `8<<28 | 12<<24 | 2<<16 | 4`; `SCRATCH_J` = square regions. `re/tools/mkcbr.py`
  produces the buffer and both register values. Program the host QUANT_TABLE/QDCT QP for table 8's
  QP, because the first MBs use it.
- **Expected (not measured):** frame sizes track the target within a few percent instead of
  following the current frame-level RC's one-frame lag. Fewer VBV overflows and re-encodes in henc (`-b` mode). QP varies ±8 inside a
  frame, so PSNR drops on busy regions and rises on flat ones.
- **Risk:** low. Data only, no ucode change. A wrong layout shows up at once as QP pinned to table 0
  or 15. Recovery: the next frame with the old flat table.
- **Stick test:** `python3 re/tools/mkcbr.py cbr.bin --qp 30 --kbps 6000 --fps 30 --w 1920 --h 1080`,
  memcpy into `buf + info[9]` instead of henc's table fill, and write the two scratch registers
  through the kmod's register-override hook (added for the host-side tuning). Encode the 120-frame CS:GO clip at
  fixed base QP 30. Compare per-frame bytes against the target (target ≈ 25 KB/frame) with and
  without the targets, and decode the per-MB QP with `mbstat.py`. Pass: the QP map varies with the
  regions and the mean |frame bytes − target| shrinks. `--flat` gives a control run in which the RC
  moves but QP cannot.

### 2. Read the per-MB dump every frame (zero risk, unlocks content-adaptive targets)
- **What:** after each frame, parse `INFO_DUMP_START_ADDR` (already set by `avc_prot_init`) with
  the §3.4 layout: per-MB bits, QP, type and SAD.
- **Expected:** exact per-MB bits and mode statistics without ffmpeg (the host-tuning `mbstat.py` becomes
  instant). Region targets from the previous frame's SAD, as the vendor does, and scene-cut
  detection from the intra share.
- **Risk:** none (read-only). The kmod must expose the dump buffer (vendor `getbuffer`
  ENCODER_BUFFER_DUMP, vei:2383). The CPU must see the dump after the frame (cache maintenance on
  the buffer).
- **Stick test:** one IDR + one P frame of the test clip. Parse the dump and check that the sum of
  per-MB bits matches `VLC_TOTAL_BYTES·8` within the slice header size, and that the mb_type
  histogram matches `mbstat.py`.

### 3. Timeout diagnostics and a safer reset
- **What:** the §2.3 register dump and PC map; before `DOS_SW_RESET1`, wait for LMEM DMA idle and
  `WRRSP_LMEM==0` (bounded, e.g. 10 ms).
- **Expected:** every timeout names its state. Possibly fewer hard hangs or reboots on reset
  (HYPOTHESIS).
- **Risk:** low. Reads, plus a bounded wait on the error path only.
- **Stick test:** none needed to land it. To exercise it, force VB-full by setting the output buffer
  size (`VLC_VB_END_PTR`) to 64 KB and encoding an IDR at QP 18. Expected: timeout with `MPC_E`
  in 1845–1848 and `VLC_VB_CONTROL[12:11]≠0`. Recovery: the existing light reset.

### 4. Per-table cost shaping for the floor (medium effect, data-only)
- **What:** with idea 1 on, give the upper tables (high QP, chosen when the RC is short of bits)
  higher I4/ME and F-zero costs, as the vendor does for tables 13–15 (gxv:605-617). The host-tuning levers
  then act only when the bitrate is over target.
- **Expected:** on fast motion the RC moves up and the costs push toward skip/zero residual, cutting
  bits beyond what QP alone does. The host-side tuning found that forcing all-inter does not lower the floor, so the
  effect comes from F-zero/skip, not from the intra/inter balance.
- **Risk:** low, data only. Visible blockiness on the high tables.
- **Stick test:** idea 1's run with tables 12–15 F-zero raised by 0x200/step. Pass: bitrate at the
  same mean QP drops.

### 5. Tune `ME_SUB_*` (unknown effect, needs one-word ucode patches)
- **What:** these seven registers (sub-pixel ME merge, reference-MV candidates, SAD thresholds,
  activity control) are set only from `movi` immediates at 616–685. Patch the immediates. For
  example, test `ME_SUB_REF_MV_CTL[27:24]` = 4 (word 637 `movi r9,#2` → `#4`, i.e. `0x6800089` →
  `0x6800109`), since the 4 at 635 is overwritten, which looks like a slip.
- **Expected:** better inter candidates on fast motion, so fewer bits at equal QP. Effect size is
  unknown.
- **Risk:** medium. Wrong ME settings can produce bad MVs, but not hangs: these are data registers.
  Always load a patched blob through `fw_name`, never over the known-good one.
- **Stick test:** blob with word 637 patched, fixed QP 30, compare bitrate/PSNR with the stock blob.
  Recovery: reload the stock blob.

### 6. Bitstream signalling fixes (small, for interoperability)
- level_idc is fixed at 4.0 (word 133 `movi r8,#0x8280`). 1080p60 needs 4.2: `#0x82a0` =
  `0x6a0a808`. For constrained-baseline signalling (WebRTC/browser `42e0xx`), set
  constraint_set1: word 131 `#0x8000` → `#0x8400` (`0x6a10008`). Alternatively the host can
  rewrite the SPS it gets from the SEQUENCE command.
- **Risk:** low. **Test:** `ffprobe -show_streams` on the output shows the new level/constraints.
  Decode is unchanged.

### 7. Multi-slice with the vendor bug fixed (resilience, not bitrate)
- `FIXED_SLICE_CFG = mb_width × rows` (not `mb_height × rows`). This gives row-aligned slices for
  loss resilience and parallel decode. Cost: one slice header per slice (about 4–6 bytes).
- **Test:** `rows=1`; ffprobe shows h slices per frame and a clean decode.

### 7b. Throttle-free ucode for static content (speed, §2.4)
- Ucode A or B (both without the GXL QDCT↔VLC throttle) may be ~15% faster on static content.
  The risk is a timeout race that the throttle may exist to prevent. Test as in §2.4. Load through
  `fw_name`; the live blob stays the default.

### 8. `short_shift` 6–8 (only with idea 1)
- Faster reaction to sudden complexity. Risk: QP oscillation. Test it like idea 1 on a scene-cut
  clip.

### Not worth doing
- The RE-REPORT.md §7 patch (NOP the `SAD_CONTROL_0` write at 2482): writing the CBR table cost area already
  sets the value per table. The patch would only let the host's `avc_prot_init` value survive,
  which is no extra lever.

---

## Not checked / limits

- **Nothing here was run on hardware.** "CONFIRMED" means static dataflow plus an independent
  source: vendor code, or the host-tuning readback of the stock ucode.
- **`movi` sign extension** is inferred from consistency (the clamp and the `VLC_PUSH_STREAM`
  formats), not observed. Check R2 in §6.0 settles it.
- **`MPC_E` units** are assumed to be word indices, matching this listing. Check R1 settles it.
- **op40** (`bz?`) and **op52** (`rpt?`) rest on 3 and 2 uses respectively. The names of ops 10–12,
  19, 20 and 23 come from decoder ucodes only.
- **Interrupt vector numbering** (vector = 32 + 2·bit) is proven only for bit 2 (2602 → 36 → 90).
  Bits 0, 1 and 3 are inferred from the handlers' registers and the m8 header names.
  `MINT_VEC_BASE` is not written by the ucode or the vendor driver; reset value 0 is assumed.
- The hardware's QP-table index (SAD → entry 0–31) comes from the vendor library's statistics model,
  not observed. The meaning of `QDCT_TOP_CONTROL` flag bits 20–23 and of the undocumented SPRs
  0x008/0x009/0x00f (HCODEC 0x1008/0x1009/0x100f, not in any public header) is not decoded.
- The "reset with DRAM writes in flight causes reboots" idea is a hypothesis. It rests only on the
  ucode's own `WRRSP_LMEM` waits.
- The SPS/PPS/slice writers were checked field by field only up to slice_qp_delta. The
  `VLC_PUSH_STREAM` short encodings were inferred from the H.264 syntax they must produce: 8-bit
  immediates `0x20`/`0x30` = one bit 0/1, `0x40` = two zero bits; 16-bit `0x8vv0` = 8 bits `vv`;
  `(n<<16)|v` = n bits of v. These were not verified on a bitstream.
- Decoder ucodes were used only for opcode naming (`tools/ophist.py`), not for the delay-slot rule.
- The CBR region-target area in henc is assumed zero (allocated buffer). Not read on the stick.

## Artifacts (all under `re/`)

- `RE2-REPORT.md`: this report.
- Not published: `disasm2_gxl.txt`, the annotated listing (mnemonics, SPR and LMEM names, labels,
  xrefs, function banners, unreachable-word marks), and `spr_access_gxl.txt`, every SPR the ucode
  reads or writes, with indices. `tools/dis1.py` and `tools/sprs.py` regenerate them.
- `tools/dis1.py`: the disassembler. It runs on all four GX-family blobs; GXTV/TXL/GX also decode
  with zero unknown words.
- `tools/waits.py`: polling-loop finder (§2.2).
- `tools/pcwhere.py`: maps `MPC_E` values from a timeout log to the function and poll loop (§2.3).
- `tools/sprs.py`: SPR access table.
- `tools/xref.py`: cross-reference lister used for the delay-slot analysis, together with a branch
  lister (not published).
- `tools/ophist.py`: opcode histogram and examples against other AMRISC blobs.
- `tools/mkcbr.py`: builds an RC-enabled CBR buffer and prints the `SCRATCH_G`/`SCRATCH_J` values
  (§6 idea 1). Layout self-check: emulating the LMEM DMA word order gives table 8 QP = base and
  the vendor costs at LMEM 0xf0–0xf5.
- Superseded: `tools/dis0.py` and its listing (RE-REPORT.md, listing not published) are kept for history. Their op48/op49 and
  ALU readings are wrong (§1.4).
