/* SPDX-License-Identifier: GPL-2.0-or-later */
/* SPS rewriter for the GXL encoder ucode's Annex-B output (see sps.c). */
#ifndef SPS_H
#define SPS_H
#include <stddef.h>
#include <stdint.h>

struct sps_opts {
	int cs;		/* constraint flags ORed into byte 1: 0, 0xc0 (cb) or 0xe0 (cbx) */
	int level;	/* 0 keep, -1 auto (4.2 when 4.0 is exceeded), else level_idc */
	int timing;	/* VUI timing_info from fps, fixed_frame_rate_flag 1 */
	int color;	/* VUI video_signal_type with BT.709 colour description */
	int full;	/* video_full_range_flag 1 (implies color) */
	int bsr;	/* VUI bitstream_restriction: no reordering, 1-frame DPB */
	double fps;	/* needed by timing and level=auto */
};

/* Parse "cb,cbx,level=auto|<idc>,timing,color,full,bsr,rec" into o. 0 ok, -1 bad item. */
int sps_opts_parse(struct sps_opts *o, const char *list);
/* Nonzero when any option changes the SPS. */
int sps_opts_active(const struct sps_opts *o);
/*
 * Copy an Annex-B stream from in to out, re-encoding every SPS NAL with o
 * applied. Other NALs are copied byte for byte. Returns the output length,
 * -1 if cap is too small, -2 for an SPS this code does not handle (only
 * profiles 66/77/88 without an existing VUI, when a VUI is to be added).
 * *nsps (if not NULL) gets the number of SPS rewritten.
 */
long sps_fix_annexb(const uint8_t *in, size_t n, uint8_t *out, size_t cap,
		    const struct sps_opts *o, int *nsps);
#endif
