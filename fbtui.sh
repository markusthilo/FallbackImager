#!/bin/bash
# Debian stable has python3 (3.13), not a "python" command.
exec python3 fallbackimager/ "$@"
