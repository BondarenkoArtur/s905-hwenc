// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * henc: feed raw NV12 frames to /dev/amvenc_avc (amvenc.ko) and write an
 * Annex-B H.264 elementary stream. Constant QP, or a frame-level CBR rate
 * control (-b) with a 1-second VBV like OBS's x264 CBR. IDR every -g frames;
 * SPS/PPS are repeated before every IDR. "-o -" writes to stdout.
 *
 *   henc -W 1280 -H 720 -i in.nv12 -o out.h264 [-q 28] [-g 60] [-n frames]
 *        [-b kbit/s] [-r fps] [-Q qmin:qmax] [-l stats.csv] [-p] [-S list] [-X]
 *        [-y rows] [-f nv12|rgb24|rgba]
 *
 * -S/-X rewrite the ucode's SPS (sps.c): Constrained Baseline flags, level,
 * VUI timing (from -r), colour and bitstream_restriction. Default: off.
 * -y: macroblock rows per slice (default: one slice per picture).
 * -f: input pixel format (default nv12). rgb24/rgba are converted to YUV by
 *     the encoder's input stage (MFDIN); see HARDEN.md for its colour matrix.
 * QPs below the output-buffer floor (amvenc_limits.h, HARDEN.md) are refused
 * before the encoder is opened.
 *   gcc -O2 -Wall -pthread -o henc henc.c sps.c -lm
 */
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <pthread.h>
#include <semaphore.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>
#include "sps.h"
#include "../kmod/amvenc_limits.h"

#define M 'E'
#define IOC_NEW_CMD		_IOW(M, 0x02, uint32_t)
#define IOC_GET_STAGE		_IOW(M, 0x03, uint32_t)
#define IOC_GET_OUTPUT_SIZE	_IOW(M, 0x04, uint32_t)
#define IOC_CONFIG_INIT		_IOW(M, 0x05, uint32_t)
#define IOC_GET_BUFFINFO	_IOW(M, 0x08, uint32_t)
#define IOC_SUBMIT		_IOW(M, 0x09, uint32_t)

enum { ENCODER_SEQUENCE = 1, ENCODER_IDR = 3, ENCODER_NON_IDR = 4,
       ENCODER_PICTURE_DONE = 8, ENCODER_IDR_DONE = 9,
       ENCODER_NON_IDR_DONE = 10 };
#define LOCAL_BUFF 0
#define PHYSICAL_BUFF 2
#define IOC_GET_PHYS		_IOW(M, 0x0b, uint32_t)	/* amvenc.ko addition */
#define FLUSH_INPUT 0x1
#define FLUSH_OUTPUT 0x2

static double now(void)
{
	struct timespec t;

	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec / 1e9;
}

static double cpu_s(void)
{
	struct rusage r;

	getrusage(RUSAGE_SELF, &r);
	return r.ru_utime.tv_sec + r.ru_utime.tv_usec / 1e6 +
	       r.ru_stime.tv_sec + r.ru_stime.tv_usec / 1e6;
}

static void die(const char *m)
{
	perror(m);
	exit(1);
}

struct enc {
	int fd, w, h;
	uint8_t *bs, *cbr;
	int tbl_mode;		/* 0: CBR table = all QP bytes (old); 1: vendor layout with costs */
	uint16_t cost[6];	/* I4, I16, ME, F_ZERO I4, F_ZERO I16, F_ZERO ME */
	uint8_t *cbr_file;	/* -K: whole CBR buffer from a file (tables + region targets) */
	size_t cbr_len;
	uint32_t bssize, need;
	uint32_t src;		/* 0: LOCAL_BUFF input; else bus address (PHYSICAL_BUFF) */
	int fmt;		/* AMVENC_FMT_* input format */
	double t_hw;
};

/* Encode the frame already in the input buffer. Returns bytes, or -1. */
static long encode_frame(struct enc *e, int idr, int qp, double *ms)
{
	uint32_t cmd[50] = { 0 }, st = 0, res[4] = { 0 };

	/*
	 * The GXL ucode always runs in "CBR" mode and reads the per-MB QP
	 * from this table (16 tables x 128 bytes), not from the request; an
	 * all-zero table means QP 0 (near lossless). Fill it with the frame
	 * QP. (Found the hard way: PSNR 66 dB at "QP 28"; matches
	 * devkeviny/meson-gxl-codecs venc.c.)
	 */
	if (e->cbr_file) {
		/* -K: prebuilt buffer, e.g. from mkcbr.py (already in RISC order) */
		memcpy(e->cbr, e->cbr_file, e->cbr_len);
	} else if (e->tbl_mode == 0) {
		/* old behaviour: every byte = QP, so the six mode-cost words in
		 * each table read as (QP << 8 | QP) too (0x2a2a at QP 42) */
		memset(e->cbr, qp, 0x800);
	} else {
		/*
		 * Vendor layout (libvpcodec gxvenclib_fast.cpp Fill_CBR_Table):
		 * 16 tables x 128 B. Per table: 3 x 32 QP bytes, then six u16
		 * costs I4, I16, ME, F_ZERO I4, F_ZERO I16, F_ZERO ME, then
		 * 0x55aa, 0xaa55. The ucode copies the costs into IE_WEIGHT,
		 * SAD_CONTROL_0/1, ME_WEIGHT, V3_F_ZERO_CTL_0/1 per MB. The
		 * vendor kernel's ConvertTable2Risc reverses each group of four
		 * u16; our module does not convert, so it is done here.
		 */
		for (int t = 0; t < 16; t++) {
			uint8_t *tb = e->cbr + t * 128;
			uint16_t c[8] = { e->cost[0], e->cost[1], e->cost[2], e->cost[3],
					  e->cost[4], e->cost[5], 0x55aa, 0xaa55 };
			uint16_t *s = (uint16_t *)(tb + 96);

			memset(tb, qp, 96);
			for (int g = 0; g < 2; g++)
				for (int k = 0; k < 4; k++)
					s[g * 4 + k] = c[g * 4 + 3 - k];
			memset(tb + 112, 0, 16);
		}
	}
	cmd[0] = idr ? ENCODER_IDR : ENCODER_NON_IDR;
	cmd[1] = 0;		/* UCODE_MODE_FULL */
	cmd[2] = e->src ? PHYSICAL_BUFF : LOCAL_BUFF;
	cmd[3] = e->fmt;
	cmd[4] = e->src;
	cmd[5] = e->need;
	cmd[6] = qp;
	cmd[7] = FLUSH_INPUT | FLUSH_OUTPUT;
	cmd[8] = 2000;		/* timeout ms */
	cmd[13] = e->w;
	cmd[14] = e->h;
	cmd[44] = 16;		/* cbr region block_w/h, long_th, start table (vendor defaults) */
	cmd[45] = 9;
	cmd[46] = 4;
	cmd[47] = 8;
	double a = now();
	if (ioctl(e->fd, IOC_NEW_CMD, cmd))
		return -1;
	*ms = (now() - a) * 1000;
	e->t_hw += *ms / 1000;
	ioctl(e->fd, IOC_GET_STAGE, &st);
	/* note: this ucode reports IDR_DONE (9) for P frames too */
	if (st != ENCODER_IDR_DONE && st != ENCODER_NON_IDR_DONE)
		return -1;
	ioctl(e->fd, IOC_GET_OUTPUT_SIZE, res);
	if (res[0] == 0 || res[0] > e->bssize)
		return -1;
	return res[0];
}

struct rd {
	FILE *fi;
	size_t fsize;
	long maxf;
	int loops;
	uint8_t *slot[2];
	uint32_t off[2];
	sem_t free_[2], ready[2];
	volatile long eof_at;
};

/* reader thread for two-slot mode */
static void *reader(void *p)
{
	struct rd *r = p;

	for (long k = 0;; k++) {
		sem_wait(&r->free_[k % 2]);
		size_t got = k < r->maxf ? fread(r->slot[k % 2], 1, r->fsize, r->fi) : 0;

		if (got != r->fsize && k < r->maxf && r->loops > 0 && fseek(r->fi, 0, SEEK_SET) == 0) {
			r->loops--;	/* -L: rewind the input file and go on */
			got = fread(r->slot[k % 2], 1, r->fsize, r->fi);
		}
		if (got != r->fsize) {
			r->eof_at = k;
			sem_post(&r->ready[k % 2]);
			return NULL;
		}
		sem_post(&r->ready[k % 2]);
	}
}

/*
 * -D PFX: with the fd still open (encoder powered, ucode idle between
 * commands) dump the per-MB info area (vendor buffspec 0x1300000, 0xa0000 B)
 * and the CBR area (info[9], 0x2000 B: tables 0x000-0x7ff, region targets
 * from 0x800), and sample the module's live diag param 4x into PFX.diag.
 */
static void diag_dump(const char *pfx, const char *tag, const uint8_t *buf, const uint8_t *cbr)
{
	char pn[512], line[256];
	FILE *f, *d;

	snprintf(pn, sizeof(pn), "%s.%s.dump", pfx, tag);
	if ((f = fopen(pn, "wb"))) {
		fwrite(buf + 0x1300000, 1, 0xa0000, f);
		fclose(f);
	}
	snprintf(pn, sizeof(pn), "%s.%s.cbr", pfx, tag);
	if ((f = fopen(pn, "wb"))) {
		fwrite(cbr, 1, 0x2000, f);
		fclose(f);
	}
	snprintf(pn, sizeof(pn), "%s.diag", pfx);
	if (!(f = fopen(pn, "a")))
		return;
	for (int k = 0; k < 4; k++) {
		if ((d = fopen("/sys/module/amvenc/parameters/diag", "r"))) {
			if (fgets(line, sizeof(line), d))
				fprintf(f, "%s %d %s", tag, k, line);
			fclose(d);
		}
		usleep(10000);
	}
	fclose(f);
}

/*
 * -A: region targets for the next frame from this frame's per-MB dump,
 * as the vendor's Prepare_CBR_BitsTable does: each region gets the frame
 * budget in proportion to its summed final_sad (chosen mode's SAD minus that
 * mode's cost, >= 0). Dump records (RE2 3.4): 24 B, 80 B for P8x8 (type 8);
 * byte 7 mb_x, 6 mb_y, 5 type (9 I4, 10 I16), intra SAD u16 @8 (@64),
 * inter SAD u16 @22 (@78). Targets are u16 bytes-per-MB in 8.8 at CBR+0x800,
 * stored in ConvertTable2Risc order (each group of four u16 reversed).
 * Returns the number of MB records parsed (8160 at 1080p), or -1.
 */
static int sadw_targets(const uint8_t *dump, uint8_t *cbr, int w, int h, int reg,
			double frame_bytes, const uint16_t *cost)
{
	int mbw = (w + 15) / 16, mbh = (h + 15) / 16, cols = (mbw + reg - 1) / reg;
	int rows = (mbh + reg - 1) / reg, n = 0;
	double sad[256] = { 0 }, tot = 0;
	int cnt[256] = { 0 };
	size_t off = 0;

	if (cols * rows > 256)
		return -1;
	for (int k = 0; k < mbw * mbh; k++) {
		const uint8_t *r = dump + off;
		int x = r[7], y = r[6], t = r[5], len = t == 8 ? 80 : 24;
		int is8 = len == 80;
		int isad = r[is8 ? 64 : 8] | r[is8 ? 65 : 9] << 8;
		int psad = r[is8 ? 78 : 22] | r[is8 ? 79 : 23] << 8;
		int f;

		if (x != k % mbw || y != k / mbw)
			return -1;
		if (t == 9)
			f = isad - cost[0];
		else if (t == 10)
			f = isad - cost[1];
		else
			f = psad - cost[2];
		if (f < 0)
			f = 0;
		int ri = (y / reg) * cols + x / reg;
		sad[ri] += f;
		cnt[ri]++;
		tot += f;
		off += len;
		n++;
	}
	uint16_t *u = (uint16_t *)(cbr + 0x800);
	for (int ri = 0; ri < 256; ri++) {
		double v = 0xffff;

		if (ri < cols * rows && cnt[ri])
			v = tot > 0 ? frame_bytes * 256 * sad[ri] / tot / cnt[ri]
				    : frame_bytes * 256 / (mbw * mbh);
		if (v > 0xffff)
			v = 0xffff;
		u[(ri & ~3) + 3 - (ri & 3)] = (uint16_t)(v + 0.5);
	}
	return n;
}

/* lowest of the 16 x 96 QP bytes of a -K CBR file; 255 if unreadable (checked later) */
static int cbr_min_qp(const char *path)
{
	uint8_t t[0x800];
	FILE *f = fopen(path, "rb");
	size_t got = f ? fread(t, 1, sizeof(t), f) : 0;
	int m = 255;

	if (f)
		fclose(f);
	for (int k = 0; got == sizeof(t) && k < 16; k++)
		for (int i = 0; i < 96; i++)
			if (t[k * 128 + i] < m)
				m = t[k * 128 + i];
	return m;
}

static int clampi(int v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : v; }
static double qstep(int qp) { return pow(2.0, (qp - 12) / 6.0); }

int main(int argc, char **argv)
{
	int w = 0, h = 0, qp = 28, gop = 60, maxf = 0x7fffffff, c, pace = 0, single = 0, loops = 0, tbl_mode = 0;
	/* vendor defaults: I4MB/I16MB/ME_WEIGHT_OFFSET and V3_*_F_ZERO_SAD */
	const char *cbr_path = NULL;
	double sadw_kbps = 0;	/* -A: SAD-weighted region targets (needs -K), kbit/s */
	int sadw_reg = 6;	/* -R: square region size in MBs (must match SCRATCH_J) */
	double sadw_idr = 1;	/* -I: budget multiplier for the next frame when it is an IDR */
	const char *dump_pfx = NULL;	/* -D: STICK-REPORT.md R4/R5, dump CBR and per-MB info buffers after frames 0 and 1 */
	uint16_t cost[6] = { 0x655, 0x560, 0x520, 0x675, 0x570, 0x530 };
	/*
	 * qmin 18: real 1080p content peaked at 655 KB per frame there (REPORT.md);
	 * the output-buffer floor (HARDEN.md) is enforced separately. qmax 40: above
	 * QP ~34-44 (content dependent) this encoder makes MORE bits, not fewer
	 * (const-QP sweeps in REPORT.md), so a higher cap only hurts.
	 */
	int qmin = 18, qmax = 40;
	double kbps = 0, fps = 30;
	const char *in = NULL, *out = NULL, *logp = NULL;
	struct sps_opts so = { 0 };
	int rows = 0;		/* -y: MB rows per slice, 0 = one slice per picture */
	int ifmt = AMVENC_FMT_NV12;	/* -f */

	while ((c = getopt(argc, argv, "W:H:i:o:q:g:n:b:r:Q:l:psL:T:C:K:D:A:R:I:S:Xy:f:")) != -1) {
		switch (c) {
		case 'W': w = atoi(optarg); break;
		case 'H': h = atoi(optarg); break;
		case 'i': in = optarg; break;
		case 'o': out = optarg; break;
		case 'q': qp = atoi(optarg); break;
		case 'g': gop = atoi(optarg); break;
		case 'n': maxf = atoi(optarg); break;
		case 'b': kbps = atof(optarg); break;
		case 'r': fps = atof(optarg); break;
		case 'Q': if (sscanf(optarg, "%d:%d", &qmin, &qmax) != 2) goto usage; break;
		case 'l': logp = optarg; break;
		case 'p': pace = 1; break;
		case 's': single = 1; break;
		case 'L': loops = atoi(optarg); break;
		case 'T': tbl_mode = atoi(optarg); break;
		case 'K': cbr_path = optarg; break;
		case 'D': dump_pfx = optarg; break;
		case 'A': sadw_kbps = atof(optarg); break;
		case 'R': sadw_reg = atoi(optarg); break;
		case 'I': sadw_idr = atof(optarg); break;
		case 'S': if (sps_opts_parse(&so, optarg)) goto usage; break;
		case 'X': sps_opts_parse(&so, "rec"); break;
		case 'y': rows = atoi(optarg); break;
		case 'f':
			if (!strcmp(optarg, "nv12"))
				ifmt = AMVENC_FMT_NV12;
			else if (!strcmp(optarg, "rgb24"))
				ifmt = AMVENC_FMT_RGB888;
			else if (!strcmp(optarg, "rgba"))
				ifmt = AMVENC_FMT_RGBA8888;
			else
				goto usage;
			break;
		case 'C':
			if (sscanf(optarg, "%hi,%hi,%hi,%hi,%hi,%hi", &cost[0], &cost[1], &cost[2], &cost[3], &cost[4], &cost[5]) != 6)
				goto usage;
			tbl_mode = 1;
			break;
		default: goto usage;
		}
	}
	if (!w || !h || !in || !out || w % 16 || h % 2 || qp < 0 || qp > 51 || gop < 1 ||
	    fps <= 0 || kbps < 0 || qmin < 1 || qmax > 51 || qmin > qmax ||
	    rows < 0 || rows > (h + 15) / 16) {
usage:
		fprintf(stderr, "usage: %s -W width(multiple of 16) -H height -i in.nv12|- -o out.h264|- [-q qp] [-g gop]\n"
			"          [-n frames] [-b kbit/s (CBR)] [-r fps] [-Q qmin:qmax] [-l stats.csv] [-p (real-time pacing)] [-s (single input slot)] [-L loops (rewind input file)]\n"
			"          [-T 0|1 CBR table: 0 all-QP (default), 1 vendor layout] [-C i4,i16,me,fz_i4,fz_i16,fz_me (implies -T 1)] [-K cbr.bin]\n"
			"          [-S cb,cbx,level=auto|<idc>,timing,color,full,bsr,rec (SPS rewrite)] [-X (= -S rec)]\n"
			"          [-y MB rows per slice (default: one slice)] [-f nv12|rgb24|rgba (input format, default nv12)]\n",
			argv[0]);
		return 2;
	}

	/*
	 * Output-buffer floor (HARDEN.md): the ucode hangs on a frame larger
	 * than the bitstream buffer, so refuse a QP below the floor for this
	 * size before the encoder is opened. The module re-checks every frame.
	 */
	unsigned long long bs = 1024 * 1024;	/* modules before the hardening build: 1 MiB */
	FILE *fb = fopen("/sys/module/amvenc/parameters/bs_kib", "r");
	if (fb) {
		unsigned int k;

		if (fscanf(fb, "%u", &k) == 1)
			bs = (unsigned long long)k * 1024;
		fclose(fb);
	}
	int qfloor = amvenc_min_qp(w, h, bs), lowq = kbps > 0 ? qmin : qp;
	if (cbr_path && cbr_min_qp(cbr_path) < lowq)
		lowq = cbr_min_qp(cbr_path);
	if (lowq < qfloor) {
		fprintf(stderr, "QP %d is below the output-buffer floor %d for %dx%d (bitstream buffer %llu KiB, HARDEN.md)\n",
			lowq, qfloor, w, h, bs / 1024);
		return 2;
	}

	FILE *fi = strcmp(in, "-") ? fopen(in, "rb") : stdin;
	FILE *fo = strcmp(out, "-") ? fopen(out, "wb") : stdout;
	FILE *fl = logp ? fopen(logp, "w") : NULL;
	if (!fi || !fo || (logp && !fl))
		die("open in/out/log");
	if (fl)
		fprintf(fl, "frame,type,qp,bytes,enc_ms,vbv_fill_bits,reencodes,t_s\n");
	int fd = open("/dev/amvenc_avc", O_RDWR);
	if (fd < 0)
		die("/dev/amvenc_avc");

	uint32_t bufsize = 0;
	if (ioctl(fd, IOC_GET_BUFFINFO, &bufsize))
		die("GET_BUFFINFO");
	uint8_t *buf = mmap(NULL, bufsize, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	if (buf == MAP_FAILED)
		die("mmap");

	uint32_t info[50] = { 0 };
	info[1] = rows ? rows : (h + 15) / 16;	/* rows per slice; default one slice per picture */
	info[2] = w;
	info[3] = h;
	if (ioctl(fd, IOC_CONFIG_INIT, info))
		die("CONFIG_INIT");
	struct enc e = { .fd = fd, .w = w, .h = h, .tbl_mode = tbl_mode };
	memcpy(e.cost, cost, sizeof(cost));
	if (cbr_path) {
		FILE *fk = fopen(cbr_path, "rb");

		e.cbr_file = malloc(0x2000);
		if (!fk || !e.cbr_file)
			die(cbr_path);
		e.cbr_len = fread(e.cbr_file, 1, 0x2000, fk);
		fclose(fk);
		if (e.cbr_len < 0x800 || e.cbr_len > info[10]) {
			fprintf(stderr, "bad -K size %zu\n", e.cbr_len);
			return 2;
		}
	}
	uint8_t *inbuf = buf + info[1];
	uint32_t insize = info[2];
	e.bs = buf + info[3];
	e.bssize = info[4];
	e.cbr = buf + info[9];

	/* SPS + PPS */
	uint32_t cmd[50] = { 0 }, st = 0, res[4] = { 0 };
	cmd[0] = ENCODER_SEQUENCE;
	cmd[2] = qp;
	cmd[3] = FLUSH_OUTPUT;
	if (ioctl(fd, IOC_NEW_CMD, cmd))
		die("NEW_CMD seq");
	ioctl(fd, IOC_GET_STAGE, &st);
	if (st != ENCODER_PICTURE_DONE) {
		fprintf(stderr, "sequence header failed, stage %u\n", st);
		return 1;
	}
	ioctl(fd, IOC_GET_OUTPUT_SIZE, res);
	uint32_t hdr = (res[0] >> 16) + (res[0] & 0xffff);
	uint8_t hdrbuf[512];
	if (hdr > 256)
		return 1;
	memcpy(hdrbuf, e.bs, hdr);
	fprintf(stderr, "sps %u pps %u bytes\n", res[0] >> 16, res[0] & 0xffff);
	if (sps_opts_active(&so)) {
		uint8_t fixed[sizeof(hdrbuf)];
		int nsps;
		long r;

		so.fps = fps;
		r = sps_fix_annexb(hdrbuf, hdr, fixed, sizeof(fixed), &so, &nsps);
		if (r < 0 || nsps != 1) {
			fprintf(stderr, "SPS rewrite failed (%ld, %d SPS)\n", r, nsps);
			return 1;
		}
		memcpy(hdrbuf, fixed, r);
		hdr = r;
		fprintf(stderr, "SPS rewritten: header %u bytes\n", hdr);
	}

	/* input layout (amvenc_limits.h): lay = LOCAL_BUFF, lph = PHYSICAL_BUFF */
	struct amvenc_layout lay, lph;
	if (amvenc_layout(ifmt, w, h, 1, &lay) || amvenc_layout(ifmt, w, h, 0, &lph)) {
		fprintf(stderr, "unsupported size/format\n");
		return 1;
	}
	int cw = lay.stride, ph = lay.rows;
	size_t fsize = lay.fsize;
	e.fmt = ifmt;
	e.need = lay.bytes;
	if (e.need > insize) {
		fprintf(stderr, "frame too big for input buffer\n");
		return 1;
	}
	uint8_t *frame = malloc(fsize);
	long n = 0, bytes = 0, reenc = 0, overflow = 0;
	double t0 = now(), c0 = cpu_s();

	/*
	 * Frame-level rate control (only with -b). Model: bits = X / qstep(qp),
	 * X tracked separately for I and P frames. VBV of 1 s (OBS CBR uses
	 * bufsize = bitrate), drained at the target rate each frame; the frame
	 * budget steers the fill towards 40% over about half a second. A
	 * frame that would overflow the VBV is re-encoded 4 QP coarser (up
	 * to 3 times) before it is submitted.
	 */
	double T = kbps * 1000 / fps;
	double B = kbps * 1000;
	double fill = 0;
	double Xi = 0, Xp = 0;
	int qp_p = qp, qp_i = qp;

	memset(inbuf, 0, e.need);
	int direct = (cw == (int)lay.line && ph == h);	/* layout already matches: read straight in */

	/*
	 * Two-slot mode (width a multiple of 32): a reader thread fills one
	 * slot of the DMA buffer while the encoder works on the other, and
	 * frames are passed as PHYSICAL_BUFF (NV12 with exactly h rows).
	 * Slots: the vendor "dct" input area and the unused "scale" area.
	 */
	struct rd r = { .fi = fi, .fsize = fsize, .maxf = maxf, .loops = loops, .eof_at = -1 };
	uint32_t phys = 0;
	int threaded = !single && lph.stride == lph.line && info[6] >= fsize &&
		       !ioctl(fd, IOC_GET_PHYS, &phys) && phys;
	pthread_t th;

	if (threaded) {
		r.slot[0] = inbuf;
		r.slot[1] = buf + info[5];
		r.off[0] = info[1];
		r.off[1] = info[5];
		for (int k = 0; k < 2; k++) {
			sem_init(&r.free_[k], 0, 1);
			sem_init(&r.ready[k], 0, 0);
		}
		pthread_create(&th, NULL, reader, &r);
	}
	while (n < maxf) {
		if (threaded) {
			sem_wait(&r.ready[n % 2]);
			if (r.eof_at >= 0 && n >= r.eof_at)
				break;
			e.src = phys + r.off[n % 2];
		} else if (direct) {
			if (fread(inbuf, 1, fsize, fi) != fsize)
				break;
		} else {
			if (fread(frame, 1, fsize, fi) != fsize)
				break;
			/* canvas layout: Y (or packed RGB) at stride cw, height ph; UV after */
			for (int y = 0; y < h; y++)
				memcpy(inbuf + (size_t)y * cw, frame + (size_t)y * lay.line, lay.line);
			for (int y = 0; ifmt == AMVENC_FMT_NV12 && y < h / 2; y++)
				memcpy(inbuf + (size_t)cw * ph + (size_t)y * cw,
				       frame + (size_t)w * h + (size_t)y * w, w);
		}
		int idr = (n % gop) == 0;
		int fq = qp, re = 0;

		if (kbps > 0) {
			double budget = T - (fill - 0.4 * B) / (fps * 0.5);

			if (idr)
				budget *= (Xp > 0 && Xi > 0) ? clampi((int)(Xi / Xp + 0.5), 2, 8) : 4;
			if (budget < T * 0.2)
				budget = T * 0.2;
			double X = idr ? Xi : Xp;
			if (X > 0) {
				fq = (int)lround(12 + 6 * log2(X / budget));
				if (!idr)
					fq = clampi(fq, qp_p - 2, qp_p + (fill > 0.8 * B ? 6 : 3));
			} else {
				/* first frame of this type: -q guess for I, I QP + 2 for P */
				fq = idr ? qp : qp_i + 2;
			}
			fq = clampi(fq, qmin, qmax);
		}

		long sz;
		double ms = 0, ms_sum = 0;
		for (;;) {
			sz = encode_frame(&e, idr, fq, &ms);
			ms_sum += ms;
			if (sz < 0) {
				fprintf(stderr, "frame %ld failed\n", n);
				return 1;
			}
			if (kbps > 0 && fq < qmax && re < 3 && fill + 8.0 * sz > B + T) {
				/* jump by what the model says the overshoot needs, at least +2 */
				double room = B + T - fill;
				int step = (int)ceil(6 * log2(8.0 * sz / (room > T * 0.5 ? room : T * 0.5)));

				fq = clampi(fq + (step > 2 ? step : 2), qmin, qmax);
				re++;
				continue;
			}
			break;
		}
		reenc += re;
		if (idr)
			fwrite(hdrbuf, 1, hdr, fo);
		fwrite(e.bs, 1, sz, fo);
		bytes += sz + (idr ? hdr : 0);
		uint32_t sub = idr ? ENCODER_IDR : ENCODER_NON_IDR;
		ioctl(fd, IOC_SUBMIT, &sub);
		if (threaded)
			sem_post(&r.free_[n % 2]);

		if (kbps > 0) {
			double bits = 8.0 * sz;
			double x = bits * qstep(fq);

			if (idr) {
				Xi = Xi > 0 ? 0.5 * Xi + 0.5 * x : x;
				qp_i = fq;
			} else {
				Xp = Xp > 0 ? 0.6 * Xp + 0.4 * x : x;
				qp_p = fq;
			}
			fill += bits - T;
			if (fill < 0)
				fill = 0;	/* underflow: real CBR would pad; this just sends less */
			if (fill > B) {
				/* VBV overflow: the frame broke CBR. Count it, and do not
				 * keep paying for it forever (QP would sit at qmax) */
				overflow++;
				fill = B;
			}
		}
		if (sadw_kbps > 0 && e.cbr_file &&
		    sadw_targets(buf + 0x1300000, e.cbr_file, w, h, sadw_reg,
				 sadw_kbps * 1000 / 8 / fps * ((n + 1) % gop == 0 ? sadw_idr : 1),
				 e.cost) < 0)
			fprintf(stderr, "frame %ld: dump parse failed, targets unchanged\n", n);
		if (dump_pfx && n < 2) {
			char tag[8];

			snprintf(tag, sizeof(tag), "f%ld", n);
			diag_dump(dump_pfx, tag, buf, e.cbr);
		}
		if (fl)
			fprintf(fl, "%ld,%c,%d,%ld,%.2f,%.0f,%d,%.3f\n", n, idr ? 'I' : 'P', fq,
				sz + (idr ? (long)hdr : 0), ms_sum, fill, re, now() - t0);
		n++;
		if (pace) {
			double d = t0 + n / fps - now();

			if (d > 0)
				usleep((useconds_t)(d * 1e6));
		}
	}
	double el = now() - t0, cpu = cpu_s() - c0;
	fprintf(stderr, "frames %ld bytes %ld (%.0f kbit/s at %.0f fps) re-encodes %ld vbv-overflows %ld wall %.3f s (%.1f fps) hw-wait %.3f s (%.1f fps) cpu %.3f s (%.0f%% of one core)\n",
		n, bytes, n ? bytes * 8.0 * fps / n / 1000 : 0, fps, reenc, overflow, el, n / el,
		e.t_hw, n / e.t_hw, cpu, 100 * cpu / el);
	fflush(fo);
	if (fl)
		fclose(fl);
	if (dump_pfx)
		diag_dump(dump_pfx, "end", buf, e.cbr);
	munmap(buf, bufsize);
	close(fd);
	return 0;
}
