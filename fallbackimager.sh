#!/bin/bash
# Linux frontend for mkewf, chckewf and blckd.
# No flags: TUI. -m/--mkewf and -k/--chckewf skip the TUI.
# Debian stable has python3 (3.13), not a "python" command.
DIR=$(cd "$(dirname "$0")" && pwd)
if [ -d "$DIR/fallbackimager" ]; then
	exec python3 "$DIR/fallbackimager" "$@"
fi
if [ -d /usr/lib/fallbackimager ]; then
	exec python3 /usr/lib/fallbackimager "$@"
fi
echo "fallbackimager not found next to this script or in /usr/lib" >&2
exit 1
