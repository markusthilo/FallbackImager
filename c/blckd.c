/* blckd */
/* Written for POSIX + gcc */
/* Author: Markus Thilo */
/* E-mail: markus.thilo@gmail.com */
/* License: GPL-3 */
/* Endless loop to check for new block devices and set to read only */
/* uses: */
/* blockdev --setro */

/* Version */
const char *VERSION = "1.0.0_2026-03-29";

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

const int STRLEN = 256;		// device names cannot be larger (e.g. nvme0n1p1  
const int LISTLEN = 256;	// if you have more blockdevices, there will be a problem
const char *DISKSTATS = "/proc/diskstats";	// here are the blockdevices listed
const int SKIP = 13;	// number of chars to skip to get device name 
const char *SETRO = "blockdev --setro /dev/";	// execute this to set read-only
const int SLEEP = 10000;	// microseconds to wait before next check
const int RETRIES = 200;	// number of retries to set read-only

/* Print help text */
void help() {
	printf(
		" _     _      _       _\n"
		"| |__ | | ___| | ____| |\n"
		"| '_ \\| |/ __| |/ / _` |\n"
		"| |_) | | (__|   < (_| |\n"
		"|_.__/|_|\\___|_|\\_\\__,_|\n"
		"\n"
		"v%s\n"
		"\n"
		"Endless loop to set new block devices to read only\n"
		"\n"
		"Usage:\n"
		"blckd [-h|--help]\n"
		"\n"
		"OPTION:\n"
		"    -h / --help  : print this help\n"
		"\n"
		"Disclaimer:\n"
		"The author is not responsible for any loss of data.\n"
		"\n"
		"Author: Markus Thilo\n"
		"License: GPL-3\n"
		"This CLI tool is part of the FallbackImager project:\n"
		"https://codeberg.org/markusthilo/FallbackImager\n"
		"\n", VERSION
	);
}

/* Get block device names without \n in array of strings */
int get_devs(char devs[LISTLEN][STRLEN], FILE *fh) {
	int n = 0;
	char line[STRLEN];
	char *skipped = line + SKIP;
	while ( fgets(line, STRLEN, fh) > 0 ) {
		if ( strncmp(skipped, "zram", 4) != 0 && strncmp(skipped, "loop", 4) != 0 )
			sscanf(skipped, "%s", devs[n++]);
	}
	if ( fseek(fh, 0, SEEK_SET) != 0 ) return -1;
	return n;
}

/* Set block device to read only */
int setro(const char dev[STRLEN]) {
	char cmd[sizeof(SETRO) + STRLEN];
	strcpy(cmd, SETRO);
    strcat(cmd, dev);
	for (int i=0; i<RETRIES; i++) {
		usleep(SLEEP);
		if ( system(cmd) == 0 ) return 0;
	}
	return -1;
}

/* Check if string is in array of strings */
int inarray(const char string[STRLEN], const char array[LISTLEN][STRLEN], const int n) {
	for (int i=0; i<n; i++) if ( strcmp(string, array[i]) == 0 ) return i;
	return -1;
}

/* Main loop */
int main(const int argc, const char **argv) {
	if ( argc == 2 && ( strcmp(argv[1], "-h") == 0  || strcmp(argv[1], "--help") == 0 ) ) {
		help();
		return 0;
	}
	if ( argc != 1 ) {
		help();
		return -1;
	}
	FILE *fh;
	fh = fopen(DISKSTATS, "r");
	if ( fh == NULL ) { fprintf(stderr, "Error: Could not open %s\n", DISKSTATS); return -1; }
	char storage_a[LISTLEN][STRLEN], storage_b[LISTLEN][STRLEN];
	char (*olddevs)[STRLEN] = storage_a;
	char (*newdevs)[STRLEN] = storage_b;
	int n_old, n_new;
	n_old = get_devs(olddevs, fh);
	if ( n_old < 0 ) {
		fprintf(stderr, "Error: A problem occured while initial reading %s", DISKSTATS);
		fclose(fh);
		return -1;
	}
	while ( 1 ) {
		usleep(SLEEP);
		n_new = get_devs(newdevs, fh);
		if (n_new < 0 ) {
			fprintf(stderr, "Error: A problem occured while reading %s", DISKSTATS);
			fclose(fh);
			return -1;
		}
		for ( int i=0; i<n_new; i++ )
			if ( inarray(newdevs[i], olddevs, n_old) == -1
				&& setro(newdevs[i]) != 0 ) {
					fprintf(stderr, "Error: Could not set to read-only: /dev/%s", newdevs[i]);
					fclose(fh);
					return -1;
				}
		char (*temp)[STRLEN] = olddevs;
		olddevs = newdevs;
		newdevs = temp;
		n_old = n_new;
	}
}