/* fwrite */
/* Written for POSIX + gcc */
/* Author: Markus Thilo */
/* E-mail: markus.thilo@proton.me */
/* License: GPL-3 */

/* Version */
const char *VERSION = "1.0.0_2026-03-31";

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

        "____              _ __     \n"
        "   / __/      _______(_) /____ \n"
        "  / /_| | /| / / ___/ / __/ _ \\\n"
        " / __/| |/ |/ / /  / / /_/  __/\n"
        "/_/   |__/|__/_/  /_/\\__/\\___/ \n"
		"\n"
		"v%s\n"
		"\n"
		"Write to file"
		"\n"
		"Usage:\n"
		"fwrite [-h|--help|TEXT FILE]\n"
		"\n"
		"OPTIONS:\n"
		"    -h / --help  : print this help\n"
		"    TEXT         : text to write\n"
        "    FILE         : file to write\n"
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

/* Main function */
int main(const int argc, const char **argv) {
	if ( argc == 2 && ( strcmp(argv[1], "-h") == 0  || strcmp(argv[1], "--help") == 0 ) ) {
		help();
		return 0;
	}
	if ( argc != 3 ) {
		help();
		return -1;
	}
	FILE *fh;
	fh = fopen(argv[2], "w");
	if ( fh == NULL ) { fprintf(stderr, "Error: Could not open %s\n", argv[2]); return -1; }
    int len = strlen(argv[1]);
    if ( fwrite(argv[1], len, 1, fh) != 1 )
        { fprintf(stderr, "Error: Could not write to %s\n", argv[2]); return -1; }
    fclose(fh);
	printf("%s", argv[1]);
    return 0;
}
