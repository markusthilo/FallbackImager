#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"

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

for src in c/*.c; do
	case "$src" in
	*_win.c|*/winfi.c) continue ;;
	esac
	name=$(basename "$src" .c)
	flags=("${cflags[@]}")
	libs=()
	if grep -q 'libdeflate.h' "$src"; then
		libs+=(-ldeflate)
	fi
	if grep -qE 'pthread\.h|#include <pthread\.h>' "$src" || grep -q 'pthread_' "$src"; then
		flags+=(-pthread)
	fi
	case "$name" in
	mkewf|chckewf)
		mkdir -p build
		python3 ./embed-proof.py "build/proof_${name}.c" "$src" LICENSE
		echo gcc "${flags[@]}" -o "./$name" "$src" "build/proof_${name}.c" "${libs[@]}" "${ldflags[@]}"
		gcc "${flags[@]}" -o "./$name" "$src" "build/proof_${name}.c" "${libs[@]}" "${ldflags[@]}"
		cp -f "$src" "./${name}.c"
		;;
	*)
		echo gcc "${flags[@]}" -o "./$name" "$src" "${libs[@]}" "${ldflags[@]}"
		gcc "${flags[@]}" -o "./$name" "$src" "${libs[@]}" "${ldflags[@]}"
		;;
	esac
done
