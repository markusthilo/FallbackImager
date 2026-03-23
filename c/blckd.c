/* blckd */
/* Written for POSIX + gcc */
/* Author: Markus Thilo */
/* E-mail: markus.thilo@gmail.com */
/* License: GPL-3 */
/* Endless loop to check for new block devices and set to read only */
/* uses: */
/* blockdev --setro */

/* Version */
const char *VERSION = "0.1.0_2026-03-23";

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

const int STRLEN = 256;		// device names cannot be larger (e.g. nvme0n1p1  
const int LISTLEN = 256;	// if you have more blockdevices, there will be a problem
const char *DISKSTATS = "/proc/diskstats";	// here are the blockdevices listed
const int SKIP = 13;	// number of chars to skip to get device name 
const char *SETRO = "blockdev --setro /dev/";	// execute this to set read-only
const int RETRIES = 100;
const int SLEEP = 10000;	// microseconds to wait before next check

/* Print help text */
void help(const int r) {
	printf(
		" _     _      _       _\n"
		"| |__ | | ___| | ____| |\n"
		"| '_ \\| |/ __| |/ / _` |\n"
		"| |_) | | (__|   < (_| |\n"
		"|_.__/|_|\\___|_|\\_\\__,_|\n"
		"\n"
		"v%s\n"
		"\n"
		"Endless loop to check for new block devices and set to read only\n"
		"\n"
		"Usage:\n"
		"blckd [-h|--help]\n"
		"\n"
		"OPTION:\n"
		"    -h / --help  : print this help\n"
		"\n"
		"Default: print new devices to stdout, do not set to read only\n"
		"\n"
		"Disclaimer:\n"
		"The author is not responsible for any loss of data.\n"
		"Obviously, this tool is dangerous as it is designed to erase data.\n"
		"\n"
		"Author: Markus Thilo\n"
		"License: GPL-3\n"
		"This CLI tool is part of the FallbackImager project:\n"
		"https://codeberg.org/markusthilo/FallbackImager\n"
		"\n", VERSION
	);
	exit(r);
}

/* Get block device names without \n in array of strings */
int lsblk(char devs[LISTLEN][STRLEN], FILE *fh) {
	int len, n = 0;
	char line[STRLEN];
	if ( fh < 0 ) return -1;
	while ( fgets(line, STRLEN, fh) > 0 ) {
		len = 0;
		for (int i=SKIP; i<STRLEN; i++)
			if ( line[i] == ' ' ) { devs[n][len] = 0; break; }
			else { devs[n][len++] = line[i]; }
		n++;
	}
	rewind(fh);
	return n;
}

/* Set block device to read only */
int setro(char dev[STRLEN]) {
	char cmd[sizeof(SETRO) + STRLEN];
	strcpy(cmd, SETRO);
    strcat(cmd, dev);
	for (int i=0; i<RETRIES; i++) if ( system(cmd) == 0 ) return 0;
	fprintf(stderr, "WARNING: could not set %s to read-only\n", dev);
	fflush(stderr);
}

/* Check if string is in array of strings */
int inarray(char string[STRLEN], char array[LISTLEN][STRLEN], const int n) {
	for (int i=0; i<n; i++) if ( strcmp(string, array[i]) == 0 ) return i;
	return -1;
}

/* Main loop */
int main(const int argc, const char **argv) {
	if ( argc == 2 ) {
		if ( ( strcmp(argv[1], "-h") == 0 ) || ( strcmp(argv[1], "--help") == 0 ) ) help(0);
		else help(1);
	} else if ( argc > 1 ) help(1);
	FILE *fh;
	fh = fopen(DISKSTATS, "r");
	char buf1[LISTLEN][STRLEN], buf2[LISTLEN][STRLEN];
	char (*olddevs)[STRLEN] = buf1;
	char (*devs)[STRLEN] = buf2;
	char (*temp)[STRLEN];
	int old, n, new;
	old = lsblk(olddevs, fh);
	if ( old == -1 ) { fprintf(stderr, "ERROR while running lsblk\n"); exit(-1); }
	while ( 1 ) {
		usleep(SLEEP);
		n = lsblk(devs, fh);
		if ( n < 0 ) {
			fprintf(stderr, "ERROR: a problem occured while reading %s", DISKSTATS);
			exit(n);
		}
		if ( n > old )
			for (int i=0; i<n; i++)
				if ( inarray(devs[i], olddevs, old) == -1 ) setro(devs[i]);
		temp = olddevs;
		olddevs = devs;
		devs = temp;
		old = n;
	}
}