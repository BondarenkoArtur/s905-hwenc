# Firmware

This directory holds only `fetch-and-verify.py`. Run it to download the stock
Amlogic encoder ucode from its pinned public source; it writes the file here
only if the sha256 matches.

```
python3 firmware/fetch-and-verify.py          # h264_enc_mc_gxl.bin (what kmod/amvenc.ko loads)
python3 firmware/fetch-and-verify.py --list   # all known variants with URL and sha256
python3 firmware/fetch-and-verify.py --all    # all of them (re/tools/test_asm.py needs the six H.264 ones)
```

| name | file | sha256 | source |
|---|---|---|---|
| `gxl` | `h264_enc_mc_gxl.bin` | `9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684` | khadas/linux @1bd6972c `h264_enc_gxl.h` (C array) |
| `gx` | `h264_enc_mc_gx.bin` | `0b33a732edc0a2f8303e2b66a4aa8f30c6fd06d0a0a7da633e369fec9b5bfd3b` | same tree, `h264_enc_gx.h` |
| `gxtv` | `h264_enc_mc_gxtv.bin` | `be74b635b7a28382a4b0f85c5df349204ffbbb066e6c171ede0dca7a4427c8ad` | same tree, `h264_enc_gxtv.h` |
| `txl` | `h264_enc_mc_txl.bin` | `5ef2a2c3b3c861c5eee24cda358f939afcf7b5704088e27cae2caed2a8881589` | same tree, `h264_enc_txl.h` |
| `ce_gxl` | `ce_gxl_h264_enc_edc596f8.bin` | `edc596f81d0ff334595ed84172c5cce92769d0572999f1f735c0ef6269a909f6` | CoreELEC/media_modules-aml @a4ceeb2f `firmware/h264_enc.bin`, entry `gxl_h264_enc.bin` |
| `ce_txl` | `ce_txl_h264_enc_cavlc_47f66437.bin` | `47f66437ea1dbc10a67f8b33f8454d5595451b67a1d4b00280628cd4278e8b56` | CoreELEC/media_modules-aml @9dbcd93e `firmware/video_ucode.bin`, entry `txl_h264_enc_cavlc.bin` (needs `fw_iface=1`) |
| `ce_cabac` | `ga_h264_enc_cabac.bin` | `b3f1c3c8e3d26b1b1a549ce51627ad9313c7f57d96fa23fdbc6484d976d2deab` | same pack, entry `ga_h264_enc_cabac.bin` (G12A; does not work on GXL) |
| `ce_jpeg` | `gxl_jpeg_enc.bin` | `4cbb8a9c25038d5d968f2e79de544a469aec820b470d91f0d3cd24d1e210223f` | same pack, entry `gxl_jpeg_enc.bin` |

The GXL file is byte-identical to the ucode in the stock Android kernel of the
S905L board this was developed on. Amlogic publishes these files without a
licence that we know of: downloading and using them is your own decision, and
nothing in this repository grants rights in them.
