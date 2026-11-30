// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * SPS rewriter. The GXL ucode writes a fixed SPS (RE2-REPORT.md §5):
 * profile 0x42, constraint flags 0x00, level_idc 0x28, bottom crop only,
 * no VUI. This re-encodes it with optional Constrained Baseline flags, a
 * level and a VUI. The bits up to vui_parameters_present_flag are copied
 * as they are (only bytes 1 and 2 of the RBSP change), so with no options
 * the output equals the input.
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "sps.h"

struct br { const uint8_t *p; size_t n, pos; int err; };	/* pos in bits */
struct bw { uint8_t *p; size_t cap, pos; int err; };

static unsigned rbit(struct br *b)
{
	if (b->pos >= b->n * 8) {
		b->err = 1;
		return 0;
	}
	unsigned v = (b->p[b->pos >> 3] >> (7 - (b->pos & 7))) & 1;
	b->pos++;
	return v;
}

static uint32_t rbits(struct br *b, int k)
{
	uint32_t v = 0;

	while (k--)
		v = v << 1 | rbit(b);
	return v;
}

static uint32_t rue(struct br *b)
{
	int z = 0;

	while (!rbit(b) && !b->err)
		if (++z > 31) {
			b->err = 1;
			return 0;
		}
	return z ? ((1u << z) - 1 + rbits(b, z)) : 0;
}

static void wbit(struct bw *w, unsigned v)
{
	if (w->pos >= w->cap * 8) {
		w->err = 1;
		return;
	}
	uint8_t m = 0x80 >> (w->pos & 7);

	if (v)
		w->p[w->pos >> 3] |= m;
	else
		w->p[w->pos >> 3] &= ~m;
	w->pos++;
}

static void wbits(struct bw *w, uint32_t v, int k)
{
	while (k--)
		wbit(w, (v >> k) & 1);
}

static void wue(struct bw *w, uint32_t v)
{
	int k = 0;

	while ((uint64_t)(v + 1) >> (k + 1))
		k++;
	wbits(w, 0, k);
	wbits(w, v + 1, k + 1);
}

int sps_opts_parse(struct sps_opts *o, const char *list)
{
	char buf[256], *s, *save = NULL;

	if (strlen(list) >= sizeof(buf))
		return -1;
	strcpy(buf, list);
	for (s = strtok_r(buf, ",", &save); s; s = strtok_r(NULL, ",", &save)) {
		if (!strcmp(s, "cb"))
			o->cs = 0xc0;
		else if (!strcmp(s, "cbx"))
			o->cs = 0xe0;
		else if (!strcmp(s, "level=auto"))
			o->level = -1;
		else if (!strncmp(s, "level=", 6)) {
			char *e;
			long l = strtol(s + 6, &e, 10);

			if (*e || l < 9 || l > 62)
				return -1;
			o->level = (int)l;
		} else if (!strcmp(s, "timing"))
			o->timing = 1;
		else if (!strcmp(s, "color"))
			o->color = 1;
		else if (!strcmp(s, "full"))
			o->color = o->full = 1;
		else if (!strcmp(s, "bsr"))
			o->bsr = 1;
		else if (!strcmp(s, "rec")) {
			/* the recommended set; full range stays opt-in */
			if (!o->cs)
				o->cs = 0xc0;
			if (!o->level)
				o->level = -1;
			o->timing = o->color = o->bsr = 1;
		} else
			return -1;
	}
	return 0;
}

int sps_opts_active(const struct sps_opts *o)
{
	return o->cs || o->level || o->timing || o->color || o->full || o->bsr;
}

/* level 4.0 limits (Table A-1): MaxMBPS 245760, MaxFS 8192 */
static int auto_level(int cur, uint32_t mbs, double fps)
{
	if (cur < 40 || cur >= 42)
		return cur;	/* only raise the ucode's 4.0 */
	if (mbs > 8192 || mbs * fps > 245760)
		return 42;
	return cur;
}

static void timing_of(double fps, uint32_t *nut, uint32_t *ts)
{
	double r = floor(fps + 0.5), n = floor(fps * 1.001 + 0.5);

	if (fabs(fps - r) < 1e-6) {
		*nut = 1;
		*ts = (uint32_t)(2 * r);
	} else if (fabs(fps * 1.001 - n) < 1e-3) {
		*nut = 1001;	/* 29.97, 59.94, ... */
		*ts = (uint32_t)(2000 * n);
	} else {
		*nut = 1000;
		*ts = (uint32_t)floor(fps * 2000 + 0.5);
	}
}

/*
 * Rewrite one SPS NAL (header byte included, emulation prevention present,
 * no trailing zero bytes). Returns the new length, -1 on cap, -2 unsupported.
 */
static long fix_one(const uint8_t *nal, size_t n, uint8_t *out, size_t cap,
		    const struct sps_opts *o)
{
	uint8_t rb[512], wb[600];
	size_t m = 0, i;
	int z = 0;

	if (n < 4 || n > sizeof(rb))
		return -2;
	for (i = 1; i < n; i++) {	/* remove emulation prevention bytes */
		if (z >= 2 && nal[i] == 3) {
			z = 0;
			continue;
		}
		z = nal[i] ? 0 : z + 1;
		rb[m++] = nal[i];
	}

	struct br b = { rb, m, 0, 0 };
	int profile = rbits(&b, 8);

	rbits(&b, 16);	/* constraint flags, level_idc */
	rue(&b);	/* seq_parameter_set_id */
	if (profile != 66 && profile != 77 && profile != 88)
		return -2;	/* high profiles carry chroma/scaling fields */
	rue(&b);	/* log2_max_frame_num_minus4 */
	uint32_t poc = rue(&b);

	if (poc == 0)
		rue(&b);
	else if (poc == 1) {
		rbit(&b);
		rue(&b);	/* se() has the same length as ue() */
		rue(&b);
		uint32_t k = rue(&b);

		if (k > 255)
			return -2;
		while (k--)
			rue(&b);
	}
	uint32_t nref = rue(&b);

	rbit(&b);	/* gaps_in_frame_num_value_allowed_flag */
	uint32_t wmb = rue(&b) + 1, hmu = rue(&b) + 1;
	int fmo = rbit(&b);

	if (!fmo)
		rbit(&b);
	rbit(&b);	/* direct_8x8_inference_flag */
	if (rbit(&b))
		for (int k = 0; k < 4; k++)
			rue(&b);
	size_t vpos = b.pos;
	int vui = rbit(&b);
	int add_vui = o->timing || o->color || o->bsr;

	if (b.err || (vui && add_vui))
		return -2;
	/* the rest must be rbsp_trailing_bits when there is no VUI */
	if (!vui) {
		if (rbit(&b) != 1)
			return -2;
		while (b.pos < m * 8)
			if (rbit(&b))
				return -2;
	}

	rb[1] |= o->cs;
	if (o->level > 0)
		rb[2] = o->level;
	else if (o->level < 0)
		rb[2] = auto_level(rb[2], wmb * hmu * (2 - fmo), o->fps);

	struct bw w = { wb, sizeof(wb), 0, 0 };
	struct br c = { rb, m, 0, 0 };

	while (c.pos < vpos)
		wbit(&w, rbit(&c));
	if (!add_vui) {
		/* keep the original flag, VUI and trailing bits */
		while (c.pos < m * 8)
			wbit(&w, rbit(&c));
	} else {
		wbit(&w, 1);		/* vui_parameters_present_flag */
		wbit(&w, 0);		/* aspect_ratio_info_present_flag */
		wbit(&w, 0);		/* overscan_info_present_flag */
		wbit(&w, o->color);	/* video_signal_type_present_flag */
		if (o->color) {
			wbits(&w, 5, 3);	/* video_format: unspecified */
			wbit(&w, o->full);
			wbit(&w, 1);		/* colour_description_present_flag */
			wbits(&w, 1, 8);	/* colour_primaries BT.709 */
			wbits(&w, 1, 8);	/* transfer_characteristics BT.709 */
			wbits(&w, 1, 8);	/* matrix_coefficients BT.709 */
		}
		wbit(&w, 0);		/* chroma_loc_info_present_flag */
		wbit(&w, o->timing);
		if (o->timing) {
			uint32_t nut, ts;

			timing_of(o->fps, &nut, &ts);
			wbits(&w, nut, 32);
			wbits(&w, ts, 32);
			wbit(&w, 1);	/* fixed_frame_rate_flag */
		}
		wbit(&w, 0);		/* nal_hrd_parameters_present_flag */
		wbit(&w, 0);		/* vcl_hrd_parameters_present_flag */
		wbit(&w, 0);		/* pic_struct_present_flag */
		wbit(&w, o->bsr);
		if (o->bsr) {
			wbit(&w, 1);	/* motion_vectors_over_pic_boundaries_flag */
			wue(&w, 0);	/* max_bytes_per_pic_denom: no limit */
			wue(&w, 0);	/* max_bits_per_mb_denom: no limit */
			/* shortcut: 15 is the loosest legal bound; the GXL search range is unmeasured */
			wue(&w, 15);	/* log2_max_mv_length_horizontal */
			wue(&w, 15);	/* log2_max_mv_length_vertical */
			wue(&w, 0);	/* max_num_reorder_frames: P only */
			wue(&w, nref ? nref : 1);	/* max_dec_frame_buffering */
		}
		wbit(&w, 1);		/* rbsp_stop_one_bit */
		while (w.pos & 7)
			wbit(&w, 0);
	}
	if (w.err || c.err)
		return -2;

	size_t wn = w.pos / 8, k = 0;

	if (cap < 1)
		return -1;
	out[k++] = nal[0];
	z = 0;
	for (i = 0; i < wn; i++) {	/* add emulation prevention bytes */
		if (z >= 2 && wb[i] <= 3) {
			if (k >= cap)
				return -1;
			out[k++] = 3;
			z = 0;
		}
		if (k >= cap)
			return -1;
		out[k++] = wb[i];
		z = wb[i] ? 0 : z + 1;
	}
	return (long)k;
}

/* offset of the next 00 00 01 at or after i, or n */
static size_t next_sc(const uint8_t *p, size_t n, size_t i)
{
	for (; i + 2 < n; i++)
		if (!p[i] && !p[i + 1] && p[i + 2] == 1)
			return i;
	return n;
}

long sps_fix_annexb(const uint8_t *in, size_t n, uint8_t *out, size_t cap,
		    const struct sps_opts *o, int *nsps)
{
	size_t i = 0, k = 0;
	int cnt = 0;

	if (nsps)
		*nsps = 0;
	size_t s = next_sc(in, n, 0);

	if (s > cap)
		return -1;
	memcpy(out, in, s);	/* anything before the first start code */
	k = s;
	while (s < n) {
		size_t p = s + 3, e = next_sc(in, n, p), end = e;

		while (end > p && !in[end - 1])
			end--;	/* zero bytes before the next start code */
		if (k + (p - s) > cap)
			return -1;
		memcpy(out + k, in + s, p - s);
		k += p - s;
		if (end > p && (in[p] & 0x1f) == 7) {
			long r = fix_one(in + p, end - p, out + k, cap - k, o);

			if (r < 0)
				return r;
			k += r;
			cnt++;
			i = end;
		} else
			i = p;
		if (k + (e - i) > cap)
			return -1;
		memcpy(out + k, in + i, e - i);
		k += e - i;
		s = e;
	}
	if (nsps)
		*nsps = cnt;
	return (long)k;
}
