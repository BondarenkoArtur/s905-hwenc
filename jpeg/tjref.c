// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * tjref: the software reference for hjpeg. Same input (NV12 frames), same
 * output shape (JPEGs back to back, or one file per frame), libjpeg-turbo
 * through its TurboJPEG C API, one thread, Annex K tables, 4:2:0, the
 * accurate integer DCT unless -F. The YUV planes go in as they are (no RGB
 * round trip), as with the hardware.
 *
 *   tjref -W 1920 -H 1080 -q 90 -i in.nv12 -o out.mjpeg [-n N] [-L N] [-N] [-F]
 *
 * The TurboJPEG prototypes are declared here, so only the runtime library
 * (libturbojpeg.so.0) is needed: cc -O2 -o tjref tjref.c -l:libturbojpeg.so.0
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>

typedef void *tjhandle;
tjhandle tjInitCompress(void);
int tjCompressFromYUVPlanes(tjhandle h, const unsigned char **planes, int width,
			    const int *strides, int height, int subsamp,
			    unsigned char **buf, unsigned long *size, int qual, int flags);
void tjFree(unsigned char *buf);
int tjDestroy(tjhandle h);
char *tjGetErrorStr2(tjhandle h);
#define TJSAMP_420 2
#define TJFLAG_FASTDCT 2048
#define TJFLAG_ACCURATEDCT 4096

static double now(void)
{
	struct timespec t;

	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec * 1e-9;
}

static size_t read_full(int fd, unsigned char *b, size_t n)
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

static void write_full(int fd, const unsigned char *b, size_t n)
{
	while (n) {
		ssize_t r = write(fd, b, n);

		if (r < 0 && errno == EINTR)
			continue;
		if (r <= 0) {
			perror("write");
			exit(1);
		}
		b += r;
		n -= r;
	}
}

int main(int argc, char **argv)
{
	const char *in = NULL, *out = NULL;
	int w = 0, h = 0, q = 90, maxn = 0, loops = 1, noout = 0, flags = TJFLAG_ACCURATEDCT, c;

	while ((c = getopt(argc, argv, "W:H:q:i:o:n:L:NF")) != -1) {
		switch (c) {
		case 'W': w = atoi(optarg); break;
		case 'H': h = atoi(optarg); break;
		case 'q': q = atoi(optarg); break;
		case 'i': in = optarg; break;
		case 'o': out = optarg; break;
		case 'n': maxn = atoi(optarg); break;
		case 'L': loops = atoi(optarg); break;
		case 'N': noout = 1; break;
		case 'F': flags = TJFLAG_FASTDCT; break;
		default: goto usage;
		}
	}
	if (w <= 0 || h <= 0 || w % 2 || h % 2 || !in || (!out && !noout)) {
usage:
		fprintf(stderr, "usage: tjref -W w -H h [-q Q] -i in.nv12|- -o out|-|pattern%%d [-n N] [-L N] [-N] [-F]\n");
		return 1;
	}
	int ifd = strcmp(in, "-") ? open(in, O_RDONLY) : 0;
	if (ifd < 0) {
		perror(in);
		return 1;
	}
	int per_file = out && strchr(out, '%'), ofd = -1;
	if (!noout && !per_file) {
		ofd = strcmp(out, "-") ? open(out, O_WRONLY | O_CREAT | O_TRUNC, 0644) : 1;
		if (ofd < 0) {
			perror(out);
			return 1;
		}
	}
	size_t ysz = (size_t)w * h, fsz = ysz * 3 / 2;
	unsigned char *frame = malloc(fsz), *u = malloc(ysz / 4), *v = malloc(ysz / 4);
	tjhandle tj = tjInitCompress();
	if (!frame || !u || !v || !tj)
		return 1;
	int strides[3] = { w, w / 2, w / 2 }, n = 0, pass = 0;
	unsigned long long bytes = 0;
	double t_enc = 0, t_split = 0, t0 = now();
	struct rusage r0, r1;
	getrusage(RUSAGE_SELF, &r0);
	for (;;) {
		if (maxn && n >= maxn)
			break;
		if (read_full(ifd, frame, fsz) != fsz) {
			if (ifd == 0 || ++pass >= loops)
				break;
			lseek(ifd, 0, SEEK_SET);
			continue;
		}
		double a = now();
		const unsigned char *uv = frame + ysz;
		for (size_t i = 0; i < ysz / 4; i++) {
			u[i] = uv[2 * i];
			v[i] = uv[2 * i + 1];
		}
		double b = now();
		const unsigned char *planes[3] = { frame, u, v };
		unsigned char *jpg = NULL;
		unsigned long size = 0;
		if (tjCompressFromYUVPlanes(tj, planes, w, strides, h, TJSAMP_420, &jpg, &size, q, flags)) {
			fprintf(stderr, "tjref: %s\n", tjGetErrorStr2(tj));
			return 1;
		}
		double e = now();
		t_split += b - a;
		t_enc += e - b;
		if (!noout) {
			int f = ofd;

			if (per_file) {
				char name[4096];

				snprintf(name, sizeof(name), out, n);
				f = open(name, O_WRONLY | O_CREAT | O_TRUNC, 0644);
				if (f < 0) {
					perror(name);
					return 1;
				}
			}
			write_full(f, jpg, size);
			if (per_file)
				close(f);
		}
		tjFree(jpg);
		bytes += size;
		n++;
	}
	double wall = now() - t0;
	getrusage(RUSAGE_SELF, &r1);
	double cpu = (r1.ru_utime.tv_sec - r0.ru_utime.tv_sec) + (r1.ru_utime.tv_usec - r0.ru_utime.tv_usec) * 1e-6 +
		     (r1.ru_stime.tv_sec - r0.ru_stime.tv_sec) + (r1.ru_stime.tv_usec - r0.ru_stime.tv_usec) * 1e-6;
	fprintf(stderr, "tjref: %d frames %dx%d q%d %s: %llu bytes (%.0f/frame), encode %.2f ms avg "
		"(+%.2f ms NV12 split), %.1f fps wall, %.1f fps encode-only, cpu %.2f s (%.0f%% of one core)\n",
		n, w, h, q, flags == TJFLAG_FASTDCT ? "fastdct" : "islow", bytes, n ? (double)bytes / n : 0,
		n ? t_enc / n * 1e3 : 0, n ? t_split / n * 1e3 : 0, n / wall, t_enc > 0 ? n / t_enc : 0,
		cpu, wall > 0 ? cpu / wall * 100 : 0);
	tjDestroy(tj);
	return n ? 0 : 1;
}
