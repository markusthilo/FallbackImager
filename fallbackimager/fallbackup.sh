#!/usr/bin/bash
# FALLBACKUP startup script

# set block devices read only except mounted of this portable system

/opt/bin/blockdevsro

# Run fallbackup.py, do nothing else
while true; do
	/usr/bin/python3 /opt/fallbackimager/fallbackup.py
done
