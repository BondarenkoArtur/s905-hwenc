/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Userspace view of /dev/jpegenc (amvjpeg.ko). The ioctl numbers and the
 * NEW_CMD word layout are the vendor's (Amlogic jpegenc.h, 'J' 0x00-0x04,
 * 0xf0). Differences from the vendor driver:
 *  - NEW_CMD is synchronous: it returns 0 when the picture is done,
 *    -ETIMEDOUT after a timeout (the driver has then reset the HCODEC and
 *    the next NEW_CMD can go ahead), -EIO if that reset failed (close and
 *    reopen), -EINVAL for a bad request.
 *  - only JPEGENC_LOCAL_BUFF input (the frame sits in the mmap()ed input
 *    area); canvas and physical-address input are refused.
 *  - CONFIG_INIT returns -EBUSY if another HCODEC user holds the block.
 */
#ifndef AMVJPEG_H
#define AMVJPEG_H
#include <stdint.h>
#include <sys/ioctl.h>

#define JPEGENC_IOC_MAGIC		'J'
#define JPEGENC_IOC_GET_DEVINFO		_IOW(JPEGENC_IOC_MAGIC, 0xf0, uint32_t)
#define JPEGENC_IOC_GET_BUFFINFO	_IOW(JPEGENC_IOC_MAGIC, 0x00, uint32_t)
#define JPEGENC_IOC_CONFIG_INIT		_IOW(JPEGENC_IOC_MAGIC, 0x01, uint32_t)
#define JPEGENC_IOC_NEW_CMD		_IOW(JPEGENC_IOC_MAGIC, 0x02, uint32_t)
#define JPEGENC_IOC_GET_STAGE		_IOW(JPEGENC_IOC_MAGIC, 0x03, uint32_t)
#define JPEGENC_IOC_GET_OUTPUT_SIZE	_IOW(JPEGENC_IOC_MAGIC, 0x04, uint32_t)

/* NEW_CMD: 30 words, the first 10 used */
enum { CMD_TYPE, CMD_IN_FMT, CMD_OUT_FMT, CMD_W, CMD_H, CMD_FRAMESIZE,
       CMD_SRC, CMD_QUALITY, CMD_QTABLE, CMD_FLUSH, CMD_WORDS = 30 };

#define JPEGENC_LOCAL_BUFF	0

/* input and output formats (vendor enum jpegenc_frame_fmt_e) */
enum {
	JPEGENC_FMT_YUV422_SINGLE = 0,	/* YUYV, 2 bytes/pixel */
	JPEGENC_FMT_YUV444_SINGLE,	/* packed YUV, 3 bytes/pixel */
	JPEGENC_FMT_NV21,
	JPEGENC_FMT_NV12,
	JPEGENC_FMT_YUV420,		/* I420 */
	JPEGENC_FMT_YUV444_PLANE,
	JPEGENC_FMT_RGB888,
	JPEGENC_FMT_RGB888_PLANE,
	JPEGENC_FMT_RGB565,		/* refused */
	JPEGENC_FMT_RGBA8888,
};

/* GET_BUFFINFO: 7 words. mmap() offset 0, length BI_BS_OFF: input and
 * header; offset BI_BS_OFF, length BI_BS_SIZE, PROT_READ: the scan buffer */
enum { BI_SIZE, BI_IN_OFF, BI_IN_SIZE, BI_HDR_OFF, BI_HDR_SIZE, BI_BS_OFF,
       BI_BS_SIZE, BI_WORDS };

/* GET_OUTPUT_SIZE: {header bytes at BI_HDR_OFF, scan bytes at BI_BS_OFF} */

#define JPEGENC_ENCODER_DONE	4	/* GET_STAGE after a good picture */
#endif
