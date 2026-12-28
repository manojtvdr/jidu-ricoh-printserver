#!/bin/sh
# Builds rastertoricohsp210 (with JBG_KEEP_TRAILING_ZEROS=1) inside an isolated
# RAM chroot (NO /dev or /proc bind mounts required).
set -eu

BUILD_DIR="/tmp/ba_sp210"
PRINT_ROOT="/mnt/printserver"
SRC_DIR="${1:?Usage: $0 /path/to/ricoh-sp210-macos}"

rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR/root/src" "$BUILD_DIR/usr/include"

# Expects alpine-minirootfs, cups-dev.apk, and source uploaded under $BUILD_DIR
# Example compile command inside $BUILD_DIR:
chroot "$BUILD_DIR" /sbin/apk add --no-cache gcc musl-dev cups-libs
ln -sf libcups.so.2 "$BUILD_DIR/usr/lib/libcups.so"
ln -sf libcupsimage.so.2 "$BUILD_DIR/usr/lib/libcupsimage.so"

chroot "$BUILD_DIR" /bin/sh -c "
  cd /root/src && \
  gcc -O2 -Wall -DJBG_KEEP_TRAILING_ZEROS=1 -Wno-deprecated-declarations \
    -Ithird_party/jbigkit -I/usr/include \
    -o rastertoricohsp210 \
    native/rastertoricohsp210.c \
    third_party/jbigkit/jbig.c \
    third_party/jbigkit/jbig_ar.c \
    -lcups -lcupsimage
"

cp "$BUILD_DIR/root/src/rastertoricohsp210" "$PRINT_ROOT/usr/lib/cups/filter/rastertoricohsp210"
chmod 755 "$PRINT_ROOT/usr/lib/cups/filter/rastertoricohsp210"

sed 's|/Library/Printers/RicohSP210/rastertoricohsp210|rastertoricohsp210|g' \
  "$SRC_DIR/native/ricoh-sp210.ppd" > "$PRINT_ROOT/usr/share/cups/model/ricoh-sp210su-verified.ppd"

rm -rf "$BUILD_DIR"
echo "Installed rastertoricohsp210 and ricoh-sp210su-verified.ppd successfully."
