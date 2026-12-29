/*
 * sp210_scan.c — Lightweight USB flatbed scanner utility for Ricoh SP 210SU (05ca:044f)
 * Streams directly from USB bulk endpoint 0x82 -> white/black level stretch -> libjpeg file.
 *
 * Usage: sp210-scan <output.jpg> [color|gray] [dpi=300] [quality=85]
 */

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <jpeglib.h>
#include <libusb-1.0/libusb.h>

#define VENDOR_ID         0x05CA
#define PRODUCT_ID        0x044F
#define SCANNER_INTERFACE 1
#define EP_OUT            0x02
#define EP_IN             0x82

#define CMD_STATUS       0x01
#define CMD_SET_PARAMS   0x03
#define CMD_START        0x04
#define CMD_STOP         0x05
#define CMD_GAMMA        0x09
#define CMD_CANCEL       0x0C
#define CMD_DRIVER_CLOSE 0x0D
#define CMD_FINISH       0x1E
#define CMD_UNLOCK       0x24
#define CMD_WAKE         0x32

#define GLASS_WIDTH_300  2546
#define GLASS_HEIGHT_300 3508
#define EDGE_SKIP_300    10

/* Levels verified on real Ricoh SP 210SU hardware */
#define BLACK_LEVEL 30
#define WHITE_GREY  190
#define WHITE_R     193
#define WHITE_G     184
#define WHITE_B     205

static void put_le16(uint8_t *buf, uint16_t v)
{
    buf[0] = (uint8_t)(v & 0xFF);
    buf[1] = (uint8_t)((v >> 8) & 0xFF);
}

static void put_le32(uint8_t *buf, uint32_t v)
{
    buf[0] = (uint8_t)(v & 0xFF);
    buf[1] = (uint8_t)((v >> 8) & 0xFF);
    buf[2] = (uint8_t)((v >> 16) & 0xFF);
    buf[3] = (uint8_t)((v >> 24) & 0xFF);
}

static int usb_write_all(libusb_device_handle *h, const uint8_t *data, int len, unsigned int timeout_ms)
{
    int transferred = 0;
    int rc = libusb_bulk_transfer(h, EP_OUT, (unsigned char *)data, len, &transferred, timeout_ms);
    if (rc != 0 || transferred != len) {
        return rc != 0 ? rc : -1;
    }
    return 0;
}

static int send_cmd(libusb_device_handle *h, uint32_t cmd)
{
    uint8_t buf[4];
    put_le32(buf, cmd);
    return usb_write_all(h, buf, 4, 5000);
}

static int send_cmd_extra(libusb_device_handle *h, uint32_t cmd, const uint8_t *extra, int extra_len)
{
    uint8_t buf[16];
    if (extra_len + 4 > (int)sizeof(buf)) return -1;
    put_le32(buf, cmd);
    memcpy(buf + 4, extra, (size_t)extra_len);
    return usb_write_all(h, buf, 4 + extra_len, 5000);
}

static uint8_t stretch(uint8_t raw, int white)
{
    if (raw <= BLACK_LEVEL) return 0;
    if (raw >= white) return 255;
    return (uint8_t)(((int)(raw - BLACK_LEVEL) * 255) / (white - BLACK_LEVEL));
}

int main(int argc, char **argv)
{
    if (argc < 2) {
        fprintf(stderr, "Usage: %s <output.jpg> [color|gray] [dpi=300] [quality=85]\n", argv[0]);
        return 2;
    }
    const char *out_path = argv[1];
    int colour = 1;
    if (argc >= 3 && (strcmp(argv[2], "gray") == 0 || strcmp(argv[2], "grey") == 0)) {
        colour = 0;
    }
    int dpi = (argc >= 4) ? atoi(argv[3]) : 300;
    if (dpi != 300 && dpi != 600) dpi = 300;
    int quality = (argc >= 5) ? atoi(argv[4]) : 85;
    if (quality < 40 || quality > 98) quality = 85;

    int k = dpi / 300;
    uint32_t width = (uint32_t)((GLASS_WIDTH_300 - EDGE_SKIP_300) * k) & ~7u;
    uint32_t height = (uint32_t)((GLASS_HEIGHT_300 - EDGE_SKIP_300) * k);
    uint16_t x_off = (uint16_t)(EDGE_SKIP_300 * k);
    uint16_t y_off = (uint16_t)(EDGE_SKIP_300 * k);
    int channels = colour ? 3 : 1;
    size_t row_bytes = (size_t)width * (size_t)channels;

    libusb_context *ctx = NULL;
    if (libusb_init(&ctx) != 0) {
        fprintf(stderr, "ERROR: libusb_init failed\n");
        return 1;
    }

    libusb_device_handle *h = libusb_open_device_with_vid_pid(ctx, VENDOR_ID, PRODUCT_ID);
    if (!h) {
        fprintf(stderr, "ERROR: Ricoh SP 210SU not found on USB (is it powered on?)\n");
        libusb_exit(ctx);
        return 1;
    }

    if (libusb_kernel_driver_active(h, SCANNER_INTERFACE) == 1) {
        libusb_detach_kernel_driver(h, SCANNER_INTERFACE);
    }
    int rc = libusb_claim_interface(h, SCANNER_INTERFACE);
    if (rc != 0) {
        fprintf(stderr, "ERROR: Cannot claim scanner interface (%s)\n", libusb_error_name(rc));
        libusb_close(h);
        libusb_exit(ctx);
        return 1;
    }

    int exit_code = 1;
    uint8_t *usb_buf = malloc(262144);
    uint8_t *row_buf = malloc(row_bytes);
    uint8_t *gamma_buf = malloc(3 * 1024);
    FILE *fp = NULL;
    int scan_started = 0;

    if (!usb_buf || !row_buf || !gamma_buf) {
        fprintf(stderr, "ERROR: out of memory\n");
        goto cleanup;
    }

    /* 1. Status request */
    if (send_cmd(h, CMD_STATUS) != 0) {
        fprintf(stderr, "ERROR: failed to send status command\n");
        goto cleanup;
    }
    int got = 0;
    rc = libusb_bulk_transfer(h, EP_IN, usb_buf, 512, &got, 5000);
    if (rc != 0 || got <= 0) {
        fprintf(stderr, "ERROR: scanner did not answer status (%s)\n", libusb_error_name(rc));
        goto cleanup;
    }

    /* 2. Wake */
    if (send_cmd(h, CMD_WAKE) != 0) {
        fprintf(stderr, "ERROR: failed to wake scanner\n");
        goto cleanup;
    }

    /* 3. SetParameter (32 bytes LE) */
    uint8_t params[32];
    memset(params, 0, sizeof(params));
    params[0x00] = 1; /* flatbed */
    params[0x01] = 1;
    params[0x02] = colour ? 2 : 1;
    put_le16(params + 0x04, (uint16_t)dpi);
    put_le16(params + 0x08, (uint16_t)dpi);
    put_le32(params + 0x0C, width);
    put_le32(params + 0x10, height);
    put_le16(params + 0x14, x_off);
    put_le16(params + 0x18, y_off);
    params[0x1C] = 8;
    if (send_cmd(h, CMD_SET_PARAMS) != 0 || usb_write_all(h, params, 32, 5000) != 0) {
        fprintf(stderr, "ERROR: failed to set scan parameters\n");
        goto cleanup;
    }

    /* 4. Gamma (linear 3 x 1024 bytes) */
    for (int ch = 0; ch < 3; ch++) {
        for (int i = 0; i < 1024; i++) {
            gamma_buf[ch * 1024 + i] = (uint8_t)(i >> 2);
        }
    }
    uint8_t gextra[2] = {0x00, 0x04};
    if (send_cmd_extra(h, CMD_GAMMA, gextra, 2) != 0 || usb_write_all(h, gamma_buf, 3072, 5000) != 0) {
        fprintf(stderr, "ERROR: failed to send gamma curve\n");
        goto cleanup;
    }

    /* Open JPEG output before starting scan */
    fp = fopen(out_path, "wb");
    if (!fp) {
        fprintf(stderr, "ERROR: cannot open output file %s\n", out_path);
        goto cleanup;
    }

    struct jpeg_compress_struct cinfo;
    struct jpeg_error_mgr jerr;
    cinfo.err = jpeg_std_error(&jerr);
    jpeg_create_compress(&cinfo);
    jpeg_stdio_dest(&cinfo, fp);
    cinfo.image_width = width;
    cinfo.image_height = height;
    cinfo.input_components = channels;
    cinfo.in_color_space = colour ? JCS_RGB : JCS_GRAYSCALE;
    jpeg_set_defaults(&cinfo);
    jpeg_set_quality(&cinfo, quality, TRUE);
    jpeg_start_compress(&cinfo, TRUE);

    /* 5. Wait 500 ms then StartScan */
    usleep(500000);
    if (send_cmd(h, CMD_START) != 0) {
        fprintf(stderr, "ERROR: failed to start scan\n");
        jpeg_destroy_compress(&cinfo);
        goto cleanup;
    }
    scan_started = 1;

    /* 6. Stream scanlines straight into libjpeg */
    size_t row_pos = 0;
    uint32_t rows_done = 0;
    int first_chunk = 1;
    while (rows_done < height) {
        got = 0;
        rc = libusb_bulk_transfer(h, EP_IN, usb_buf, 262144, &got, 30000);
        if (rc != 0 || got <= 0) {
            fprintf(stderr, "ERROR: scan interrupted at row %u/%u (%s)\n", rows_done, height, libusb_error_name(rc));
            send_cmd(h, CMD_CANCEL);
            jpeg_destroy_compress(&cinfo);
            goto cleanup;
        }
        size_t offset = 0;
        if (first_chunk && got >= 8 && usb_buf[0] == 1 && usb_buf[1] == 0 && usb_buf[2] == 0 && usb_buf[3] == 0) {
            /* Skip rare late 8-byte status reply */
            offset = 8;
        }
        first_chunk = 0;

        while (offset < (size_t)got && rows_done < height) {
            size_t need = row_bytes - row_pos;
            size_t avail = (size_t)got - offset;
            size_t take = (avail < need) ? avail : need;
            memcpy(row_buf + row_pos, usb_buf + offset, take);
            row_pos += take;
            offset += take;
            if (row_pos == row_bytes) {
                if (colour) {
                    for (uint32_t x = 0; x < width; x++) {
                        uint8_t *p = row_buf + (size_t)x * 3;
                        p[0] = stretch(p[0], WHITE_R);
                        p[1] = stretch(p[1], WHITE_G);
                        p[2] = stretch(p[2], WHITE_B);
                    }
                } else {
                    for (uint32_t x = 0; x < width; x++) {
                        row_buf[x] = stretch(row_buf[x], WHITE_GREY);
                    }
                }
                JSAMPROW ptr = row_buf;
                jpeg_write_scanlines(&cinfo, &ptr, 1);
                row_pos = 0;
                rows_done++;
            }
        }
    }

    jpeg_finish_compress(&cinfo);
    jpeg_destroy_compress(&cinfo);
    fclose(fp);
    fp = NULL;
    printf("OK width=%u height=%u channels=%d dpi=%d\n", width, height, channels, dpi);
    exit_code = 0;

cleanup:
    if (scan_started) {
        send_cmd(h, CMD_FINISH);
        send_cmd(h, CMD_STOP);
        send_cmd(h, CMD_DRIVER_CLOSE);
        send_cmd(h, CMD_UNLOCK);
    }
    if (fp) fclose(fp);
    if (exit_code != 0) unlink(out_path);
    free(usb_buf);
    free(row_buf);
    free(gamma_buf);
    libusb_release_interface(h, SCANNER_INTERFACE);
    libusb_close(h);
    libusb_exit(ctx);
    return exit_code;
}
