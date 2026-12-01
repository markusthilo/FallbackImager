#!/bin/bash
# Install FallbackImager on a Linux host (Arch or Debian).
# Wrappers and mkewf/chckewf in $PREFIX/bin, blckd/blockdevsro in $PREFIX/sbin,
# man pages in $PREFIX/share/man, Python in $PREFIX/lib/fallbackimager,
# templates in /etc/fallbackimager.
# Does not install winfi or Windows .exe files.
set -euo pipefail

cd "$(dirname "$0")"

PREFIX="${PREFIX:-/usr}"
DESTDIR="${DESTDIR:-}"
SYSCONFDIR="${SYSCONFDIR:-/etc}"
ROOT="${DESTDIR}${PREFIX}"
ETC="${DESTDIR}${SYSCONFDIR}/fallbackimager"
LIB="$ROOT/lib/fallbackimager"
SHARE="$ROOT/share/fallbackimager"
MAN1="$ROOT/share/man/man1"
MAN8="$ROOT/share/man/man8"
BIN="$ROOT/bin"
SBIN="$ROOT/sbin"

if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 13) else 1)'; then
	echo "Python 3.13 or newer is required." >&2
	exit 1
fi

for name in mkewf chckewf blckd blockdevsro; do
	if [ ! -x "./$name" ]; then
		echo "Missing ./$name — run ./make-bin.sh first" >&2
		exit 1
	fi
done

install -d "$BIN" "$SBIN" "$LIB/utils" "$SHARE" "$ETC" "$MAN1" "$MAN8"

for py in \
	__main__.py \
	__version__.py \
	fallbackup.py \
	config.toml
do
	install -m 644 "fallbackimager/$py" "$LIB/$py"
done
install -m 644 make-fbimage.py "$LIB/make-fbimage.py"
install -m 644 make-fbimage.config.toml "$LIB/make-fbimage.config.toml"
for py in fallbackimager/utils/*.py; do
	install -m 644 "$py" "$LIB/utils/$(basename "$py")"
done

install -m 755 mkewf chckewf "$BIN/"
install -m 755 blckd blockdevsro "$SBIN/"

for page in man/man1/*.1; do
	install -m 644 "$page" "$MAN1/$(basename "$page")"
done
for page in man/man8/*.8; do
	install -m 644 "$page" "$MAN8/$(basename "$page")"
done
gzip -9nf "$MAN1"/*.1 "$MAN8"/*.8

install -m 644 LICENSE "$SHARE/LICENSE"
install -m 644 DISCLAIMER "$SHARE/DISCLAIMER"
install -m 644 requirements.txt "$SHARE/requirements.txt"
for src in mkewf.c chckewf.c blckd.c blockdevsro.c; do
	install -m 644 "c/$src" "$SHARE/$src"
done

install -m 644 fallbackimager/config.toml "$ETC/config.toml"
install -m 644 make-fbimage.config.toml "$ETC/make-fbimage.config.toml"

cat > "$BIN/fallbackimager" <<EOF
#!/bin/sh
exec python3 ${PREFIX}/lib/fallbackimager "\$@"
EOF
cat > "$BIN/make-fbimage" <<EOF
#!/bin/sh
exec python3 ${PREFIX}/lib/fallbackimager/make-fbimage.py "\$@"
EOF
chmod 755 "$BIN/fallbackimager" "$BIN/make-fbimage"

echo "Installed FallbackImager to ${PREFIX}"
echo "  commands: fallbackimager make-fbimage mkewf chckewf"
echo "  sbin:     blckd blockdevsro"
echo "  man:      man fallbackimager   (also make-fbimage, mkewf, chckewf, blckd, blockdevsro)"
echo "  config:   ${SYSCONFDIR}/fallbackimager"
echo "winfi and Windows executables were not installed."
