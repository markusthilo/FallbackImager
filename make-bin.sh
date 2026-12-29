#!/bin/bash
# Build Linux tools for this host: the machine where gcc and fallbackimager run.
# mkewf, chckewf, blckd, blockdevsro. Honors CFLAGS/LDFLAGS.
# Boot-image tools are compiled separately by make-fbimage.py.
#   ./make-bin.sh
#   ./make-bin.sh --deb    also build dist/*.deb (needs dpkg-deb)
set -euo pipefail

cd "$(dirname "$0")"

BUILD_DEB=0
usage() {
	cat <<EOF
Build FallbackImager Linux binaries for this host (mkewf, chckewf, blckd, blockdevsro).

  $0
  $0 --deb     then build a Debian package into dist/ (needs dpkg-deb)

Windows zip: ./make-exe.sh
Arch AUR:    ./packaging/arch/push-aur.sh --dry-run
Debian only: ./packaging/debian/make-deb.sh
EOF
}

for arg in "$@"; do
	case "$arg" in
	-h|--help)
		usage
		exit 0
		;;
	--deb|--package)
		BUILD_DEB=1
		;;
	*)
		echo "Unknown argument: $arg" >&2
		usage >&2
		exit 1
		;;
	esac
done

DEFLATE_VER=1.22
DEFLATE_DIR=build/libdeflate

if [ -n "${CFLAGS:-}" ]; then
	# word-split flags from the environment (makepkg)
	# shellcheck disable=SC2206
	cflags=($CFLAGS)
else
	cflags=(-O2)
fi
ldflags=()
if [ -n "${LDFLAGS:-}" ]; then
	# shellcheck disable=SC2206
	ldflags=($LDFLAGS)
fi

# Fetch libdeflate once and archive it, same as make-exe.sh for MinGW.
# -fPIC so the .a can link into a PIE (gcc default on Linux).
ensure_static_libdeflate() {
	if [ -f "$DEFLATE_DIR/libdeflate.a" ] && [ -f "$DEFLATE_DIR/libdeflate.h" ]; then
		return 0
	fi
	echo "building static libdeflate $DEFLATE_VER into $DEFLATE_DIR"
	mkdir -p "$DEFLATE_DIR"
	srcdir=$(mktemp -d)
	(
		trap 'rm -rf "$srcdir"' EXIT
		url="https://github.com/ebiggers/libdeflate/archive/refs/tags/v${DEFLATE_VER}.tar.gz"
		if command -v curl >/dev/null 2>&1; then
			curl -fsSL "$url" | tar -xz -C "$srcdir"
		elif command -v wget >/dev/null 2>&1; then
			wget -qO- "$url" | tar -xz -C "$srcdir"
		else
			echo "need curl or wget to fetch libdeflate $DEFLATE_VER" >&2
			exit 1
		fi
		cd "$srcdir/libdeflate-${DEFLATE_VER}"
		gcc -O2 -fPIC -I. -c lib/utils.c -o utils.o
		gcc -O2 -fPIC -I. -c lib/adler32.c -o adler32.o
		gcc -O2 -fPIC -I. -c lib/crc32.c -o crc32.o
		gcc -O2 -fPIC -I. -c lib/deflate_compress.c -o deflate_compress.o
		gcc -O2 -fPIC -I. -c lib/deflate_decompress.c -o deflate_decompress.o
		gcc -O2 -fPIC -I. -c lib/zlib_compress.c -o zlib_compress.o
		gcc -O2 -fPIC -I. -c lib/zlib_decompress.c -o zlib_decompress.o
		gcc -O2 -fPIC -I. -c lib/x86/cpu_features.c -o x86_cpu_features.o
		gcc -O2 -fPIC -I. -c lib/arm/cpu_features.c -o arm_cpu_features.o
		ar rcs libdeflate.a utils.o adler32.o crc32.o deflate_compress.o \
			deflate_decompress.o zlib_compress.o zlib_decompress.o \
			x86_cpu_features.o arm_cpu_features.o
		cp -f libdeflate.a libdeflate.h "$OLDPWD/$DEFLATE_DIR/"
	)
}

for src in c/*.c; do
	case "$src" in
	*_win.c|*/winfi.c) continue ;;
	esac
	name=$(basename "$src" .c)
	flags=("${cflags[@]}" -I c)
	libs=()
	if grep -q 'libdeflate.h' "$src"; then
		ensure_static_libdeflate
		flags+=(-I "$DEFLATE_DIR")
		libs+=("$DEFLATE_DIR/libdeflate.a")
	fi
	if grep -qE 'pthread\.h|#include <pthread\.h>' "$src" || grep -q 'pthread_' "$src"; then
		flags+=(-pthread)
	fi
	case "$name" in
	mkewf|chckewf)
		mkdir -p build
		python3 ./fallbackimager/utils/embed-proof.py "build/proof_${name}.c" "$src" LICENSE
		echo gcc "${flags[@]}" -o "./$name" "$src" "build/proof_${name}.c" "${libs[@]}" "${ldflags[@]}"
		gcc "${flags[@]}" -o "./$name" "$src" "build/proof_${name}.c" "${libs[@]}" "${ldflags[@]}"
		;;
	*)
		echo gcc "${flags[@]}" -o "./$name" "$src" "${libs[@]}" "${ldflags[@]}"
		gcc "${flags[@]}" -o "./$name" "$src" "${libs[@]}" "${ldflags[@]}"
		;;
	esac
done

if [ "$BUILD_DEB" -eq 1 ]; then
	./packaging/debian/make-deb.sh --skip-build
fi
