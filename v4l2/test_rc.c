// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Mac/host test: the fixed-point rate control in rc.h against a float copy
 * of tool/henc.c's (same formulas, doubles and libm). Both see the same
 * frames: a synthetic encoder (bits = X / qstep(qp), noisy, content changes
 * every few seconds, scene cuts) is driven by the fixed-point QPs, and at
 * every decision the float reference, fed the same history, decides too.
 *   cc -O2 -Wall -o test_rc test_rc.c -lm && ./test_rc
 * Exit 0 when every decision is within 1 QP and under 1% differ at all.
 */
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef int32_t s32;
typedef int64_t s64;
typedef uint64_t u64;
typedef uint32_t u32;
#include "rc.h"

/* henc.c's state and formulas, verbatim apart from the struct */
struct ref {
	double kbps, fps, T, B, fill, Xi, Xp;
	int qp, qp_i, qp_p, qmin, qmax;
};

static int clampi(int v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : v; }
static double qstep(int qp) { return pow(2.0, (qp - 12) / 6.0); }

static int ref_qp(const struct ref *r, int idr)
{
	int fq = r->qp;
	double budget = r->T - (r->fill - 0.4 * r->B) / (r->fps * 0.5);

	if (idr)
		budget *= (r->Xp > 0 && r->Xi > 0) ? clampi((int)(r->Xi / r->Xp + 0.5), 2, 8) : 4;
	if (budget < r->T * 0.2)
		budget = r->T * 0.2;
	double X = idr ? r->Xi : r->Xp;
	if (X > 0) {
		fq = (int)lround(12 + 6 * log2(X / budget));
		if (!idr)
			fq = clampi(fq, r->qp_p - 2, r->qp_p + (r->fill > 0.8 * r->B ? 6 : 3));
	} else {
		fq = idr ? r->qp : r->qp_i + 2;
	}
	return clampi(fq, r->qmin, r->qmax);
}

static int ref_reencode(const struct ref *r, int fq, long sz, int re)
{
	if (fq < r->qmax && re < 3 && r->fill + 8.0 * sz > r->B + r->T) {
		double room = r->B + r->T - r->fill;
		int step = (int)ceil(6 * log2(8.0 * sz / (room > r->T * 0.5 ? room : r->T * 0.5)));

		return clampi(fq + (step > 2 ? step : 2), r->qmin, r->qmax);
	}
	return 0;
}

static void ref_update(struct ref *r, int idr, int fq, long sz)
{
	double bits = 8.0 * sz, x = bits * qstep(fq);

	if (idr) {
		r->Xi = r->Xi > 0 ? 0.5 * r->Xi + 0.5 * x : x;
		r->qp_i = fq;
	} else {
		r->Xp = r->Xp > 0 ? 0.6 * r->Xp + 0.4 * x : x;
		r->qp_p = fq;
	}
	r->fill += bits - r->T;
	if (r->fill < 0)
		r->fill = 0;
	if (r->fill > r->B)
		r->fill = r->B;
}

static double urand(void) { return rand() / (RAND_MAX + 1.0); }

int main(void)
{
	long decisions = 0, differ = 0, worst = 0;
	const int kbps_set[] = { 800, 2500, 4500, 6000, 12000 };
	const int fps_set[][2] = { { 30, 1 }, { 60, 1 }, { 30000, 1001 }, { 25, 1 } };

	srand(1);
	for (int run = 0; run < 200; run++) {
		int kbps = kbps_set[run % 5];
		int fn = fps_set[run % 4][0], fd = fps_set[run % 4][1];
		int gop = (run % 3 == 0) ? 30 : (run % 3 == 1) ? 60 : 250;
		struct amvl_rc rc = { .bitrate = kbps * 1000LL, .fps_num = fn, .fps_den = fd,
				      .qmin = 18, .qmax = run % 2 ? 40 : 46, .qp_init = 28 };
		struct ref r = { .kbps = kbps, .fps = (double)fn / fd, .qp = 28,
				 .qmin = rc.qmin, .qmax = rc.qmax };
		double cplx = 2e6 * (0.2 + 4 * urand());	/* bits at qstep 1 for a P frame */

		r.T = r.kbps * 1000 / r.fps;
		r.B = r.kbps * 1000;
		r.qp_i = r.qp_p = r.qp;
		amvl_rc_reset(&rc);
		for (int n = 0; n < 1500; n++) {
			int idr = n % gop == 0, re = 0, q, qr, nq, nr;

			if (urand() < 0.01)
				cplx = 2e6 * (0.2 + 4 * urand());	/* scene change */
			q = amvl_rc_qp(&rc, idr);
			qr = ref_qp(&r, idr);
			decisions++;
			if (q != qr) {
				differ++;
				if (abs(q - qr) > worst)
					worst = abs(q - qr);
			}
			for (;;) {
				double bits = cplx * (idr ? 6 : 1) * (0.7 + 0.6 * urand()) / qstep(q);
				long sz = (long)(bits / 8) + 20;

				nq = amvl_rc_reencode(&rc, q, sz, re);
				nr = ref_reencode(&r, q, sz, re);
				decisions++;
				if (nq != nr) {
					differ++;
					if (abs(nq - nr) > worst)
						worst = abs(nq - nr);
				}
				if (nq) {
					q = nq;
					re++;
					continue;
				}
				amvl_rc_update(&rc, idr, q, sz);
				ref_update(&r, idr, q, sz);
				break;
			}
		}
	}
	/* also the helpers on their own */
	int bad = 0;
	for (int qp = 0; qp <= 51; qp++)
		if (fabs(amvl_qstep_q16(qp) / 65536.0 / qstep(qp) - 1) > 1e-4)
			bad++;
	for (u64 x = 1; x < (1ULL << 50); x = x * 3 + 1)
		if (fabs(amvl_log2_q16(x) / 65536.0 - log2((double)x)) > 2.0 / 65536)
			bad++;
	printf("decisions %ld, differ %ld (%.3f%%), worst |dQP| %ld, helper errors %d\n",
	       decisions, differ, 100.0 * differ / decisions, worst, bad);
	return (worst <= 1 && differ * 100 < decisions && !bad) ? 0 : 1;
}
