#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"

# MinGW-w64, Windows 10/11, 64-bit
MINGW_CC=${MINGW_CC:-x86_64-w64-mingw32-gcc}
MINGW_AR=${MINGW_AR:-x86_64-w64-mingw32-ar}
MINGW_WINDRES=${MINGW_WINDRES:-x86_64-w64-mingw32-windres}
MINGW_DEFLATE_INC=()
MINGW_DEFLATE_LIB=(-ldeflate)
OUT=winfbi

if ! echo 'int main(void){return 0;}' | "$MINGW_CC" -x c - -ldeflate -o /tmp/mkewf-deflate-probe.exe >/dev/null 2>&1; then
	DEFLATE_DIR=build/libdeflate-mingw
	if [ ! -f "$DEFLATE_DIR/libdeflate.a" ] || [ ! -f "$DEFLATE_DIR/libdeflate.h" ]; then
		echo "building static mingw libdeflate into $DEFLATE_DIR"
		srcdir=$(mktemp -d)
		trap 'rm -rf "$srcdir"' EXIT
		curl -fsSL https://github.com/ebiggers/libdeflate/archive/refs/tags/v1.22.tar.gz | tar -xz -C "$srcdir"
		(
			cd "$srcdir"/libdeflate-1.22
			"$MINGW_CC" -O2 -I. -c lib/utils.c -o utils.o
			"$MINGW_CC" -O2 -I. -c lib/adler32.c -o adler32.o
			"$MINGW_CC" -O2 -I. -c lib/deflate_compress.c -o deflate_compress.o
			"$MINGW_CC" -O2 -I. -c lib/deflate_decompress.c -o deflate_decompress.o
			"$MINGW_CC" -O2 -I. -c lib/zlib_compress.c -o zlib_compress.o
			"$MINGW_CC" -O2 -I. -c lib/zlib_decompress.c -o zlib_decompress.o
			"$MINGW_CC" -O2 -I. -c lib/x86/cpu_features.c -o x86_cpu_features.o
			"$MINGW_CC" -O2 -I. -c lib/arm/cpu_features.c -o arm_cpu_features.o
			"$MINGW_AR" rcs libdeflate.a utils.o adler32.o deflate_compress.o deflate_decompress.o zlib_compress.o zlib_decompress.o x86_cpu_features.o arm_cpu_features.o
			mkdir -p "$OLDPWD/$DEFLATE_DIR"
			cp -f libdeflate.a libdeflate.h "$OLDPWD/$DEFLATE_DIR/"
		)
	fi
	MINGW_DEFLATE_INC=(-I"$DEFLATE_DIR")
	MINGW_DEFLATE_LIB=("$DEFLATE_DIR/libdeflate.a")
fi

mkdir -p "$OUT" build

# Static PE so the folder has no MinGW DLLs. -mwindows = GUI, double-click, no console.
echo "$MINGW_CC" -O2 -pthread -static "${MINGW_DEFLATE_INC[@]}" -o "$OUT/mkewf.exe" c/mkewf_win.c "${MINGW_DEFLATE_LIB[@]}"
"$MINGW_CC" -O2 -pthread -static "${MINGW_DEFLATE_INC[@]}" -o "$OUT/mkewf.exe" c/mkewf_win.c "${MINGW_DEFLATE_LIB[@]}"
echo "$MINGW_CC" -O2 -pthread -static "${MINGW_DEFLATE_INC[@]}" -o "$OUT/chckewf.exe" c/chckewf_win.c "${MINGW_DEFLATE_LIB[@]}"
"$MINGW_CC" -O2 -pthread -static "${MINGW_DEFLATE_INC[@]}" -o "$OUT/chckewf.exe" c/chckewf_win.c "${MINGW_DEFLATE_LIB[@]}"

# c/winfbi.rc embeds c/winfbi.manifest (UAC requireAdministrator) and the app icon
echo "$MINGW_WINDRES" -O coff --target=pe-x86-64 -o ../build/winfbi_res.o winfbi.rc
( cd c && "$MINGW_WINDRES" -O coff --target=pe-x86-64 -o ../build/winfbi_res.o winfbi.rc )
echo "$MINGW_CC" -O2 -mwindows -static -o "$OUT/winfbi.exe" c/winfbi.c build/winfbi_res.o -lcomctl32 -lcomdlg32 -lgdi32 -lshell32 -lole32
"$MINGW_CC" -O2 -mwindows -static -o "$OUT/winfbi.exe" c/winfbi.c build/winfbi_res.o -lcomctl32 -lcomdlg32 -lgdi32 -lshell32 -lole32

rm -f "$OUT/FallbackImager.ico" "$OUT/fallbackimager.ico"
cp -f LICENSE "$OUT/LICENSE"
# keep last-run settings if the portable folder already has a config
if [ ! -f "$OUT/config.toml" ]; then
	cp -f c/winfbi.config.toml "$OUT/config.toml"
fi

echo "ready: $OUT/"
ls -l "$OUT"
