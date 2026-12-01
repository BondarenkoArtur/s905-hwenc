# dec/: meson_vdec replacement module

`*.c`, `*.h`, `Makefile`, `Kconfig`, `TODO` are the stick kernel's own source of
`drivers/staging/media/meson/vdec/`: unifreq/linux-6.12.y commit `04f592a3143caeac583bb9477ff7b8526589788a`
("up to 6.12.114", 2026-10-22 05:28 UTC; the stick's 6.12.114-ophub was built 2026-10-22 07:52 UTC), fetched from
`https://raw.githubusercontent.com/unifreq/linux-6.12.y/04f592a3.../drivers/staging/media/meson/vdec/` (GPL-2.0+,
BayLibre and the LibreELEC HEVC patches). Plain Linux v6.12.114 is NOT the stock module: it lacks `codec_hevc.c` and
lists MPEG-1/2 instead of HEVC on GXL (DECODER.md, phase 1). The teardown code in `vdec.c`, `vdec_1.c` and
`esparser_queue_all_src()` is the same in both. `UPSTREAM.sha256` has the hash of every file as fetched.
The files here carry the decoder-stability fixes (DECODER.md and its two follow-up notes) on top of that tree; `patches/decoder-stability.patch` is the whole change as one diff
against it (`sha256sum -c` of `UPSTREAM.sha256` passes only on the unpatched files).

Build on the stick: `bash dec/build.sh` (needs `hosttools/modpost`, see the top README). Load by hand only after the
stock module is gone: `sudo rmmod meson_vdec && sudo insmod dec/meson-vdec.ko`. Never install it over
`/lib/modules`; a reboot brings the stock module back.
