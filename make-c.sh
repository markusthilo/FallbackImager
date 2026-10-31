#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"

for src in c/*.c; do
	case "$src" in
	*_win.c|*/winfbi.c) continue ;;
	esac
	name=$(basename "$src" .c)
	flags=(-O2)
	libs=()
	if grep -q 'libdeflate.h' "$src"; then
		libs+=(-ldeflate)
	fi
	if grep -qE 'pthread\.h|#include <pthread\.h>' "$src" || grep -q 'pthread_' "$src"; then
		flags+=(-pthread)
	fi
	echo gcc "${flags[@]}" -o "./$name" "$src" "${libs[@]}"
	gcc "${flags[@]}" -o "./$name" "$src" "${libs[@]}"
done
