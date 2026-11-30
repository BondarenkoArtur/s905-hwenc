// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * spsfix: apply henc's SPS rewrite (-S/-X) to an Annex-B file. Runs
 * anywhere; used to test the rewriter on stored stick streams.
 *
 *   spsfix [-r fps] [-S list] [-X] in.h264 out.h264
 *   gcc -O2 -Wall -o spsfix spsfix.c sps.c -lm
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "sps.h"

int main(int argc, char **argv)
{
	struct sps_opts so = { .fps = 30 };
	int c, nsps;

	while ((c = getopt(argc, argv, "r:S:X")) != -1) {
		switch (c) {
		case 'r': so.fps = atof(optarg); break;
		case 'S': if (sps_opts_parse(&so, optarg)) goto usage; break;
		case 'X': sps_opts_parse(&so, "rec"); break;
		default: goto usage;
		}
	}
	if (argc - optind != 2 || so.fps <= 0) {
usage:
		fprintf(stderr, "usage: %s [-r fps (30)] [-S cb,cbx,level=auto|<idc>,timing,color,full,bsr,rec] [-X (= -S rec)] in.h264 out.h264\n",
			argv[0]);
		return 2;
	}
	FILE *fi = fopen(argv[optind], "rb"), *fo;

	if (!fi) {
		perror(argv[optind]);
		return 1;
	}
	fseek(fi, 0, SEEK_END);
	long n = ftell(fi);
	fseek(fi, 0, SEEK_SET);
	/* each SPS grows by under 40 bytes and is at least 8 bytes long */
	size_t cap = (size_t)n * 6 + 4096;
	uint8_t *in = malloc(n ? n : 1), *out = malloc(cap);

	if (!in || !out || fread(in, 1, n, fi) != (size_t)n) {
		perror("read");
		return 1;
	}
	fclose(fi);
	long r = sps_fix_annexb(in, n, out, cap, &so, &nsps);

	if (r < 0) {
		fprintf(stderr, "spsfix: %s\n", r == -1 ? "output too large" : "unsupported SPS");
		return 1;
	}
	fo = fopen(argv[optind + 1], "wb");
	if (!fo || fwrite(out, 1, r, fo) != (size_t)r || fclose(fo)) {
		perror(argv[optind + 1]);
		return 1;
	}
	fprintf(stderr, "spsfix: %d SPS rewritten, %ld -> %ld bytes\n", nsps, n, r);
	return 0;
}
