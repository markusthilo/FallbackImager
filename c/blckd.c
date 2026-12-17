/* blckd */
/* Written for POSIX + gcc */
/* Author: Markus Thilo */
/* E-mail: markus.thilo@proton.me */
/* License: MIT */
/*
 * Software write-blocker daemon. Polls /proc/diskstats and sets any
 * newly attached block device read-only (BLKROSET). Skips zram and
 * loop. Devices already present at start are left as they are. Needs
 * root. The Linux TUI starts this in the background when blckd is on.
 *
 * This is not a hardware write-blocker. Do not mount evidence disks.
 * Poll interval is SLEEP microseconds. BLKROSET is retried until udev
 * creates /dev/NAME. Already-present devices are never changed.
 */

/* Version */
const char *VERSION = "1.0.0_2026-10-31";

#include <ctype.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

#define STRLEN 256		/* device name length (e.g. nvme0n1p1) */
#define LISTLEN 256		/* max block devices tracked */

const char *DISKSTATS = "/proc/diskstats";	/* here are the blockdevices listed */
const int SLEEP = 10000;	/* microseconds to wait before next check */
const int RETRIES = 200;	/* number of retries to set read-only */

/* Print help text */
static void help(void) {
	printf(
		" _     _      _       _\n"
		"| |__ | | ___| | ____| |\n"
		"| '_ \\| |/ __| |/ / _` |\n"
		"| |_) | | (__|   < (_| |\n"
		"|_.__/|_|\\___|_|\\_\\__,_|\n"
		"\n"
		"v%s\n"
		"\n"
		"Software write-blocker daemon. Watches /proc/diskstats and sets\n"
		"newly attached block devices read-only (BLKROSET). Devices already\n"
		"present at start are left as they are. Skips zram and loop.\n"
		"Needs root. This is not a hardware write-blocker. Do not mount\n"
		"evidence disks.\n"
		"\n"
		"The Linux TUI starts blckd in the background when [ blckd:on ].\n"
		"\n"
		"Usage:\n"
		"blckd [-h|--help]\n"
		"\n"
		"OPTIONS:\n"
		"    -h, --help               show this help\n"
		"\n"
		"Build: ./make-bin.sh\n"
		"\n"
		"Disclaimer:\n"
		"Stable release. Provided AS IS, without warranty of any kind. Use at\n"
		"your own risk. No liability for data loss, evidence issues, or other\n"
		"damages, except where United States or European Union law does not\n"
		"allow that limit. You are responsible for lawful use, validation, and\n"
		"chain of custody. This is not a hardware write-blocker. See\n"
		"DISCLAIMER and LICENSE.\n"
		"\n"
		"Author: Markus Thilo\n"
		"License: MIT\n"
		"This CLI tool is part of the FallbackImager project:\n"
		"https://codeberg.org/markusthilo/FallbackImager\n"
		"See README.md, DISCLAIMER and LICENSE in the project tree.\n"
		"\n", VERSION
	);
}

/* Get block device names without \n in array of strings */
static int get_devs(char devs[LISTLEN][STRLEN]) {
	FILE *fh;
	int n = 0;
	char line[512];

	fh = fopen(DISKSTATS, "r");
	if (fh == NULL) return -1;
	while (fgets(line, (int)sizeof(line), fh) != NULL) {
		int major, minor;
		char name[STRLEN];
		if (n >= LISTLEN) break;
		if (sscanf(line, "%d %d %255s", &major, &minor, name) != 3)
			continue;
		if (strncmp(name, "zram", 4) == 0 || strncmp(name, "loop", 4) == 0)
			continue;
		snprintf(devs[n], STRLEN, "%s", name);
		n++;
	}
	fclose(fh);
	return n;
}

/* Kernel device names are [A-Za-z0-9._-]+ */
static int valid_devname(const char *dev) {
	const char *p;
	if (!dev || !dev[0]) return 0;
	for (p = dev; *p; p++) {
		if (!isalnum((unsigned char)*p) && *p != '_' && *p != '-' && *p != '.')
			return 0;
	}
	return 1;
}

/* Set block device to read only (BLKROSET, retry until udev creates /dev/NAME) */
static int setro(const char dev[STRLEN]) {
	char path[STRLEN + 8];
	int i, fd, ro = 1;

	if (!valid_devname(dev)) return -1;
	if (snprintf(path, sizeof(path), "/dev/%s", dev) >= (int)sizeof(path))
		return -1;
	for (i = 0; i < RETRIES; i++) {
		usleep(SLEEP);
		fd = open(path, O_RDONLY | O_CLOEXEC);
		if (fd < 0) continue;
		if (ioctl(fd, BLKROSET, &ro) == 0) {
			close(fd);
			return 0;
		}
		close(fd);
	}
	return -1;
}

/* Check if string is in array of strings */
static int inarray(const char string[STRLEN], const char array[LISTLEN][STRLEN], const int n) {
	for (int i=0; i<n; i++) if ( strcmp(string, array[i]) == 0 ) return i;
	return -1;
}

/* Snapshot current disks, then forever: any new name is set read-only. */
int main(const int argc, const char **argv) {
	if ( argc == 2 && ( strcmp(argv[1], "-h") == 0  || strcmp(argv[1], "--help") == 0 ) ) {
		help();
		return 0;
	}
	if ( argc != 1 ) {
		help();
		return 1;
	}
	char storage_a[LISTLEN][STRLEN], storage_b[LISTLEN][STRLEN];
	char (*olddevs)[STRLEN] = storage_a;
	char (*newdevs)[STRLEN] = storage_b;
	int n_old, n_new;
	n_old = get_devs(olddevs);
	if ( n_old < 0 ) {
		fprintf(stderr, "Error: Could not open %s\n", DISKSTATS);
		return 1;
	}
	while ( 1 ) {
		usleep(SLEEP);
		n_new = get_devs(newdevs);
		if (n_new < 0) {
			fprintf(stderr, "Error: A problem occured while reading %s\n", DISKSTATS);
			return 1;
		}
		for ( int i=0; i<n_new; i++ ) {
			if (inarray(newdevs[i], olddevs, n_old) != -1)
				continue;
			if (setro(newdevs[i]) != 0)
				fprintf(stderr, "Error: Could not set to read-only: /dev/%s\n", newdevs[i]);
		}
		char (*temp)[STRLEN] = olddevs;
		olddevs = newdevs;
		newdevs = temp;
		n_old = n_new;
	}
}