#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"

# MinGW-w64, Windows 10/11, 64-bit
MINGW_CC=${MINGW_CC:-x86_64-w64-mingw32-gcc}
MINGW_AR=${MINGW_AR:-x86_64-w64-mingw32-ar}
MINGW_WINDRES=${MINGW_WINDRES:-x86_64-w64-mingw32-windres}
MINGW_DEFLATE_INC=()
MINGW_DEFLATE_LIB=(-ldeflate)
OUT=winfi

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
			"$MINGW_CC" -O2 -I. -c lib/crc32.c -o crc32.o
			"$MINGW_CC" -O2 -I. -c lib/deflate_compress.c -o deflate_compress.o
			"$MINGW_CC" -O2 -I. -c lib/deflate_decompress.c -o deflate_decompress.o
			"$MINGW_CC" -O2 -I. -c lib/zlib_compress.c -o zlib_compress.o
			"$MINGW_CC" -O2 -I. -c lib/zlib_decompress.c -o zlib_decompress.o
			"$MINGW_CC" -O2 -I. -c lib/x86/cpu_features.c -o x86_cpu_features.o
			"$MINGW_CC" -O2 -I. -c lib/arm/cpu_features.c -o arm_cpu_features.o
			"$MINGW_AR" rcs libdeflate.a utils.o adler32.o crc32.o deflate_compress.o deflate_decompress.o zlib_compress.o zlib_decompress.o x86_cpu_features.o arm_cpu_features.o
			mkdir -p "$OLDPWD/$DEFLATE_DIR"
			cp -f libdeflate.a libdeflate.h "$OLDPWD/$DEFLATE_DIR/"
		)
	fi
	MINGW_DEFLATE_INC=(-I"$DEFLATE_DIR")
	MINGW_DEFLATE_LIB=("$DEFLATE_DIR/libdeflate.a")
fi

mkdir -p "$OUT" build

python3 ./fallbackimager/utils/embed-proof.py build/proof_mkewf_win.c c/mkewf_win.c LICENSE
python3 ./fallbackimager/utils/embed-proof.py build/proof_chckewf_win.c c/chckewf_win.c LICENSE

# Static PE so the folder has no MinGW DLLs. -mwindows = GUI, double-click, no console.
echo "$MINGW_CC" -O2 -pthread -static -I c "${MINGW_DEFLATE_INC[@]}" -o "$OUT/mkewf_win.exe" c/mkewf_win.c build/proof_mkewf_win.c "${MINGW_DEFLATE_LIB[@]}"
"$MINGW_CC" -O2 -pthread -static -I c "${MINGW_DEFLATE_INC[@]}" -o "$OUT/mkewf_win.exe" c/mkewf_win.c build/proof_mkewf_win.c "${MINGW_DEFLATE_LIB[@]}"
echo "$MINGW_CC" -O2 -pthread -static -I c "${MINGW_DEFLATE_INC[@]}" -o "$OUT/chckewf_win.exe" c/chckewf_win.c build/proof_chckewf_win.c "${MINGW_DEFLATE_LIB[@]}"
"$MINGW_CC" -O2 -pthread -static -I c "${MINGW_DEFLATE_INC[@]}" -o "$OUT/chckewf_win.exe" c/chckewf_win.c build/proof_chckewf_win.c "${MINGW_DEFLATE_LIB[@]}"
rm -f "$OUT/mkewf.exe" "$OUT/chckewf.exe"

# c/winfi.rc embeds c/winfi.manifest (UAC requireAdministrator) and the app icon
echo "$MINGW_WINDRES" -O coff --target=pe-x86-64 -o ../build/winfi_res.o winfi.rc
( cd c && "$MINGW_WINDRES" -O coff --target=pe-x86-64 -o ../build/winfi_res.o winfi.rc )
echo "$MINGW_CC" -O2 -mwindows -static -o "$OUT/winfi.exe" c/winfi.c build/winfi_res.o -lcomctl32 -lcomdlg32 -lgdi32 -lshell32 -lole32
"$MINGW_CC" -O2 -mwindows -static -o "$OUT/winfi.exe" c/winfi.c build/winfi_res.o -lcomctl32 -lcomdlg32 -lgdi32 -lshell32 -lole32

rm -f "$OUT/FallbackImager.ico" "$OUT/fallbackimager.ico"
cp -f LICENSE "$OUT/LICENSE"
cp -f DISCLAIMER "$OUT/DISCLAIMER"
cp -f README.md "$OUT/README.md"
cp -f c/mkewf_win.c "$OUT/mkewf_win.c"
cp -f c/chckewf_win.c "$OUT/chckewf_win.c"
# keep last-run settings if the portable folder already has a config
if [ ! -f "$OUT/config.toml" ]; then
	cp -f c/winfi.config.toml "$OUT/config.toml"
fi

echo "ready: $OUT/"
ls -l "$OUT"

VERSION=$(sed -n 's/^const char \*VERSION = "\([^"]*\)".*/\1/p' c/winfi.c | head -n 1)
if [ -z "$VERSION" ]; then
	echo "cannot read VERSION from c/winfi.c" >&2
	exit 1
fi
ZIP="WinFI_v${VERSION}.zip"
rm -f winfi.zip "winfi_v${VERSION}.zip" "$ZIP"

# Flat WinFI/ folder: GUI + tools + sources. Unpack and run winfi.exe.
python3 - "$OUT" "$ZIP" <<'PY'
import sys
import zipfile
from pathlib import Path

out = Path(sys.argv[1])
zip_path = Path(sys.argv[2])
members = [
	"mkewf_win.exe",
	"chckewf_win.exe",
	"winfi.exe",
	"mkewf_win.c",
	"chckewf_win.c",
	"README.md",
	"LICENSE",
	"DISCLAIMER",
]
with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
	for name in members:
		zf.write(out / name, f"WinFI/{name}")
	print("ready:", zip_path)
	for info in zf.infolist():
		print(f"  {info.file_size:9d} -> {info.compress_size:9d}  {info.filename}")
PY
