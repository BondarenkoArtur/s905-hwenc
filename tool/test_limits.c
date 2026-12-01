// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Host tests for kmod/amvenc_limits.h (HARDEN.md): input layouts and the
 * output-buffer QP floor. Run: tool/test_limits.sh (or
 *   cc -O2 -Wall -o test_limits test_limits.c && ./test_limits)
 */
#include <stdio.h>
#include "../kmod/amvenc_limits.h"

static int pass, fail;

#define CHECK(c, ...) do { \
	if (c) pass++; \
	else { fail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } \
} while (0)

/* henc.c before the hardening build: NV12 need = cw * ph * 3 / 2, file frame = w * h * 3 / 2 */
static void nv12_matches_old_henc(unsigned int w, unsigned int h)
{
	struct amvenc_layout l;
	unsigned int cw = (w + 31) & ~31u, ph = (h + 15) & ~15u;

	CHECK(!amvenc_layout(AMVENC_FMT_NV12, w, h, 1, &l), "nv12 %ux%u", w, h);
	CHECK(l.bytes == cw * ph * 3 / 2, "nv12 local %ux%u bytes %u, old %u", w, h, l.bytes, cw * ph * 3 / 2);
	CHECK(l.fsize == w * h * 3 / 2, "nv12 fsize %ux%u", w, h);
	CHECK(l.stride == cw && l.rows == ph, "nv12 stride/rows %ux%u", w, h);
	/* PHYSICAL_BUFF: exactly h rows, UV right after cw * h (henc's two-slot mode) */
	CHECK(!amvenc_layout(AMVENC_FMT_NV12, w, h, 0, &l) && l.bytes == cw * h * 3 / 2,
	      "nv12 physical %ux%u bytes %u", w, h, l.bytes);
}

int main(void)
{
	struct amvenc_layout l;
	int q, prev;

	nv12_matches_old_henc(1920, 1080);
	nv12_matches_old_henc(1280, 720);
	nv12_matches_old_henc(320, 240);
	nv12_matches_old_henc(16, 16);
	nv12_matches_old_henc(1904, 1088);

	/* RGB888: canvas pw * 3 aligned to 32 */
	CHECK(!amvenc_layout(AMVENC_FMT_RGB888, 1920, 1080, 1, &l) && l.stride == 5760 &&
	      l.rows == 1088 && l.bytes == 5760 * 1088 && l.line == 5760 && l.fsize == 5760 * 1080,
	      "rgb888 1080p local stride %u rows %u", l.stride, l.rows);
	CHECK(!amvenc_layout(AMVENC_FMT_RGB888, 1920, 1080, 0, &l) && l.bytes == 5760 * 1080,
	      "rgb888 1080p physical %u", l.bytes);
	CHECK(!amvenc_layout(AMVENC_FMT_RGB888, 336, 240, 1, &l) && l.stride == 1024 && l.line == 1008,
	      "rgb888 336 wide: stride %u line %u", l.stride, l.line);
	/* RGBA8888: linear, pw * 4 */
	CHECK(!amvenc_layout(AMVENC_FMT_RGBA8888, 1920, 1080, 1, &l) && l.stride == 7680 &&
	      l.bytes == 7680 * 1088 && l.fsize == 7680 * 1080, "rgba 1080p");
	/* everything fits the vendor's 8 MiB "dct" input area at the largest size */
	for (int f = 0; f < 3; f++) {
		int fmt = (int[]){ AMVENC_FMT_NV12, AMVENC_FMT_RGB888, AMVENC_FMT_RGBA8888 }[f];

		CHECK(!amvenc_layout(fmt, 1920, 1088, 1, &l) && l.bytes <= 0x800000,
		      "fmt %d 1920x1088 %u > 8 MiB", fmt, l.bytes);
	}
	/* refused */
	CHECK(amvenc_layout(4, 1280, 720, 1, &l) == -1, "I420 is outside the envelope");
	CHECK(amvenc_layout(8, 1280, 720, 1, &l) == -1, "fmt 8 refused");
	CHECK(amvenc_layout(AMVENC_FMT_NV12, 1936, 1080, 1, &l) == -1, "too wide");
	CHECK(amvenc_layout(AMVENC_FMT_NV12, 1920, 1090, 1, &l) == -1, "too high");
	CHECK(amvenc_layout(AMVENC_FMT_NV12, 8, 16, 1, &l) == -1, "too narrow");
	CHECK(amvenc_layout(AMVENC_FMT_NV12, 320, 241, 1, &l) == -1, "odd height NV12");

	/* worst-frame table must not increase with QP */
	for (q = 1; q < 52; q++)
		CHECK(amvenc_worst_bpm[q] <= amvenc_worst_bpm[q - 1], "worst_bpm rises at QP %d", q);

	/* floor: the default buffer allows every QP up to 1920x1088 */
	CHECK(amvenc_min_qp(1920, 1088, AMVENC_DEFAULT_BS) == 0,
	      "1080p floor %d > 0 with the default buffer", amvenc_min_qp(1920, 1088, AMVENC_DEFAULT_BS));
	/* the measured table: main's 1 MiB buffer has no safe QP at 1080p, 4 MiB starts at QP 21 */
	CHECK(amvenc_min_qp(1920, 1080, 1024 * 1024) == 52, "1 MiB at 1080p: %d", amvenc_min_qp(1920, 1080, 1024 * 1024));
	CHECK(amvenc_min_qp(1920, 1080, 4096 * 1024) == 21, "4 MiB at 1080p: %d", amvenc_min_qp(1920, 1080, 4096 * 1024));
	CHECK(amvenc_min_qp(1280, 720, 1024 * 1024) == 36, "1 MiB at 720p: %d", amvenc_min_qp(1280, 720, 1024 * 1024));
	/* the floor really keeps the worst frame inside the buffer, and one QP lower would not */
	for (unsigned long long bs = 256 * 1024; bs <= 16 * 1024 * 1024; bs += 256 * 1024) {
		unsigned int sz[][2] = { { 1920, 1088 }, { 1280, 720 }, { 640, 360 }, { 16, 16 } };

		for (int k = 0; k < 4; k++) {
			int f = amvenc_min_qp(sz[k][0], sz[k][1], bs);

			if (f <= 51)
				CHECK(amvenc_worst_bytes(sz[k][0], sz[k][1], f) <= bs, "fits");
			if (f >= 1 && f <= 51)
				CHECK(amvenc_worst_bytes(sz[k][0], sz[k][1], f - 1) > bs,
				      "floor %d not tight for %ux%u bs %llu", f, sz[k][0], sz[k][1], bs);
		}
	}
	/* floor falls as the buffer grows, rises with the picture */
	prev = 99;
	for (unsigned long long bs = 256 * 1024; bs <= 16 * 1024 * 1024; bs *= 2) {
		q = amvenc_min_qp(1920, 1080, bs);
		CHECK(q <= prev, "floor rises with buffer at %llu", bs);
		prev = q;
	}
	CHECK(amvenc_min_qp(1280, 720, AMVENC_DEFAULT_BS) <= amvenc_min_qp(1920, 1080, AMVENC_DEFAULT_BS),
	      "720p floor above 1080p");
	CHECK(amvenc_min_qp(1920, 1088, 1024) == 52, "1 KiB buffer: no QP fits");
	CHECK(amvenc_worst_bytes(1920, 1080, -5) == amvenc_worst_bytes(1920, 1080, 0) &&
	      amvenc_worst_bytes(1920, 1080, 60) == amvenc_worst_bytes(1920, 1080, 51), "QP clamp");
	/* 1080 and 1088 rows are the same 68 MB rows */
	CHECK(amvenc_worst_bytes(1920, 1080, 20) == amvenc_worst_bytes(1920, 1088, 20), "MB rounding");

	printf("test_limits: %d pass, %d fail\n", pass, fail);
	for (q = 0; q < 52; q += 1)
		if (q % 13 == 0 || q == 18 || q == 28)
			printf("  floor info: QP %2d worst 1080p frame %llu bytes\n", q,
			       amvenc_worst_bytes(1920, 1080, q));
	printf("  floor 1080p %d, 720p %d with the default %u KiB buffer\n",
	       amvenc_min_qp(1920, 1080, AMVENC_DEFAULT_BS), amvenc_min_qp(1280, 720, AMVENC_DEFAULT_BS),
	       AMVENC_DEFAULT_BS / 1024);
	return fail != 0;
}
