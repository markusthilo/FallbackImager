#!/bin/bash
# Build a .deb for Debian (dpkg -i). Linux tools only; no winfi or .exe.
#
#   ./make-bin.sh --deb
#   ./packaging/debian/make-deb.sh
#
# Python runtime is requirements.txt (stdlib only) plus python3 (>= 3.13).
# Needs dpkg-deb, gcc, curl (libdeflate source is fetched once and linked
# statically). Works on Python 3.13 (Debian stable) and 3.14.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
OUTDIR="${OUTDIR:-$ROOT/dist}"
SKIP_BUILD=0

usage() {
	cat <<EOF
Build a Debian package for FallbackImager (dpkg -i).

  $0
  $0 --skip-build   reuse existing mkewf/chckewf/blckd binaries

Environment:
  OUTDIR   default: $ROOT/dist
EOF
}

for arg in "$@"; do
	case "$arg" in
	-h|--help)
		usage
		exit 0
		;;
	--skip-build)
		SKIP_BUILD=1
		;;
	*)
		echo "Unknown argument: $arg" >&2
		usage >&2
		exit 1
		;;
	esac
done

if ! command -v dpkg-deb >/dev/null; then
	echo "dpkg-deb not found (install dpkg)" >&2
	exit 1
fi
if [ ! -f "$ROOT/requirements.txt" ]; then
	echo "Missing $ROOT/requirements.txt" >&2
	exit 1
fi
# Pip lines would need matching Depends. This project is stdlib-only.
if grep -E '^[[:space:]]*[^#[:space:]]' "$ROOT/requirements.txt" >/dev/null; then
	echo "requirements.txt lists pip packages. Add matching Debian Depends" >&2
	echo "in packaging/debian/make-deb.sh, or keep the file comments-only." >&2
	exit 1
fi
if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 13) else 1)'; then
	echo "Python 3.13 or newer is required to build the package." >&2
	exit 1
fi

cd "$ROOT"

if [ "$SKIP_BUILD" -eq 0 ]; then
	./make-bin.sh
fi
for name in mkewf chckewf blckd blockdevsro; do
	if [ ! -x "./$name" ]; then
		echo "Missing ./$name — run ./make-bin.sh first" >&2
		exit 1
	fi
done

upstream=$(sed -n 's/^__version__ = "\([^"]*\)".*/\1/p' fallbackimager/__version__.py | head -n1)
if [ -z "$upstream" ]; then
	echo "Could not read fallbackimager/__version__.py" >&2
	exit 1
fi
if [[ "$upstream" == *_* ]]; then
	rest=${upstream#*_}
	rest=${rest//-/.}
	DEBVER="${upstream%%_*}+${rest}-1"
else
	DEBVER="${upstream}-1"
fi
ARCH=$(dpkg --print-architecture 2>/dev/null || echo amd64)
PKGNAME=fallbackimager
DEBFILE="$OUTDIR/${PKGNAME}_${DEBVER}_${ARCH}.deb"

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
DEST="$STAGE/root"
mkdir -p "$DEST"

DESTDIR="$DEST" PREFIX=/usr ./install-linux.sh >/dev/null

if command -v strip >/dev/null; then
	strip --strip-unneeded \
		"$DEST/usr/bin/mkewf" \
		"$DEST/usr/bin/chckewf" \
		"$DEST/usr/sbin/blckd" \
		"$DEST/usr/sbin/blockdevsro" \
		2>/dev/null || true
fi

doc="$DEST/usr/share/doc/$PKGNAME"
mkdir -p "$doc"
install -m 644 LICENSE "$doc/copyright"
install -m 644 DISCLAIMER "$doc/DISCLAIMER"
install -m 644 "$ROOT/requirements.txt" "$doc/requirements.txt"
cat > "$doc/changelog.Debian" <<EOF
$PKGNAME ($DEBVER) stable; urgency=low

  * Local package built with packaging/debian/make-deb.sh.

 -- Markus Thilo <markus.thilo@proton.me>  $(date -u -R)
EOF
gzip -9n "$doc/changelog.Debian"

SIZE=$(du -sk "$DEST" | awk '{print $1}')

mkdir -p "$DEST/DEBIAN"
cat > "$DEST/DEBIAN/control" <<EOF
Package: $PKGNAME
Version: $DEBVER
Section: utils
Priority: optional
Architecture: $ARCH
Maintainer: Markus Thilo <markus.thilo@proton.me>
Homepage: https://codeberg.org/markusthilo/FallbackImager
Installed-Size: $SIZE
Depends: python3 (>= 3.13)
Recommends: python3-curses
Suggests: debootstrap, debian-archive-keyring, parted, dosfstools, e2fsprogs, ntfs-3g, exfatprogs
Description: Forensic acquire and verify for EnCase 6 EWF/E01
 FallbackImager writes and checks EnCase 6 E01 images with mkewf and
 chckewf (libdeflate zlib, not libewf; libdeflate is linked statically).
 This package installs the Linux TUI/CLI (fallbackimager),
 make-fbimage, mkewf, chckewf, blckd and blockdevsro, with man pages.
 Python 3.13 or newer (Debian stable 3.13; also 3.14). No pip packages
 (see /usr/share/doc/fallbackimager/requirements.txt). winfi and
 Windows executables are not included.
EOF
chmod 644 "$DEST/DEBIAN/control"

cat > "$DEST/DEBIAN/conffiles" <<EOF
/etc/fallbackimager/config.toml
/etc/fallbackimager/make-fbimage.config.toml
EOF
chmod 644 "$DEST/DEBIAN/conffiles"

mkdir -p "$OUTDIR"
dpkg-deb --root-owner-group --build "$DEST" "$DEBFILE"
echo "Built $DEBFILE"
echo "Install with: sudo dpkg -i $DEBFILE"
