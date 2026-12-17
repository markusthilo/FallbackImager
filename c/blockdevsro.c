/* blockdevsro */
/* Written for POSIX + gcc */
/* Author: Markus Thilo */
/* E-mail: markus.thilo@proton.me */
/* License: MIT */
/*
 * One-shot write-block helper. Sets every unmounted block device
 * read-only (BLKROSET). Leaves mounted disks and their partitions
 * alone (sda vs sda1, nvme0n1 vs nvme0n1p2). Skips zram and loop.
 * Needs root. Unlike blckd this exits after one pass.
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
const char *MOUNTS = "/proc/mounts";	/* here are the mounted devices listed */
const int SLEEP = 10000;	/* microseconds to wait for /dev/NAME */
const int RETRIES = 50;		/* retries when the node is not there yet */

/* Print help text */
static void help(void) {
	printf(
		" _    _         _      _                    \n"
		"| |__| |___  __| |____| |_____ ______ _ ___ \n"
		"| '_ \\ / _ \\/ _| / / _` / -_) V (_-< '_/ _ \\\n"
		"|_.__/_\\___/\\__|_\\_\\__,_\\___|\\_//__/_| \\___/\n"
		"\n"
		"v%s\n"
		"\n"
		"One-shot write-block helper. Sets every unmounted block device\n"
		"read-only (BLKROSET). Leaves mounted disks and their partitions\n"
		"alone. Skips zram and loop. Needs root. Unlike blckd this exits\n"
		"after one pass. This is not a hardware write-blocker.\n"
		"\n"
		"Usage:\n"
		"blockdevsro [-h|--help]\n"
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

/* Set block device to read only */
static int setro(const char dev[STRLEN]) {
	char path[STRLEN + 8];
	int i, fd, ro = 1;

	if (!valid_devname(dev)) return -1;
	if (snprintf(path, sizeof(path), "/dev/%s", dev) >= (int)sizeof(path))
		return -1;
	for (i = 0; i < RETRIES; i++) {
		fd = open(path, O_RDONLY | O_CLOEXEC);
		if (fd >= 0) {
			int rc = ioctl(fd, BLKROSET, &ro);
			close(fd);
			return rc == 0 ? 0 : -1;
		}
		usleep(SLEEP);
	}
	return -1;
}

/* Exact name, or a mounted partition of this disk (sda vs sda1, nvme0n1 vs nvme0n1p2) */
static int is_mounted(const char *name, const char mounted[LISTLEN][STRLEN], const int n) {
	size_t nlen = strlen(name);
	int i;

	for (i = 0; i < n; i++) {
		if (strcmp(name, mounted[i]) == 0)
			return 1;
		if (strncmp(mounted[i], name, nlen) == 0) {
			char c = mounted[i][nlen];
			if (c == '\0' || isdigit((unsigned char)c) || c == 'p')
				return 1;
		}
	}
	return 0;
}

/* Read /proc/mounts, then BLKROSET every unmounted name in /proc/diskstats. */
int main(const int argc, const char **argv) {
	FILE *fh;
	char mounted[LISTLEN][STRLEN];
	char line[512];
	int n_mounted = 0, failed = 0;

	if (argc == 2 && (strcmp(argv[1], "-h") == 0 || strcmp(argv[1], "--help") == 0)) {
		help();
		return 0;
	}
	if (argc != 1) {
		help();
		return 1;
	}

	fh = fopen(MOUNTS, "r");
	if (fh == NULL) {
		fprintf(stderr, "Error: Could not open %s\n", MOUNTS);
		return 1;
	}
	while (fgets(line, (int)sizeof(line), fh) != NULL) {
		char name[STRLEN];
		if (n_mounted >= LISTLEN) break;
		if (sscanf(line, "/dev/%255s", name) != 1)
			continue;
		snprintf(mounted[n_mounted], STRLEN, "%s", name);
		n_mounted++;
	}
	fclose(fh);

	fh = fopen(DISKSTATS, "r");
	if (fh == NULL) {
		fprintf(stderr, "Error: Could not open %s\n", DISKSTATS);
		return 1;
	}
	while (fgets(line, (int)sizeof(line), fh) != NULL) {
		int major, minor;
		char name[STRLEN];
		if (sscanf(line, "%d %d %255s", &major, &minor, name) != 3)
			continue;
		if (strncmp(name, "zram", 4) == 0 || strncmp(name, "loop", 4) == 0)
			continue;
		if (is_mounted(name, mounted, n_mounted))
			continue;
		if (setro(name) != 0) {
			fprintf(stderr, "Error: Could not set to read-only: /dev/%s\n", name);
			failed = 1;
		}
	}
	fclose(fh);
	return failed;
}
