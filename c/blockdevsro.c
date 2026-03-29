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

const size_t STRLEN = 256;		// device names cannot be larger (e.g. nvme0n1p1  
const int LISTLEN = 256;	// if you have more blockdevices, there will be a problem
const char *DISKSTATS = "/proc/diskstats";	// here are the blockdevices listed
const size_t SKIP = 13;	// number of chars to skip to get device name 
const char *MOUNTS = "/proc/mounts";	// here are the mounted devices listed
const char *SETRO = "blockdev --setro /dev/";	// execute this to set read-only
const size_t SETRO_LEN = 22;	// length of SETRO string

/* Print help text */
void help() {
	printf(
		" _    _         _      _                    \n"
        "| |__| |___  __| |____| |_____ ______ _ ___ \n"
        "| '_ \\ / _ \\/ _| / / _` / -_) V (_-< '_/ _ \\\n"
        "|_.__/_\\___/\\__|_\\_\\__,_\\___|\\_//__/_| \\___/\n"
		"\n"
		"v%s\n"
		"\n"
		"Set not mounted block devices to read only\n"
		"\n"
		"Usage:\n"
		"blockdevsro [-h|--help]\n"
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

/* Set block device to read only */
int setro(const char dev[STRLEN]) {
	char cmd[STRLEN];
	strcpy(cmd, SETRO);
    sscanf(dev, "%s", cmd + SETRO_LEN);
	return system(cmd);
}

/* Check if string is in array of strings (startswith) */
int inarray(const char string[STRLEN], const char array[LISTLEN][STRLEN], const int n) {
	const size_t len = strcspn(string, " ");
	for (int i=0; i<n; i++) if ( strncmp(string, array[i], len) == 0 ) return i;
	return -1;
}

/* Main function */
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
	fh = fopen(MOUNTS, "r");
	if ( fh == NULL ) { fprintf(stderr, "Error: Could not open %s\n", MOUNTS); return -1; }
	char mounted[LISTLEN][STRLEN];
    int n_mounted = 0;
    char line[STRLEN];
	while ( fgets(line, STRLEN, fh) != NULL )
        if ( strncmp(line, "/dev/", 5) == 0 ) sscanf(line+5, "%s", mounted[n_mounted++]);
	fclose(fh);
	fh = fopen(DISKSTATS, "r");
	if ( fh == NULL ) { fprintf(stderr, "Error: Could not open %s\n", DISKSTATS); return -1; }
	while ( fgets(line, STRLEN, fh) != NULL ) {
		char *skipped = line + SKIP;
		if ( inarray(skipped, mounted, n_mounted) == -1
			&& strncmp(skipped, "zram", 4) != 0
			&& strncmp(skipped, "loop", 4) != 0
			&& setro(skipped) != 0
		) {
			fprintf(stderr, "Error: Could not set to read-only: /dev/%s", skipped);
			fclose(fh);
			return -1;
		}
	}
	fclose(fh);
    return 0;
}