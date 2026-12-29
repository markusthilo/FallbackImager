/* chckewf */
/* Written for Linux + gcc */
/* Author: Markus Thilo */
/* E-mail: markus.thilo@proton.me */
/* License: MIT */
/*
 * Verify an EnCase 6 EWF/E01 image (ewfverify-style).
 *
 * This file is the verify tool and, when deposited next to an image,
 * the forensic proof of how that image was checked. It does not link
 * libewf. It walks every segment and chunk table, inflates with
 * libdeflate, checks Adler-32 on raw chunks, and recomputes MD5 and
 * SHA-256 over the same acquired bytes mkewf hashed. MD5 is compared
 * to the stored hash and digest sections. SHA-256 is printed only
 * (EnCase 6 does not store it). Each run appends the verify log to
 * <image>.txt and <image>.json, or creates those files if missing.
 *
 * Every run writes this running binary, this source and LICENSE into
 * <image>.progs.zip, using the original names (chckewf, chckewf.c,
 * LICENSE). Source is linked into the binary (see make-bin.sh /
 * fallbackimager/utils/embed-proof.py). LICENSE is taken from next
 * to this binary, or from the built-in copy if that file is missing.
 *
 * Pipeline: reader -> decompressors -> hasher. -j is the total thread
 * count (default max(3, nproc/2); -j 0 selects that). Same 4 MiB
 * prefetch window as mkewf. Hashes run on the hasher thread, not the
 * reader, so the MD5 matches mkewf.
 *
 * On-disk layout is the EnCase 6 map documented in mkewf.c:
 *   13-byte EVF header, then 76-byte section descriptors (type, next,
 *   size, Adler-32). volume gives chunk/sector sizes. table entries
 *   are LE32: bits 0-30 = offset from the first chunk, bit 31 = zlib.
 *   table2 must match table. hash and digest store MD5 only.
 *
 * This file:
 *   cancel / forensic proof zip
 *   built-in MD5 and SHA-256
 *   section / table parsers
 *   decompress pipeline
 *   reports and main()
 *
 * Build with ./make-bin.sh (embeds this source; links libdeflate statically).
 */

#define _GNU_SOURCE

const char *VERSION = "1.2.0_2026-12-29";

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <libdeflate.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

/* EnCase 6 on-disk sizes. Accepts <target> or <target>.E01. */
#define EWF_SIG			"EVF\x09\x0d\x0a\xff\x00"
#define EWF_SIG_LEN		8
#define SECTION_DESC_SIZE	76
#define VOLUME_SIZE		1052
#define HASH_SIZE		36
#define DIGEST_SIZE		80
#define FILE_HEADER_SIZE	13
#define MAX_TABLE_ENTRIES	16375	/* EnCase 6 table section limit */
#define MAX_JOBS		256
#define MAX_SLOTS		256
#define STRLEN			4096

/* Pipeline slot: empty -> read -> busy (inflate) -> done (hash) */
#define SLOT_EMPTY	0
#define SLOT_READ	1
#define SLOT_BUSY	2
#define SLOT_DONE	3

/* Table entry: bits 0-30 = offset from table base, bit 31 set = zlib chunk */
#define EWF_TABLE_COMPRESSED	0x80000000u
#define EWF_TABLE_OFFSET_MASK	0x7fffffffu
#define PROGRESS_INTERVAL	1	/* seconds between progress flushes */
#define PROGRESS_ETA_DELAY	60	/* seconds before ETA is shown */
#define SPIN_FRAMES		"-/|\\"
#define LIVE_MAX		512	/* one terminal row; never wrap a live status line */
#define READ_WINDOW		(4u << 20)

static volatile sig_atomic_t g_stop = 0;
static volatile sig_atomic_t g_watch_stop = 0;
static int g_cancel_r = -1, g_cancel_w = -1;
static char g_errbuf[STRLEN];
static char g_argv0[PATH_MAX];
static void status_erase(void);

extern const unsigned char g_proof_src[];
extern const unsigned int g_proof_src_len;
extern const unsigned char g_proof_license[];
extern const unsigned int g_proof_license_len;

static void cancel_kick(void) {
	char c = 1;
	if (g_cancel_w >= 0)
		(void)write(g_cancel_w, &c, 1);
}

static void on_signal(int sig) {
	g_stop = 1;
	cancel_kick();
	signal(sig, SIG_DFL);
}

static void setup_cancel(void) {
	int p[2];
	struct sigaction sa;
	if (pipe(p) == 0) {
		g_cancel_r = p[0];
		g_cancel_w = p[1];
		fcntl(g_cancel_r, F_SETFD, FD_CLOEXEC);
		fcntl(g_cancel_w, F_SETFD, FD_CLOEXEC);
		fcntl(g_cancel_r, F_SETFL, O_NONBLOCK);
		fcntl(g_cancel_w, F_SETFL, O_NONBLOCK);
	}
	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = on_signal;
	sigemptyset(&sa.sa_mask);
	sigaddset(&sa.sa_mask, SIGINT);
	sigaddset(&sa.sa_mask, SIGTERM);
	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGTERM, &sa, NULL);
}

static void err(const char *fmt, ...) {
	va_list ap, aq;
	status_erase();
	va_start(ap, fmt);
	va_copy(aq, ap);
	fputs("chckewf: ", stderr);
	vfprintf(stderr, fmt, ap);
	fputc('\n', stderr);
	if (!g_errbuf[0])
		vsnprintf(g_errbuf, sizeof(g_errbuf), fmt, aq);
	va_end(aq);
	va_end(ap);
}

static int self_exe(char *dst, size_t n) {
	ssize_t r = readlink("/proc/self/exe", dst, n - 1);
	if (r > 0 && (size_t)r < n - 1) {
		char *gone;
		dst[r] = '\0';
		gone = strstr(dst, " (deleted)");
		if (gone)
			*gone = '\0';
		if (access(dst, R_OK) == 0)
			return 0;
	}
	if (g_argv0[0] && realpath(g_argv0, dst))
		return 0;
	if (g_argv0[0] && !strchr(g_argv0, '/')) {
		const char *path = getenv("PATH");
		char buf[PATH_MAX], resolved[PATH_MAX];
		while (path && *path) {
			const char *colon = strchr(path, ':');
			size_t len = colon ? (size_t)(colon - path) : strlen(path);
			if (len && len < sizeof(buf) - 2) {
				snprintf(buf, sizeof(buf), "%.*s/%s", (int)len, path, g_argv0);
				if (access(buf, R_OK) == 0 && realpath(buf, resolved)) {
					snprintf(dst, n, "%s", resolved);
					return 0;
				}
			}
			path = colon ? colon + 1 : NULL;
		}
	}
	if (g_argv0[0] && access(g_argv0, R_OK) == 0) {
		snprintf(dst, n, "%s", g_argv0);
		return 0;
	}
	return -1;
}

#include "proofzip.h"

/* Write chckewf, chckewf.c and LICENSE into <image>.progs.zip. */
static int deposit_source_proof(const char *base) {
	char exe[PATH_MAX], zip[PATH_MAX];
	const char *name = (base && base[0]) ? base : "image";
	const char *exe_name;

	if (snprintf(zip, sizeof(zip), "%s.progs.zip", name) >= (int)sizeof(zip)) {
		err("path too long");
		return -1;
	}
	if (self_exe(exe, sizeof(exe)) != 0)
		snprintf(exe, sizeof(exe), "/proc/self/exe");
	exe_name = proof_zip_basename(exe, "chckewf");
	if (write_progs_zip(zip, exe, exe_name, "chckewf.c",
			g_proof_src, g_proof_src_len) != 0) {
		err("cannot write %s", zip);
		return -1;
	}
	return 0;
}

static void *xmalloc(size_t n) {
	void *p = malloc(n);
	if (!p) { err("out of memory"); exit(1); }
	return p;
}

static void *xmemalign(size_t n) {
	void *p = NULL;
	size_t sz = n ? n : 1;
	sz = (sz + 63u) & ~(size_t)63u;
	if (posix_memalign(&p, 64, sz) != 0) { err("out of memory"); exit(1); }
	return p;
}

static int cpu_count(void) {
	long n = sysconf(_SC_NPROCESSORS_ONLN);
	return n < 1 ? 1 : (int)n;
}

static int default_jobs(void) {
	int n = cpu_count() / 2;
	if (n < 3) n = 3;
	if (n > MAX_JOBS) n = MAX_JOBS;
	return n;
}

static int parse_jobs(const char *s) {
	int nproc = cpu_count();
	long j;
	char *end = NULL;
	if (!s || !s[0]) {
		err("invalid jobs");
		return -1;
	}
	if (s[0] == '/') {
		long d = strtol(s + 1, &end, 10);
		if (d < 1 || (end && *end)) {
			err("invalid jobs: %s", s);
			return -1;
		}
		j = nproc / d;
	} else {
		j = strtol(s, &end, 10);
		if (end && *end) {
			err("invalid jobs: %s", s);
			return -1;
		}
	}
	if (j < 0) {
		err("invalid jobs: %s", s);
		return -1;
	}
	if (j == 0) return default_jobs();
	if (j > nproc) {
		printf("chckewf: warning: -j %ld exceeds CPU threads (%d)\n", j, nproc);
		fflush(stdout);
	}
	if (j > MAX_JOBS) j = MAX_JOBS;
	return (int)j;
}

static uint32_t load_le32(const unsigned char *p) {
	return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint64_t load_le64(const unsigned char *p) {
	return (uint64_t)load_le32(p) | ((uint64_t)load_le32(p + 4) << 32);
}

static uint32_t load_be32(const unsigned char *p) {
	return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static void store_le32(unsigned char *p, uint32_t v) {
	p[0] = (unsigned char)v;
	p[1] = (unsigned char)(v >> 8);
	p[2] = (unsigned char)(v >> 16);
	p[3] = (unsigned char)(v >> 24);
}

static void store_be32_bytes(unsigned char *p, uint32_t v) {
	p[0] = (unsigned char)(v >> 24);
	p[1] = (unsigned char)(v >> 16);
	p[2] = (unsigned char)(v >> 8);
	p[3] = (unsigned char)v;
}

static uint32_t rol32(uint32_t x, int k) { return (x << k) | (x >> (32 - k)); }
static uint32_t ror32(uint32_t x, int k) { return (x >> k) | (x << (32 - k)); }

static uint32_t adler32(const void *data, size_t n) {
	return libdeflate_adler32(1, data, n);
}

typedef struct { uint32_t s[4]; uint64_t bits; unsigned char buf[64]; size_t n; } md5_ctx;
typedef struct { uint32_t s[8]; uint64_t bits; unsigned char buf[64]; size_t n; } sha256_ctx;

static void md5_transform(uint32_t s[4], const unsigned char blk[64]) {
	static const uint32_t T[64] = {
		0xd76aa478,0xe8c7b756,0x242070db,0xc1bdceee,0xf57c0faf,0x4787c62a,0xa8304613,0xfd469501,
		0x698098d8,0x8b44f7af,0xffff5bb1,0x895cd7be,0x6b901122,0xfd987193,0xa679438e,0x49b40821,
		0xf61e2562,0xc040b340,0x265e5a51,0xe9b6c7aa,0xd62f105d,0x02441453,0xd8a1e681,0xe7d3fbc8,
		0x21e1cde6,0xc33707d6,0xf4d50d87,0x455a14ed,0xa9e3e905,0xfcefa3f8,0x676f02d9,0x8d2a4c8a,
		0xfffa3942,0x8771f681,0x6d9d6122,0xfde5380c,0xa4beea44,0x4bdecfa9,0xf6bb4b60,0xbebfbc70,
		0x289b7ec6,0xeaa127fa,0xd4ef3085,0x04881d05,0xd9d4d039,0xe6db99e5,0x1fa27cf8,0xc4ac5665,
		0xf4292244,0x432aff97,0xab9423a7,0xfc93a039,0x655b59c3,0x8f0ccc92,0xffeff47d,0x85845dd1,
		0x6fa87e4f,0xfe2ce6e0,0xa3014314,0x4e0811a1,0xf7537e82,0xbd3af235,0x2ad7d2bb,0xeb86d391
	};
	static const unsigned char S[64] = {
		7,12,17,22,7,12,17,22,7,12,17,22,7,12,17,22,
		5,9,14,20,5,9,14,20,5,9,14,20,5,9,14,20,
		4,11,16,23,4,11,16,23,4,11,16,23,4,11,16,23,
		6,10,15,21,6,10,15,21,6,10,15,21,6,10,15,21
	};
	uint32_t a = s[0], b = s[1], c = s[2], d = s[3], w[16];
	int i;
	for (i = 0; i < 16; i++) w[i] = load_le32(blk + i * 4);
	for (i = 0; i < 64; i++) {
		uint32_t f, g, t;
		if (i < 16) { f = (b & c) | (~b & d); g = (uint32_t)i; }
		else if (i < 32) { f = (d & b) | (~d & c); g = (5u * (uint32_t)i + 1u) & 15u; }
		else if (i < 48) { f = b ^ c ^ d; g = (3u * (uint32_t)i + 5u) & 15u; }
		else { f = c ^ (b | ~d); g = (7u * (uint32_t)i) & 15u; }
		t = d; d = c; c = b;
		b = b + rol32(a + f + T[i] + w[g], S[i]);
		a = t;
	}
	s[0] += a; s[1] += b; s[2] += c; s[3] += d;
}

static void md5_init(md5_ctx *c) {
	c->s[0] = 0x67452301; c->s[1] = 0xefcdab89; c->s[2] = 0x98badcfe; c->s[3] = 0x10325476;
	c->bits = 0; c->n = 0;
}

static void md5_update(md5_ctx *c, const void *data, size_t n) {
	const unsigned char *p = data;
	c->bits += (uint64_t)n * 8;
	if (c->n) {
		size_t k = 64 - c->n;
		if (k > n) k = n;
		memcpy(c->buf + c->n, p, k);
		c->n += k; p += k; n -= k;
		if (c->n == 64) { md5_transform(c->s, c->buf); c->n = 0; }
	}
	while (n >= 64) {
		md5_transform(c->s, p);
		p += 64; n -= 64;
	}
	if (n) { memcpy(c->buf, p, n); c->n = n; }
}

static void md5_final(md5_ctx *c, unsigned char out[16]) {
	size_t i;
	c->buf[c->n++] = 0x80;
	if (c->n > 56) { while (c->n < 64) c->buf[c->n++] = 0; md5_transform(c->s, c->buf); c->n = 0; }
	while (c->n < 56) c->buf[c->n++] = 0;
	for (i = 0; i < 8; i++) c->buf[56 + i] = (unsigned char)(c->bits >> (8 * i));
	md5_transform(c->s, c->buf);
	for (i = 0; i < 4; i++) store_le32(out + i * 4, c->s[i]);
}

static void sha256_transform(uint32_t s[8], const unsigned char blk[64]) {
	static const uint32_t K[64] = {
		0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
		0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
		0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
		0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
		0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
		0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
		0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
		0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
	};
	uint32_t w[64], a = s[0], b = s[1], c = s[2], d = s[3], e = s[4], f = s[5], g = s[6], h = s[7];
	int i;
	for (i = 0; i < 16; i++) w[i] = load_be32(blk + i * 4);
	for (i = 16; i < 64; i++) {
		uint32_t s0 = ror32(w[i - 15], 7) ^ ror32(w[i - 15], 18) ^ (w[i - 15] >> 3);
		uint32_t s1 = ror32(w[i - 2], 17) ^ ror32(w[i - 2], 19) ^ (w[i - 2] >> 10);
		w[i] = w[i - 16] + s0 + w[i - 7] + s1;
	}
	for (i = 0; i < 64; i++) {
		uint32_t S1 = ror32(e, 6) ^ ror32(e, 11) ^ ror32(e, 25);
		uint32_t ch = (e & f) ^ (~e & g);
		uint32_t t1 = h + S1 + ch + K[i] + w[i];
		uint32_t S0 = ror32(a, 2) ^ ror32(a, 13) ^ ror32(a, 22);
		uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
		uint32_t t2 = S0 + maj;
		h = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
	}
	s[0] += a; s[1] += b; s[2] += c; s[3] += d; s[4] += e; s[5] += f; s[6] += g; s[7] += h;
}

static void sha256_init(sha256_ctx *c) {
	c->s[0] = 0x6a09e667; c->s[1] = 0xbb67ae85; c->s[2] = 0x3c6ef372; c->s[3] = 0xa54ff53a;
	c->s[4] = 0x510e527f; c->s[5] = 0x9b05688c; c->s[6] = 0x1f83d9ab; c->s[7] = 0x5be0cd19;
	c->bits = 0; c->n = 0;
}

static void sha256_update(sha256_ctx *c, const void *data, size_t n) {
	const unsigned char *p = data;
	c->bits += (uint64_t)n * 8;
	if (c->n) {
		size_t k = 64 - c->n;
		if (k > n) k = n;
		memcpy(c->buf + c->n, p, k);
		c->n += k; p += k; n -= k;
		if (c->n == 64) { sha256_transform(c->s, c->buf); c->n = 0; }
	}
	while (n >= 64) {
		sha256_transform(c->s, p);
		p += 64; n -= 64;
	}
	if (n) { memcpy(c->buf, p, n); c->n = n; }
}

static void sha256_final(sha256_ctx *c, unsigned char out[32]) {
	size_t i;
	c->buf[c->n++] = 0x80;
	if (c->n > 56) { while (c->n < 64) c->buf[c->n++] = 0; sha256_transform(c->s, c->buf); c->n = 0; }
	while (c->n < 56) c->buf[c->n++] = 0;
	for (i = 0; i < 8; i++) c->buf[56 + i] = (unsigned char)(c->bits >> (56 - 8 * i));
	sha256_transform(c->s, c->buf);
	for (i = 0; i < 8; i++) store_be32_bytes(out + i * 4, c->s[i]);
}

static void human_bytes(char *dst, size_t dstsz, uint64_t n) {
	static const char *u[] = { "B", "KiB", "MiB", "GiB", "TiB", "PiB" };
	double v = (double)n;
	int i = 0;
	while (v >= 1024.0 && i < 5) { v /= 1024.0; i++; }
	if (i == 0) snprintf(dst, dstsz, "%" PRIu64 " B", n);
	else snprintf(dst, dstsz, "%.1f %s", v, u[i]);
}

/* Info line: always 3 digits, e.g. 1.23 TiB, 30.2 MiB, 320 KiB. */
static void human_bytes_info(char *dst, size_t dstsz, uint64_t n) {
	static const char *u[] = { "B", "KiB", "MiB", "GiB", "TiB", "PiB" };
	double v = (double)n;
	int i = 0;
	while (v >= 1024.0 && i < 5) { v /= 1024.0; i++; }
	if (i == 0) {
		snprintf(dst, dstsz, "%" PRIu64 " B", n);
		return;
	}
	for (;;) {
		int dec = (v >= 99.95) ? 0 : (v >= 9.995) ? 1 : 2;
		double scale = (dec == 0) ? 1.0 : (dec == 1) ? 10.0 : 100.0;
		double shown = (double)((long long)(v * scale + 0.5)) / scale;
		if (shown >= 1024.0 && i < 5) {
			v /= 1024.0;
			i++;
			continue;
		}
		if (dec == 0) snprintf(dst, dstsz, "%.0f %s", shown, u[i]);
		else if (dec == 1) snprintf(dst, dstsz, "%.1f %s", shown, u[i]);
		else snprintf(dst, dstsz, "%.2f %s", shown, u[i]);
		return;
	}
}

static void human_duration(char *dst, size_t dstsz, double sec) {
	unsigned long total, h, m, s;
	if (sec < 0) sec = 0;
	total = (unsigned long)(sec + 0.5);
	h = total / 3600;
	m = (total % 3600) / 60;
	s = total % 60;
	snprintf(dst, dstsz, "%02lu:%02lu:%02lu", h, m, s);
}

static void hex_digest(char *dst, size_t dstsz, const unsigned char *p, size_t n) {
	size_t i;
	if (dstsz < n * 2 + 1) return;
	for (i = 0; i < n; i++) sprintf(dst + i * 2, "%02x", p[i]);
}

static void help(void) {
	printf(
		"      _          _                   __\n"
		"  ___| |__   ___| | _____      _____/ _|\n"
		" / __| '_ \\ / __| |/ / _ \\ \\ /\\ / / _ \\ |\n"
		"| (__| | | | (__|   <  __/\\ V  V /  __/ |\n"
		" \\___|_| |_|\\___|_|\\_\\___| \\_/\\_/ \\___|_|\n"
		"\n"
		"v%s\n"
		"\n"
		"Verify an EnCase 6 EWF/E01 image. Does not use libewf. Checks structure,\n"
		"chunk tables, zlib/raw chunks and Adler-32. Recomputes MD5 and SHA-256.\n"
		"MD5 is compared to the value stored in the image. SHA-256 is printed\n"
		"only (EnCase 6 does not store it).\n"
		"\n"
		"Every run writes this running binary, chckewf.c and LICENSE into\n"
		"<image>.progs.zip, using those original names inside the zip.\n"
		"The zip stays if the run fails or is cancelled. Source is linked\n"
		"into the binary.\n"
		"\n"
		"Ctrl+C / SIGTERM stop the verify. A second signal kills the process.\n"
		"\n"
		"Usage:\n"
		"chckewf [ -j jobs ] [ -hwV ] image\n"
		"\n"
		"    image: path to an .E01 file, or the target name without extension\n"
		"\n"
		"OPTIONS:\n"
		"    -h, --help               show this help\n"
		"    -j jobs                  total thread count (reader + decompressors +\n"
		"                             hasher). default is half the CPU threads, but\n"
		"                             at least 3 (same as -j 0). /n uses CPU threads\n"
		"                             divided by n\n"
		"    -w                       accepted; verify always appends to\n"
		"                             <image>.txt and <image>.json (creates them\n"
		"                             if missing) and writes <image>.progs.zip\n"
		"    -V                       print version\n"
		"\n"
		"Exit status: 0 if the image is OK, 2 on MD5 mismatch, 1 on other errors.\n"
		"\n"
		"Build: ./make-bin.sh  (embeds chckewf.c into the binary)\n"
		"\n"
		"Disclaimer:\n"
		"Stable release. Provided AS IS, without warranty of any kind. Use at\n"
		"your own risk. No liability for data loss, evidence issues, or other\n"
		"damages, except where United States or European Union law does not\n"
		"allow that limit. You are responsible for lawful use, validation, and\n"
		"chain of custody. Software write-blocking is not a hardware write-\n"
		"blocker. See DISCLAIMER and LICENSE.\n"
		"\n"
		"Author: Markus Thilo\n"
		"License: MIT\n"
		"This CLI tool is part of the FallbackImager project:\n"
		"https://codeberg.org/markusthilo/FallbackImager\n"
		"See README.md, DISCLAIMER and LICENSE in the project tree.\n"
		"\n", VERSION
	);
}

/* EnCase 6 names: 1..99 -> E01..E99, then EAA, EAB, ... */
static void segment_extension(char *ext, int seg) {
	if (seg < 100) {
		ext[0] = 'E';
		ext[1] = (char)('0' + (seg / 10) % 10);
		ext[2] = (char)('0' + (seg % 10));
		ext[3] = '\0';
		return;
	}
	seg -= 100;
	ext[0] = (char)('E' + (seg / (26 * 26)));
	ext[1] = (char)('A' + ((seg / 26) % 26));
	ext[2] = (char)('A' + (seg % 26));
	ext[3] = 0;
}

static int segment_path(char *dst, size_t dstsz, const char *base, int number) {
	char ext[8];
	segment_extension(ext, number);
	return snprintf(dst, dstsz, "%s.%s", base, ext) >= (int)dstsz ? -1 : 0;
}

/* Sum of existing EWF/E01 segment files, not the uncompressed media size. */
static uint64_t ewf_files_size(const char *base) {
	uint64_t sum = 0;
	int n;
	char path[PATH_MAX];
	struct stat st;
	for (n = 1; n < 100000; n++) {
		if (segment_path(path, sizeof(path), base, n) != 0)
			break;
		if (stat(path, &st) != 0)
			break;
		sum += (uint64_t)st.st_size;
	}
	return sum;
}

static void strip_ewf_ext(char *base) {
	size_t n = strlen(base);
	if (n >= 4 && base[n - 4] == '.' && (base[n - 3] == 'E' || base[n - 3] == 'e') &&
	    isalnum((unsigned char)base[n - 2]) && isalnum((unsigned char)base[n - 1]))
		base[n - 4] = '\0';
}

static int read_full(FILE *fp, void *buf, size_t n) {
	unsigned char *p = buf;
	while (n) {
		size_t r = fread(p, 1, n, fp);
		if (r == 0) return -1;
		p += r;
		n -= r;
	}
	return 0;
}

static int read_at(FILE *fp, uint64_t off, void *buf, size_t n) {
	if (fseeko(fp, (off_t)off, SEEK_SET) != 0) return -1;
	return read_full(fp, buf, n);
}

static int type_is(const char *have, const char *want) {
	return strncmp(have, want, 16) == 0;
}

/* One EWF section descriptor (76 bytes, Adler-32 over the first 72). */
typedef struct {
	char type[16];
	uint64_t next;
	uint64_t size;
	uint64_t off;
} section_t;

/* One table entry being inflated. zbuf is the on-disk chunk. */
typedef struct {
	int state;
	int compressed;
	uint64_t off;
	size_t z_len;
	size_t raw_len;
	unsigned char *zbuf;
	unsigned char *raw;
} slot_t;

/* Live verify state: hashes, current table, prefetch window, pipeline. */
typedef struct {
	md5_ctx md5;
	sha256_ctx sha256;
	uint64_t done_bytes;
	uint64_t media_size;
	uint64_t ewf_size;	/* sum of EWF/E01 segment file sizes */
	uint32_t chunk_count;
	uint32_t sectors_per_chunk;
	uint32_t bytes_per_sector;
	uint64_t sector_count;
	uint32_t chunks_seen;
	int have_volume;
	int have_hash;
	int have_digest;
	unsigned char stored_md5[16];
	unsigned char digest_md5[16];
	int stdout_tty;
	int jobs;
	int nslots;
	int fail;
	int reader_done;
	uint32_t hash_index;
	char fail_msg[STRLEN];
	slot_t slots[MAX_SLOTS];
	size_t chunk_size;
	size_t raw_cap;
	size_t z_cap;
	FILE *fp;
	int src_fd;
	uint64_t file_pos;
	const unsigned char *table_ent;
	uint32_t table_n;
	uint64_t table_first;
	uint64_t table_sectors_end;
	unsigned char *win;
	unsigned char *win_pf;
	size_t win_cap;
	uint64_t win_off;
	size_t win_len;
	uint64_t win_pf_off;
	size_t win_pf_len;
	int win_pf_ready;
	int win_pf_fail;
	uint64_t pf_req;
	int pf_on;
	int pf_stop;
	pthread_t pf_th;
	pthread_mutex_t pf_mx;
	pthread_cond_t pf_cv;
	int pipe_live;
	pthread_mutex_t mx;
	pthread_cond_t cv_empty;
	pthread_cond_t cv_read;
	pthread_cond_t cv_done;
	struct timespec t0;
	time_t last_progress;
	int spin_frame;
	struct libdeflate_decompressor *dec;
} chk_t;

/* Read a 76-byte section descriptor and check its Adler-32. */
static int read_section(FILE *fp, uint64_t off, section_t *s) {
	unsigned char d[SECTION_DESC_SIZE];
	uint32_t got, expect;
	if (read_at(fp, off, d, SECTION_DESC_SIZE) != 0) {
		err("cannot read section at offset %" PRIu64, off);
		return -1;
	}
	memcpy(s->type, d, 16);
	s->next = load_le64(d + 16);
	s->size = load_le64(d + 24);
	s->off = off;
	expect = load_le32(d + 72);
	got = adler32(d, 72);
	if (got != expect) {
		err("section descriptor checksum failed at offset %" PRIu64 " (%s)", off, s->type);
		return -1;
	}
	return 0;
}

static int choose_nslots(int jobs) {
	int nw = jobs >= 3 ? jobs - 2 : 0;
	int n;
	if (jobs <= 1) return 1;
	if (nw > 0) n = nw * 2 + 4;
	else n = 8;
	if (n < 2) n = 2;
	if (n > MAX_SLOTS) n = MAX_SLOTS;
	return n;
}

static int alloc_slots(chk_t *c) {
	int i;
	size_t chunk, zcap;
	if (c->nslots > 0) return 0;
	chunk = (size_t)c->sectors_per_chunk * c->bytes_per_sector;
	if (!chunk) chunk = 32768;
	zcap = chunk + 64;
	c->chunk_size = chunk;
	c->raw_cap = chunk;
	c->z_cap = zcap;
	c->nslots = choose_nslots(c->jobs);
	for (i = 0; i < c->nslots; i++) {
		c->slots[i].zbuf = xmemalign(zcap);
		c->slots[i].raw = xmemalign(chunk);
		c->slots[i].state = SLOT_EMPTY;
	}
	return 0;
}

static void free_slots(chk_t *c) {
	int i;
	for (i = 0; i < c->nslots; i++) {
		free(c->slots[i].zbuf);
		free(c->slots[i].raw);
		c->slots[i].zbuf = NULL;
		c->slots[i].raw = NULL;
	}
	c->nslots = 0;
}

/* write() so a pipe (Linux TUI) sees each progress line; fflush as well. */
static void stdout_write(const char *s) {
	size_t n, off = 0;
	if (!s || !s[0]) return;
	n = strlen(s);
	while (off < n) {
		ssize_t w = write(STDOUT_FILENO, s + off, n - off);
		if (w < 0) {
			if (errno == EINTR) continue;
			fputs(s, stdout);
			break;
		}
		if (w == 0) break;
		off += (size_t)w;
	}
	fflush(stdout);
}

static pthread_mutex_t g_status_mx = PTHREAD_MUTEX_INITIALIZER;
static size_t g_live_len;

static int term_cols(void) {
	struct winsize ws;
	int cols = 80;
	if (ioctl(STDOUT_FILENO, TIOCGWINSZ, &ws) == 0 && ws.ws_col > 1)
		cols = (int)ws.ws_col;
	if (cols > LIVE_MAX) cols = LIVE_MAX;
	return cols;
}

/* Wipe a live \r status so the next write is not glued to it. */
static void status_erase(void) {
	char buf[LIVE_MAX + 16];
	size_t used, pad;

	pthread_mutex_lock(&g_status_mx);
	if (!g_live_len) {
		pthread_mutex_unlock(&g_status_mx);
		return;
	}
	used = 0;
	buf[used++] = '\r';
	pad = g_live_len;
	memset(buf + used, ' ', pad);
	used += pad;
	memcpy(buf + used, "\r\033[K", 4);
	used += 4;
	buf[used] = '\0';
	stdout_write(buf);
	g_live_len = 0;
	pthread_mutex_unlock(&g_status_mx);
}

static void overwrite_status(const chk_t *c, const char *msg) {
	char buf[LIVE_MAX + 16];
	size_t n, pad, used, maxn;

	if (!msg) msg = "";
	pthread_mutex_lock(&g_status_mx);
	if (!c->stdout_tty) {
		snprintf(buf, sizeof(buf), "%s\n", msg);
		stdout_write(buf);
		g_live_len = 0;
		pthread_mutex_unlock(&g_status_mx);
		return;
	}
	maxn = (size_t)term_cols();
	if (maxn > 1) maxn--;
	n = strlen(msg);
	if (n > maxn) n = maxn;
	pad = (g_live_len > n) ? g_live_len - n : 0;
	if (n + pad > maxn) pad = maxn - n;
	used = 0;
	buf[used++] = '\r';
	memcpy(buf + used, msg, n);
	used += n;
	if (pad) {
		memset(buf + used, ' ', pad);
		used += pad;
	}
	memcpy(buf + used, "\033[K", 3);
	used += 3;
	buf[used] = '\0';
	stdout_write(buf);
	g_live_len = n;
	pthread_mutex_unlock(&g_status_mx);
}

static void keep_status(const chk_t *c, const char *msg) {
	char buf[PATH_MAX + 32];

	pthread_mutex_lock(&g_status_mx);
	if (c->stdout_tty && g_live_len) {
		char clr[LIVE_MAX + 16];
		size_t used = 0, pad = g_live_len;
		clr[used++] = '\r';
		memset(clr + used, ' ', pad);
		used += pad;
		memcpy(clr + used, "\r\033[K", 4);
		used += 4;
		clr[used] = '\0';
		stdout_write(clr);
		g_live_len = 0;
	}
	if (c->stdout_tty)
		snprintf(buf, sizeof(buf), "\r\033[K%s\n", msg);
	else
		snprintf(buf, sizeof(buf), "%s\n", msg);
	stdout_write(buf);
	g_live_len = 0;
	pthread_mutex_unlock(&g_status_mx);
}

static void print_progress(chk_t *c, int force) {
	struct timespec now;
	double elapsed, remain;
	uint64_t rate, eta_sec, total;
	char t[64], eta[32];
	int pct;
	unsigned long h, min, s;
	time_t sec;

	clock_gettime(CLOCK_MONOTONIC, &now);
	sec = now.tv_sec;
	if (!force) {
		if (c->last_progress && sec - c->last_progress < PROGRESS_INTERVAL)
			return;
		c->last_progress = sec;
	}
	elapsed = (now.tv_sec - c->t0.tv_sec) + (now.tv_nsec - c->t0.tv_nsec) / 1e9;
	if (elapsed <= 0) elapsed = 0.001;
	total = c->media_size ? c->media_size : c->done_bytes;
	rate = (uint64_t)(c->done_bytes / elapsed);
	if (elapsed < PROGRESS_ETA_DELAY)
		remain = -1;
	else if (total && c->done_bytes >= total) remain = 0;
	else if (rate && total > c->done_bytes)
		remain = (double)(total - c->done_bytes) / (double)rate;
	else
		remain = -1;
	pct = total ? (int)((c->done_bytes * 100) / total) : 0;
	if (pct > 100) pct = 100;
	human_bytes_info(t, sizeof(t), c->ewf_size ? c->ewf_size : (total ? total : c->done_bytes));
	if (remain < 0)
		snprintf(eta, sizeof(eta), "--:--:--");
	else {
		eta_sec = (uint64_t)(remain + 0.5);
		h = eta_sec / 3600;
		min = (eta_sec % 3600) / 60;
		s = eta_sec % 60;
		snprintf(eta, sizeof(eta), "%02lu:%02lu:%02lu", h, min, s);
	}
	{
		char sp = SPIN_FRAMES[c->spin_frame & 3];
		char line[160];
		if (!force)
			c->spin_frame++;
		snprintf(line, sizeof(line), "...verified %3d%% of %s, ETA: %s %c", pct, t, eta, sp);
		overwrite_status(c, line);
	}
	fflush(stdout);
}

static void clear_progress(int tty) {
	(void)tty;
	status_erase();
}

static pthread_mutex_t g_progress_mx = PTHREAD_MUTEX_INITIALIZER;
static volatile int g_progress_stop = 0;

static void print_progress_tick(chk_t *c, int force) {
	pthread_mutex_lock(&g_progress_mx);
	print_progress(c, force);
	pthread_mutex_unlock(&g_progress_mx);
}

static void *progress_main(void *arg) {
	chk_t *c = arg;
	print_progress_tick(c, 0);
	while (!g_progress_stop && !g_stop) {
		struct pollfd pfd;
		nfds_t nfd = 0;
		int pr;
		if (g_cancel_r >= 0) {
			pfd.fd = g_cancel_r;
			pfd.events = POLLIN;
			nfd = 1;
		}
		pr = poll(nfd ? &pfd : NULL, nfd, 1000);
		if (g_progress_stop || g_stop) break;
		if (nfd && pr > 0 && (pfd.revents & POLLIN)) {
			char buf[64];
			while (read(g_cancel_r, buf, sizeof buf) > 0) {}
		}
		print_progress_tick(c, 0);
	}
	return NULL;
}

static int start_progress(chk_t *c, pthread_t *th) {
	g_progress_stop = 0;
	if (pthread_create(th, NULL, progress_main, c) != 0)
		return 0;
	return 1;
}

static void stop_progress(pthread_t th, int running) {
	if (!running) return;
	g_progress_stop = 1;
	if (g_cancel_w >= 0) {
		char one = 1;
		(void)write(g_cancel_w, &one, 1);
	}
	pthread_join(th, NULL);
}

/* volume/data: chunk size, sector size, sector count. Needed to size slots. */
static int parse_volume(chk_t *c, FILE *fp, const section_t *s) {
	unsigned char v[VOLUME_SIZE];
	uint32_t got, expect;
	if (s->size < SECTION_DESC_SIZE + VOLUME_SIZE) {
		err("truncated volume section");
		return -1;
	}
	if (read_at(fp, s->off + SECTION_DESC_SIZE, v, VOLUME_SIZE) != 0) {
		err("cannot read volume data");
		return -1;
	}
	expect = load_le32(v + 1048);
	got = adler32(v, 1048);
	if (got != expect) {
		err("volume checksum failed");
		return -1;
	}
	c->chunk_count = load_le32(v + 4);
	c->sectors_per_chunk = load_le32(v + 8);
	c->bytes_per_sector = load_le32(v + 12);
	c->sector_count = load_le64(v + 16);
	if (!c->sectors_per_chunk || !c->bytes_per_sector) {
		err("invalid sectors per chunk or bytes per sector");
		return -1;
	}
	c->media_size = c->sector_count * (uint64_t)c->bytes_per_sector;
	c->have_volume = 1;
	return alloc_slots(c);
}

static void set_fail(chk_t *c, const char *fmt, ...) {
	char msg[STRLEN];
	va_list ap;
	va_start(ap, fmt);
	vsnprintf(msg, sizeof(msg), fmt, ap);
	va_end(ap);
	pthread_mutex_lock(&c->mx);
	if (c->fail) {
		pthread_mutex_unlock(&c->mx);
		return;
	}
	c->fail = 1;
	snprintf(c->fail_msg, sizeof(c->fail_msg), "%s", msg);
	pthread_cond_broadcast(&c->cv_empty);
	pthread_cond_broadcast(&c->cv_read);
	pthread_cond_broadcast(&c->cv_done);
	pthread_mutex_unlock(&c->mx);
	err("%s", msg);
}

static int slot_span(chk_t *c, uint32_t i, slot_t *s) {
	uint32_t e = load_le32(c->table_ent + (size_t)i * 4);
	s->compressed = (e & EWF_TABLE_COMPRESSED) != 0;
	s->off = c->table_first + (e & EWF_TABLE_OFFSET_MASK);
	if (i + 1 < c->table_n) {
		uint32_t e1 = load_le32(c->table_ent + (size_t)(i + 1) * 4);
		s->z_len = (size_t)((e1 & EWF_TABLE_OFFSET_MASK) - (e & EWF_TABLE_OFFSET_MASK));
	} else {
		if (c->table_sectors_end <= s->off) return -1;
		s->z_len = (size_t)(c->table_sectors_end - s->off);
	}
	if (s->z_len == 0 || s->z_len > c->z_cap) return -1;
	return 0;
}

static ssize_t pread_win(chk_t *c, unsigned char *buf, size_t n, uint64_t off) {
	size_t done = 0;
	if (c->src_fd < 0) return -1;
	while (done < n) {
		ssize_t r = pread(c->src_fd, buf + done, n - done, (off_t)(off + done));
		if (r < 0) {
			if (errno == EINTR) {
				if (g_stop) return -1;
				continue;
			}
			return -1;
		}
		if (r == 0) break;
		done += (size_t)r;
	}
	return (ssize_t)done;
}

static size_t window_want(const chk_t *c, uint64_t off) {
	uint64_t end = c->table_sectors_end;
	size_t n = c->win_cap;
	if (!n || off >= end) return 0;
	if (off + n > end) n = (size_t)(end - off);
	return n;
}

static void advise_readahead(chk_t *c, uint64_t off) {
	size_t n = window_want(c, off);
	if (!n || c->src_fd < 0) return;
	posix_fadvise(c->src_fd, (off_t)off, (off_t)n, POSIX_FADV_WILLNEED);
	readahead(c->src_fd, (off_t)off, n);
}

/* --- Read window: keep the next 4 MiB in flight while this window inflates --- */

static void *prefetch_main(void *arg) {
	chk_t *c = arg;
	for (;;) {
		uint64_t off;
		size_t n;
		ssize_t r;
		pthread_mutex_lock(&c->pf_mx);
		while (!c->pf_stop && !g_stop && c->pf_req == UINT64_MAX)
			pthread_cond_wait(&c->pf_cv, &c->pf_mx);
		if (c->pf_stop || g_stop) {
			pthread_mutex_unlock(&c->pf_mx);
			return NULL;
		}
		off = c->pf_req;
		c->pf_req = UINT64_MAX;
		c->win_pf_ready = 0;
		pthread_mutex_unlock(&c->pf_mx);
		n = window_want(c, off);
		r = n ? pread_win(c, c->win_pf, n, off) : -1;
		pthread_mutex_lock(&c->pf_mx);
		c->win_pf_off = off;
		c->win_pf_len = n;
		c->win_pf_fail = (r != (ssize_t)n);
		c->win_pf_ready = 1;
		pthread_cond_signal(&c->pf_cv);
		pthread_mutex_unlock(&c->pf_mx);
	}
}

static void prefetch_request(chk_t *c, uint64_t off) {
	if (!c->pf_on || off >= c->table_sectors_end) return;
	advise_readahead(c, off);
	pthread_mutex_lock(&c->pf_mx);
	c->pf_req = off;
	pthread_cond_signal(&c->pf_cv);
	pthread_mutex_unlock(&c->pf_mx);
}

static void wake_prefetch(chk_t *c) {
	if (!c || !c->pf_on) return;
	pthread_mutex_lock(&c->pf_mx);
	pthread_cond_broadcast(&c->pf_cv);
	pthread_mutex_unlock(&c->pf_mx);
}

static void wake_pipeline(chk_t *c) {
	if (!c || !c->pipe_live) return;
	pthread_mutex_lock(&c->mx);
	if (c->pipe_live) {
		pthread_cond_broadcast(&c->cv_empty);
		pthread_cond_broadcast(&c->cv_read);
		pthread_cond_broadcast(&c->cv_done);
	}
	pthread_mutex_unlock(&c->mx);
}

static chk_t *g_live;
static pthread_mutex_t g_wake_mx = PTHREAD_MUTEX_INITIALIZER;
static pthread_t g_watch_th;
static int g_watch_on;

static void attach_live(chk_t *c) {
	pthread_mutex_lock(&g_wake_mx);
	g_live = c;
	pthread_mutex_unlock(&g_wake_mx);
}

static void detach_live(chk_t *c) {
	pthread_mutex_lock(&g_wake_mx);
	if (g_live == c)
		g_live = NULL;
	pthread_mutex_unlock(&g_wake_mx);
}

static void wake_live(void) {
	pthread_mutex_lock(&g_wake_mx);
	if (g_live) {
		wake_prefetch(g_live);
		wake_pipeline(g_live);
	}
	pthread_mutex_unlock(&g_wake_mx);
}

static void *watch_main(void *arg) {
	(void)arg;
	while (!g_watch_stop) {
		if (g_cancel_r >= 0) {
			struct pollfd pfd;
			int pr;
			pfd.fd = g_cancel_r;
			pfd.events = POLLIN;
			pr = poll(&pfd, 1, 200);
			if (pr > 0 && (pfd.revents & POLLIN)) {
				char buf[32];
				while (read(g_cancel_r, buf, sizeof buf) > 0) {}
			}
		} else
			usleep(200000);
		if (g_stop)
			wake_live();
	}
	return NULL;
}

static void start_watch(void) {
	g_watch_stop = 0;
	if (pthread_create(&g_watch_th, NULL, watch_main, NULL) == 0)
		g_watch_on = 1;
}

static void stop_watch(void) {
	if (!g_watch_on) return;
	g_watch_stop = 1;
	cancel_kick();
	pthread_join(g_watch_th, NULL);
	g_watch_on = 0;
}

static int prefetch_take(chk_t *c, uint64_t off) {
	unsigned char *tmp;
	if (!c->pf_on) return 0;
	pthread_mutex_lock(&c->pf_mx);
	if (!(c->win_pf_ready && c->win_pf_off == off) && c->pf_req != off) {
		pthread_mutex_unlock(&c->pf_mx);
		return 0;
	}
	while (!c->pf_stop && !g_stop && !c->fail &&
	    !(c->win_pf_ready && c->win_pf_off == off))
		pthread_cond_wait(&c->pf_cv, &c->pf_mx);
	if (!(c->win_pf_ready && c->win_pf_off == off) || c->win_pf_fail) {
		pthread_mutex_unlock(&c->pf_mx);
		return 0;
	}
	tmp = c->win;
	c->win = c->win_pf;
	c->win_pf = tmp;
	c->win_off = off;
	c->win_len = c->win_pf_len;
	c->win_pf_ready = 0;
	pthread_mutex_unlock(&c->pf_mx);
	return 1;
}

static int start_prefetch(chk_t *c) {
	c->win_pf = xmemalign(c->win_cap);
	c->pf_req = UINT64_MAX;
	c->pf_stop = 0;
	c->win_pf_ready = 0;
	c->win_pf_fail = 0;
	pthread_mutex_init(&c->pf_mx, NULL);
	pthread_cond_init(&c->pf_cv, NULL);
	if (pthread_create(&c->pf_th, NULL, prefetch_main, c) != 0) {
		free(c->win_pf);
		c->win_pf = NULL;
		pthread_mutex_destroy(&c->pf_mx);
		pthread_cond_destroy(&c->pf_cv);
		return 0;
	}
	c->pf_on = 1;
	return 1;
}

static void stop_prefetch(chk_t *c) {
	if (!c->pf_on) return;
	pthread_mutex_lock(&c->pf_mx);
	c->pf_stop = 1;
	pthread_cond_broadcast(&c->pf_cv);
	pthread_mutex_unlock(&c->pf_mx);
	pthread_join(c->pf_th, NULL);
	pthread_mutex_destroy(&c->pf_mx);
	pthread_cond_destroy(&c->pf_cv);
	free(c->win_pf);
	c->win_pf = NULL;
	c->pf_on = 0;
}

static int init_window(chk_t *c) {
	c->win_cap = READ_WINDOW;
	if (c->z_cap && c->win_cap < c->z_cap)
		c->win_cap = c->z_cap;
	c->win = xmemalign(c->win_cap);
	c->win_off = UINT64_MAX;
	c->win_len = 0;
	c->win_pf = NULL;
	c->pf_on = 0;
	c->src_fd = c->fp ? fileno(c->fp) : -1;
	return 0;
}

static void free_window(chk_t *c) {
	stop_prefetch(c);
	free(c->win);
	c->win = NULL;
	c->win_cap = 0;
	c->win_off = UINT64_MAX;
	c->win_len = 0;
}

static int read_chunk_data(chk_t *c, unsigned char *dst, uint64_t off, size_t n) {
	if (n == 0) return 0;
	if (off < c->win_off || off + n > c->win_off + c->win_len) {
		size_t want = window_want(c, off);
		if (!want || want < n) return -1;
		if (!prefetch_take(c, off)) {
			if (pread_win(c, c->win, want, off) != (ssize_t)want)
				return -1;
			c->win_off = off;
			c->win_len = want;
		}
		if (c->win_off + c->win_len < c->table_sectors_end)
			prefetch_request(c, c->win_off + c->win_len);
		else
			advise_readahead(c, c->win_off + c->win_len);
	}
	memcpy(dst, c->win + (size_t)(off - c->win_off), n);
	return 0;
}

/* Inflate a zlib chunk or check Adler-32 on a raw chunk. */
static const char *decode_slot(slot_t *s, struct libdeflate_decompressor *dec, size_t raw_cap) {
	if (s->compressed) {
		enum libdeflate_result zr;
		zr = libdeflate_zlib_decompress(dec, s->zbuf, s->z_len, s->raw, raw_cap, &s->raw_len);
		if (zr != LIBDEFLATE_SUCCESS || s->raw_len == 0) return "zlib decompress failed";
		return NULL;
	}
	if (s->z_len < 4) return "raw chunk too short";
	s->raw_len = s->z_len - 4;
	if (s->raw_len > raw_cap) return "raw chunk larger than chunk size";
	memcpy(s->raw, s->zbuf, s->raw_len);
	if (load_le32(s->zbuf + s->raw_len) != adler32(s->raw, s->raw_len))
		return "Adler-32 mismatch";
	return NULL;
}

static void consume_decoded(chk_t *c, slot_t *s) {
	md5_update(&c->md5, s->raw, s->raw_len);
	sha256_update(&c->sha256, s->raw, s->raw_len);
	c->done_bytes += s->raw_len;
	c->chunks_seen++;
	print_progress_tick(c, 0);
}

/* Reader loads compressed chunks; workers inflate; hasher updates MD5/SHA-256. */
static void *reader_main(void *arg) {
	chk_t *c = arg;
	uint32_t idx;
	for (idx = 0; idx < c->table_n && !g_stop && !c->fail; idx++) {
		slot_t *s;
		pthread_mutex_lock(&c->mx);
		while (!c->fail && !g_stop && c->slots[idx % (uint32_t)c->nslots].state != SLOT_EMPTY)
			pthread_cond_wait(&c->cv_empty, &c->mx);
		if (c->fail || g_stop) { pthread_mutex_unlock(&c->mx); break; }
		s = &c->slots[idx % (uint32_t)c->nslots];
		s->state = SLOT_BUSY;
		pthread_mutex_unlock(&c->mx);
		if (slot_span(c, idx, s) != 0) {
			set_fail(c, "invalid chunk size at table index %" PRIu32, idx);
			pthread_mutex_lock(&c->mx);
			s->state = SLOT_EMPTY;
			pthread_cond_broadcast(&c->cv_empty);
			pthread_cond_broadcast(&c->cv_read);
			pthread_cond_broadcast(&c->cv_done);
			pthread_mutex_unlock(&c->mx);
			break;
		}
		if (read_chunk_data(c, s->zbuf, s->off, s->z_len) != 0) {
			if (!g_stop)
				set_fail(c, "cannot read chunk at offset %" PRIu64, s->off);
			pthread_mutex_lock(&c->mx);
			s->state = SLOT_EMPTY;
			pthread_cond_broadcast(&c->cv_empty);
			pthread_cond_broadcast(&c->cv_read);
			pthread_cond_broadcast(&c->cv_done);
			pthread_mutex_unlock(&c->mx);
			break;
		}
		pthread_mutex_lock(&c->mx);
		s->state = SLOT_READ;
		pthread_cond_signal(&c->cv_read);
		pthread_mutex_unlock(&c->mx);
	}
	pthread_mutex_lock(&c->mx);
	c->reader_done = 1;
	pthread_cond_broadcast(&c->cv_read);
	pthread_mutex_unlock(&c->mx);
	return NULL;
}

static void *worker_main(void *arg) {
	chk_t *c = arg;
	struct libdeflate_decompressor *dec = libdeflate_alloc_decompressor();
	if (!dec) { set_fail(c, "libdeflate_alloc_decompressor failed"); return NULL; }
	for (;;) {
		int i, found = -1;
		const char *msg;
		pthread_mutex_lock(&c->mx);
		for (;;) {
			if (c->fail) { pthread_mutex_unlock(&c->mx); libdeflate_free_decompressor(dec); return NULL; }
			found = -1;
			{
				int prefer = (int)(c->hash_index % (uint32_t)c->nslots);
				if (c->slots[prefer].state == SLOT_READ) found = prefer;
				else {
					for (i = 0; i < c->nslots; i++) {
						if (c->slots[i].state == SLOT_READ) { found = i; break; }
					}
				}
			}
			if (found >= 0) break;
			if (c->reader_done || g_stop) { pthread_mutex_unlock(&c->mx); libdeflate_free_decompressor(dec); return NULL; }
			pthread_cond_wait(&c->cv_read, &c->mx);
		}
		c->slots[found].state = SLOT_BUSY;
		pthread_mutex_unlock(&c->mx);
		msg = decode_slot(&c->slots[found], dec, c->raw_cap);
		if (msg) {
			set_fail(c, "%s at offset %" PRIu64, msg, c->slots[found].off);
			pthread_mutex_lock(&c->mx);
			c->slots[found].state = SLOT_EMPTY;
			pthread_cond_broadcast(&c->cv_done);
			pthread_mutex_unlock(&c->mx);
			libdeflate_free_decompressor(dec);
			return NULL;
		}
		pthread_mutex_lock(&c->mx);
		c->slots[found].state = SLOT_DONE;
		pthread_cond_signal(&c->cv_done);
		pthread_mutex_unlock(&c->mx);
	}
}

static int process_table_serial(chk_t *c) {
	uint32_t i;
	slot_t *s = &c->slots[0];
	for (i = 0; i < c->table_n; i++) {
		const char *msg;
		if (g_stop) { err("interrupted"); return -1; }
		if (slot_span(c, i, s) != 0) {
			err("invalid chunk size at table index %" PRIu32, i);
			return -1;
		}
		if (read_chunk_data(c, s->zbuf, s->off, s->z_len) != 0) {
			err("cannot read chunk at offset %" PRIu64, s->off);
			return -1;
		}
		msg = decode_slot(s, c->dec, c->raw_cap);
		if (msg) {
			err("%s at offset %" PRIu64, msg, s->off);
			return -1;
		}
		consume_decoded(c, s);
	}
	return 0;
}

static int process_table_threaded(chk_t *c) {
	pthread_t reader, workers[MAX_JOBS];
	int i, nw, wait_state, started = 0;
	uint32_t done;

	nw = c->jobs >= 3 ? c->jobs - 2 : 0;
	if (nw > MAX_JOBS) nw = MAX_JOBS;
	wait_state = nw > 0 ? SLOT_DONE : SLOT_READ;
	c->fail = 0;
	c->reader_done = 0;
	c->hash_index = 0;
	c->fail_msg[0] = '\0';
	for (i = 0; i < c->nslots; i++)
		c->slots[i].state = SLOT_EMPTY;
	pthread_mutex_init(&c->mx, NULL);
	pthread_cond_init(&c->cv_empty, NULL);
	pthread_cond_init(&c->cv_read, NULL);
	pthread_cond_init(&c->cv_done, NULL);
	c->pipe_live = 1;
	if (pthread_create(&reader, NULL, reader_main, c) != 0) {
		err("pthread_create reader");
		c->pipe_live = 0;
		pthread_mutex_destroy(&c->mx);
		pthread_cond_destroy(&c->cv_empty);
		pthread_cond_destroy(&c->cv_read);
		pthread_cond_destroy(&c->cv_done);
		return -1;
	}
	for (i = 0; i < nw; i++) {
		if (pthread_create(&workers[i], NULL, worker_main, c) != 0) {
			set_fail(c, "pthread_create worker");
			break;
		}
		started++;
	}
	for (done = 0; done < c->table_n; done++) {
		slot_t *s;
		int ready;
		pthread_mutex_lock(&c->mx);
		c->hash_index = done;
		s = &c->slots[done % (uint32_t)c->nslots];
		while (!c->fail && s->state != wait_state) {
			if (g_stop && s->state == SLOT_EMPTY) break;
			pthread_cond_wait(wait_state == SLOT_DONE ? &c->cv_done : &c->cv_read, &c->mx);
		}
		ready = (!c->fail && s->state == wait_state);
		if (ready && wait_state == SLOT_READ) s->state = SLOT_BUSY;
		pthread_mutex_unlock(&c->mx);
		if (c->fail || !ready) break;
		if (nw == 0) {
			const char *msg = decode_slot(s, c->dec, c->raw_cap);
			if (msg) {
				set_fail(c, "%s at offset %" PRIu64, msg, s->off);
				break;
			}
		}
		consume_decoded(c, s);
		pthread_mutex_lock(&c->mx);
		s->state = SLOT_EMPTY;
		pthread_cond_signal(&c->cv_empty);
		pthread_mutex_unlock(&c->mx);
	}
	pthread_mutex_lock(&c->mx);
	if (g_stop && !c->fail) c->fail = 1;
	pthread_cond_broadcast(&c->cv_empty);
	pthread_cond_broadcast(&c->cv_read);
	pthread_cond_broadcast(&c->cv_done);
	pthread_mutex_unlock(&c->mx);
	wake_prefetch(c);
	pthread_join(reader, NULL);
	for (i = 0; i < started; i++) pthread_join(workers[i], NULL);
	detach_live(c);
	pthread_mutex_lock(&c->mx);
	c->pipe_live = 0;
	pthread_mutex_unlock(&c->mx);
	pthread_mutex_destroy(&c->mx);
	pthread_cond_destroy(&c->cv_empty);
	pthread_cond_destroy(&c->cv_read);
	pthread_cond_destroy(&c->cv_done);
	if (g_stop && !c->fail_msg[0]) { err("interrupted"); return -1; }
	return c->fail || done != c->table_n ? -1 : 0;
}

/* Walk one table section: offsets + compressed bit, then decode each chunk. */
static int process_table(chk_t *c, FILE *fp, const section_t *s, uint64_t sectors_end) {
	unsigned char hdr[24], foot[4];
	uint32_t n, got, expect;
	uint64_t first, payload;
	unsigned char *ent;
	int rc;

	if (!c->have_volume) {
		err("table section before volume");
		return -1;
	}
	payload = s->off + SECTION_DESC_SIZE;
	if (s->size < SECTION_DESC_SIZE + 24 + 4) {
		err("truncated table section");
		return -1;
	}
	if (read_at(fp, payload, hdr, 24) != 0) {
		err("cannot read table header");
		return -1;
	}
	n = load_le32(hdr);
	first = load_le64(hdr + 8);
	expect = load_le32(hdr + 20);
	got = adler32(hdr, 20);
	if (got != expect) {
		err("table header checksum failed");
		return -1;
	}
	if (n == 0 || n > MAX_TABLE_ENTRIES) {
		err("invalid table entry count %" PRIu32, n);
		return -1;
	}
	if (s->size < SECTION_DESC_SIZE + 24 + 4ULL * n + 4) {
		err("table section shorter than entry count");
		return -1;
	}
	ent = xmalloc((size_t)n * 4);
	if (read_at(fp, payload + 24, ent, (size_t)n * 4) != 0) {
		err("cannot read table entries");
		free(ent);
		return -1;
	}
	if (read_at(fp, payload + 24 + 4ULL * n, foot, 4) != 0) {
		err("cannot read table checksum");
		free(ent);
		return -1;
	}
	expect = load_le32(foot);
	got = adler32(ent, (size_t)n * 4);
	if (got != expect) {
		err("table entry checksum failed");
		free(ent);
		return -1;
	}
	if (alloc_slots(c) != 0) { free(ent); return -1; }
	c->table_ent = ent;
	c->table_n = n;
	c->table_first = first;
	c->table_sectors_end = sectors_end;
	c->fp = fp;
	c->file_pos = UINT64_MAX;
	init_window(c);
	attach_live(c);
	start_prefetch(c);
	{
		slot_t span;
		if (slot_span(c, 0, &span) == 0)
			prefetch_request(c, span.off);
	}
	if (c->jobs <= 1)
		rc = process_table_serial(c);
	else
		rc = process_table_threaded(c);
	detach_live(c);
	free_window(c);
	c->table_ent = NULL;
	c->fp = NULL;
	c->src_fd = -1;
	free(ent);
	return rc;
}

/* Stored MD5 from the hash section (16 bytes + padding + Adler-32). */
static int read_hash(chk_t *c, FILE *fp, const section_t *s) {
	unsigned char h[HASH_SIZE];
	uint32_t got, expect;
	if (s->size < SECTION_DESC_SIZE + HASH_SIZE) {
		err("truncated hash section");
		return -1;
	}
	if (read_at(fp, s->off + SECTION_DESC_SIZE, h, HASH_SIZE) != 0) {
		err("cannot read hash section");
		return -1;
	}
	expect = load_le32(h + 32);
	got = adler32(h, 32);
	if (got != expect) {
		err("hash section checksum failed");
		return -1;
	}
	memcpy(c->stored_md5, h, 16);
	c->have_hash = 1;
	return 0;
}

/* Stored MD5 from the digest section. Must match hash if both exist. */
static int read_digest(chk_t *c, FILE *fp, const section_t *s) {
	unsigned char d[DIGEST_SIZE];
	uint32_t got, expect;
	if (s->size < SECTION_DESC_SIZE + DIGEST_SIZE) {
		err("truncated digest section");
		return -1;
	}
	if (read_at(fp, s->off + SECTION_DESC_SIZE, d, DIGEST_SIZE) != 0) {
		err("cannot read digest section");
		return -1;
	}
	expect = load_le32(d + 76);
	got = adler32(d, 76);
	if (got != expect) {
		err("digest section checksum failed");
		return -1;
	}
	memcpy(c->digest_md5, d, 16);
	c->have_digest = 1;
	return 0;
}

static int open_segment(FILE **fp, const char *base, int number, char *path, size_t pathsz) {
	unsigned char hdr[FILE_HEADER_SIZE];
	uint16_t seg;
	if (segment_path(path, pathsz, base, number) != 0) {
		err("target path too long");
		return -1;
	}
	*fp = fopen(path, "rb");
	if (!*fp) {
		err("cannot open %s: %s", path, strerror(errno));
		return -1;
	}
	setvbuf(*fp, NULL, _IOFBF, 1 << 20);
	posix_fadvise(fileno(*fp), 0, 0, POSIX_FADV_SEQUENTIAL);
	if (read_full(*fp, hdr, FILE_HEADER_SIZE) != 0) {
		err("%s: truncated file header", path);
		return -1;
	}
	if (memcmp(hdr, EWF_SIG, EWF_SIG_LEN) != 0) {
		err("%s: not an EnCase EWF file", path);
		return -1;
	}
	seg = (uint16_t)(hdr[9] | (hdr[10] << 8));
	if (seg != (uint16_t)number) {
		err("%s: segment number is %u, expected %d", path, seg, number);
		return -1;
	}
	return 0;
}

static const char *integrity_str(int rc) {
	return rc == 0 ? "ok" : "corrupt";
}

static const char *md5_match_str(int rc) {
	if (rc == 0) return "yes";
	if (rc == 2) return "no";
	return "not compared";
}

static void json_escape(FILE *f, const char *s) {
	fputc('"', f);
	if (!s) {
		fputc('"', f);
		return;
	}
	for (; *s; s++) {
		unsigned char c = (unsigned char)*s;
		switch (c) {
		case '"': fputs("\\\"", f); break;
		case '\\': fputs("\\\\", f); break;
		case '\b': fputs("\\b", f); break;
		case '\f': fputs("\\f", f); break;
		case '\n': fputs("\\n", f); break;
		case '\r': fputs("\\r", f); break;
		case '\t': fputs("\\t", f); break;
		default:
			if (c < 0x20) fprintf(f, "\\u%04x", c);
			else fputc(c, f);
		}
	}
	fputc('"', f);
}

static int slurp_file(const char *path, char **out, size_t *len) {
	FILE *f;
	char *p = NULL;
	size_t cap = 0, n = 0;

	*out = NULL;
	*len = 0;
	f = fopen(path, "rb");
	if (!f)
		return -1;
	for (;;) {
		size_t r;
		if (n + 4096 > cap) {
			size_t ncap = cap ? cap * 2 : 4096;
			char *q = realloc(p, ncap + 1);
			if (!q) {
				free(p);
				fclose(f);
				return -1;
			}
			p = q;
			cap = ncap;
		}
		r = fread(p + n, 1, cap - n, f);
		n += r;
		if (r == 0)
			break;
	}
	fclose(f);
	if (!p) {
		p = malloc(1);
		if (!p)
			return -1;
	}
	p[n] = '\0';
	*out = p;
	*len = n;
	return 0;
}

static void write_chck_txt_body(FILE *f, const char *image, int rc, int have_hashes,
	const char *md5s, const char *md5c, const char *shac)
{
	fprintf(f, "chckewf %s\n\n", VERSION);
	fprintf(f, "Image: %s\n", image);
	fprintf(f, "Integrity: %s\n", integrity_str(rc));
	fprintf(f, "MD5 hashes match: %s\n", md5_match_str(rc));
	if (have_hashes) {
		fprintf(f, "\n");
		fprintf(f, "MD5 stored:   %s\n", md5s);
		fprintf(f, "MD5 computed: %s\n", md5c);
		if (shac && shac[0])
			fprintf(f, "SHA-256:      %s\n", shac);
	}
	if (g_errbuf[0])
		fprintf(f, "\nError: %s\n", g_errbuf);
}

static void write_chck_json_fields(FILE *f, const char *image, int rc, int have_hashes,
	const char *md5s, const char *md5c, const char *shac, const char *indent)
{
	fprintf(f, "%s\"application\": \"chckewf\",\n", indent);
	fprintf(f, "%s\"version\": ", indent);
	json_escape(f, VERSION);
	fputs(",\n", f);
	fprintf(f, "%s\"image\": ", indent);
	json_escape(f, image);
	fputs(",\n", f);
	fprintf(f, "%s\"integrity\": ", indent);
	json_escape(f, integrity_str(rc));
	fputs(",\n", f);
	fprintf(f, "%s\"md5_hashes_match\": ", indent);
	json_escape(f, md5_match_str(rc));
	if (have_hashes) {
		fputs(",\n", f);
		fprintf(f, "%s\"MD5\": ", indent);
		json_escape(f, md5c);
		fputs(",\n", f);
		fprintf(f, "%s\"MD5_stored\": ", indent);
		json_escape(f, md5s);
		if (shac && shac[0]) {
			fputs(",\n", f);
			fprintf(f, "%s\"SHA-256\": ", indent);
			json_escape(f, shac);
		}
	}
	if (g_errbuf[0]) {
		fputs(",\n", f);
		fprintf(f, "%s\"error\": ", indent);
		json_escape(f, g_errbuf);
	}
	fputc('\n', f);
}

static int write_chck_json_object(FILE *f, const char *image, int rc, int have_hashes,
	const char *md5s, const char *md5c, const char *shac)
{
	fputs("{\n", f);
	write_chck_json_fields(f, image, rc, have_hashes, md5s, md5c, shac, "  ");
	fputs("}\n", f);
	return 0;
}

/* Drop a previous top-level "verification" object so a re-check can replace it. */
static int json_strip_verification(char *buf, size_t *len) {
	char *key, *p, *start, *end;
	int depth = 0, in_str = 0, esc = 0;

	key = strstr(buf, "\"verification\"");
	if (!key)
		return 0;
	start = key;
	while (start > buf && (start[-1] == ' ' || start[-1] == '\t'))
		start--;
	if (start > buf && start[-1] == ',')
		start--;
	p = strchr(key, ':');
	if (!p)
		return -1;
	p++;
	while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r')
		p++;
	if (*p != '{')
		return -1;
	for (; *p; p++) {
		if (in_str) {
			if (esc) esc = 0;
			else if (*p == '\\') esc = 1;
			else if (*p == '"') in_str = 0;
			continue;
		}
		if (*p == '"') {
			in_str = 1;
			continue;
		}
		if (*p == '{') depth++;
		else if (*p == '}') {
			depth--;
			if (depth == 0) {
				end = p + 1;
				memmove(start, end, strlen(end) + 1);
				*len = strlen(buf);
				return 0;
			}
		}
	}
	return -1;
}

static int json_insert_verification(const char *path, const char *image, int rc, int have_hashes,
	const char *md5s, const char *md5c, const char *shac)
{
	char *buf = NULL, *end;
	size_t len = 0;
	FILE *f;
	int rc_ins = -1;

	if (slurp_file(path, &buf, &len) != 0)
		return -1;
	if (json_strip_verification(buf, &len) != 0) {
		free(buf);
		return -1;
	}
	end = buf + len;
	while (end > buf && (end[-1] == ' ' || end[-1] == '\t' || end[-1] == '\n' || end[-1] == '\r'))
		end--;
	if (end == buf || end[-1] != '}') {
		free(buf);
		return -1;
	}
	end--;
	while (end > buf && (end[-1] == ' ' || end[-1] == '\t' || end[-1] == '\n' || end[-1] == '\r'))
		end--;
	f = fopen(path, "wb");
	if (!f) {
		free(buf);
		return -1;
	}
	if (fwrite(buf, 1, (size_t)(end - buf), f) != (size_t)(end - buf))
		goto out;
	if (end > buf && end[-1] != '{' && end[-1] != ',')
		fputc(',', f);
	fputs("\n  \"verification\": {\n", f);
	write_chck_json_fields(f, image, rc, have_hashes, md5s, md5c, shac, "    ");
	fputs("  }\n}\n", f);
	rc_ins = 0;
out:
	if (fclose(f) != 0)
		rc_ins = -1;
	free(buf);
	return rc_ins;
}

static int write_chck_txt(const char *path, const char *image, int rc, int have_hashes,
	const char *md5s, const char *md5c, const char *shac)
{
	FILE *exist, *f;
	int append = 0;

	exist = fopen(path, "rb");
	if (exist) {
		if (fgetc(exist) != EOF)
			append = 1;
		fclose(exist);
	}
	f = fopen(path, "ab");
	if (!f) {
		err("cannot write %s: %s", path, strerror(errno));
		return -1;
	}
	if (append)
		fputc('\n', f);
	write_chck_txt_body(f, image, rc, have_hashes, md5s, md5c, shac);
	if (fclose(f) != 0) {
		err("cannot write %s: %s", path, strerror(errno));
		return -1;
	}
	return 0;
}

static int write_chck_json(const char *path, const char *image, int rc, int have_hashes,
	const char *md5s, const char *md5c, const char *shac)
{
	FILE *exist, *f;
	int have = 0, chck_only = 0;
	char *buf = NULL;
	size_t len = 0;

	exist = fopen(path, "rb");
	if (exist) {
		have = 1;
		fclose(exist);
	}
	if (have && slurp_file(path, &buf, &len) == 0) {
		if (strstr(buf, "\"application\": \"chckewf\"") && !strstr(buf, "\"application\": \"mkewf\"")
		    && !strstr(buf, "\"verification\""))
			chck_only = 1;
		free(buf);
	}
	if (have && !chck_only) {
		if (json_insert_verification(path, image, rc, have_hashes, md5s, md5c, shac) == 0)
			return 0;
	}
	f = fopen(path, "wb");
	if (!f) {
		err("cannot write %s: %s", path, strerror(errno));
		return -1;
	}
	write_chck_json_object(f, image, rc, have_hashes, md5s, md5c, shac);
	if (fclose(f) != 0) {
		err("cannot write %s: %s", path, strerror(errno));
		return -1;
	}
	return 0;
}

static int write_chck_reports(const char *base, int rc, int have_hashes,
	const char *md5s, const char *md5c, const char *shac)
{
	char txt[PATH_MAX], js[PATH_MAX], image[PATH_MAX];

	if (snprintf(txt, sizeof(txt), "%s.txt", base) >= (int)sizeof(txt) ||
	    snprintf(js, sizeof(js), "%s.json", base) >= (int)sizeof(js) ||
	    snprintf(image, sizeof(image), "%s.E01", base) >= (int)sizeof(image)) {
		err("report path too long");
		return -1;
	}
	if (write_chck_txt(txt, image, rc, have_hashes, md5s, md5c, shac) != 0)
		return -1;
	if (write_chck_json(js, image, rc, have_hashes, md5s, md5c, shac) != 0)
		return -1;
	return 0;
}

/* Walk header -> volume/sectors/table/hash/digest/next/done across segments. */
static int verify_image(const char *input, int write_report, int jobs) {
	chk_t c;
	char base[PATH_MAX], path[PATH_MAX];
	FILE *fp = NULL;
	pthread_t progress;
	int seg = 1, finished = 0, rc = 1, have_hashes = 0, progress_on = 0;
	uint64_t pos, sectors_end = 0;
	unsigned char md5[16], sha[32];
	char md5s[40], md5c[40], shac[80], sizeh[64], dur[32];
	struct timespec t1;
	double elapsed;

	memset(&c, 0, sizeof(c));
	md5s[0] = md5c[0] = shac[0] = '\0';
	if (strlen(input) >= sizeof(base)) {
		err("path too long");
		return 1;
	}
	snprintf(base, sizeof(base), "%s", input);
	strip_ewf_ext(base);
	c.ewf_size = ewf_files_size(base);
	if (deposit_source_proof(base) != 0)
		return 1;
	c.jobs = jobs < 1 ? 1 : jobs;
	c.stdout_tty = isatty(STDOUT_FILENO);
	setvbuf(stdout, NULL, _IONBF, 0);
	c.file_pos = UINT64_MAX;
	c.src_fd = -1;
	start_watch();
	c.dec = libdeflate_alloc_decompressor();
	if (!c.dec) { err("libdeflate_alloc_decompressor failed"); goto out; }
	md5_init(&c.md5);
	sha256_init(&c.sha256);
	clock_gettime(CLOCK_MONOTONIC, &c.t0);

	printf("chckewf %s\n\n", VERSION);
	printf("Using %d thread%s\n\n", c.jobs, c.jobs == 1 ? "" : "s");
	if (open_segment(&fp, base, seg, path, sizeof(path)) != 0) goto out;
	{
		char line[PATH_MAX + 16];
		snprintf(line, sizeof(line), "Verifying %s", path);
		keep_status(&c, line);
	}
	progress_on = start_progress(&c, &progress);
	pos = FILE_HEADER_SIZE;

	while (!g_stop && !finished) {
		section_t s;
		if (read_section(fp, pos, &s) != 0) goto out;
		if (type_is(s.type, "volume") || type_is(s.type, "data")) {
			if (!c.have_volume && parse_volume(&c, fp, &s) != 0) goto out;
		} else if (type_is(s.type, "sectors")) {
			if (s.size < SECTION_DESC_SIZE) {
				err("invalid sectors section size");
				goto out;
			}
			sectors_end = s.off + s.size;
		} else if (type_is(s.type, "table")) {
			if (process_table(&c, fp, &s, sectors_end) != 0) goto out;
		} else if (type_is(s.type, "table2")) {
			/* checksum already validated in read_section; entries checked via table */
		} else if (type_is(s.type, "hash")) {
			if (read_hash(&c, fp, &s) != 0) goto out;
		} else if (type_is(s.type, "digest")) {
			if (read_digest(&c, fp, &s) != 0) goto out;
		} else if (type_is(s.type, "next")) {
			fclose(fp);
			fp = NULL;
			seg++;
			if (open_segment(&fp, base, seg, path, sizeof(path)) != 0) goto out;
			{
				char line[PATH_MAX + 16];
				snprintf(line, sizeof(line), "Verifying %s", path);
				keep_status(&c, line);
			}
			pos = FILE_HEADER_SIZE;
			sectors_end = 0;
			continue;
		} else if (type_is(s.type, "done")) {
			finished = 1;
			break;
		}
		if (s.next == s.off) {
			err("section chain stops without done at offset %" PRIu64, s.off);
			goto out;
		}
		pos = s.next;
	}
	if (g_stop) { err("interrupted"); goto out; }
	if (!finished) { err("image does not end with a done section"); goto out; }
	if (!c.have_volume) { err("no volume section"); goto out; }
	if (!c.have_hash && !c.have_digest) { err("no MD5 stored in image"); goto out; }
	if (c.have_hash && c.have_digest && memcmp(c.stored_md5, c.digest_md5, 16) != 0) {
		err("stored MD5 in hash and digest sections differ");
		goto out;
	}
	if (!c.have_hash) memcpy(c.stored_md5, c.digest_md5, 16);
	if (c.chunk_count && c.chunks_seen != c.chunk_count) {
		err("chunk count is %" PRIu32 ", volume says %" PRIu32, c.chunks_seen, c.chunk_count);
		goto out;
	}
	md5_final(&c.md5, md5);
	sha256_final(&c.sha256, sha);
	clock_gettime(CLOCK_MONOTONIC, &t1);
	elapsed = (t1.tv_sec - c.t0.tv_sec) + (t1.tv_nsec - c.t0.tv_nsec) / 1e9;
	hex_digest(md5s, sizeof(md5s), c.stored_md5, 16);
	hex_digest(md5c, sizeof(md5c), md5, 16);
	hex_digest(shac, sizeof(shac), sha, 32);
	have_hashes = 1;
	if (memcmp(md5, c.stored_md5, 16) != 0) {
		err("MD5 mismatch");
		err("stored:   %s", md5s);
		err("computed: %s", md5c);
		rc = 2;
		goto out;
	}
	human_bytes(sizeh, sizeof(sizeh), c.done_bytes);
	human_duration(dur, sizeof(dur), elapsed);
	stop_progress(progress, progress_on);
	progress_on = 0;
	clear_progress(c.stdout_tty);
	printf("Image is OK\n\n");
	printf("Image: %s.E01%s\n", base, seg > 1 ? " (+ further segments)" : "");
	printf("Format: EnCase 6\n");
	printf("Media size: %s (%" PRIu64 " bytes)\n", sizeh, c.done_bytes);
	printf("Sectors per chunk: %" PRIu32 "\n", c.sectors_per_chunk);
	printf("Bytes per sector: %" PRIu32 "\n", c.bytes_per_sector);
	printf("Chunks: %" PRIu32 "\n", c.chunks_seen);
	printf("Segments: %d\n", seg);
	printf("Verify took: %s\n\n", dur);
	printf("MD5 stored:   %s\n", md5s);
	printf("MD5 computed: %s\n", md5c);
	printf("SHA-256:      %s\n", shac);
	rc = 0;
out:
	stop_progress(progress, progress_on);
	if (rc)
		clear_progress(c.stdout_tty);
	detach_live(&c);
	stop_watch();
	if (fp) fclose(fp);
	if (c.dec) libdeflate_free_decompressor(c.dec);
	free_slots(&c);
	(void)write_report;
	if (write_chck_reports(base, rc, have_hashes, md5s, md5c, shac) != 0 && rc == 0)
		rc = 1;
	if (deposit_source_proof(base) != 0 && rc == 0)
		rc = 1;
	return rc;
}

int main(int argc, char **argv) {	/* parse image path, verify, append .txt/.json */
	int i, write_report = 0, jobs;
	const char *image = NULL;
	if (argv[0] && argv[0][0])
		snprintf(g_argv0, sizeof(g_argv0), "%s", argv[0]);
	g_errbuf[0] = '\0';
	jobs = default_jobs();
	setup_cancel();
	for (i = 1; i < argc; i++) {
		if (strcmp(argv[i], "-h") == 0 || strcmp(argv[i], "--help") == 0) { help(); return 0; }
		if (strcmp(argv[i], "-V") == 0) { printf("chckewf %s\n", VERSION); return 0; }
		if (strcmp(argv[i], "-w") == 0) { write_report = 1; continue; }
		if (strcmp(argv[i], "-j") == 0) {
			if (i + 1 >= argc) { err("option -j requires an argument"); return 1; }
			jobs = parse_jobs(argv[++i]);
			if (jobs < 0) return 1;
			continue;
		}
		if (argv[i][0] == '-') { err("unknown option: %s", argv[i]); return 1; }
		if (image) { err("unexpected argument: %s", argv[i]); return 1; }
		image = argv[i];
	}
	if (!image) { help(); return 1; }
	{
		int rc = verify_image(image, write_report, jobs);
		if (g_cancel_r >= 0) close(g_cancel_r);
		if (g_cancel_w >= 0) close(g_cancel_w);
		return rc;
	}
}
