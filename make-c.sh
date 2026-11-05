#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"

for src in c/*.c; do
	case "$src" in
	*_win.c|*/winfi.c) continue ;;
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
	case "$name" in
	mkewf|chckewf)
		mkdir -p build
		python3 ./embed-proof.py "build/proof_${name}.c" "$src" LICENSE
		echo gcc "${flags[@]}" -o "./$name" "$src" "build/proof_${name}.c" "${libs[@]}"
		gcc "${flags[@]}" -o "./$name" "$src" "build/proof_${name}.c" "${libs[@]}"
		cp -f "$src" "./${name}.c"
		;;
	*)
		echo gcc "${flags[@]}" -o "./$name" "$src" "${libs[@]}"
		gcc "${flags[@]}" -o "./$name" "$src" "${libs[@]}"
		;;
	esac
done
