#!/bin/bash
# Linux frontend for mkewf, chckewf and blckd.
# No flags: TUI. -m/--mkewf and -k/--chckewf skip the TUI.
# Debian stable has python3 (3.13), not a "python" command.
exec python3 fallbackimager/ "$@"
