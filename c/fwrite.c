/* fwrite */
/* Written for POSIX + gcc */
/* Author: Markus Thilo */
/* E-mail: markus.thilo@proton.me */
/* License: MIT */
/*
 * Tiny helper: write TEXT to FILE, then echo TEXT to stdout.
 * Not the EWF writer (that is mkewf). Used by scripts that need a
 * simple overwrite of a text file.
 */

/* Version */
const char *VERSION = "1.0.0_2026-10-31";

#include <stdio.h>
#include <string.h>

/* Print help text */
static void help(void) {
	printf(
		"   ____              _ __     \n"
		"  / __/      _______(_) /____ \n"
		" / /_| | /| / / ___/ / __/ _ \\\n"
		"/ __/| |/ |/ / /  / / /_/  __/\n"
		"/_/   |__/|__/_/  /_/\\__/\\___/ \n"
		"\n"
		"v%s\n"
		"\n"
		"Write TEXT to FILE (overwrite), then print TEXT to stdout.\n"
		"Not the EWF writer. Use mkewf to acquire an EnCase 6 image.\n"
		"\n"
		"Usage:\n"
		"fwrite [-h|--help] | TEXT FILE\n"
		"\n"
		"OPTIONS:\n"
		"    -h, --help               show this help\n"
		"    TEXT                     text to write\n"
		"    FILE                     file to overwrite\n"
		"\n"
		"Build: ./make-c.sh\n"
		"\n"
		"Disclaimer:\n"
		"The author is not responsible for any loss of data.\n"
		"\n"
		"Author: Markus Thilo\n"
		"License: MIT\n"
		"This CLI tool is part of the FallbackImager project:\n"
		"https://codeberg.org/markusthilo/FallbackImager\n"
		"See README.md in the project tree.\n"
		"\n", VERSION
	);
}

/* argv[1] = TEXT, argv[2] = FILE. Overwrites FILE. */
int main(const int argc, const char **argv) {
	FILE *fh;
	size_t len, nw;

	if (argc == 2 && (strcmp(argv[1], "-h") == 0 || strcmp(argv[1], "--help") == 0)) {
		help();
		return 0;
	}
	if (argc != 3) {
		help();
		return 1;
	}
	fh = fopen(argv[2], "w");
	if (fh == NULL) {
		fprintf(stderr, "Error: Could not open %s\n", argv[2]);
		return 1;
	}
	len = strlen(argv[1]);
	nw = fwrite(argv[1], 1, len, fh);
	if (nw != len) {
		fprintf(stderr, "Error: Could not write to %s\n", argv[2]);
		fclose(fh);
		return 1;
	}
	if (fclose(fh) != 0) {
		fprintf(stderr, "Error: Could not write to %s\n", argv[2]);
		return 1;
	}
	printf("%s", argv[1]);
	return 0;
}
