// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * hjpeg: raw frames -> /dev/jpegenc (amvjpeg.ko) -> JPEG files or an MJPEG
 * stream (JPEGs back to back, what ffmpeg's "mjpeg" demuxer reads).
 *
 *   hjpeg -W 1920 -H 1080 [-f nv12] [-q 90] [-t 1] -i in.nv12 -o out.mjpeg
 *   hjpeg ... -o 'frame%04d.jpg'      one file per frame
 *   hjpeg ... -i - -o -               stdin to stdout
 *
 * -f   input layout as ffmpeg -pix_fmt: nv12 nv21 yuv420p yuyv422 yuv444p rgb24
 * -s   output subsampling 420 (default) or 422
 * -q   quality 1..100 (IJG scaling, as libjpeg -quality)
 * -t   quant table: 0 vendor "Canon" (vendor default), 1 JPEG Annex K
 *      (the libjpeg tables), 2 Annex K with a long-ZRL test tweak
 * -n   stop after N frames; -L N read a file input N times
 * -N   encode only, write nothing; -l FILE per-frame CSV
 * -k   keep going after a timed-out frame (the driver resets the block)
 * -V B:N  TEST: set the driver's test_vb_limit to B bytes for the first N
 *      frames, then back to 0 (forces scan-buffer-full timeouts; needs root)
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
#include "amvjpeg.h"

#define ALIGN(x, a) (((x) + (a) - 1) / (a) * (a))

struct plane {
	size_t src_off, src_stride;	/* tightly packed input */
	size_t dst_off, dst_stride;	/* hardware canvas layout */
	unsigned rows, pad_rows;	/* real rows, rows up to the 16-line MCU edge */
	size_t row_bytes, pad_bytes;	/* real bytes per row, up to the 16-px edge */
	unsigned elem;			/* bytes per pixel group (edge copy unit) */
};

struct layout {
	const char *name;
	int hw_fmt;
	size_t frame;			/* input bytes per frame */
	int np;
	struct plane p[3];
};

static double now(void)
{
	struct timespec t;

	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec * 1e-9;
}

static void die(const char *m)
{
	perror(m);
	exit(1);
}

static void plane(struct layout *l, size_t src_off, size_t src_stride,
		  size_t dst_off, size_t dst_stride, unsigned rows, unsigned pad_rows,
		  size_t row_bytes, size_t pad_bytes, unsigned elem)
{
	struct plane *p = &l->p[l->np++];

	*p = (struct plane){ src_off, src_stride, dst_off, dst_stride, rows,
			     pad_rows, row_bytes, pad_bytes, elem };
}

/* mirrors jpeg_input_bytes()/set_jpeg_input_format() in the driver */
static int make_layout(struct layout *l, const char *f, unsigned w, unsigned h)
{
	unsigned px = ALIGN(w, 16), py = ALIGN(h, 16), s;

	memset(l, 0, sizeof(*l));
	l->name = f;
	if (!strcmp(f, "nv12") || !strcmp(f, "nv21")) {
		l->hw_fmt = f[3] == '2' ? JPEGENC_FMT_NV12 : JPEGENC_FMT_NV21;
		s = ALIGN(w, 32);
		plane(l, 0, w, 0, s, h, py, w, px, 1);
		plane(l, (size_t)w * h, w, (size_t)s * py, s, h / 2, py / 2, w, px, 2);
		l->frame = (size_t)w * h * 3 / 2;
	} else if (!strcmp(f, "yuv420p")) {
		l->hw_fmt = JPEGENC_FMT_YUV420;
		s = ALIGN(w, 64);
		plane(l, 0, w, 0, s, h, py, w, px, 1);
		plane(l, (size_t)w * h, w / 2, (size_t)s * py, s / 2, h / 2, py / 2, w / 2, px / 2, 1);
		plane(l, (size_t)w * h * 5 / 4, w / 2, (size_t)s * py * 5 / 4, s / 2, h / 2, py / 2,
		      w / 2, px / 2, 1);
		l->frame = (size_t)w * h * 3 / 2;
	} else if (!strcmp(f, "yuyv422")) {
		l->hw_fmt = JPEGENC_FMT_YUV422_SINGLE;
		s = ALIGN(px * 2, 32);
		plane(l, 0, w * 2, 0, s, h, py, w * 2, px * 2, 4);
		l->frame = (size_t)w * h * 2;
	} else if (!strcmp(f, "rgb24")) {
		l->hw_fmt = JPEGENC_FMT_RGB888;
		s = ALIGN(px * 3, 32);
		plane(l, 0, w * 3, 0, s, h, py, w * 3, px * 3, 3);
		l->frame = (size_t)w * h * 3;
	} else if (!strcmp(f, "yuv444p")) {
		l->hw_fmt = JPEGENC_FMT_YUV444_PLANE;
		s = ALIGN(w, 32);
		for (int i = 0; i < 3; i++)
			plane(l, (size_t)w * h * i, w, (size_t)s * py * i, s, h, py, w, px, 1);
		l->frame = (size_t)w * h * 3;
	} else {
		return -1;
	}
	return 0;
}

/* copy one frame into the canvas layout and repeat the edge pixels/rows
 * into the padding, as libjpeg does, so the MCUs past the edge cost little */
static void place(const struct layout *l, const uint8_t *src, uint8_t *dst)
{
	for (int i = 0; i < l->np; i++) {
		const struct plane *p = &l->p[i];
		uint8_t *d = dst + p->dst_off;

		for (unsigned y = 0; y < p->pad_rows; y++) {
			unsigned sy = y < p->rows ? y : p->rows - 1;
			uint8_t *row = d + y * p->dst_stride;

			if (y < p->rows) {
				memcpy(row, src + p->src_off + sy * p->src_stride, p->row_bytes);
				for (size_t x = p->row_bytes; x + p->elem <= p->pad_bytes; x += p->elem)
					memcpy(row + x, row + p->row_bytes - p->elem, p->elem);
			} else {
				memcpy(row, d + (p->rows - 1) * p->dst_stride, p->pad_bytes);
			}
		}
	}
}

static size_t read_full(int fd, uint8_t *b, size_t n)
{
	size_t got = 0;

	while (got < n) {
		ssize_t r = read(fd, b + got, n - got);

		if (r < 0 && errno == EINTR)
			continue;
		if (r <= 0)
			break;
		got += r;
	}
	return got;
}

static void write_full(int fd, const uint8_t *b, size_t n)
{
	while (n) {
		ssize_t r = write(fd, b, n);

		if (r < 0 && errno == EINTR)
			continue;
		if (r <= 0)
			die("write");
		b += r;
		n -= r;
	}
}

static void set_vb_limit(unsigned v)
{
	FILE *f = fopen("/sys/module/amvjpeg/parameters/test_vb_limit", "w");

	if (!f || fprintf(f, "%u\n", v) < 0 || fclose(f))
		die("test_vb_limit");
}

static void usage(void)
{
	fprintf(stderr, "usage: hjpeg -W w -H h [-f nv12|nv21|yuv420p|yuyv422|yuv444p|rgb24] "
		"[-s 420|422] [-q 1..100] [-t 0|1|2] -i in|- [-o out|-|pattern%%d] [-n N] [-L N] "
		"[-N] [-l csv] [-k] [-V bytes:frames] [-d /dev/jpegenc]\n");
	exit(1);
}

int main(int argc, char **argv)
{
	const char *in = NULL, *out = NULL, *fmt = "nv12", *csv = NULL, *dev = "/dev/jpegenc";
	unsigned w = 0, h = 0, q = 90, tbl = 1, sub = 420, maxn = 0, loops = 1;
	unsigned vb_bytes = 0, vb_frames = 0;
	int noout = 0, keep = 0, c;
	struct layout l;

	while ((c = getopt(argc, argv, "W:H:f:s:q:t:i:o:n:L:Nl:kd:V:")) != -1) {
		switch (c) {
		case 'W': w = atoi(optarg); break;
		case 'H': h = atoi(optarg); break;
		case 'f': fmt = optarg; break;
		case 's': sub = atoi(optarg); break;
		case 'q': q = atoi(optarg); break;
		case 't': tbl = atoi(optarg); break;
		case 'i': in = optarg; break;
		case 'o': out = optarg; break;
		case 'n': maxn = atoi(optarg); break;
		case 'L': loops = atoi(optarg); break;
		case 'N': noout = 1; break;
		case 'l': csv = optarg; break;
		case 'k': keep = 1; break;
		case 'd': dev = optarg; break;
		case 'V':
			if (sscanf(optarg, "%u:%u", &vb_bytes, &vb_frames) != 2)
				usage();
			break;
		default: usage();
		}
	}
	if (!w || !h || !in || (!out && !noout) || (sub != 420 && sub != 422))
		usage();
	if (w % 2 || h % 2 || make_layout(&l, fmt, w, h)) {
		fprintf(stderr, "hjpeg: bad format %s or odd size %ux%u\n", fmt, w, h);
		return 1;
	}
	int ifd = strcmp(in, "-") ? open(in, O_RDONLY) : 0;
	if (ifd < 0)
		die(in);
	int per_file = out && strchr(out, '%');
	int ofd = -1;
	if (!noout && !per_file) {
		ofd = strcmp(out, "-") ? open(out, O_WRONLY | O_CREAT | O_TRUNC, 0644) : 1;
		if (ofd < 0)
			die(out);
	}
	FILE *log = csv ? fopen(csv, "w") : NULL;
	if (csv && !log)
		die(csv);
	if (log)
		fprintf(log, "frame,bytes,header,ioctl_us,place_us,ok\n");

	int fd = open(dev, O_RDWR);
	if (fd < 0)
		die(dev);
	uint32_t bi[BI_WORDS];
	if (ioctl(fd, JPEGENC_IOC_GET_BUFFINFO, bi))
		die("GET_BUFFINFO");
	/* input + header (uncached), and the scan buffer (read only, cached
	 * unless the module has bs_cached=0) */
	uint8_t *map = mmap(NULL, bi[BI_BS_OFF], PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	const uint8_t *bmap = mmap(NULL, bi[BI_BS_SIZE], PROT_READ, MAP_SHARED, fd, bi[BI_BS_OFF]);
	if (map == MAP_FAILED || bmap == MAP_FAILED)
		die("mmap");
	uint32_t init[CMD_WORDS] = { 0 };
	if (ioctl(fd, JPEGENC_IOC_CONFIG_INIT, init))
		die("CONFIG_INIT");
	uint8_t *frame = malloc(l.frame);
	if (!frame)
		die("malloc");

	unsigned n = 0, fails = 0, pass = 0;
	uint64_t bytes = 0;
	double t_ioctl = 0, t_max = 0, t_min = 1e9, t0 = now();
	struct rusage ru0, ru1;
	getrusage(RUSAGE_SELF, &ru0);
	for (;;) {
		if (maxn && n >= maxn)
			break;
		if (read_full(ifd, frame, l.frame) != l.frame) {
			if (ifd == 0 || ++pass >= loops)
				break;
			lseek(ifd, 0, SEEK_SET);
			continue;
		}
		if (vb_frames && n < vb_frames)
			set_vb_limit(vb_bytes);
		else if (vb_frames && n == vb_frames)
			set_vb_limit(0);
		double a = now();
		place(&l, frame, map + bi[BI_IN_OFF]);
		double b = now();
		uint32_t cmd[CMD_WORDS] = { 0 };
		cmd[CMD_TYPE] = JPEGENC_LOCAL_BUFF;
		cmd[CMD_IN_FMT] = l.hw_fmt;
		cmd[CMD_OUT_FMT] = sub == 422 ? JPEGENC_FMT_YUV422_SINGLE : JPEGENC_FMT_NV12;
		cmd[CMD_W] = w;
		cmd[CMD_H] = h;
		cmd[CMD_FRAMESIZE] = l.frame;
		cmd[CMD_QUALITY] = q;
		cmd[CMD_QTABLE] = tbl;
		int r = ioctl(fd, JPEGENC_IOC_NEW_CMD, cmd);
		double e = now();
		uint32_t os[2] = { 0, 0 };
		if (!r && ioctl(fd, JPEGENC_IOC_GET_OUTPUT_SIZE, os))
			die("GET_OUTPUT_SIZE");
		if (log)
			fprintf(log, "%u,%u,%u,%.0f,%.0f,%d\n", n, os[0] + os[1], os[0],
				(e - b) * 1e6, (b - a) * 1e6, r ? -errno : 1);
		if (r) {
			int err = errno;

			fprintf(stderr, "hjpeg: frame %u: NEW_CMD: %s\n", n, strerror(err));
			fails++;
			if (!keep || err != ETIMEDOUT)
				break;
			n++;
			continue;
		}
		t_ioctl += e - b;
		if (e - b > t_max)
			t_max = e - b;
		if (e - b < t_min)
			t_min = e - b;
		const uint8_t *hd = map + bi[BI_HDR_OFF], *bs = bmap;
		if (os[0] > bi[BI_HDR_SIZE] || os[1] < 2 || os[1] > bi[BI_BS_SIZE]) {
			fprintf(stderr, "hjpeg: frame %u: bad sizes %u %u\n", n, os[0], os[1]);
			return 1;
		}
		if (bs[os[1] - 2] != 0xff || bs[os[1] - 1] != 0xd9)
			fprintf(stderr, "hjpeg: frame %u: no EOI at the end (%02x %02x)\n",
				n, bs[os[1] - 2], bs[os[1] - 1]);
		if (!noout) {
			int f = ofd;

			if (per_file) {
				char name[4096];

				snprintf(name, sizeof(name), out, n);
				f = open(name, O_WRONLY | O_CREAT | O_TRUNC, 0644);
				if (f < 0)
					die(name);
			}
			write_full(f, hd, os[0]);
			write_full(f, bs, os[1]);
			if (per_file)
				close(f);
		}
		bytes += os[0] + os[1];
		n++;
	}
	if (vb_frames)
		set_vb_limit(0);
	double wall = now() - t0;
	getrusage(RUSAGE_SELF, &ru1);
	double cpu = (ru1.ru_utime.tv_sec - ru0.ru_utime.tv_sec) +
		     (ru1.ru_utime.tv_usec - ru0.ru_utime.tv_usec) * 1e-6 +
		     (ru1.ru_stime.tv_sec - ru0.ru_stime.tv_sec) +
		     (ru1.ru_stime.tv_usec - ru0.ru_stime.tv_usec) * 1e-6;
	unsigned ok = n - fails;
	fprintf(stderr, "hjpeg: %u frames (%u failed) %ux%u %s q%u t%u %u: %llu bytes (%.0f/frame), "
		"ioctl %.2f ms avg (%.2f..%.2f), %.1f fps wall, %.1f fps ioctl-only, cpu %.2f s (%.0f%% of one core)\n",
		n, fails, w, h, fmt, q, tbl, sub, (unsigned long long)bytes, ok ? (double)bytes / ok : 0,
		ok ? t_ioctl / ok * 1e3 : 0, ok ? t_min * 1e3 : 0, t_max * 1e3, n / wall,
		t_ioctl > 0 ? ok / t_ioctl : 0, cpu, wall > 0 ? cpu / wall * 100 : 0);
	if (log)
		fclose(log);
	if (ofd > 1)
		close(ofd);
	close(fd);
	return fails ? 2 : (n ? 0 : 1);
}
