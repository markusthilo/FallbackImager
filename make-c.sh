#!/bin/bash

mkdir -pv fallbackimager/bin
gcc -o fallbackimager/bin/blckd c/blckd.c
gcc -o fallbackimager/bin/blockdevsro c/blockdevsro.c
gcc -o fallbackimager/bin/fwrite c/fwrite.c
