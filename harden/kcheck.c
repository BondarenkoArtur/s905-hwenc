// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * kcheck: stick test of amvenc.ko's per-frame envelope checks (HARDEN.md).
 * Bypasses henc's own checks and sends bad requests straight to the module;
 * each must be refused before the hardware starts, and a good frame must
 * still encode afterwards. Needs amvenc.ko loaded (the hardening build or later).
 *   gcc -O2 -Wall -o kcheck kcheck.c && sudo ./kcheck
 */
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

#define M 'E'
#define IOC_NEW_CMD		_IOW(M, 0x02, uint32_t)
#define IOC_GET_STAGE		_IOW(M, 0x03, uint32_t)
#define IOC_GET_OUTPUT_SIZE	_IOW(M, 0x04, uint32_t)
#define IOC_CONFIG_INIT		_IOW(M, 0x05, uint32_t)
#define IOC_GET_BUFFINFO	_IOW(M, 0x08, uint32_t)
#define IOC_GET_PHYS		_IOW(M, 0x0b, uint32_t)

static int fd, pass, fail;
static uint8_t *buf, *cbr;
static uint32_t phys, bufsize, info[50];

/* one IDR request; returns 0 or errno */
static int frame(int type, int fmt, uint32_t src, int qp, int tblqp, int scale)
{
	uint32_t cmd[50] = { 0 };

	memset(cbr, tblqp, 0x800);
	cmd[0] = 3;		/* ENCODER_IDR */
	cmd[2] = type;
	cmd[3] = fmt;
	cmd[4] = src;
	cmd[6] = qp;
	cmd[7] = 3;
	cmd[8] = 2000;
	cmd[13] = 1920;
	cmd[14] = 1088;
	cmd[15] = scale;
	cmd[44] = 16; cmd[45] = 9; cmd[46] = 4; cmd[47] = 8;
	return ioctl(fd, IOC_NEW_CMD, cmd) ? errno : 0;
}

static void expect(const char *what, int got, int want)
{
	int ok = got == want;

	ok ? pass++ : fail++;
	printf("%s %-58s errno %d (%s), want %d\n", ok ? "PASS" : "FAIL", what, got,
	       got ? strerror(got) : "ok", want);
}

int main(void)
{
	uint32_t st = 0, res[4] = { 0 };

	fd = open("/dev/amvenc_avc", O_RDWR);
	if (fd < 0 || ioctl(fd, IOC_GET_BUFFINFO, &bufsize) || ioctl(fd, IOC_GET_PHYS, &phys)) {
		perror("open/buffinfo/phys");
		return 1;
	}
	buf = mmap(NULL, bufsize, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	if (buf == MAP_FAILED) {
		perror("mmap");
		return 1;
	}
	info[1] = 68;
	info[2] = 1920;
	info[3] = 1088;
	if (ioctl(fd, IOC_CONFIG_INIT, info)) {
		perror("CONFIG_INIT");
		return 1;
	}
	cbr = buf + info[9];
	memset(buf + info[1], 16, 1920 * 1088);			/* black NV12 */
	memset(buf + info[1] + 1920 * 1088, 128, 1920 * 544);
	printf("buffer %u bytes at 0x%x, bitstream %u bytes at +0x%x\n", bufsize, phys, info[4], info[3]);

	expect("format I420 (outside the envelope)", frame(0, 4, 0, 30, 30, 0), EINVAL);
	expect("format RGB565", frame(0, 8, 0, 30, 30, 0), EINVAL);
	expect("CANVAS_BUFF input", frame(1, 3, 0x0706, 30, 30, 0), EINVAL);
	expect("scale_enable (no GE2D)", frame(0, 3, 0, 30, 30, 1), EINVAL);
	expect("PHYSICAL_BUFF src 0x1000 (outside the buffer)", frame(2, 3, 0x1000, 30, 30, 0), EINVAL);
	expect("PHYSICAL_BUFF src runs past the buffer end", frame(2, 3, phys + bufsize - 4096, 30, 30, 0), EINVAL);
	expect("PHYSICAL_BUFF src below the buffer", frame(2, 3, phys - 4096, 30, 30, 0), EINVAL);
	expect("CBR table QP 10 (below the 1080p floor 21 at 4 MiB)", frame(0, 3, 0, 30, 10, 0), ERANGE);
	expect("request QP 10, table QP 30", frame(0, 3, 0, 10, 30, 0), ERANGE);
	memset(cbr, 30, 0x800);
	cbr[5 * 128 + 40] = 1;		/* one entry of table 5 */
	{
		uint32_t cmd[50] = { 0 };

		cmd[0] = 3; cmd[3] = 3; cmd[6] = 30; cmd[7] = 3; cmd[8] = 2000;
		cmd[44] = 16; cmd[45] = 9; cmd[46] = 4; cmd[47] = 8;
		expect("one table entry at QP 1", ioctl(fd, IOC_NEW_CMD, cmd) ? errno : 0, ERANGE);
	}
	/* a good frame still encodes, from LOCAL_BUFF and from PHYSICAL_BUFF */
	expect("good frame, LOCAL_BUFF QP 30", frame(0, 3, 0, 30, 30, 0), 0);
	ioctl(fd, IOC_GET_STAGE, &st);
	ioctl(fd, IOC_GET_OUTPUT_SIZE, res);
	expect("  stage 9 (IDR_DONE)", st == 9 ? 0 : (int)st, 0);
	expect("  output size > 0", res[0] > 0 && res[0] <= info[4] ? 0 : -1, 0);
	printf("  good frame %u bytes\n", res[0]);
	expect("good frame, PHYSICAL_BUFF at the input area", frame(2, 3, phys + info[1], 30, 30, 0), 0);
	ioctl(fd, IOC_GET_STAGE, &st);
	expect("  stage 9 (IDR_DONE)", st == 9 ? 0 : (int)st, 0);
	printf("kcheck: %d pass, %d fail\n", pass, fail);
	munmap(buf, bufsize);
	close(fd);
	return fail != 0;
}
