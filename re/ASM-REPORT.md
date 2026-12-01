# AMRISC assembler, source patches and public provenance (2026-11-27)

Mac-only work; the stick was not used. Everything here is a static result. Claims are marked
**CONFIRMED** (with the evidence) or **HYPOTHESIS**. Word indices are decimal, as in `dis1.py`.
The ISA and the delay-slot rule come from `RE2-REPORT.md` §1.

## Summary

1. **`re/tools/asm.py` assembles the source that `dis1.py --asm` writes.** Disassembling and then
   assembling gives a **byte-identical file for all six GX-family encoder blobs** (CONFIRMED,
   `python3 re/tools/test_asm.py`). It needed no raw-bit escapes: every bit of every word is described by its
   mnemonic and operands.
2. **It relocates.** Labels carry every branch, call and `jmpr` continuation address. A NOP
   inserted after the vector table, or in the middle of the program, re-encodes exactly the
   branches that cross it and remaps the four `movi r6/r7, #addr` continuation addresses. Every
   other word stays identical, checked against a disassembly of the new blob (CONFIRMED).
3. **Source patches** are unified diffs of the `dis1.py --asm` source. A header pins the stock
   blob's sha256, the source's sha256 and the result's sha256. `re/tools/fwpatch.py apply` checks
   all three, applies the hunks with exact context only, and assembles with warnings treated as
   errors.
4. **Provenance:** the live blob `h264_enc_mc_gxl.bin` (sha256 `9a2a1e62…`) is in khadas/linux,
   pinned at commit `1bd6972c`, as the C array `h264_enc_gxl.h`. Downloaded and converted, it is
   byte-identical (CONFIRMED). `re/tools/getblob.py` fetches all six stock blobs from pinned public
   URLs and checks their sha256. An earlier note had this slightly wrong: FIRMWARE2.md says the
   CoreELEC, LineageOS and Yocto trees carry ucode **A** (`edc596f8…`), not the live blob.
5. **Example patches** (static checks only, no stick): level_idc 4.2, `ME_SUB_REF_MV_CTL[27:24]` = 4,
   **host-owned `ME_SUB_*`** (7 words; this lets the host-tuning `ovr_reg` tune all seven registers), and
   **heartbeat counters** in the two per-MB ISRs (8 inserted words). Each patch has a sha256 and a
   proposed stick test.

## 1. Tools

All tools are under `re/tools/`, licensed 0BSD, and use only Python 3 with no extra packages.

| tool | what it does |
|---|---|
| `dis1.py --asm BLOB` | writes the assembler source (new mode). Plain `dis1.py BLOB` still writes the listing |
| `asm.py SRC -o OUT.bin [--map MAP] [--strict]` | assembler. `--map` writes `word NEW ORIG` and `label NAME ADDR` lines. `--strict` exits 2 on any warning |
| `fwpatch.py src BLOB -o X.s` | editable source (the same as `dis1.py --asm`) |
| `fwpatch.py make BLOB EDITED.s -o P.patch --desc …` | writes the diff and header, assembling the edited source. EDITED may also be a patched `.bin`, which is diffed by its disassembly |
| `fwpatch.py apply BLOB P.patch [P2 …] -o OUT.bin [--expect SHA] [--source-out X.s]` | the checked patch flow (§3) |
| `getblob.py --list` / `getblob.py gxl OUT.bin` | fetches a stock blob from its pinned public source and checks its sha256 (§4) |
| `pcwhere.py [--map MAP] PC…` | maps `MPC_E` values to ucode states. With `--map` the PCs come from a patched blob |
| `test_asm.py [FIRMWARE_DIR]` | all of the evidence below; 38 checks, exit status 0 = pass |

### 1.1 Source format

```
; ==== 1007: isr_mb_done ...            comment (banners only for the GXL blob)
L1007:    ; <- jmp@34                   label (L<n> = ORIGINAL word index n)
        mfsp    r9, HENC_SCRATCH_H     ; @1007   instruction; "; @n" = original index
        movi    r6, #L1045             ; @416    code address as a label (relocates)
        bnz     r8, #2, L1858          ; @1855   conditional branch, immediate form
        .org    32                              pad with zeros up to word 32; error if already past it
        .word   0x6800000                       raw word (warns if the opcode is unknown)
        .size   10520                           pad the file to N bytes (keeps the stock length)
```

- Operands: `rN`, `#imm` (decimal, `0x` hex, negative values for `movi`/`movhi`, or a label),
  SPR names from `hcodec_regmap.txt` with or without `HCODEC_` (or `spr_XXX`), `LMEM[0x0f0]`,
  `LMEM[0x0f0=name]` or `LMEM[name]`, `[rB]`, `[MINDEXn]+`, `ins rB[pos+:w], rD`,
  `ext rB, rD, pos, w`. A `?` on a mnemonic (`ei?`, `rpt?`) is optional.
- `| 0xN` after the operands ORs raw bits into the word. It exists as an escape for bits the decoder
  does not explain. None of the six blobs need it. `dis1.py --asm` adds it, or falls back to
  `.word`, by itself, and says so on stderr.
- The assembler also accepts the plain `dis1.py` listing: it strips the address and hex columns.
  That listing has no `.org`/`.size` and gives `movi r6` code addresses as numbers, so use the
  `--asm` form for editing.
- **Fixed addresses.** Reset is at 0 and the vectors are at 32/34/36/38. `.org` pins the vectors,
  so code added before word 32 uses up the 14 unreachable padding words (18–31). The 15th word
  makes `.org 32` fail instead of moving the vectors.
- Encodings, CONFIRMED by the round trip on 15,040 words across six blobs: `jmp` and `jmpr` carry
  bits 21:19 = 111 in every instance, `call` carries 000. The assembler emits these bits by itself.

### 1.2 Diagnostics

| check | kind |
|---|---|
| `jmp`/`call`/`jmpr`/`ret` in the delay slot of `jmp`/`call`/`jmpr`/`ret` | warning (undefined) |
| a transfer in the slot of a **conditional** branch | allowed: stock code relies on it being cancelled when the branch is taken (RE2 §1.2) |
| **the delay slot of an original transfer or branch changed** (the word after `; @n` is no longer `; @n+1`), e.g. a line inserted between `call` and its slot | warning |
| any non-zero word at index ≥ 4096 (`HCODEC_IMEM_DMA_COUNT` = 0x1000 words; the host-tuning build's `amvenc_loadmc` also refuses such a file) | warning |
| `.word` with an opcode not seen in any blob | warning |
| branch offset out of range: imm-form conditional ±31, reg-form ±127, `jmp`/`call` ±4095 | error |
| `.org` already passed, `.size` smaller than the code, undefined or duplicate labels, unknown SPR or LMEM names, immediates out of range | error |

`asm.py` prints the number of words used and free (stock GXL: 2605 used, 1491 free of 4096).

## 2. Round trip and relocation evidence (CONFIRMED, `python3 re/tools/test_asm.py`)

| blob | bytes | round trip | listing input |
|---|---|---|---|
| `h264_enc_mc_gxl.bin` (live) | 10520 | identical, 0 warnings | same words |
| `h264_enc_mc_gx.bin` | 8280 | identical | same words |
| `h264_enc_mc_gxtv.bin` | 10480 | identical | same words |
| `h264_enc_mc_txl.bin` | 10480 | identical | same words |
| `ce_gxl_h264_enc_edc596f8.bin` (ucode A) | 24576 | identical | same words |
| `ce_txl_h264_enc_cavlc_47f66437.bin` (ucode B) | 24576 | identical | same words |

- **No-op edits give an identical file.** Tested together: tabs instead of spaces, `L1007` renamed
  to `isr_mb_done` everywhere, `LMEM[cbr_cost_i4]` by name, `HCODEC_MCPU_INTR_MSK` without spaces,
  `#1024` instead of `#0x0400`, and added comment and blank lines.
- **Relocation, early:** a NOP inserted before `L42`, right after the vector table. 20 branch and
  call words are re-encoded (the vector jumps, the reset calls, and the jumps back to `isr_exit`
  at 40). 274 keep their encoding because both ends shifted. The 4 `movi r6/r7` continuation
  addresses become 1046/1390/1856. The other 2306 words are identical. Every control word of the new blob,
  disassembled, equals the old text with each `L<n>` remapped. The file stays 10520 bytes.
- **Relocation, mid-program:** a NOP at word 1400. 32 words re-encoded, 262 unchanged, 4 movi
  remapped, 2306 identical.
- **Diagnostics fire:** `jmp` in the `ret` slot; a NOP between `call@135` and its slot; code at
  word 4096; `.word` op 5; 20 words before `.org 32`; 40 NOPs inside the 864–875 loop (6-bit
  offset −48); an undefined label; `#0x10000`; an unknown SPR.

## 3. Patch format and flow

A patch is a text file:

```
# AMRISC source patch (apply with re/tools/fwpatch.py apply BLOB THIS.patch -o OUT.bin)
# Base: h264_enc_mc_gxl.bin
# Base-sha256: 9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684
# Source-sha256: 0bd1ae5d…      sha256 of the dis1.py --asm text it was made from
# Result-sha256: 589cf517…
# Result-words-used: 2604 of 4096
# Description: …
--- a/h264_enc_mc_gxl.s
+++ b/h264_enc_mc_gxl.s
@@ … unified diff, 3 lines of context …
```

`fwpatch.py apply` does the following:
1. It refuses a blob whose sha256 is not `Base-sha256`.
2. It disassembles the blob with `dis1.py --asm`. The source header names the blob by its sha256,
   not its file name, so the text does not depend on what the user called the file. If the text
   still differs from `Source-sha256` (because `dis1.py` naming changed), it prints a note and
   goes on.
3. It applies each hunk by exact context. Every source line ends in a unique `; @n`, so a hunk can
   match in only one place. Lines may shift because of earlier patches, but there is no fuzz: a
   context mismatch is an error.
4. It assembles. Any warning is an error.
5. It compares the result with `Result-sha256` (one patch) or `--expect` (several stacked patches),
   then writes the output.

Tested (CONFIRMED): each patch alone reproduces its `Result-sha256`, also end to end from a fresh
`getblob.py gxl` download. level42 + mesub-host +
heartbeat stack correctly. A GXL patch on the GXTV blob is refused (sha256). A wrong `--expect` is
refused. Overlapping hunks (refmv4 then mesub-host, whose contexts share @636–640) are refused,
not fuzzed.

The one-word binary patch of the first static analysis (RE-REPORT.md; not published) was converted with
`fwpatch.py make BLOB that.bin`. The result is `re/patches/gxl-nop-sadctl0-w2482.patch` (one hunk,
@2482 → nop), and it reproduces that binary's sha256 `7f45ddaa…`.

## 4. Provenance of the stock blobs (all CONFIRMED by download, conversion and sha256, 2026-11-27)

| `getblob.py` name | sha256 | public source |
|---|---|---|
| `gxl` (**live**) | `9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684` | [khadas/linux @1bd6972c `…/arch/ucode/h264_enc/h264_enc_gxl.h`](https://github.com/khadas/linux/blob/1bd6972cd0093725c0b1dc87f6546648bbb22452/drivers/amlogic/amports/arch/ucode/h264_enc/h264_enc_gxl.h) (head of branch `Nougat`, 2019-03-13). `const u32 MicroCode[]`, 2630 words, little-endian |
| `gx` | `0b33a732edc0a2f8303e2b66a4aa8f30c6fd06d0a0a7da633e369fec9b5bfd3b` | same tree, `h264_enc_gx.h` |
| `gxtv` | `be74b635b7a28382a4b0f85c5df349204ffbbb066e6c171ede0dca7a4427c8ad` | same tree, `h264_enc_gxtv.h` |
| `txl` | `5ef2a2c3b3c861c5eee24cda358f939afcf7b5704088e27cae2caed2a8881589` | same tree, `h264_enc_txl.h` |
| `ce_gxl` (ucode A) | `edc596f81d0ff334595ed84172c5cce92769d0572999f1f735c0ef6269a909f6` | [CoreELEC/media_modules-aml @a4ceeb2f `firmware/h264_enc.bin`](https://github.com/CoreELEC/media_modules-aml/blob/a4ceeb2ff0ac5613220b6b9fd807d16eac894a2c/firmware/h264_enc.bin), PACK entry `gxl_h264_enc.bin` |
| `ce_txl` (ucode B) | `47f66437ea1dbc10a67f8b33f8454d5595451b67a1d4b00280628cd4278e8b56` | [CoreELEC/media_modules-aml @9dbcd93e `firmware/video_ucode.bin`](https://github.com/CoreELEC/media_modules-aml/blob/9dbcd93ea37788c3f689b8ec80792c0ee55b6c82/firmware/video_ucode.bin) (branch `5.15.196_20260225`), entry `txl_h264_enc_cavlc.bin` |

The four 3.14 C arrays convert to exactly the files extracted from the stick's stock eMMC kernel.
The khadas header has a GPL-2.0+ notice (Amlogic 2015), but it is a binary array with no source
code. I would not read that notice as a licence for the ucode (my reading, not legal advice).
Downloads go to `re/dl/`, which is gitignored and not committed.

## 5. Example patches (static only in this phase; stick results in STICK-REPORT.md)

Load any of them like this. Do not overwrite the known-good blob. Copy the patched file to the
stick with rsync, then:

```
sudo cp gxl-X.bin /lib/firmware/amvenc/ && sudo rmmod amvenc
sudo insmod kmod/amvenc.ko fw_name=amvenc/gxl-X.bin
# rollback: sudo rmmod amvenc; sudo insmod kmod/amvenc.ko   (default h264_enc_mc_gxl.bin)
#           sudo rm /lib/firmware/amvenc/gxl-X.bin
```

Build each one on the Mac with `python3 re/tools/getblob.py gxl stock.bin && python3 re/tools/fwpatch.py
apply stock.bin re/patches/gxl-X.patch -o gxl-X.bin`.

### 5a. `gxl-level42.patch`: SPS level_idc 40 → 42 (RE2 idea 6)
- Change: word 133 `movi r8, #0x8280` → `#0x82a0` (`0x6a0a008` → `0x6a0a808`). The
  `VLC_PUSH_STREAM` short form `0x8vv0` pushes 8 bits `vv`, so 0x28 becomes 0x2a.
- **sha256 `589cf51729dddeef07fdda83a61e1f9f1cc3fefcba4de12011b38c0cea20292f`**
- Predicted effect: SPS `level_idc` = 42 and nothing else changes. Level 4.2 allows 1080p60 Baseline
  (MaxMBPS 522240, against 8160 × 60 = 489600). The push-format reading is a HYPOTHESIS that
  ffprobe settles.
- Stick test: `henc -W 1920 -H 1080 -i c120.nv12 -o l42.h264 -q 30 -n 10 -g 60`, then
  `ffprobe -v error -show_entries stream=profile,level l42.h264` → `Baseline`, `42` (stock: `40`).
  `ffmpeg -v error -i l42.h264 -f null -` prints nothing. The first NAL (SPS) differs from a stock
  run's SPS in exactly one byte, 0x28 → 0x2a. Compare the SPS, not the decoded pictures: two stock
  runs already differ (FIRMWARE2.md).

### 5b. `gxl-mesub-refmv4.patch`: `ME_SUB_REF_MV_CTL[27:24]` 2 → 4 (RE2 idea 5)
- Change: word 637 `movi r9, #2` → `#4` (`0x6800089` → `0x6800109`). The register goes from
  `0x0235120e` to `0x0435120e`. The value is CONFIRMED by emulating the movi/ins sequence at
  @628–639.
- **sha256 `ab28734f20e95457ff4f95162f49edb5b9cc08b7802ed3287256bb73c4917c11`**
- Predicted effect: unknown. HYPOTHESIS: more reference-MV candidates in sub-pel ME, so fewer bits
  at equal QP on fast motion. The register affects data only, so a hang is unlikely.
- Stick test: 30-frame encodes, 120 s each, with this blob loaded and with the stock blob,
  3 runs each (the tuning harness is not published). Pass: no timeouts, a clean decode, and a kbit/s and PSNR delta
  larger than the stock-vs-stock spread. **5d does the same experiment without a separate blob per
  value**, so prefer 5d.

### 5c. `gxl-heartbeat.patch`: per-MB counters for the timeout map
- Change: 8 words inserted, so the program grows from 2605 to 2613 words. 1483 words stay free.
  - At `L1007` (VLC MB-done ISR entry): `mfsp r4, HENC_SCRATCH_2; addi r4, r4, #1; mtsp HENC_SCRATCH_2, r4`.
    `HENC_SCRATCH_2` is the vendor `DEBUG_REG`, which **the kmod's timeout message already prints**
    (`port_timeout_dump()` in `kmod/amvenc.c` prints `DEBUG_REG`).
  - At `L1852` (QDCT ISR entry): the same with r3 and `HENC_SCRATCH_N`.
  - At `L2598` (main loop, picture start for commands 3/4, before `rc_frame_init`): both
    registers are set to 0.
- **sha256 `421cc00ae7bd9865dea7ccfb238f05f8e1a530a340078bcc4e01502686d63132`**
- Safety argument:
  - r3 and r4 appear nowhere else in this ucode (CONFIRMED, register scan). They are ordinary
    GPRs in the GXL decoder ucodes (797 and 607 uses), so they are not special (HYPOTHESIS for HCODEC).
  - Neither register is used anywhere else in the encoder, and no other code reads or writes
    `HENC_SCRATCH_2`/`N` (CONFIRMED, per-word register index made by `re/tools/sprs.py`, not published). The host does not write them either
    (CONFIRMED by grep of the host-tuning build's `kmod/`).
  - Read-modify-write of an SPR on consecutive words is a stock idiom (@126–128 on `VLC_STREAM_BUFF`).
  - No delay slot changed (the assembler reports none).
  - The ISRs start 3 words later. HYPOTHESIS: negligible, about 3 cycles per interrupt.
- PCs shift: +3 from 1007 and +6 from 1852. For a patched blob, run
  `asm.py … --map hb.map`, then `pcwhere.py --map hb.map <MPC_E>`.
- Predicted effect (HYPOTHESIS): after a good 1080p frame, `DEBUG_REG` = 8160 (120 × 68: one VLC
  MB-done interrupt per MB, skipped MBs included), and `SCRATCH_N` ≥ 8160 (the QDCT ISR also
  handles the bit-2 ME-row event, RE2 §2.1). On a timeout, `DEBUG_REG` is the number of MBs VLC
  finished, which gives the stall position as (n mod 120, n div 120). `SCRATCH_N − DEBUG_REG` tells
  whether QDCT got ahead (1 = normal throttle; 0 = QDCT also stopped).
- Stick test:
  - Load the blob and encode 2 frames.
  - Read both registers after the frame. `rb_regs` is a fixed list in the kmod, so either add
    `HCODEC_HENC_SCRATCH_2, HCODEC_HENC_SCRATCH_N` to `rb_regs` (a one-line kmod change),
    or try `sudo busybox devmem 0xc8826b08` / `0xc8826b5c`. The address is DOS base 0xc8820000
    (mainline vdec node) + reg·4; HYPOTHESIS, `/dev/mem` may be restricted.
  - Expected values are as above. Then force a VB-full timeout as in RE2 idea 3 (small
    `VLC_VB_END_PTR`, IDR at QP 18). dmesg should show `debug` < 8160 and `pc` in 1848–1851 (stock
    1845–1848 + 3).
  - Rollback as above.

### 5d. `gxl-mesub-host.patch`: let the host own `ME_SUB_*` (unlocks a tuning lever)
- Finding (CONFIRMED static): The host-tuning `ovr_reg` writes happen just before `ENCODER_STATUS = cmd`
  (`vendor_encoder.inc:2351-2352`). The P-picture command handler then writes all seven `ME_SUB_*`
  registers from constants (@616–685). **Overrides of 0x1f59–0x1f5f therefore have no effect with
  the stock ucode.**
- Change: the 7 `mtsp ME_SUB_*` words become `nop`, in place, so nothing moves.
- **sha256 `c3c498d11b790c6e02bf7a8a2c9d15d01a0397db9ad2b24f9951c96966f80830`**
- The host must then write all seven before every frame. Stock values (CONFIRMED by emulating
  @616–685):

  | reg | addr | stock value |
  |---|---|---|
  | ME_SUB_MERGE_CTL | 0x1f59 | 0x00005333 |
  | ME_SUB_REF_MV_CTL | 0x1f5a | 0x0235120e |
  | ME_SUB_ANY_WEIGHT_SAD | 0x1f5b | 0x50200000 |
  | ME_SUB_FIX_SAD | 0x1f5c | 0xc0600040 |
  | ME_SUB_FIX_MIN_SAD | 0x1f5d | 0x60205018 |
  | ME_SUB_SNAP_GLITCH | 0x1f5e | 0x30090603 |
  | ME_SUB_ACT_CTL | 0x1f5f | 0x0700c013 |

- Stick test:
  - Control run: `BASE="0x1f59=0x00005333 0x1f5a=0x0235120e 0x1f5b=0x50200000 0x1f5c=0xc0600040 0x1f5d=0x60205018 0x1f5e=0x30090603 0x1f5f=0x0700c013"`,
    then a 30-frame tuning run with these register values and this blob. It must match a stock-blob run
    within run-to-run noise. This also proves the registers are not reset between frames.
  - Experiment: replace `0x1f5a=0x0435120e` (= 5b), then sweep the other fields.
  - This uses 7 of the 16 ovr slots. Rollback as above.
  - Risk: if the control run differs from stock, something else (for example a reset value)
    matters, and the sweep is not valid.

### Registers the ucode forces after `ovr_reg` (CONFIRMED static; used for the tuning runs)
- P frames (@480–615):
  - `IE_CONTROL`: rebuilt whole.
  - `ME_CONTROL`: bits 0–2, 7, 9, 10, 12, 24–27, 29–31.
  - `QDCT_MB_CONTROL`: 0, 9, 12, 13, 17–20, 23–27, 29.
  - `QDCT_ADV_CONFIG`: set 5, 15–17, 20, 23. `VLC_ADV_CONFIG`: set 6, 7, 10.
  - `SAD_CONTROL`: bits 0–3. `SAD_CONTROL_1`: bit 31.
  - Other bits of these registers survive the host's override.
- I frames: `IE_CONTROL` whole (@466), `ME_CONTROL` bit 1, `VLC_DELTA_QP`, `IE_ME_MB_INFO`,
  `IE_CUR_REF_SEL`.

## 6. What is safe to share publicly, and what is not

| shareable (my judgement, not legal advice) | keep private |
|---|---|
| `re/tools/*.py` (0BSD; `dis1.py` builds on cyrozap's 0BSD work) | every Amlogic binary: `firmware/*.bin`, the RE-REPORT.md one-word binary patch (a whole patched blob), `re/dl/`, any assembled output |
| `ASM-REPORT.md`, `RE2-REPORT.md`, `RE-REPORT.md` (they quote short instruction fragments) | full listings and sources: full `dis1.py` listings, any `dis1.py --asm` output |
| `re/patches/*.patch`: each carries 3 lines of disassembly context per hunk, about 6–50 lines | |
| the sha256 values and pinned URLs in §4; `hcodec_regmap.txt` (from GPL kernel headers) | |

A user then runs `getblob.py gxl` → `fwpatch.py apply` and ends up with the same bytes, so no
Amlogic binary changes hands. If even the patch context is too much, a patch can be cut to
`-U0` hunks. `apply` still works, because every `; @n` line is unique. This option is not built.

## Limits

- **Nothing ran on hardware.** Byte identity and relocation are CONFIRMED statically. Whether a
  relocated blob *runs* is a HYPOTHESIS until a stick test. The only absolute code addresses known
  are the reset/vector slots and the `movi r6/r7` → `jmpr` continuations. A computed jump the
  analysis missed would break under relocation. In-place patches (5a, 5b, 5d) carry no such risk.
- Insertions need judgement that the tools cannot supply. A line inserted in front of a label goes
  before the label (`L42` case); one after the label runs as part of the target (heartbeat). The
  delay-slot warning catches only changes to *original* slots, by `; @n`.
- `.size` keeps the stock 10520-byte length. A patch that grows past 2630 words fails at `.size`
  until it is raised; the kmod loads up to 4096 words.
- `Source-sha256` ties a patch to the exact `dis1.py` text. Renaming an LMEM or SPR name in
  `dis1.py` can break the context of existing patches. They then fail loudly; they do not
  misapply.
- The predicted effects in §5 are HYPOTHESES. Only the word changes and sha256 values are
  CONFIRMED.

## Artifacts

`re/tools/asm.py`, `fwpatch.py`, `getblob.py`, `test_asm.py`, `dis1.py` (`--asm` mode),
`pcwhere.py` (`--map`); `re/patches/gxl-{level42,mesub-refmv4,mesub-host,heartbeat,nop-sadctl0-w2482}.patch`.
