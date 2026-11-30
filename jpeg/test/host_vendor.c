// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Host test: run the vendor JPEG header and LUT code (vendor_jpegenc.inc,
 * the same file the module compiles) in userspace with a fake register
 * file, and dump what it would write.
 *
 *   host_vendor W H QUALITY TABLE HDR_OUT LUT_OUT
 *
 * HDR_OUT: the header bytes (SOI .. SOS) the module puts in the header area.
 * LUT_OUT: text, one "reg value" line per write to the quant/Huffman LUT
 *          and control registers, in order.
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef int8_t s8;
typedef int32_t s32;
typedef unsigned long ulong;
#define __iomem
typedef int atomic_t, wait_queue_head_t, spinlock_t;
struct tasklet_struct { int x; };
struct platform_device;
struct page;
#define CONFIG_CMA 0
#define pr_info printf
#define printk printf

#include "../../kmod/hcodec_regs.h"
#include "../../kmod/dos_regs.h"

static FILE *lut;
static u32 regs[0x10000];
static u32 rd(u32 r) { return regs[r & 0xffff]; }
static void wr(u32 r, u32 v)
{
	regs[r & 0xffff] = v;
	if (lut)
		fprintf(lut, "0x%04x 0x%08x\n", r, v);
}
#define READ_HREG(r)		rd(r)
#define WRITE_HREG(r, v)	wr(r, v)
#define READ_VREG(r)		rd(r)
#define WRITE_VREG(r, v)	wr(r, v)
#define READ_HHI_REG(r)		rd(r)
#define WRITE_HHI_REG(r, v)	wr(r, v)
#define READ_AOREG(r)		rd(r)
#define WRITE_AOREG(r, v)	wr(r, v)
#define WRITE_VREG_BITS(r, v, s, l)	wr(r, v)
#define WRITE_HHI_REG_BITS(r, v, s, l)	wr(r, v)

#define MESON_CPU_MAJOR_ID_M8		0x19
#define MESON_CPU_MAJOR_ID_GXBB		0x1F
#define MESON_CPU_MAJOR_ID_GXL		0x21
#define MESON_CPU_MAJOR_ID_TXL		0x23
#define MESON_CPU_MAJOR_ID_SM1		0x2B
#define MESON_CPU_MAJOR_ID_TM2		0x2C
#define MESON_CPU_MAJOR_ID_SC2		0x32
#define get_cpu_type() MESON_CPU_MAJOR_ID_GXL
#define jpegenc_clk_config(on)		do { } while (0)
#define pwr_ctrl_psci_smc(id, on)	do { } while (0)
#define PDID_DOS_HCODEC 0
#define PWR_ON 1
#define PWR_OFF 0
#define LOG_LINE() do { } while (0)
#define HHI_VDEC_CLK_CNTL	0x1078
#define AO_RTI_PWR_CNTL_REG0	((0x00 << 10) | (0x04 << 2))
#define AO_RTI_GEN_PWR_SLEEP0	((0x00 << 10) | (0x3a << 2))
#define AO_RTI_GEN_PWR_ISO0	((0x00 << 10) | (0x3b << 2))
#define CANVAS_ADDR_NOWRAP 0
#define CANVAS_BLKMODE_LINEAR 0
static int jpeg_canvas_base = 4;
#define ENC_CANVAS_OFFSET jpeg_canvas_base
static void canvas_config(u32 i, u32 a, u32 w, u32 h, u32 wr_, u32 b)
{
	if (lut)
		fprintf(lut, "canvas %u 0x%x %u %u\n", i, a, w, h);
}
static void amports_switch_gate(const char *n, int on) { }
#define spin_lock_irqsave(l, f) ((void)(f))
#define spin_unlock_irqrestore(l, f) ((void)(f))
#define udelay(x) do { } while (0)
#define mdelay(x) do { } while (0)
#define schedule() do { } while (0)
static ulong jiffies;
#define HZ 100
#define time_after(a, b) ((long)((b) - (a)) < 0)
#define LOG_ALL 0
#define LOG_INFO 1
#define LOG_DEBUG 2
#define LOG_ERROR 3
#define jenc_pr(level, x...) do { if ((level) >= LOG_ERROR) fprintf(stderr, x); } while (0)
#define dma_flush(a, b) do { } while (0)
static int lock;

#include "../vendor_jpegenc.h"
static u16 gQuantTable[2][DCTSIZE2];
#include "../vendor_jpegenc.inc"

int main(int argc, char **argv)
{
	static u8 hdr[4096];
	struct jpegenc_wq_s wq;

	if (argc != 7) {
		fprintf(stderr, "usage: host_vendor W H QUALITY TABLE HDR_OUT LUT_OUT\n");
		return 1;
	}
	memset(&wq, 0, sizeof(wq));
	wq.cmd.encoder_width = atoi(argv[1]);
	wq.cmd.encoder_height = atoi(argv[2]);
	wq.cmd.jpeg_quality = jpeg_quality_scaling(atoi(argv[3]));
	wq.cmd.QuantTable_id = atoi(argv[4]);
	wq.cmd.input_fmt = JPEGENC_FMT_NV12;
	wq.cmd.output_fmt = JPEGENC_FMT_NV12;
	wq.cmd.type = JPEGENC_LOCAL_BUFF;
	wq.InputBuffStart = 0x10000000;
	wq.BitstreamStart = 0x20000000;
	wq.BitstreamEnd = 0x20ffffff;
	wq.AssitstreamStartVirtAddr = hdr;
	lut = fopen(argv[6], "w");
	set_jpeg_input_format(&wq, &wq.cmd);
	init_jpeg_encoder(&wq);
	jpegenc_init_output_buffer(&wq);
	fclose(lut);
	FILE *f = fopen(argv[5], "wb");
	fwrite(hdr, 1, wq.headbytes, f);
	fclose(f);
	fprintf(stderr, "header %u bytes\n", wq.headbytes);
	return 0;
}
