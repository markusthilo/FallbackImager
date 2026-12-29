/* mkewf */
/* Written for Linux + gcc */
/* Author: Markus Thilo */
/* E-mail: markus.thilo@proton.me */
/* License: MIT */
/*
 * Acquire a file or block device as EnCase 6 EWF/E01.
 *
 * This file is the acquire tool and, when deposited next to an image,
 * the forensic proof of how that image was written. It does not link
 * libewf. Chunks are zlib-wrapped with libdeflate. A chunk that does
 * not shrink is stored raw. MD5 of the acquired bytes is written into
 * the EWF hash and digest sections. SHA-256 of the same bytes is
 * always computed and recorded in <target>.txt / <target>.json
 * (EnCase 6 has no SHA-256 field).
 *
 * Pipeline: reader -> compressors -> writer. -j is the total thread
 * count (default max(3, nproc/2); -j 0 selects that). Slot RAM is
 * capped at 1/4 of MemAvailable. A 4 MiB prefetch window overlaps the
 * next read with compression.
 *
 * Every run writes this running binary, this source and LICENSE into
 * <target>.progs.zip next to the E?? files, using the original names
 * (mkewf, mkewf.c, LICENSE). Source is linked into the binary
 * (see make-bin.sh / fallbackimager/utils/embed-proof.py). LICENSE is
 * taken from next to this binary, or from the built-in copy if that
 * file is missing.
 *
 * EnCase 6 on-disk layout (one segment file):
 *   13-byte file header
 *     bytes 0-7  signature EVF 0x09 0x0d 0x0a 0xff 0x00
 *     byte  8    0x01
 *     bytes 9-10 little-endian segment number (1 = .E01)
 *     bytes 11-12 0
 *   then a chain of 76-byte section descriptors:
 *     bytes 0-15  type, NUL padded (header, volume, sectors, table,
 *                 table2, hash, digest, error2, next, done)
 *     bytes 16-23 little-endian offset of the next descriptor
 *     bytes 24-31 little-endian size of this section including the
 *                 descriptor
 *     bytes 72-75 Adler-32 of the first 72 bytes
 *   header / header2  zlib-compressed UTF-16LE case text
 *   volume / data     1052-byte media description (chunk size, sector
 *                     size, sector count, GUID, media type/flags)
 *   sectors           concatenated chunks (zlib or raw)
 *   table / table2    chunk count, base offset, then one LE32 per
 *                     chunk: bits 0-30 = offset from first chunk,
 *                     bit 31 set = zlib. table2 is a copy of table.
 *   hash              16-byte MD5, padding, signature, Adler-32
 *   digest            16-byte MD5 again (EnCase 6 stores MD5 only)
 *   error2            optional read-error ranges in sector units
 *   next              more segments follow; done = last segment
 *
 * Segment names: 1..99 -> .E01 .. .E99, then .EAA, .EAB, ...
 *
 * This file:
 *   cancel / forensic proof zip
 *   built-in MD5 and SHA-256 (no OpenSSL)
 *   CLI
 *   EWF section writers
 *   read / compress / write pipeline
 *   sidecar log/json and main()
 *
 * Build with ./make-bin.sh (embeds this source; links libdeflate statically).
 */

#define _GNU_SOURCE

const char *VERSION = "1.2.0_2026-12-29";

#include <ctype.h>
#include <dirent.h>
#include <endian.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <libdeflate.h>
#include <limits.h>
#include <linux/fs.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/time.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

/* EnCase 6 on-disk sizes. Segment names are <target>.E01, .E02, ... */
#define EWF_SIG			"EVF\x09\x0d\x0a\xff\x00"
#define EWF_SIG_LEN		8
#define SECTION_DESC_SIZE	76
#define VOLUME_SIZE		1052
#define HASH_SIZE		36
#define DIGEST_SIZE		80
#define ERROR2_HEADER_SIZE	520
#define FILE_HEADER_SIZE	13
#define MAX_TABLE_ENTRIES	16375	/* EnCase 6 table section limit */
#define MAX_JOBS		256
#define MAX_SLOTS		256
#define RAM_SLOT_FRACTION	4	/* use at most 1/4 of MemAvailable for chunk buffers */
#define MAX_ERRORS		65536
#define STRLEN			4096
#define IO_BUF_SIZE		(2u << 20)
#define READ_WINDOW		(4u << 20)	/* prefetch window; next 4 MiB while this one compresses */
#define ADVISE_CHUNKS		64
#define BLK_READAHEAD_SECT	16384	/* 8 MiB kernel readahead on block devices */
#define PROGRESS_INTERVAL	1	/* seconds between progress flushes */
#define PROGRESS_ETA_DELAY	60	/* seconds before ETA is shown */
#define SPIN_FRAMES		"-/|\\"
#define LIVE_MAX		512	/* one terminal row; never wrap a live status line */

/* Pipeline slot: empty -> raw (read) -> busy (compress) -> done (write) */
#define SLOT_EMPTY	0
#define SLOT_RAW	1
#define SLOT_BUSY	2
#define SLOT_DONE	3

#define MEDIA_REMOVABLE	0x00
#define MEDIA_FIXED	0x01
#define MEDIA_OPTICAL	0x03
#define MEDIA_MEMORY	0x10

#define FLAG_IMAGE	0x01
#define FLAG_PHYSICAL	0x02

/* Table entry: bits 0-30 = offset from table base, bit 31 set = zlib chunk */
#define EWF_TABLE_COMPRESSED	0x80000000u
#define EWF_TABLE_OFFSET_MASK	0x7fffffffu

/* Ctrl+C / SIGTERM: set g_stop and wake threads blocked on cond/pipe. */
static volatile sig_atomic_t g_stop = 0;	/* Ctrl+C / SIGTERM: stop the pipeline */
static volatile sig_atomic_t g_sig = 0;	/* signal number for the exit code */
static int g_cancel_r = -1, g_cancel_w = -1;	/* pipe to wake blocking reads */
static char g_argv0[PATH_MAX];		/* argv[0] if /proc/self/exe is missing */
static char g_proof_target[PATH_MAX];	/* image base; die() writes proof here */
static int g_in_die;			/* stop die() from recursing into proof copy */

extern const unsigned char g_proof_src[];
extern const unsigned int g_proof_src_len;
extern const unsigned char g_proof_license[];
extern const unsigned int g_proof_license_len;

static int write_proof_files(const char *target);
static void status_erase(void);
static void give_to_invoker(const char *path);

/* Wake threads blocked in poll() so they see g_stop. */
static void cancel_kick(void) {
	char c = 1;
	if (g_cancel_w >= 0)
		(void)write(g_cancel_w, &c, 1);
}

/* First SIGINT/SIGTERM: request a clean stop. A second hit uses the default. */
static void on_signal(int sig) {
	g_stop = 1;
	g_sig = (sig_atomic_t)sig;
	cancel_kick();
	signal(sig, SIG_DFL);
}

/* Print the error, leave proof files next to the target, then exit. */
static void die(const char *fmt, ...) {
	va_list ap;
	status_erase();
	fputs("mkewf: ", stdout);
	va_start(ap, fmt);
	vfprintf(stdout, fmt, ap);
	va_end(ap);
	fputc('\n', stdout);
	fflush(stdout);
	if (!g_in_die && g_proof_target[0]) {
		g_in_die = 1;
		write_proof_files(g_proof_target);
	}
	exit(1);
}

/* Resolve this process image: /proc/self/exe, then argv[0] / PATH. */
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

/* Write mkewf, mkewf.c and LICENSE into <target>.progs.zip. */
static int write_proof_files(const char *target) {
	char exe[PATH_MAX], zip[PATH_MAX];
	const char *base = (target && target[0]) ? target : "image";
	const char *exe_name;

	if (base[0])
		snprintf(g_proof_target, sizeof(g_proof_target), "%s", base);
	if (snprintf(zip, sizeof(zip), "%s.progs.zip", base) >= (int)sizeof(zip))
		return -1;
	if (self_exe(exe, sizeof(exe)) != 0)
		snprintf(exe, sizeof(exe), "/proc/self/exe");
	exe_name = proof_zip_basename(exe, "mkewf");
	if (write_progs_zip(zip, exe, exe_name, "mkewf.c",
			g_proof_src, g_proof_src_len) != 0)
		return -1;
	give_to_invoker(zip);
	return 0;
}

static void deposit_source_proof(const char *target) {
	if (write_proof_files(target) != 0)
		die("cannot write %s.progs.zip", (target && target[0]) ? target : "image");
}

/* malloc that exits on failure. Forensic runs must not continue half-done. */
static void *xmalloc(size_t n) {
	void *p = malloc(n);
	if (!p) die("out of memory");
	return p;
}

static void *xmemalign(size_t n) {
	void *p = NULL;
	size_t sz = n ? n : 1;
	sz = (sz + 63u) & ~(size_t)63u;
	if (posix_memalign(&p, 64, sz) != 0) die("out of memory");
	return p;
}

static char *xstrdup(const char *s) {
	char *p = strdup(s ? s : "");
	if (!p) die("out of memory");
	return p;
}

/* EWF header text is one line: turn tab/CR/LF into spaces. */
static void sanitize(char *s) {
	if (!s) return;
	for (; *s; s++)
		if (*s == '\t' || *s == '\n' || *s == '\r') *s = ' ';
}

/* EnCase 6 integers are little-endian. */
static void store_le16(unsigned char *p, uint16_t v) {
	p[0] = (unsigned char)(v);
	p[1] = (unsigned char)(v >> 8);
}

static void store_le32(unsigned char *p, uint32_t v) {
	p[0] = (unsigned char)(v);
	p[1] = (unsigned char)(v >> 8);
	p[2] = (unsigned char)(v >> 16);
	p[3] = (unsigned char)(v >> 24);
}

static void store_le64(unsigned char *p, uint64_t v) {
	store_le32(p, (uint32_t)v);
	store_le32(p + 4, (uint32_t)(v >> 32));
}

/* Adler-32 as used on EWF section descriptors, tables and raw chunks. */
static uint32_t adler32(const void *data, size_t n) {
	return libdeflate_adler32(1, data, n);
}

/* --- MD5 / SHA-1 / SHA-256 (no OpenSSL; compression stays libdeflate-only) --- */

static uint32_t rol32(uint32_t x, int k) { return (x << k) | (x >> (32 - k)); }
static uint32_t ror32(uint32_t x, int k) { return (x >> k) | (x << (32 - k)); }

static uint32_t load_le32(const unsigned char *p) {
	return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static uint32_t load_be32(const unsigned char *p) {
	return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}
static void store_be32_bytes(unsigned char *p, uint32_t v) {
	p[0] = (unsigned char)(v >> 24);
	p[1] = (unsigned char)(v >> 16);
	p[2] = (unsigned char)(v >> 8);
	p[3] = (unsigned char)v;
}

/* Built-in RFC 1321 MD5 and FIPS 180-4 SHA-256. No OpenSSL. */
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

/* Progress / log: 16384 -> "16.0 KiB". */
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

static const char *media_type_name(int t) {
	switch (t) {
	case MEDIA_REMOVABLE: return "removable";
	case MEDIA_OPTICAL: return "optical";
	case MEDIA_MEMORY: return "memory";
	default: return "fixed";
	}
}

/* Parse -S: bytes, KiB/MiB/GiB/TiB, or KB/MB/GB/TB. */
static uint64_t parse_size(const char *s) {
	char *end = NULL;
	char unit[8];
	double v = strtod(s, &end);
	uint64_t mul = 1;
	size_t i, n;
	if (end == s || v < 0) die("invalid size: %s", s);
	while (*end == ' ') end++;
	if (*end == '\0') return (uint64_t)(v + 0.5);
	n = strlen(end);
	if (n >= sizeof(unit)) die("invalid size: %s", s);
	for (i = 0; i < n; i++) unit[i] = (char)tolower((unsigned char)end[i]);
	unit[n] = '\0';
	if (strcmp(unit, "b") == 0) mul = 1;
	else if (strcmp(unit, "k") == 0 || strcmp(unit, "kib") == 0 || strcmp(unit, "ki") == 0) mul = 1024ULL;
	else if (strcmp(unit, "m") == 0 || strcmp(unit, "mib") == 0 || strcmp(unit, "mi") == 0) mul = 1024ULL * 1024ULL;
	else if (strcmp(unit, "g") == 0 || strcmp(unit, "gib") == 0 || strcmp(unit, "gi") == 0) mul = 1024ULL * 1024ULL * 1024ULL;
	else if (strcmp(unit, "t") == 0 || strcmp(unit, "tib") == 0 || strcmp(unit, "ti") == 0) mul = 1024ULL * 1024ULL * 1024ULL * 1024ULL;
	else if (strcmp(unit, "kb") == 0) mul = 1000ULL;
	else if (strcmp(unit, "mb") == 0) mul = 1000ULL * 1000ULL;
	else if (strcmp(unit, "gb") == 0) mul = 1000ULL * 1000ULL * 1000ULL;
	else if (strcmp(unit, "tb") == 0) mul = 1000ULL * 1000ULL * 1000ULL * 1000ULL;
	else die("invalid size: %s", s);
	return (uint64_t)(v * (double)mul + 0.5);
}

static int cpu_count(void) {
	long n = sysconf(_SC_NPROCESSORS_ONLN);
	return n < 1 ? 1 : (int)n;
}

/* Default -j: half the CPUs, at least 3 (reader + worker + writer). */
static int default_jobs(void) {
	int n = cpu_count() / 2;
	if (n < 3) n = 3;
	if (n > MAX_JOBS) n = MAX_JOBS;
	return n;
}

/* -j N, -j 0 (auto), or -j /n (CPUs divided by n). */
static int parse_jobs(const char *s) {
	int nproc = cpu_count();
	long j;
	if (s[0] == '/') {
		long d = strtol(s + 1, NULL, 10);
		if (d < 1) die("invalid jobs: %s", s);
		j = nproc / d;
	} else {
		j = strtol(s, NULL, 10);
	}
	if (j < 0) die("invalid jobs: %s", s);
	if (j == 0) return default_jobs();
	if (j > nproc) {
		printf("mkewf: warning: -j %ld exceeds CPU threads (%d)\n", j, nproc);
		fflush(stdout);
	}
	if (j > MAX_JOBS) j = MAX_JOBS;
	return (int)j;
}

/* Linux MemAvailable, else half of MemTotal. Caps pipeline RAM. */
static uint64_t mem_available(void) {
	FILE *f = fopen("/proc/meminfo", "r");
	char line[256];
	uint64_t avail = 0, total = 0, kb;
	if (!f) return 256ULL << 20;
	while (fgets(line, sizeof(line), f)) {
		if (sscanf(line, "MemAvailable: %" SCNu64, &kb) == 1) avail = kb * 1024ULL;
		else if (sscanf(line, "MemTotal: %" SCNu64, &kb) == 1) total = kb * 1024ULL;
	}
	fclose(f);
	if (avail) return avail;
	if (total) return total / 2;
	return 256ULL << 20;
}

/* Cap in-flight chunk buffers to a fraction of RAM. */
static int choose_nslots(uint64_t chunk_size, int n_compress, int serial, int need_out) {
	uint64_t ram = mem_available();
	uint64_t budget = ram / RAM_SLOT_FRACTION;
	uint64_t slot_sz = chunk_size + 64;
	uint64_t extra = (uint64_t)n_compress * 512ULL * 1024ULL;
	int n, want, min_slots;
	if (need_out) slot_sz += chunk_size;
	min_slots = serial ? 1 : 2;
	if (budget < 8ULL << 20) budget = 8ULL << 20;
	if (ram && budget > ram / 2) budget = ram / 2;
	if (extra + (uint64_t)min_slots * slot_sz > budget) extra = 0;
	if (slot_sz == 0 || budget <= extra) n = min_slots;
	else n = (int)((budget - extra) / slot_sz);
	if (n < min_slots) n = min_slots;
	if (ram && (uint64_t)min_slots * slot_sz > ram / 2)
		die("chunk buffers exceed available RAM (need %" PRIu64 " B for %d slot(s), MemAvailable %" PRIu64 " B)",
			(uint64_t)min_slots * slot_sz, min_slots, ram);
	if (serial) want = 1;
	else if (n_compress > 0) want = n_compress * 2 + 4;
	else want = 8;
	if (want < min_slots) want = min_slots;
	if (n > want) n = want;
	if (n > MAX_SLOTS) n = MAX_SLOTS;
	return n;
}

/* EWF hash section padding: 8 random bytes (EnCase 6 layout). */
static void fill_random(void *buf, size_t n) {
	int fd = open("/dev/urandom", O_RDONLY);
	if (fd < 0) die("cannot open /dev/urandom: %s", strerror(errno));
	size_t got = 0;
	while (got < n) {
		ssize_t r = read(fd, (unsigned char *)buf + got, n - got);
		if (r <= 0) die("cannot read /dev/urandom");
		got += (size_t)r;
	}
	close(fd);
}

/* Random 16-byte volume GUID stored in the EWF volume section. */
static void make_guid(unsigned char guid[16]) {
	fill_random(guid, 16);
	guid[6] = (unsigned char)((guid[6] & 0x0f) | 0x40);
	guid[8] = (unsigned char)((guid[8] & 0x3f) | 0x80);
}

/* EWF header/header2 body is UTF-16LE. Input is ASCII case text. */
static size_t utf16le_from_ascii(unsigned char *dst, size_t dstsz, const char *src) {
	size_t n = 0;
	if (dstsz < 4) return 0;
	dst[n++] = 0xff;
	dst[n++] = 0xfe;
	for (; *src && n + 2 <= dstsz; src++) {
		dst[n++] = (unsigned char)*src;
		dst[n++] = 0;
	}
	if (n + 2 <= dstsz) {
		dst[n++] = 0;
		dst[n++] = 0;
	}
	return n;
}

/* One read-error range stored in the EWF error2 section (sector units). */
typedef struct {
	uint32_t start_sector;
	uint32_t number_of_sectors;
} ewf_error_t;

/* One chunk in the pipeline ring. raw is source data; out is zlib if smaller. */
typedef struct {
	int state;
	size_t raw_len;
	unsigned char *raw;
	unsigned char *out;
	size_t out_len;
	int compressed;
	uint32_t raw_adler;	/* for uncompressed chunks (EWF stores Adler-32) */
} slot_t;

/* CLI / header fields. target is the path without .E01. */
typedef struct {
	char *source;
	char *target;
	char *case_number;
	char *evidence_number;
	char *description;
	char *examiner;
	char *notes;
	int compression;	/* libdeflate 0..12; 0 = store raw */
	int jobs;		/* total threads; 0 = auto */
	int media_type;
	int media_flags;
	int retries;
	uint32_t sectors_per_chunk;
	uint32_t bytes_per_sector;
	int segment_div;	/* -S /n: split image into n segments */
	uint64_t segment_size;
	char *model;
	char *serial;
} opts_t;

/* Disk / partition identity written to the sidecar txt and json. */
typedef struct {
	char vendor[128];
	char revision[64];
	char wwn[128];
	char bus[32];
	char source_kind[16];	/* disk, partition, file */
	char parent[256];
	char partition_number[16];
	char partition_table[16];
	char partition_label[128];
	char partition_uuid[80];
	char partition_type[80];
	char label[128];
	char filesystem[64];
	char uuid[80];
	char volume_serial[32];
} devinfo_t;

/* Live acquire state: source, pipeline ring, current segment, hashes. */
typedef struct {
	opts_t o;
	devinfo_t dev;
	int src_fd;
	int is_blk;
	uint64_t media_size;
	uint64_t acquire_size;
	uint64_t chunk_size;
	uint64_t chunk_count;
	uint64_t sector_count;
	unsigned char guid[16];
	unsigned char volume[VOLUME_SIZE];
	time_t started;
	struct timespec t0;
	FILE *logf;
	FILE *jsonf;
	_Atomic uint64_t done_bytes;
	int stdout_tty;
	int spin_frame;
	time_t last_progress;
	volatile int progress_stop;
	pthread_mutex_t progress_mx;
	pthread_cond_t progress_cv;
	int cancelled;
	volatile int pipe_live;
	uint64_t volume_off;

	int nslots;
	slot_t slots[MAX_SLOTS];
	pthread_mutex_t mx;
	pthread_cond_t cv_empty;
	pthread_cond_t cv_raw;
	pthread_cond_t cv_done;
	uint64_t read_index;
	uint64_t write_index;
	int reader_done;
	int fail;
	char fail_msg[STRLEN];

	md5_ctx md5;
	sha256_ctx sha256;
	unsigned char md5_sum[16];
	unsigned char sha256_sum[32];

	ewf_error_t *errors;
	uint32_t nerrors;
	uint32_t errors_cap;

	FILE *fp;
	int seg_no;
	uint64_t pos;
	uint64_t sectors_desc_off;
	uint64_t first_chunk_off;
	uint32_t table_count;
	uint32_t *table;
	int sectors_open;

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
	int have_ra;
	unsigned long old_ra;
} mkewf_t;

/* --- CLI, cancel, and EWF writers --- */

/* SIGINT/SIGTERM plus a self-pipe so blocking reads wake up. */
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

static void wake_pipeline(mkewf_t *m) {
	if (!m || !m->pipe_live) return;
	pthread_mutex_lock(&m->mx);
	if (m->pipe_live) {
		pthread_cond_broadcast(&m->cv_empty);
		pthread_cond_broadcast(&m->cv_raw);
		pthread_cond_broadcast(&m->cv_done);
	}
	pthread_mutex_unlock(&m->mx);
}

static void set_fail(mkewf_t *m, const char *fmt, ...) {
	va_list ap;
	pthread_mutex_lock(&m->mx);
	if (!m->fail) {
		m->fail = 1;
		va_start(ap, fmt);
		vsnprintf(m->fail_msg, sizeof(m->fail_msg), fmt, ap);
		va_end(ap);
		pthread_cond_broadcast(&m->cv_empty);
		pthread_cond_broadcast(&m->cv_raw);
		pthread_cond_broadcast(&m->cv_done);
	}
	pthread_mutex_unlock(&m->mx);
}

static void log_line(mkewf_t *m, const char *fmt, ...) {
	va_list ap;
	if (!m->logf) return;
	va_start(ap, fmt);
	vfprintf(m->logf, fmt, ap);
	va_end(ap);
	fputc('\n', m->logf);
	fflush(m->logf);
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

static void json_key_str(FILE *f, const char *key, const char *val) {
	fprintf(f, "  \"%s\": ", key);
	json_escape(f, val ? val : "");
	fputs(",\n", f);
}

static void json_key_u64(FILE *f, const char *key, uint64_t val) {
	fprintf(f, "  \"%s\": %" PRIu64 ",\n", key, val);
}

static void json_key_u32(FILE *f, const char *key, uint32_t val) {
	fprintf(f, "  \"%s\": %" PRIu32 ",\n", key, val);
}

static void json_key_int(FILE *f, const char *key, int val) {
	fprintf(f, "  \"%s\": %d,\n", key, val);
}

static void compression_level_str(int level, char *buf, size_t bufsz) {
	if (level <= 0) snprintf(buf, bufsz, "none");
	else if (level < 7) snprintf(buf, bufsz, "fast (libdeflate %d)", level);
	else snprintf(buf, bufsz, "best (libdeflate %d)", level);
}

static void help(void) {
	printf(
		"           _                  __\n"
		" _ __ ___ | | _______      __/ _|\n"
		"| '_ ` _ \\| |/ / _ \\ \\ /\\ / / |_\n"
		"| | | | | |   <  __/\\ V  V /|  _|\n"
		"|_| |_| |_|_|\\_\\___| \\_/\\_/ |_|\n"
		"\n"
		"v%s\n"
		"\n"
		"Acquire a file or block device as EnCase 6 EWF/E01. Does not use libewf.\n"
		"Chunks use libdeflate zlib. Incompressible chunks are stored raw.\n"
		"MD5 is stored in the image. SHA-256 is written to <target>.txt and,\n"
		"on success, <target>.json (EnCase 6 has no SHA-256 field).\n"
		"\n"
		"Every run writes this running binary, mkewf.c and LICENSE into\n"
		"<target>.progs.zip next to the E?? files, using those original\n"
		"names inside the zip. The zip stays if the run fails or is cancelled.\n"
		"Source is linked into the binary.\n"
		"\n"
		"Ctrl+C / SIGTERM stop the acquire. A second signal kills the process.\n"
		"\n"
		"Usage:\n"
		"mkewf [ -b number_of_sectors ] [ -c compression_level ]\n"
		"      [ -C case_number ] [ -D description ] [ -e examiner_name ]\n"
		"      [ -E evidence_number ] [ -j jobs ]\n"
		"      [ -m media_type ] [ -N notes ]\n"
		"      [ -P bytes_per_sector ] [ -r read_error_retries ]\n"
		"      [ -S segment_file_size ] [ -t target ] [ -hsV ] source\n"
		"\n"
		"    source: the source file or block device\n"
		"                             EWF media flags are physical for a block device\n"
		"                             and logical for a file\n"
		"\n"
		"OPTIONS:\n"
		"    -b number_of_sectors     specify the number of sectors to read at once\n"
		"                             (per chunk), options: 16, 32, 64 (default), 128,\n"
		"                             256, 512, 1024, 2048, 4096, 8192, 16384 or 32768\n"
		"    -c compression_level     libdeflate 0..12 (incompressible stays raw):\n"
		"                             0=none (store uncompressed),\n"
		"                             1=fastest, 2-5=fast, 6=default,\n"
		"                             7-9=high (zlib range), 10-12=ultra/slowest\n"
		"    -C case_number           specify the case number\n"
		"    -D description           specify the description\n"
		"    -e examiner_name         specify the examiner name\n"
		"    -E evidence_number       specify the evidence number\n"
		"    -h, --help               show this help\n"
		"    -j jobs                  total thread count (reader + compressors + writer).\n"
		"                             default is half the CPU threads, but at least 3\n"
		"                             (same as -j 0). /n uses CPU threads divided by n\n"
		"    -m media_type            specify the media type, options: fixed (default),\n"
		"                             removable, optical, memory\n"
		"    -N notes                 specify the notes\n"
		"    -P bytes_per_sector      specify the number of bytes per sector\n"
		"                             (default is detect or 512)\n"
		"    -r read_error_retries    specify the number of retries when a read error\n"
		"                             occurs (default is 2)\n"
		"    -S segment_file_size     segment file size. Default is /40 (target size\n"
		"                             divided by 40). /1 writes one segment. /n divides\n"
		"                             the target by n. Size is rounded to a multiple of\n"
		"                             1 GiB. Minimum is 1 GiB, or the whole image if it\n"
		"                             is smaller.\n"
		"    -t target                specify the target file (without extension) to\n"
		"                             write to (default is image). also writes target.txt\n"
		"                             and, on success, target.json. always writes\n"
		"                             <target>.progs.zip (mkewf, mkewf.c, LICENSE).\n"
		"                             For a disk or partition, the sidecars also record\n"
		"                             model, serial, labels, filesystem and UUIDs.\n"
		"    -V                       print version\n"
		"\n"
		"Sizes for -S may be /n, bytes, or a unit: KiB, MiB, GiB, TiB\n"
		"or KB, MB, GB, TB.\n"
		"\n"
		"Build: ./make-bin.sh  (embeds mkewf.c into the binary)\n"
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

static void defaults(opts_t *o) {
	memset(o, 0, sizeof(*o));
	o->target = xstrdup("image");
	o->case_number = xstrdup("");
	o->evidence_number = xstrdup("");
	o->description = xstrdup("");
	o->examiner = xstrdup("");
	o->notes = xstrdup("");
	o->model = xstrdup("");
	o->serial = xstrdup("");
	o->compression = 6;
	o->jobs = default_jobs();
	o->retries = 2;
	o->sectors_per_chunk = 64;
	o->bytes_per_sector = 0;
	o->segment_div = 40;
	o->segment_size = 0;
	o->media_type = MEDIA_FIXED;
	o->media_flags = FLAG_IMAGE | FLAG_PHYSICAL;
}

static int valid_spc(uint32_t n) {
	return n == 16 || n == 32 || n == 64 || n == 128 || n == 256 || n == 512
		|| n == 1024 || n == 2048 || n == 4096 || n == 8192
		|| n == 16384 || n == 32768;
}

/* Last non-option argument is the source. -t default is "image". */
static void parse_args(opts_t *o, int argc, char **argv) {
	int i;
	defaults(o);
	for (i = 1; i < argc; i++) {
		const char *a = argv[i];
		const char *arg = NULL;
		if (strcmp(a, "-h") == 0 || strcmp(a, "--help") == 0) { help(); exit(0); }
		if (strcmp(a, "-V") == 0) { printf("mkewf %s\n", VERSION); exit(0); }
		if (a[0] != '-' || a[1] == '\0' || a[1] == '-') {
			if (o->source) die("unexpected argument: %s", a);
			o->source = xstrdup(a);
			continue;
		}
		if (strchr("bcCDeEjmNPrSt", a[1]) && a[2] == '\0') {
			if (i + 1 >= argc) die("option -%c requires an argument", a[1]);
			arg = argv[++i];
		} else if (a[2] != '\0' && strchr("bcCDeEjmNPrSt", a[1])) {
			arg = a + 2;
		}
		switch (a[1]) {
		case 'b': o->sectors_per_chunk = (uint32_t)strtoul(arg, NULL, 10); break;
		case 'c': {
			char *end = NULL;
			long level = strtol(arg, &end, 10);
			if (end == arg || (end && *end)) die("invalid compression level: %s (use 0..12)", arg);
			if (level == -1) level = 6;
			if (level < 0 || level > 12) die("compression level must be 0..12 (or -1 for 6)");
			o->compression = (int)level;
			break;
		}
		case 'C': free(o->case_number); o->case_number = xstrdup(arg); break;
		case 'D': free(o->description); o->description = xstrdup(arg); break;
		case 'e': free(o->examiner); o->examiner = xstrdup(arg); break;
		case 'E': free(o->evidence_number); o->evidence_number = xstrdup(arg); break;
		case 'j': o->jobs = parse_jobs(arg); break;
		case 'm':
			if (strcmp(arg, "fixed") == 0) o->media_type = MEDIA_FIXED;
			else if (strcmp(arg, "removable") == 0) o->media_type = MEDIA_REMOVABLE;
			else if (strcmp(arg, "optical") == 0) o->media_type = MEDIA_OPTICAL;
			else if (strcmp(arg, "memory") == 0) o->media_type = MEDIA_MEMORY;
			else die("invalid media type: %s", arg);
			break;
		case 'N': free(o->notes); o->notes = xstrdup(arg); break;
		case 'P': o->bytes_per_sector = (uint32_t)strtoul(arg, NULL, 10); break;
		case 'r': o->retries = (int)strtol(arg, NULL, 10); break;
		case 'S':
			if (arg[0] == '/') {
				char *end = NULL;
				long n = strtol(arg + 1, &end, 10);
				if (end == arg + 1 || (end && *end) || n < 1)
					die("invalid segment size: %s (use /n or a size)", arg);
				o->segment_div = (int)n;
				o->segment_size = 0;
			} else {
				o->segment_div = 0;
				o->segment_size = parse_size(arg);
			}
			break;
		case 't': free(o->target); o->target = xstrdup(arg); break;
		default: die("unknown option: %s", a);
		}
	}
	if (!o->source) {
		help();
		printf("mkewf: missing source\n");
		fflush(stdout);
		exit(1);
	}
	if (!valid_spc(o->sectors_per_chunk)) die("invalid sectors per chunk (see -h)");
	if (o->bytes_per_sector != 0 && o->bytes_per_sector < 256) die("bytes per sector must be >= 256");
	/* segment size is resolved after the source size is known */
	if (o->retries < 0) o->retries = 0;
	if (o->jobs < 1) o->jobs = 1;
	if (o->jobs > MAX_JOBS) o->jobs = MAX_JOBS;
	sanitize(o->case_number);
	sanitize(o->evidence_number);
	sanitize(o->description);
	sanitize(o->examiner);
	sanitize(o->notes);
}

#define SEG_MIN_BYTES	(1ULL << 30)	/* 1 GiB */

static uint64_t round_segment_gib(uint64_t sz, uint64_t acquire_size) {
	uint64_t n;
	if (acquire_size <= SEG_MIN_BYTES)
		return acquire_size;
	if (sz < SEG_MIN_BYTES)
		sz = SEG_MIN_BYTES;
	n = (sz + SEG_MIN_BYTES / 2) / SEG_MIN_BYTES;
	if (n < 1) n = 1;
	sz = n * SEG_MIN_BYTES;
	if (sz > acquire_size) {
		n = acquire_size / SEG_MIN_BYTES;
		sz = n < 1 ? acquire_size : n * SEG_MIN_BYTES;
	}
	return sz;
}

/* -S /n splits the image into n parts, min 1 GiB, except /1 = one segment. */
static void resolve_segment_size(opts_t *o, uint64_t acquire_size) {
	uint64_t sz;
	if (acquire_size == 0) die("nothing to acquire");
	if (o->segment_div == 1) {
		o->segment_size = acquire_size;
		return;
	}
	if (o->segment_div > 1)
		sz = acquire_size / (uint64_t)o->segment_div;
	else
		sz = o->segment_size;
	o->segment_size = round_segment_gib(sz, acquire_size);
}

/* BLKGETSIZE64 for a block device, else fstat. That is the acquire size. */
static uint64_t source_size(int fd, const char *path, int *is_blk) {
	struct stat st;
	uint64_t sz = 0;
	if (fstat(fd, &st) != 0) die("fstat %s: %s", path, strerror(errno));
	*is_blk = S_ISBLK(st.st_mode);
	if (*is_blk) {
		if (ioctl(fd, BLKGETSIZE64, &sz) != 0) die("BLKGETSIZE64 %s: %s", path, strerror(errno));
		return sz;
	}
	if (!S_ISREG(st.st_mode)) die("source is not a file or block device: %s", path);
	return (uint64_t)st.st_size;
}

static uint32_t source_sector_size(int fd, int is_blk) {
	int ssz = 512;
	if (is_blk && ioctl(fd, BLKSSZGET, &ssz) == 0 && ssz > 0) return (uint32_t)ssz;
	return 512;
}

static uint64_t pad_to_sector(uint64_t n, uint32_t bps) {
	uint64_t rem;
	if (!bps) return n;
	rem = n % bps;
	if (!rem) return n;
	return n + (bps - rem);
}

static void read_sysfs_attr(const char *devpath, const char *attr, char **dst) {
	char path[PATH_MAX], buf[256], name[256];
	const char *base;
	FILE *fp;
	size_t n;
	base = strrchr(devpath, '/');
	base = base ? base + 1 : devpath;
	snprintf(name, sizeof(name), "%s", base);
	/* strip partition suffix for disk-level attrs: nvme0n1p1 -> nvme0n1, sda1 -> sda */
	{
		size_t L = strlen(name);
		if (L > 2 && name[L - 2] == 'p' && isdigit((unsigned char)name[L - 1])) {
			/* nvme0n1pN: strip pN, keep going for multi-digit */
			char *p = strrchr(name, 'p');
			if (p && p != name && isdigit((unsigned char)p[1])) *p = '\0';
		} else {
			while (L > 0 && isdigit((unsigned char)name[L - 1])) name[--L] = '\0';
		}
	}
	snprintf(path, sizeof(path), "/sys/class/block/%s/device/%s", name, attr);
	fp = fopen(path, "r");
	if (!fp) return;
	if (!fgets(buf, sizeof(buf), fp)) { fclose(fp); return; }
	fclose(fp);
	n = strlen(buf);
	while (n && (buf[n - 1] == '\n' || buf[n - 1] == '\r' || buf[n - 1] == ' ')) buf[--n] = '\0';
	free(*dst);
	*dst = xstrdup(buf);
	sanitize(*dst);
}

static void trim_copy(char *dst, size_t n, const char *src) {
	size_t L;
	if (!dst || n == 0) return;
	dst[0] = '\0';
	if (!src) return;
	while (*src == ' ' || *src == '\t') src++;
	snprintf(dst, n, "%s", src);
	L = strlen(dst);
	while (L && (dst[L - 1] == '\n' || dst[L - 1] == '\r' || dst[L - 1] == ' ' || dst[L - 1] == '\t'))
		dst[--L] = '\0';
	sanitize(dst);
}

static void set_if_empty(char *dst, size_t n, const char *src) {
	char tmp[256];
	if (!dst || dst[0] || !src || !src[0]) return;
	trim_copy(tmp, sizeof(tmp), src);
	if (tmp[0]) snprintf(dst, n, "%s", tmp);
}

static int read_file_trim(const char *path, char *dst, size_t n) {
	FILE *fp;
	char buf[512];
	if (!path || !dst || n == 0) return 0;
	fp = fopen(path, "r");
	if (!fp) return 0;
	if (!fgets(buf, sizeof(buf), fp)) {
		fclose(fp);
		return 0;
	}
	fclose(fp);
	trim_copy(dst, n, buf);
	return dst[0] != '\0';
}

static void bus_pretty(char *dst, size_t n, const char *raw) {
	if (!raw || !raw[0]) return;
	if (!strcasecmp(raw, "nvme")) snprintf(dst, n, "NVMe");
	else if (!strcasecmp(raw, "usb")) snprintf(dst, n, "USB");
	else if (!strcasecmp(raw, "ata") || !strcasecmp(raw, "sata")) snprintf(dst, n, "SATA");
	else if (!strcasecmp(raw, "scsi")) snprintf(dst, n, "SCSI");
	else if (!strcasecmp(raw, "mmc") || !strcasecmp(raw, "sd")) snprintf(dst, n, "MMC");
	else snprintf(dst, n, "%s", raw);
}

static void lookup_dev_link(const char *dir, const char *devreal, char *dst, size_t n) {
	DIR *dp;
	struct dirent *de;
	char link[PATH_MAX], resolved[PATH_MAX];
	if (dst[0] || !dir || !devreal || !devreal[0]) return;
	dp = opendir(dir);
	if (!dp) return;
	while ((de = readdir(dp)) != NULL) {
		if (de->d_name[0] == '.') continue;
		if (snprintf(link, sizeof(link), "%s/%s", dir, de->d_name) >= (int)sizeof(link))
			continue;
		if (!realpath(link, resolved)) continue;
		if (strcmp(resolved, devreal) == 0) {
			trim_copy(dst, n, de->d_name);
			break;
		}
	}
	closedir(dp);
}

static void read_udev_props(dev_t rdev, devinfo_t *d) {
	char path[64], line[512], busraw[32];
	FILE *fp;
	snprintf(path, sizeof(path), "/run/udev/data/b%u:%u", major(rdev), minor(rdev));
	fp = fopen(path, "r");
	if (!fp) return;
	busraw[0] = '\0';
	while (fgets(line, sizeof(line), fp)) {
		char *eq, *key, *val;
		size_t L = strlen(line);
		while (L && (line[L - 1] == '\n' || line[L - 1] == '\r')) line[--L] = '\0';
		if (line[0] != 'E' || line[1] != ':') continue;
		key = line + 2;
		eq = strchr(key, '=');
		if (!eq) continue;
		*eq = '\0';
		val = eq + 1;
		if (!strcmp(key, "ID_VENDOR")) set_if_empty(d->vendor, sizeof(d->vendor), val);
		else if (!strcmp(key, "ID_MODEL")) { /* model goes to opts later */ }
		else if (!strcmp(key, "ID_REVISION")) set_if_empty(d->revision, sizeof(d->revision), val);
		else if (!strcmp(key, "ID_SERIAL_SHORT")) { /* serial later */ }
		else if (!strcmp(key, "ID_WWN")) set_if_empty(d->wwn, sizeof(d->wwn), val);
		else if (!strcmp(key, "ID_BUS")) set_if_empty(busraw, sizeof(busraw), val);
		else if (!strcmp(key, "ID_PATH") && !busraw[0]) {
			if (strstr(val, "nvme")) snprintf(busraw, sizeof(busraw), "nvme");
			else if (strstr(val, "usb")) snprintf(busraw, sizeof(busraw), "usb");
			else if (strstr(val, "ata") || strstr(val, "sata")) snprintf(busraw, sizeof(busraw), "sata");
		}
		else if (!strcmp(key, "ID_FS_LABEL")) set_if_empty(d->label, sizeof(d->label), val);
		else if (!strcmp(key, "ID_FS_TYPE")) set_if_empty(d->filesystem, sizeof(d->filesystem), val);
		else if (!strcmp(key, "ID_FS_UUID") && val[0]) trim_copy(d->uuid, sizeof(d->uuid), val);
		else if (!strcmp(key, "ID_PART_TABLE_TYPE")) set_if_empty(d->partition_table, sizeof(d->partition_table), val);
		else if (!strcmp(key, "ID_PART_TABLE_UUID")) set_if_empty(d->uuid, sizeof(d->uuid), val);
		else if (!strcmp(key, "ID_PART_ENTRY_NAME")) set_if_empty(d->partition_label, sizeof(d->partition_label), val);
		else if (!strcmp(key, "ID_PART_ENTRY_UUID")) set_if_empty(d->partition_uuid, sizeof(d->partition_uuid), val);
		else if (!strcmp(key, "ID_PART_ENTRY_TYPE")) set_if_empty(d->partition_type, sizeof(d->partition_type), val);
		else if (!strcmp(key, "ID_PART_ENTRY_NUMBER")) set_if_empty(d->partition_number, sizeof(d->partition_number), val);
	}
	fclose(fp);
	if (busraw[0] && !d->bus[0]) bus_pretty(d->bus, sizeof(d->bus), busraw);
}

/* Fill model/serial plus labels, UUID, parent disk, bus. */
static void collect_devinfo(mkewf_t *m) {
	struct stat st;
	char sys[PATH_MAX], resolved[PATH_MAX], disk[256], part[32];
	char attr[PATH_MAX], buf[256], src_real[PATH_MAX], busraw[32];
	buf[0] = '\0';
	busraw[0] = '\0';
	char *slash;
	devinfo_t *d = &m->dev;
	memset(d, 0, sizeof(*d));
	if (fstat(m->src_fd, &st) != 0 || !S_ISBLK(st.st_mode)) {
		snprintf(d->source_kind, sizeof(d->source_kind), "file");
		return;
	}
	if (!realpath(m->o.source, src_real))
		snprintf(src_real, sizeof(src_real), "%s", m->o.source);
	snprintf(sys, sizeof(sys), "/sys/dev/block/%u:%u", major(st.st_rdev), minor(st.st_rdev));
	if (!realpath(sys, resolved))
		resolved[0] = '\0';
	slash = resolved[0] ? strrchr(resolved, '/') : NULL;
	snprintf(disk, sizeof(disk), "%s", slash ? slash + 1 : "");
	if (resolved[0] && snprintf(attr, sizeof(attr), "%s/partition", resolved) < (int)sizeof(attr)
	    && read_file_trim(attr, part, sizeof(part))) {
		char parent_sys[PATH_MAX], parent_real[PATH_MAX], *ps;
		snprintf(d->source_kind, sizeof(d->source_kind), "partition");
		set_if_empty(d->partition_number, sizeof(d->partition_number), part);
		snprintf(parent_sys, sizeof(parent_sys), "%s/..", resolved);
		if (realpath(parent_sys, parent_real)) {
			ps = strrchr(parent_real, '/');
			trim_copy(disk, sizeof(disk), ps ? ps + 1 : parent_real);
			if (snprintf(d->parent, sizeof(d->parent), "/dev/%s", disk) >= (int)sizeof(d->parent))
				d->parent[sizeof(d->parent) - 1] = '\0';
		}
	} else {
		snprintf(d->source_kind, sizeof(d->source_kind), "disk");
	}
	if (disk[0]) {
		buf[0] = '\0';
		snprintf(attr, sizeof(attr), "/sys/class/block/%s/device/vendor", disk);
		if (read_file_trim(attr, buf, sizeof(buf)))
			set_if_empty(d->vendor, sizeof(d->vendor), buf);
		snprintf(attr, sizeof(attr), "/sys/class/block/%s/device/model", disk);
		if (read_file_trim(attr, buf, sizeof(buf)) && buf[0]) {
			free(m->o.model);
			m->o.model = xstrdup(buf);
		}
		snprintf(attr, sizeof(attr), "/sys/class/block/%s/device/serial", disk);
		if (read_file_trim(attr, buf, sizeof(buf)) && buf[0]) {
			free(m->o.serial);
			m->o.serial = xstrdup(buf);
		}
		snprintf(attr, sizeof(attr), "/sys/class/block/%s/device/rev", disk);
		if (!read_file_trim(attr, buf, sizeof(buf))) {
			snprintf(attr, sizeof(attr), "/sys/class/block/%s/device/firmware_rev", disk);
			if (!read_file_trim(attr, buf, sizeof(buf)))
				buf[0] = '\0';
		}
		set_if_empty(d->revision, sizeof(d->revision), buf);
		snprintf(attr, sizeof(attr), "/sys/class/block/%s/device/wwid", disk);
		if (!read_file_trim(attr, buf, sizeof(buf))) {
			snprintf(attr, sizeof(attr), "/sys/class/block/%s/wwid", disk);
			if (!read_file_trim(attr, buf, sizeof(buf)))
				buf[0] = '\0';
		}
		set_if_empty(d->wwn, sizeof(d->wwn), buf);
		snprintf(attr, sizeof(attr), "/sys/class/block/%s/device/subsystem", disk);
		if (realpath(attr, resolved)) {
			char *ss = strrchr(resolved, '/');
			trim_copy(busraw, sizeof(busraw), ss ? ss + 1 : resolved);
			if (busraw[0] && strcasecmp(busraw, "block") != 0)
				bus_pretty(d->bus, sizeof(d->bus), busraw);
		}
	}
	read_udev_props(st.st_rdev, d);
	if (!m->o.model[0] || !m->o.serial[0]) {
		char line[512], path[64];
		FILE *fp;
		snprintf(path, sizeof(path), "/run/udev/data/b%u:%u", major(st.st_rdev), minor(st.st_rdev));
		fp = fopen(path, "r");
		if (fp) {
			while (fgets(line, sizeof(line), fp)) {
				char *eq, *key, *val;
				size_t L = strlen(line);
				while (L && (line[L - 1] == '\n' || line[L - 1] == '\r')) line[--L] = '\0';
				if (line[0] != 'E' || line[1] != ':') continue;
				key = line + 2;
				eq = strchr(key, '=');
				if (!eq) continue;
				*eq = '\0';
				val = eq + 1;
				if (!m->o.model[0] && !strcmp(key, "ID_MODEL") && val[0]) {
					free(m->o.model);
					m->o.model = xstrdup(val);
					sanitize(m->o.model);
				}
				if (!m->o.serial[0] && !strcmp(key, "ID_SERIAL_SHORT") && val[0]) {
					free(m->o.serial);
					m->o.serial = xstrdup(val);
					sanitize(m->o.serial);
				}
			}
			fclose(fp);
		}
	}
	lookup_dev_link("/dev/disk/by-label", src_real, d->label, sizeof(d->label));
	lookup_dev_link("/dev/disk/by-uuid", src_real, d->uuid, sizeof(d->uuid));
	lookup_dev_link("/dev/disk/by-partlabel", src_real, d->partition_label, sizeof(d->partition_label));
	lookup_dev_link("/dev/disk/by-partuuid", src_real, d->partition_uuid, sizeof(d->partition_uuid));
}

static void print_devinfo(const mkewf_t *m) {
	const devinfo_t *d = &m->dev;
	if (!m->is_blk) return;
	if (d->vendor[0]) printf("Vendor: %s\n", d->vendor);
	if (m->o.model[0]) printf("Model: %s\n", m->o.model);
	if (d->revision[0]) printf("Revision: %s\n", d->revision);
	if (m->o.serial[0]) printf("Serial: %s\n", m->o.serial);
	if (d->wwn[0]) printf("WWN: %s\n", d->wwn);
	if (d->bus[0]) printf("Bus: %s\n", d->bus);
	if (d->source_kind[0]) printf("Source kind: %s\n", d->source_kind);
	if (d->parent[0]) printf("Parent: %s\n", d->parent);
	if (d->partition_number[0]) printf("Partition number: %s\n", d->partition_number);
	if (d->partition_table[0]) printf("Partition table: %s\n", d->partition_table);
	if (d->partition_label[0]) printf("Partition label: %s\n", d->partition_label);
	if (d->partition_uuid[0]) printf("Partition UUID: %s\n", d->partition_uuid);
	if (d->partition_type[0]) printf("Partition type: %s\n", d->partition_type);
	if (d->label[0]) printf("Label: %s\n", d->label);
	if (d->filesystem[0]) printf("Filesystem: %s\n", d->filesystem);
	if (d->uuid[0]) printf("UUID: %s\n", d->uuid);
	if (d->volume_serial[0]) printf("Volume serial: %s\n", d->volume_serial);
}

static int write_full(FILE *fp, const void *buf, size_t n) {
	const unsigned char *p = buf;
	while (n) {
		size_t w = fwrite(p, 1, n, fp);
		if (w == 0) return -1;
		p += w;
		n -= w;
	}
	return 0;
}

static void wr(mkewf_t *m, const void *buf, size_t n) {
	if (write_full(m->fp, buf, n) != 0)
		die("write failed at offset %" PRIu64 ": %s", m->pos, strerror(errno));
	m->pos += n;
}

/* 13-byte EVF header: signature, 0x01, little-endian segment number. */
static void write_file_header(mkewf_t *m) {
	unsigned char hdr[FILE_HEADER_SIZE];
	memcpy(hdr, EWF_SIG, EWF_SIG_LEN);
	hdr[8] = 0x01;
	store_le16(hdr + 9, (uint16_t)m->seg_no);
	store_le16(hdr + 11, 0);
	wr(m, hdr, FILE_HEADER_SIZE);
}

/* 76-byte section descriptor. next/size are filled when the section ends. */
static void write_section_desc(mkewf_t *m, const char *type, uint64_t next, uint64_t size) {
	unsigned char d[SECTION_DESC_SIZE];
	memset(d, 0, sizeof(d));
	strncpy((char *)d, type, 16);
	store_le64(d + 16, next);
	store_le64(d + 24, size);
	store_le32(d + 72, adler32(d, 72));
	wr(m, d, SECTION_DESC_SIZE);
}

/* Seek back and write the real next/size after the section body is known. */
static void patch_section_desc(mkewf_t *m, uint64_t off, const char *type, uint64_t next, uint64_t size) {
	unsigned char d[SECTION_DESC_SIZE];
	uint64_t save = m->pos;
	memset(d, 0, sizeof(d));
	strncpy((char *)d, type, 16);
	store_le64(d + 16, next);
	store_le64(d + 24, size);
	store_le32(d + 72, adler32(d, 72));
	if (fseeko(m->fp, (off_t)off, SEEK_SET) != 0) die("fseeko failed");
	if (write_full(m->fp, d, SECTION_DESC_SIZE) != 0) die("patch write failed");
	if (fseeko(m->fp, (off_t)save, SEEK_SET) != 0) die("fseeko failed");
}

/* libdeflate zlib (RFC 1950). Used for header/header2 and volume. */
static unsigned char *zlib_compress_buf(const void *in, size_t in_len, size_t *out_len, int level) {
	struct libdeflate_compressor *c = libdeflate_alloc_compressor(level);
	size_t bound, n;
	unsigned char *out;
	if (!c) die("libdeflate_alloc_compressor failed");
	bound = libdeflate_zlib_compress_bound(c, in_len);
	out = xmalloc(bound);
	n = libdeflate_zlib_compress(c, in, in_len, out, bound);
	libdeflate_free_compressor(c);
	if (n == 0) die("zlib compress failed");
	*out_len = n;
	return out;
}

/* Descriptor placeholder, zlib body, then patch the descriptor. */
static void write_compressed_section(mkewf_t *m, const char *type, const void *plain, size_t plain_len) {
	size_t zlen = 0;
	unsigned char *z = zlib_compress_buf(plain, plain_len, &zlen, 9);
	uint64_t desc = m->pos;
	unsigned char pad[SECTION_DESC_SIZE];
	memset(pad, 0, sizeof(pad));
	wr(m, pad, SECTION_DESC_SIZE);
	wr(m, z, zlen);
	free(z);
	patch_section_desc(m, desc, type, m->pos, m->pos - desc);
}

/* EnCase header date: "YYYY M D h m s" in local time. */
static void date_encase(char *dst, size_t n, time_t t) {
	struct tm tm;
	localtime_r(&t, &tm);
	snprintf(dst, n, "%d %d %d %d %d %d",
		tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday, tm.tm_hour, tm.tm_min, tm.tm_sec);
}

/* ISO-8601 with offset for the sidecar .txt/.json. */
static void iso_time(char *dst, size_t dstsz, time_t t) {
	struct tm tm;
	int off, sign, oh, om;
	localtime_r(&t, &tm);
	off = (int)tm.tm_gmtoff;
	sign = off < 0 ? '-' : '+';
	if (off < 0) off = -off;
	oh = off / 3600;
	om = (off % 3600) / 60;
	snprintf(dst, dstsz, "%04d-%02d-%02dT%02d:%02d:%02d%c%02d:%02d",
		tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
		tm.tm_hour, tm.tm_min, tm.tm_sec, sign, oh, om);
}

/* header and header2: same UTF-16LE case text, zlib, written twice. */
static void build_and_write_headers(mkewf_t *m) {
	char ascii[STRLEN * 2];
	char utf8[STRLEN * 4];
	unsigned char utf16[STRLEN * 8];
	char d1[64], d2[64];
	size_t u16n;
	date_encase(d1, sizeof(d1), m->started);
	date_encase(d2, sizeof(d2), m->started);
	snprintf(ascii, sizeof(ascii),
		"1\r\n"
		"main\r\n"
		"c\tn\ta\te\tt\tav\tov\tm\tu\tp\r\n"
		"%s\t%s\t%s\t%s\t%s\tmkewf\tLinux\t%s\t%s\t0\r\n"
		"\r\n",
		m->o.case_number, m->o.evidence_number, m->o.description,
		m->o.examiner, m->o.notes, d1, d2);
	snprintf(utf8, sizeof(utf8),
		"3\n"
		"main\n"
		"a\tc\tn\te\tt\tmd\tsn\tav\tov\tm\tu\tp\tdc\n"
		"%s\t%s\t%s\t%s\t%s\t%s\t%s\tmkewf\tLinux\t%" PRIu64 "\t%" PRIu64 "\t0\t\n"
		"\n"
		"srce\n"
		"0 1\n"
		"p\tn\tid\tev\ttb\tlo\tpo\tah\tgu\taq\n"
		"0 0\n"
		"\t\t1\t%s\t%" PRIu64 "\t-1\t-1\t00000000000000000000000000000000\t0\t%" PRIu64 "\n"
		"\n"
		"sub\n"
		"0 1\n"
		"p\tn\tid\tnu\tco\tgu\n"
		"0 0\n"
		"\t\t1\t\t\t\n"
		"\n",
		m->o.description, m->o.case_number, m->o.evidence_number, m->o.examiner,
		m->o.notes, m->o.model, m->o.serial,
		(uint64_t)m->started, (uint64_t)m->started,
		m->o.evidence_number, m->acquire_size, (uint64_t)m->started);
	u16n = utf16le_from_ascii(utf16, sizeof(utf16), utf8);
	write_compressed_section(m, "header2", utf16, u16n);
	write_compressed_section(m, "header2", utf16, u16n);
	write_compressed_section(m, "header", ascii, strlen(ascii));
}

/* 1052-byte volume: chunk size, sector size, counts, GUID, media flags. */
static void build_volume(mkewf_t *m) {
	unsigned char *v = m->volume;
	int cl = 0;
	memset(v, 0, VOLUME_SIZE);
	v[0] = (unsigned char)m->o.media_type;
	store_le32(v + 4, (uint32_t)m->chunk_count);
	store_le32(v + 8, m->o.sectors_per_chunk);
	store_le32(v + 12, m->o.bytes_per_sector);
	store_le64(v + 16, m->sector_count);
	v[36] = (unsigned char)m->o.media_flags;
	if (m->o.compression >= 7) cl = 2;
	else if (m->o.compression > 0) cl = 1;
	v[52] = (unsigned char)cl;
	store_le32(v + 56, 1);	/* one-sector error granularity */
	memcpy(v + 64, m->guid, 16);
	store_le32(v + 1048, adler32(v, 1048));
}

static void write_volume_like(mkewf_t *m, const char *type) {
	uint64_t desc = m->pos;
	unsigned char pad[SECTION_DESC_SIZE];
	memset(pad, 0, sizeof(pad));
	wr(m, pad, SECTION_DESC_SIZE);
	if (strcmp(type, "volume") == 0)
		m->volume_off = m->pos;
	wr(m, m->volume, VOLUME_SIZE);
	patch_section_desc(m, desc, type, m->pos, m->pos - desc);
}

static void segment_path(char *dst, size_t dstsz, const char *target, int number);

static void patch_volume_section(mkewf_t *m) {
	if (!m->volume_off) return;
	if (m->seg_no == 1 && m->fp) {
		uint64_t save = m->pos;
		if (fseeko(m->fp, (off_t)m->volume_off, SEEK_SET) != 0) die("fseeko failed");
		if (write_full(m->fp, m->volume, VOLUME_SIZE) != 0) die("patch write failed");
		if (fseeko(m->fp, (off_t)save, SEEK_SET) != 0) die("fseeko failed");
		return;
	}
	{
		char path[PATH_MAX];
		FILE *f;
		segment_path(path, sizeof(path), m->o.target, 1);
		f = fopen(path, "r+b");
		if (!f) return;
		if (fseeko(f, (off_t)m->volume_off, SEEK_SET) == 0)
			(void)write_full(f, m->volume, VOLUME_SIZE);
		fclose(f);
	}
}

static void commit_acquired_size(mkewf_t *m, uint64_t done_bytes) {
	if (done_bytes >= m->acquire_size) return;
	m->acquire_size = done_bytes;
	m->chunk_count = done_bytes ? (done_bytes + m->chunk_size - 1) / m->chunk_size : 0;
	m->sector_count = done_bytes
		? (done_bytes + m->o.bytes_per_sector - 1) / m->o.bytes_per_sector : 0;
	build_volume(m);
	patch_volume_section(m);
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

static void segment_path(char *dst, size_t dstsz, const char *target, int number) {
	char ext[8];
	segment_extension(ext, number);
	if (snprintf(dst, dstsz, "%s.%s", target, ext) >= (int)dstsz)
		die("target path too long");
}

/* sudo mkewf runs as root; give the file to the user who invoked sudo. */
static void give_to_invoker(const char *path) {
	const char *uid_s, *gid_s;
	uid_t uid;
	gid_t gid;

	if (!path || !path[0] || geteuid() != 0)
		return;
	uid_s = getenv("SUDO_UID");
	gid_s = getenv("SUDO_GID");
	if (!uid_s || !uid_s[0] || !gid_s || !gid_s[0])
		return;
	uid = (uid_t)strtoul(uid_s, NULL, 10);
	gid = (gid_t)strtoul(gid_s, NULL, 10);
	if (chown(path, uid, gid) != 0)
		return;
	(void)chmod(path, 0644);
}

static void give_job_files_to_invoker(const char *target, int seg_no) {
	char path[PATH_MAX];
	int i;

	if (!target || !target[0])
		return;
	for (i = 1; i <= seg_no; i++) {
		segment_path(path, sizeof(path), target, i);
		give_to_invoker(path);
	}
	if (snprintf(path, sizeof(path), "%s.txt", target) < (int)sizeof(path))
		give_to_invoker(path);
	if (snprintf(path, sizeof(path), "%s.json", target) < (int)sizeof(path))
		give_to_invoker(path);
	if (snprintf(path, sizeof(path), "%s.progs.zip", target) < (int)sizeof(path))
		give_to_invoker(path);
}

static void bind_stdio(void) {
	setvbuf(stdout, NULL, _IONBF, 0);
	setvbuf(stderr, NULL, _IONBF, 0);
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

static void overwrite_status(const mkewf_t *m, const char *msg) {
	char buf[LIVE_MAX + 16];
	size_t n, pad, used, maxn;

	if (!msg) msg = "";
	pthread_mutex_lock(&g_status_mx);
	if (!m->stdout_tty) {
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

static void keep_status(const mkewf_t *m, const char *msg) {
	char buf[PATH_MAX + 32];

	pthread_mutex_lock(&g_status_mx);
	if (m->stdout_tty && g_live_len) {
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
	if (m->stdout_tty)
		snprintf(buf, sizeof(buf), "\r\033[K%s\n", msg);
	else
		snprintf(buf, sizeof(buf), "%s\n", msg);
	stdout_write(buf);
	g_live_len = 0;
	pthread_mutex_unlock(&g_status_mx);
}

/* Create <target>.E0n, write file header, header/header2, volume. */
static void open_segment(mkewf_t *m, int number) {
	char path[PATH_MAX];
	segment_path(path, sizeof(path), m->o.target, number);
	m->fp = fopen(path, "w+b");
	if (!m->fp) die("cannot create %s: %s", path, strerror(errno));
	give_to_invoker(path);
	setvbuf(m->fp, NULL, _IOFBF, IO_BUF_SIZE);
	m->seg_no = number;
	m->pos = 0;
	m->sectors_open = 0;
	m->table_count = 0;
	write_file_header(m);
	if (number == 1) {
		build_and_write_headers(m);
		write_volume_like(m, "volume");
	} else {
		write_volume_like(m, "data");
	}
	{
		char line[PATH_MAX + 16];
		snprintf(line, sizeof(line), "Writing %s", path);
		keep_status(m, line);
	}
}

static void close_segment(mkewf_t *m) {
	if (!m->fp) return;
	if (fflush(m->fp) != 0) die("fflush failed");
	fclose(m->fp);
	m->fp = NULL;
}

static uint64_t table_bytes(uint32_t n) {
	return (uint64_t)SECTION_DESC_SIZE + 24 + 4ULL * n + 4;
}

static uint64_t footer_reserve(void) {
	return 65536;
}

static void begin_sectors(mkewf_t *m) {
	unsigned char pad[SECTION_DESC_SIZE];
	m->sectors_desc_off = m->pos;
	memset(pad, 0, sizeof(pad));
	wr(m, pad, SECTION_DESC_SIZE);
	m->first_chunk_off = m->pos;
	m->table_count = 0;
	m->sectors_open = 1;
}

static void end_sectors(mkewf_t *m) {
	if (!m->sectors_open) return;
	patch_section_desc(m, m->sectors_desc_off, "sectors", m->pos, m->pos - m->sectors_desc_off);
	m->sectors_open = 0;
}

/* table / table2: count, first-chunk offset, LE32 entries, Adler-32. */
static void write_table_section(mkewf_t *m, const char *type) {
	unsigned char hdr[24], foot[4];
	uint64_t desc = m->pos;
	unsigned char pad[SECTION_DESC_SIZE];
	uint32_t sum;
	memset(pad, 0, sizeof(pad));
	wr(m, pad, SECTION_DESC_SIZE);
	memset(hdr, 0, sizeof(hdr));
	store_le32(hdr + 0, m->table_count);
	store_le64(hdr + 8, m->first_chunk_off);
	store_le32(hdr + 20, adler32(hdr, 20));
	wr(m, hdr, 24);
#if __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
	wr(m, m->table, (size_t)m->table_count * 4);
#else
	{
		uint32_t i;
		for (i = 0; i < m->table_count; i++) {
			unsigned char e[4];
			store_le32(e, m->table[i]);
			wr(m, e, 4);
		}
	}
#endif
	sum = adler32(m->table, (size_t)m->table_count * 4);
	store_le32(foot, sum);
	wr(m, foot, 4);
	patch_section_desc(m, desc, type, m->pos, m->pos - desc);
}

/* EnCase 6 stores table twice (table + table2). Both must match. */
static void write_tables(mkewf_t *m) {
	write_table_section(m, "table");
	write_table_section(m, "table2");
}

/* hash + digest: MD5 of acquired bytes. SHA-256 is sidecar only. */
static void write_hash_digest(mkewf_t *m) {
	unsigned char hash[HASH_SIZE], digest[DIGEST_SIZE];
	uint64_t desc;
	unsigned char pad[SECTION_DESC_SIZE];
	memset(hash, 0, sizeof(hash));
	memcpy(hash, m->md5_sum, 16);
	fill_random(hash + 16, 8);
	memcpy(hash + 24, EWF_SIG, 8);
	store_le32(hash + 32, adler32(hash, 32));
	memset(pad, 0, sizeof(pad));
	desc = m->pos;
	wr(m, pad, SECTION_DESC_SIZE);
	wr(m, hash, HASH_SIZE);
	patch_section_desc(m, desc, "hash", m->pos, m->pos - desc);
	memset(digest, 0, sizeof(digest));
	memcpy(digest, m->md5_sum, 16);
	store_le32(digest + 76, adler32(digest, 76));
	desc = m->pos;
	wr(m, pad, SECTION_DESC_SIZE);
	wr(m, digest, DIGEST_SIZE);
	patch_section_desc(m, desc, "digest", m->pos, m->pos - desc);
}

/* Optional error2: read-error ranges as start sector + count. */
static void write_error2(mkewf_t *m) {
	unsigned char hdr[ERROR2_HEADER_SIZE], foot[4];
	uint64_t desc;
	unsigned char pad[SECTION_DESC_SIZE];
	uint32_t i, sum;
	if (m->nerrors == 0) return;
	memset(hdr, 0, sizeof(hdr));
	store_le32(hdr + 0, m->nerrors);
	store_le32(hdr + 516, adler32(hdr, 516));
	memset(pad, 0, sizeof(pad));
	desc = m->pos;
	wr(m, pad, SECTION_DESC_SIZE);
	wr(m, hdr, ERROR2_HEADER_SIZE);
	for (i = 0; i < m->nerrors; i++) {
		unsigned char e[8];
		store_le32(e, m->errors[i].start_sector);
		store_le32(e + 4, m->errors[i].number_of_sectors);
		wr(m, e, 8);
	}
	sum = 1;
	for (i = 0; i < m->nerrors; i++) {
		unsigned char e[8];
		store_le32(e, m->errors[i].start_sector);
		store_le32(e + 4, m->errors[i].number_of_sectors);
		sum = libdeflate_adler32(sum, e, 8);
	}
	store_le32(foot, sum);
	wr(m, foot, 4);
	patch_section_desc(m, desc, "error2", m->pos, m->pos - desc);
}

static void write_terminator(mkewf_t *m, const char *type) {
	/* next/done: size 0, next offset points at itself */
	write_section_desc(m, type, m->pos, 0);
}

static int need_rotate(mkewf_t *m, size_t chunk_on_disk) {
	uint64_t need, used;
	if (!m->sectors_open) return 0;
	if (m->table_count == 0) return 0;
	if (m->table_count >= MAX_TABLE_ENTRIES) return 1;
	used = (m->pos + chunk_on_disk) - m->first_chunk_off;
	if (used >= 0x7fffffffULL) return 1;
	need = m->pos + chunk_on_disk + 2 * table_bytes(m->table_count + 1) + footer_reserve();
	if (need > m->o.segment_size) return 1;
	return 0;
}

static void close_chunk_run(mkewf_t *m) {
	end_sectors(m);
	if (m->table_count) write_tables(m);
}

static void finish_chunk_run(mkewf_t *m) {
	close_chunk_run(m);
	write_error2(m);
	write_hash_digest(m);
	if (m->seg_no == 1) write_volume_like(m, "data");
	write_terminator(m, "done");
}

/* Write one chunk into sectors and append its table entry (bit 31 = zlib). */
static void emit_chunk(mkewf_t *m, const slot_t *s) {
	uint32_t rel, entry;
	if (need_rotate(m, s->out_len)) {
		int start_new_seg = (m->pos + s->out_len + 2 * table_bytes(1) + footer_reserve() > m->o.segment_size);
		close_chunk_run(m);
		if (start_new_seg) {
			write_terminator(m, "next");
			close_segment(m);
			open_segment(m, m->seg_no + 1);
		}
		begin_sectors(m);
	}
	if (!m->sectors_open) begin_sectors(m);
	rel = (uint32_t)(m->pos - m->first_chunk_off);
	entry = rel & EWF_TABLE_OFFSET_MASK;
	if (s->compressed)
		entry |= EWF_TABLE_COMPRESSED;	/* bit 31 = 1: zlib */
	/* else bit 31 stays 0: raw chunk + Adler-32 */
	m->table[m->table_count++] = entry;
	if (s->compressed)
		wr(m, s->out, s->out_len);
	else {
		unsigned char tail[4];
		store_le32(tail, s->raw_adler);
		wr(m, s->raw, s->raw_len);
		wr(m, tail, 4);
	}
}

/* Record a zero-filled read-error range for the error2 section. */
static void add_error(mkewf_t *m, uint64_t off, uint64_t len) {
	uint64_t start = off / m->o.bytes_per_sector;
	uint64_t nsec = (len + m->o.bytes_per_sector - 1) / m->o.bytes_per_sector;
	if (m->nerrors >= m->errors_cap) {
		m->errors_cap = m->errors_cap ? m->errors_cap * 2 : 64;
		m->errors = realloc(m->errors, m->errors_cap * sizeof(*m->errors));
		if (!m->errors) die("out of memory");
	}
	m->errors[m->nerrors].start_sector = (uint32_t)start;
	m->errors[m->nerrors].number_of_sectors = (uint32_t)nsec;
	m->nerrors++;
}

/* Pread with -r retries. Failed ranges are zero-filled and logged. */
static ssize_t pread_retry(mkewf_t *m, unsigned char *buf, size_t n, uint64_t off) {
	int attempt;
	size_t done = 0;
	while (done < n) {
		ssize_t r = -1;
		uint64_t pos = off + done;
		size_t want;
		if (g_stop) break;
		if (pos >= m->media_size) {
			memset(buf + done, 0, n - done);
			done = n;
			break;
		}
		want = n - done;
		if (pos + want > m->media_size)
			want = (size_t)(m->media_size - pos);
		for (attempt = 0; attempt <= m->o.retries; attempt++) {
			if (g_stop) break;
			r = pread(m->src_fd, buf + done, want, (off_t)pos);
			if (r > 0) break;
			if (r == 0) break;
			if (errno == EINTR) {
				if (g_stop) break;
				attempt--;
				continue;
			}
		}
		if (g_stop) break;
		if (r > 0) {
			done += (size_t)r;
			continue;
		}
		{
			uint64_t gran = (uint64_t)m->o.bytes_per_sector;
			uint64_t g0 = (pos / gran) * gran;
			uint64_t g1 = g0 + gran;
			uint64_t left = n - done;
			uint64_t wipe = g1 > pos ? g1 - pos : gran;
			if (wipe > left) wipe = left;
			memset(buf + done, 0, (size_t)wipe);
			add_error(m, pos, wipe);
			done += (size_t)wipe;
		}
	}
	return (ssize_t)done;
}

/* Hash acquired bytes (including zero-fill). Same stream as EnCase MD5. */
static void hash_bytes(mkewf_t *m, const void *data, size_t n) {
	md5_update(&m->md5, data, n);
	sha256_update(&m->sha256, data, n);
}

static void advise_readahead(mkewf_t *m, uint64_t off) {
	uint64_t len = m->win_cap ? (uint64_t)m->win_cap : m->chunk_size * ADVISE_CHUNKS;
	if (off >= m->acquire_size) return;
	if (off + len > m->acquire_size) len = m->acquire_size - off;
	if (!len) return;
	posix_fadvise(m->src_fd, (off_t)off, (off_t)len, POSIX_FADV_WILLNEED);
	readahead(m->src_fd, (off_t)off, (size_t)len);
}

/* --- Read window: keep the next 4 MiB in flight while this window compresses --- */

static void *prefetch_main(void *arg) {
	mkewf_t *m = arg;
	for (;;) {
		uint64_t off;
		size_t n;
		ssize_t r;
		pthread_mutex_lock(&m->pf_mx);
		while (!m->pf_stop && !g_stop && m->pf_req == UINT64_MAX)
			pthread_cond_wait(&m->pf_cv, &m->pf_mx);
		if (m->pf_stop || g_stop) {
			pthread_mutex_unlock(&m->pf_mx);
			return NULL;
		}
		off = m->pf_req;
		m->pf_req = UINT64_MAX;
		m->win_pf_ready = 0;
		pthread_mutex_unlock(&m->pf_mx);
		n = m->win_cap;
		if (off + n > m->acquire_size) n = (size_t)(m->acquire_size - off);
		r = pread_retry(m, m->win_pf, n, off);
		pthread_mutex_lock(&m->pf_mx);
		m->win_pf_off = off;
		m->win_pf_len = n;
		m->win_pf_fail = (r != (ssize_t)n);
		m->win_pf_ready = 1;
		pthread_cond_signal(&m->pf_cv);
		pthread_mutex_unlock(&m->pf_mx);
	}
}

static void prefetch_request(mkewf_t *m, uint64_t off) {
	if (!m->pf_on || off >= m->acquire_size) return;
	advise_readahead(m, off);
	pthread_mutex_lock(&m->pf_mx);
	m->pf_req = off;
	pthread_cond_signal(&m->pf_cv);
	pthread_mutex_unlock(&m->pf_mx);
}

static int prefetch_take(mkewf_t *m, uint64_t off) {
	unsigned char *tmp;
	if (!m->pf_on) return 0;
	pthread_mutex_lock(&m->pf_mx);
	while (!m->pf_stop && !g_stop && !m->fail &&
	    !(m->win_pf_ready && m->win_pf_off == off))
		pthread_cond_wait(&m->pf_cv, &m->pf_mx);
	if (!(m->win_pf_ready && m->win_pf_off == off) || m->win_pf_fail) {
		pthread_mutex_unlock(&m->pf_mx);
		return 0;
	}
	tmp = m->win;
	m->win = m->win_pf;
	m->win_pf = tmp;
	m->win_off = off;
	m->win_len = m->win_pf_len;
	m->win_pf_ready = 0;
	pthread_mutex_unlock(&m->pf_mx);
	return 1;
}

static int start_prefetch(mkewf_t *m) {
	m->win_pf = xmemalign(m->win_cap);
	m->pf_req = 0;
	m->pf_stop = 0;
	m->win_pf_ready = 0;
	pthread_mutex_init(&m->pf_mx, NULL);
	pthread_cond_init(&m->pf_cv, NULL);
	if (pthread_create(&m->pf_th, NULL, prefetch_main, m) != 0)
		die("pthread_create prefetch");
	m->pf_on = 1;
	return 1;
}

static void stop_prefetch(mkewf_t *m) {
	if (!m->pf_on) return;
	pthread_mutex_lock(&m->pf_mx);
	m->pf_stop = 1;
	pthread_cond_broadcast(&m->pf_cv);
	pthread_mutex_unlock(&m->pf_mx);
	pthread_join(m->pf_th, NULL);
	pthread_mutex_destroy(&m->pf_mx);
	pthread_cond_destroy(&m->pf_cv);
	free(m->win_pf);
	m->win_pf = NULL;
	m->pf_on = 0;
}

static int read_chunk(mkewf_t *m, unsigned char *dst, size_t want, uint64_t off) {
	if (want == 0) return 0;
	if (off < m->win_off || off + want > m->win_off + m->win_len) {
		size_t n = m->win_cap;
		if (off + n > m->acquire_size) n = (size_t)(m->acquire_size - off);
		if (!prefetch_take(m, off)) {
			if (pread_retry(m, m->win, n, off) != (ssize_t)n) return -1;
			m->win_off = off;
			m->win_len = n;
		}
		if (off + n < m->acquire_size)
			prefetch_request(m, off + n);
		else
			advise_readahead(m, off + n);
	}
	memcpy(dst, m->win + (size_t)(off - m->win_off), want);
	return 0;
}

/* zlib if smaller; else raw + Adler-32 (EnCase uncompressed chunk). */
static void compress_slot(slot_t *s, struct libdeflate_compressor *c, int level) {
	s->compressed = 0;
	s->out_len = 0;
	/*
	 * If zlib grows past the original chunk size (32 KiB for the default
	 * 64*512 layout, or the last partial chunk), store this chunk raw.
	 * Passing out_nbytes_avail == raw_len makes libdeflate return 0 when
	 * the zlib payload would be larger than the chunk.
	 */
	if (level > 0 && c && s->out) {
		size_t n = libdeflate_zlib_compress(c, s->raw, s->raw_len, s->out, s->raw_len);
		if (n > 0 && n <= s->raw_len) {
			s->out_len = n;
			s->compressed = 1;
			return;
		}
	}
	s->raw_adler = adler32(s->raw, s->raw_len);
	s->out_len = s->raw_len + 4;
}

/* Reader fills empty slots; workers compress; the writer thread emits EWF chunks. */
static void *reader_main(void *arg) {
	mkewf_t *m = arg;
	uint64_t idx;
	for (idx = 0; idx < m->chunk_count && !g_stop; idx++) {
		slot_t *s;
		uint64_t off = idx * m->chunk_size;
		size_t want = (size_t)m->chunk_size;
		if (off + want > m->acquire_size)
			want = (size_t)(m->acquire_size - off);
		pthread_mutex_lock(&m->mx);
		while (!m->fail && !g_stop && m->slots[idx % m->nslots].state != SLOT_EMPTY)
			pthread_cond_wait(&m->cv_empty, &m->mx);
		if (m->fail || g_stop) { pthread_mutex_unlock(&m->mx); break; }
		s = &m->slots[idx % m->nslots];
		s->state = SLOT_BUSY;
		pthread_mutex_unlock(&m->mx);
		s->raw_len = 0;
		if (read_chunk(m, s->raw, want, off) != 0) {
			if (!g_stop)
				set_fail(m, "read failed at offset %" PRIu64 ": %s", off, strerror(errno));
			pthread_mutex_lock(&m->mx);
			s->state = SLOT_EMPTY;
			pthread_cond_broadcast(&m->cv_empty);
			pthread_cond_broadcast(&m->cv_raw);
			pthread_cond_broadcast(&m->cv_done);
			pthread_mutex_unlock(&m->mx);
			break;
		}
		s->raw_len = want;
		pthread_mutex_lock(&m->mx);
		m->read_index = idx + 1;
		s->state = SLOT_RAW;
		pthread_cond_signal(&m->cv_raw);
		pthread_mutex_unlock(&m->mx);
	}
	pthread_mutex_lock(&m->mx);
	m->reader_done = 1;
	pthread_cond_broadcast(&m->cv_raw);
	pthread_mutex_unlock(&m->mx);
	return NULL;
}

static void *worker_main(void *arg) {
	mkewf_t *m = arg;
	struct libdeflate_compressor *c = NULL;
	int level = m->o.compression;
	if (level > 0) {
		c = libdeflate_alloc_compressor(level);
		if (!c) { set_fail(m, "libdeflate_alloc_compressor failed"); return NULL; }
	}
	for (;;) {
		int i, found = -1;
		pthread_mutex_lock(&m->mx);
		for (;;) {
			int prefer;
			if (m->fail) { pthread_mutex_unlock(&m->mx); libdeflate_free_compressor(c); return NULL; }
			found = -1;
			prefer = (int)(m->write_index % (uint64_t)m->nslots);
			if (m->slots[prefer].state == SLOT_RAW) found = prefer;
			else {
				for (i = 0; i < m->nslots; i++) {
					if (m->slots[i].state == SLOT_RAW) { found = i; break; }
				}
			}
			if (found >= 0) break;
			if (m->reader_done || g_stop) { pthread_mutex_unlock(&m->mx); libdeflate_free_compressor(c); return NULL; }
			pthread_cond_wait(&m->cv_raw, &m->mx);
		}
		m->slots[found].state = SLOT_BUSY;
		pthread_mutex_unlock(&m->mx);
		compress_slot(&m->slots[found], c, m->o.compression);
		pthread_mutex_lock(&m->mx);
		m->slots[found].state = SLOT_DONE;
		pthread_cond_signal(&m->cv_done);
		pthread_mutex_unlock(&m->mx);
	}
}

static void hex_digest(char *dst, size_t dstsz, const unsigned char *p, size_t n) {
	size_t i;
	if (dstsz < n * 2 + 1) return;
	for (i = 0; i < n; i++) sprintf(dst + i * 2, "%02x", p[i]);
}

/* --- Sidecar log/json (written only if acquire finishes) --- */

static void write_json(mkewf_t *m, const char *clvl, const char *sizeh, const char *acqh,
	const char *segh, const char *t0, const char *t1, const char *dur,
	const char *md5, const char *sha)
{
	char path[PATH_MAX];
	int i;
	FILE *f = m->jsonf;
	if (!f) return;
	fputs("{\n", f);
	json_key_str(f, "application", "mkewf");
	json_key_str(f, "version", VERSION);
	json_key_str(f, "status", "completed");
	json_key_str(f, "case_number", m->o.case_number);
	json_key_str(f, "description", m->o.description);
	json_key_str(f, "examiner_name", m->o.examiner);
	json_key_str(f, "evidence_number", m->o.evidence_number);
	json_key_str(f, "notes", m->o.notes);
	json_key_str(f, "acquiry_software_version", VERSION);
	json_key_str(f, "acquiry_operating_system", "Linux");
	json_key_str(f, "acquiry_date", t0);
	json_key_str(f, "system_date", t0);
	json_key_str(f, "model", m->o.model);
	json_key_str(f, "serial_number", m->o.serial);
	if (m->is_blk) {
		json_key_str(f, "vendor", m->dev.vendor);
		json_key_str(f, "revision", m->dev.revision);
		json_key_str(f, "wwn", m->dev.wwn);
		json_key_str(f, "bus", m->dev.bus);
		json_key_str(f, "source_kind", m->dev.source_kind);
		json_key_str(f, "parent_device", m->dev.parent);
		json_key_str(f, "partition_number", m->dev.partition_number);
		json_key_str(f, "partition_table", m->dev.partition_table);
		json_key_str(f, "partition_label", m->dev.partition_label);
		json_key_str(f, "partition_uuid", m->dev.partition_uuid);
		json_key_str(f, "partition_type", m->dev.partition_type);
		json_key_str(f, "label", m->dev.label);
		json_key_str(f, "filesystem", m->dev.filesystem);
		json_key_str(f, "uuid", m->dev.uuid);
		json_key_str(f, "volume_serial", m->dev.volume_serial);
	}
	json_key_str(f, "media_type", media_type_name(m->o.media_type));
	json_key_str(f, "media_flags", (m->o.media_flags & FLAG_PHYSICAL) ? "physical" : "logical");
	json_key_str(f, "compression_level", clvl);
	json_key_u32(f, "sectors_per_chunk", m->o.sectors_per_chunk);
	json_key_u32(f, "bytes_per_sector", m->o.bytes_per_sector);
	json_key_u64(f, "number_of_bytes", m->acquire_size);
	json_key_str(f, "number_of_bytes_human", acqh);
	json_key_int(f, "jobs", m->o.jobs);
	json_key_u64(f, "segment_file_size", m->o.segment_size);
	json_key_str(f, "segment_file_size_human", segh);
	json_key_str(f, "source", m->o.source);
	json_key_str(f, "source_type", m->is_blk ? "block device" : "regular file");
	json_key_u64(f, "source_size", m->media_size);
	json_key_str(f, "source_size_human", sizeh);
	json_key_str(f, "target", m->o.target);
	json_key_str(f, "start_time", t0);
	json_key_str(f, "end_time", t1);
	json_key_str(f, "duration", dur);
	fputs("  \"created_files\": [\n", f);
	for (i = 1; i <= m->seg_no; i++) {
		segment_path(path, sizeof(path), m->o.target, i);
		fputs("    ", f);
		json_escape(f, path);
		fputs(i < m->seg_no ? ",\n" : "\n", f);
	}
	fputs("  ],\n", f);
	json_key_str(f, "MD5", md5);
	fprintf(f, "  \"SHA-256\": ");
	json_escape(f, sha);
	if (m->nerrors) {
		fputs(",\n", f);
		json_key_u32(f, "read_error_count", m->nerrors);
		fputs("  \"read_errors\": [\n", f);
		for (i = 0; i < (int)m->nerrors; i++) {
			fprintf(f, "    {\"start_sector\": %" PRIu32 ", \"number_of_sectors\": %" PRIu32 "}%s\n",
				m->errors[i].start_sector, m->errors[i].number_of_sectors,
				i + 1 < (int)m->nerrors ? "," : "");
		}
		fputs("  ]\n", f);
	} else {
		fputc('\n', f);
	}
	fputs("}\n", f);
	fflush(f);
}

/* <target>.txt and <target>.json: hashes, sizes, case fields, command. */
static void write_log(mkewf_t *m, time_t ended, double elapsed) {
	char sizeh[64], acqh[64], segh[64], t0[64], t1[64], dur[64], clvl[64];
	char md5[40], sha[80], path[PATH_MAX];
	int i;

	human_bytes(sizeh, sizeof(sizeh), m->media_size);
	human_bytes(acqh, sizeof(acqh), m->acquire_size);
	human_bytes(segh, sizeof(segh), m->o.segment_size);
	iso_time(t0, sizeof(t0), m->started);
	iso_time(t1, sizeof(t1), ended);
	human_duration(dur, sizeof(dur), elapsed);
	hex_digest(md5, sizeof(md5), m->md5_sum, 16);
	hex_digest(sha, sizeof(sha), m->sha256_sum, 32);
	compression_level_str(m->o.compression, clvl, sizeof(clvl));

	log_line(m, "mkewf %s", VERSION);
	log_line(m, "");
	log_line(m, "Status:                %s", m->cancelled ? "cancelled" : "completed");
	log_line(m, "");
	log_line(m, "Metadata");
	log_line(m, "  case_number:                  %s", m->o.case_number);
	log_line(m, "  description:                  %s", m->o.description);
	log_line(m, "  examiner_name:                %s", m->o.examiner);
	log_line(m, "  evidence_number:              %s", m->o.evidence_number);
	log_line(m, "  notes:                        %s", m->o.notes);
	log_line(m, "  acquiry_software_version:     %s", VERSION);
	log_line(m, "  acquiry_operating_system:     Linux");
	log_line(m, "  acquiry_date:                 %s", t0);
	log_line(m, "  system_date:                  %s", t0);
	log_line(m, "  model:                        %s", m->o.model);
	log_line(m, "  serial_number:                %s", m->o.serial);
	if (m->is_blk) {
		log_line(m, "  vendor:                       %s", m->dev.vendor);
		log_line(m, "  revision:                     %s", m->dev.revision);
		log_line(m, "  wwn:                          %s", m->dev.wwn);
		log_line(m, "  bus:                          %s", m->dev.bus);
		log_line(m, "  source_kind:                  %s", m->dev.source_kind);
		log_line(m, "  parent_device:                %s", m->dev.parent);
		log_line(m, "  partition_number:             %s", m->dev.partition_number);
		log_line(m, "  partition_table:              %s", m->dev.partition_table);
		log_line(m, "  partition_label:              %s", m->dev.partition_label);
		log_line(m, "  partition_uuid:               %s", m->dev.partition_uuid);
		log_line(m, "  partition_type:               %s", m->dev.partition_type);
		log_line(m, "  label:                        %s", m->dev.label);
		log_line(m, "  filesystem:                   %s", m->dev.filesystem);
		log_line(m, "  uuid:                         %s", m->dev.uuid);
		log_line(m, "  volume_serial:                %s", m->dev.volume_serial);
	}
	log_line(m, "  media_type:                   %s", media_type_name(m->o.media_type));
	log_line(m, "  media_flags:                  %s", (m->o.media_flags & FLAG_PHYSICAL) ? "physical" : "logical");
	log_line(m, "  compression_level:            %s", clvl);
	log_line(m, "  sectors_per_chunk:            %" PRIu32, m->o.sectors_per_chunk);
	log_line(m, "  bytes_per_sector:             %" PRIu32, m->o.bytes_per_sector);
	log_line(m, "  number_of_bytes:              %s (%" PRIu64 " bytes)", acqh, m->acquire_size);
	log_line(m, "  jobs:                         %d", m->o.jobs);
	log_line(m, "  segment_file_size:            %s (%" PRIu64 " bytes)", segh, m->o.segment_size);
	log_line(m, "  source:                       %s (%s, %s / %" PRIu64 " bytes)",
		m->o.source, m->is_blk ? "block device" : "regular file", sizeh, m->media_size);
	log_line(m, "  target:                       %s", m->o.target);
	log_line(m, "");
	log_line(m, "Start time:            %s", t0);
	log_line(m, "End time:              %s", t1);
	log_line(m, "Duration:              %s", dur);
	log_line(m, "");
	log_line(m, "Created file(s)");
	for (i = 1; i <= m->seg_no; i++) {
		segment_path(path, sizeof(path), m->o.target, i);
		log_line(m, "  %s", path);
	}
	log_line(m, "");
	log_line(m, "MD5:                   %s", md5);
	log_line(m, "SHA-256:               %s", sha);
	if (m->nerrors) {
		log_line(m, "");
		log_line(m, "Read errors:           %" PRIu32, m->nerrors);
		for (i = 0; i < (int)m->nerrors; i++)
			log_line(m, "  start sector %" PRIu32 "  sectors %" PRIu32,
				m->errors[i].start_sector, m->errors[i].number_of_sectors);
	}
	if (!m->cancelled)
		write_json(m, clvl, sizeh, acqh, segh, t0, t1, dur, md5, sha);
}

static void print_status(mkewf_t *m, uint64_t done_bytes, int force) {
	struct timespec now;
	double elapsed, remain;
	uint64_t rate, eta_sec;
	char t[64], eta[32];
	int pct;
	unsigned long h, min, s;

	clock_gettime(CLOCK_MONOTONIC, &now);
	if (!force) {
		if (m->last_progress && now.tv_sec - m->last_progress < PROGRESS_INTERVAL)
			return;
		m->last_progress = now.tv_sec;
	}
	elapsed = (now.tv_sec - m->t0.tv_sec) + (now.tv_nsec - m->t0.tv_nsec) / 1e9;
	if (elapsed <= 0) elapsed = 0.001;
	rate = (uint64_t)(done_bytes / elapsed);
	if (elapsed < PROGRESS_ETA_DELAY)
		remain = -1;
	else if (done_bytes >= m->acquire_size)
		remain = 0;
	else if (rate)
		remain = (double)(m->acquire_size - done_bytes) / (double)rate;
	else
		remain = -1;
	pct = m->acquire_size ? (int)((done_bytes * 100) / m->acquire_size) : 100;
	if (pct > 100) pct = 100;
	human_bytes_info(t, sizeof(t), m->acquire_size);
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
		char sp = SPIN_FRAMES[m->spin_frame & 3];
		char line[160];
		if (!force)
			m->spin_frame++;
		snprintf(line, sizeof(line), "...acquired %3d%% of %s, ETA: %s %c", pct, t, eta, sp);
		overwrite_status(m, line);
	}
	fflush(stdout);
}

static void clear_progress(int tty) {
	(void)tty;
	status_erase();
}

static void *progress_main(void *arg) {
	mkewf_t *m = arg;
	print_status(m, atomic_load_explicit(&m->done_bytes, memory_order_relaxed), 0);
	while (!m->progress_stop) {
		struct pollfd pfd;
		nfds_t nfd = 0;
		int pr;
		if (g_cancel_r >= 0) {
			pfd.fd = g_cancel_r;
			pfd.events = POLLIN;
			nfd = 1;
		}
		pr = poll(nfd ? &pfd : NULL, nfd, 1000);
		if (m->progress_stop) break;
		if (nfd && pr > 0 && (pfd.revents & POLLIN)) {
			char buf[64];
			while (read(g_cancel_r, buf, sizeof buf) > 0) {}
		}
		if (g_stop) {
			wake_pipeline(m);
			continue;
		}
		if (!m->progress_stop) {
			print_status(m, atomic_load_explicit(&m->done_bytes, memory_order_relaxed), 0);
			fflush(stdout);
		}
	}
	return NULL;
}

static int start_progress(mkewf_t *m, pthread_t *th) {
	pthread_condattr_t ca;
	m->stdout_tty = isatty(STDOUT_FILENO);
	setvbuf(stdout, NULL, _IONBF, 0);
	atomic_store_explicit(&m->done_bytes, 0, memory_order_relaxed);
	m->progress_stop = 0;
	pthread_mutex_init(&m->progress_mx, NULL);
	pthread_condattr_init(&ca);
	pthread_condattr_setclock(&ca, CLOCK_MONOTONIC);
	pthread_cond_init(&m->progress_cv, &ca);
	pthread_condattr_destroy(&ca);
	if (pthread_create(th, NULL, progress_main, m) != 0) die("pthread_create progress");
	return 1;
}

static void stop_progress(mkewf_t *m, pthread_t th, int running) {
	if (running) {
		pthread_mutex_lock(&m->progress_mx);
		m->progress_stop = 1;
		pthread_cond_signal(&m->progress_cv);
		pthread_mutex_unlock(&m->progress_mx);
		cancel_kick();
		pthread_join(th, NULL);
		pthread_mutex_destroy(&m->progress_mx);
		pthread_cond_destroy(&m->progress_cv);
	}
	clear_progress(m->stdout_tty);
}

/* Start the pipeline, write segments, then hash/digest/done. */
static void acquire(mkewf_t *m) {
	pthread_t reader, workers[MAX_JOBS], progress;
	struct libdeflate_compressor *c = NULL;
	int i, total = m->o.jobs, nw, serial, wait_state, progress_on;
	uint64_t done_bytes = 0, idx;

	serial = (total <= 1);
	m->stdout_tty = isatty(STDOUT_FILENO);
	setvbuf(stdout, NULL, _IONBF, 0);
	/* Uncompressed: extra compressor threads only memcpy. Reader+writer is faster. */
	if (m->o.compression <= 0)
		nw = 0;
	else
		nw = total >= 3 ? total - 2 : 0;
	m->nslots = choose_nslots(m->chunk_size, nw, serial, m->o.compression > 0);
	m->win_cap = READ_WINDOW;
	if (m->win_cap > m->acquire_size) m->win_cap = (size_t)m->acquire_size;
	if (m->win_cap < (size_t)m->chunk_size) m->win_cap = (size_t)m->chunk_size;
	m->win = xmemalign(m->win_cap);
	m->win_off = UINT64_MAX;
	m->win_len = 0;
	for (i = 0; i < m->nslots; i++) {
		m->slots[i].state = SLOT_EMPTY;
		m->slots[i].raw = xmemalign((size_t)m->chunk_size);
		m->slots[i].out = m->o.compression > 0 ? xmemalign((size_t)m->chunk_size + 64) : NULL;
	}
	m->table = xmalloc(MAX_TABLE_ENTRIES * sizeof(uint32_t));
	open_segment(m, 1);
	begin_sectors(m);
	progress_on = start_progress(m, &progress);

	if (serial) {
		if (m->o.compression > 0) {
			c = libdeflate_alloc_compressor(m->o.compression);
			if (!c) die("libdeflate_alloc_compressor failed");
		}
		for (idx = 0; idx < m->chunk_count; idx++) {
			slot_t *s = &m->slots[0];
			uint64_t off = idx * m->chunk_size;
			size_t want = (size_t)m->chunk_size;
			if (g_stop) break;
			if (off + want > m->acquire_size)
				want = (size_t)(m->acquire_size - off);
			if (read_chunk(m, s->raw, want, off) != 0) {
				if (g_stop) break;
				die("read failed at offset %" PRIu64 ": %s", off, strerror(errno));
			}
			s->raw_len = want;
			hash_bytes(m, s->raw, want);
			compress_slot(s, c, m->o.compression);
			emit_chunk(m, s);
			done_bytes += s->raw_len;
			atomic_store_explicit(&m->done_bytes, done_bytes, memory_order_relaxed);
		}
		libdeflate_free_compressor(c);
	} else {
		wait_state = nw > 0 ? SLOT_DONE : SLOT_RAW;
		pthread_mutex_init(&m->mx, NULL);
		pthread_cond_init(&m->cv_empty, NULL);
		pthread_cond_init(&m->cv_raw, NULL);
		pthread_cond_init(&m->cv_done, NULL);
		m->pipe_live = 1;
		if (nw == 0 && m->o.compression > 0) {
			c = libdeflate_alloc_compressor(m->o.compression);
			if (!c) die("libdeflate_alloc_compressor failed");
		}
		start_prefetch(m);
		if (pthread_create(&reader, NULL, reader_main, m) != 0) die("pthread_create reader");
		for (i = 0; i < nw; i++)
			if (pthread_create(&workers[i], NULL, worker_main, m) != 0) die("pthread_create worker");
		for (m->write_index = 0; m->write_index < m->chunk_count; m->write_index++) {
			slot_t *s;
			int ready;
			pthread_mutex_lock(&m->mx);
			s = &m->slots[m->write_index % m->nslots];
			while (!m->fail && s->state != wait_state) {
				if (g_stop && s->state == SLOT_EMPTY) break;
				pthread_cond_wait(wait_state == SLOT_DONE ? &m->cv_done : &m->cv_raw, &m->mx);
			}
			ready = (!m->fail && s->state == wait_state);
			if (ready && wait_state == SLOT_RAW) s->state = SLOT_BUSY;
			pthread_mutex_unlock(&m->mx);
			if (m->fail) break;
			if (!ready) break;
			if (nw == 0) compress_slot(s, c, m->o.compression);
			hash_bytes(m, s->raw, s->raw_len);
			emit_chunk(m, s);
			done_bytes += s->raw_len;
			atomic_store_explicit(&m->done_bytes, done_bytes, memory_order_relaxed);
			pthread_mutex_lock(&m->mx);
			s->state = SLOT_EMPTY;
			pthread_cond_signal(&m->cv_empty);
			pthread_mutex_unlock(&m->mx);
		}
		pthread_join(reader, NULL);
		stop_prefetch(m);
		pthread_mutex_lock(&m->mx);
		pthread_cond_broadcast(&m->cv_raw);
		pthread_mutex_unlock(&m->mx);
		for (i = 0; i < nw; i++) pthread_join(workers[i], NULL);
		libdeflate_free_compressor(c);
		if (m->fail) {
			stop_progress(m, progress, progress_on);
			m->pipe_live = 0;
			pthread_mutex_destroy(&m->mx);
			pthread_cond_destroy(&m->cv_empty);
			pthread_cond_destroy(&m->cv_raw);
			pthread_cond_destroy(&m->cv_done);
			die("%s", m->fail_msg);
		}
	}

	if (g_stop && done_bytes < m->acquire_size)
		m->cancelled = 1;
	if (m->cancelled)
		commit_acquired_size(m, done_bytes);
	md5_final(&m->md5, m->md5_sum);
	sha256_final(&m->sha256, m->sha256_sum);
	finish_chunk_run(m);
	close_segment(m);
	stop_progress(m, progress, progress_on);
	if (!serial) {
		m->pipe_live = 0;
		pthread_mutex_destroy(&m->mx);
		pthread_cond_destroy(&m->cv_empty);
		pthread_cond_destroy(&m->cv_raw);
		pthread_cond_destroy(&m->cv_done);
	}
	for (i = 0; i < m->nslots; i++) {
		free(m->slots[i].raw);
		free(m->slots[i].out);
	}
	free(m->win);
	m->win = NULL;
}

int main(int argc, char **argv) {	/* parse, open source, acquire, write sidecars */
	mkewf_t m;
	bind_stdio();
	if (argv[0] && argv[0][0])
		snprintf(g_argv0, sizeof(g_argv0), "%s", argv[0]);
	char hs[80], tbuf[64], dur[16], logpath[PATH_MAX], jsonpath[PATH_MAX];
	struct timespec t1;
	time_t done;
	double elapsed;
	memset(&m, 0, sizeof(m));
	parse_args(&m.o, argc, argv);
	deposit_source_proof(m.o.target);
	setup_cancel();
	if (snprintf(logpath, sizeof(logpath), "%s.txt", m.o.target) >= (int)sizeof(logpath))
		die("target path too long");
	if (snprintf(jsonpath, sizeof(jsonpath), "%s.json", m.o.target) >= (int)sizeof(jsonpath))
		die("target path too long");
	m.src_fd = open(m.o.source, O_RDONLY | O_NOATIME);
	if (m.src_fd < 0) m.src_fd = open(m.o.source, O_RDONLY);
	if (m.src_fd < 0) die("cannot open %s: %s", m.o.source, strerror(errno));
	posix_fadvise(m.src_fd, 0, 0, POSIX_FADV_SEQUENTIAL);
	m.media_size = source_size(m.src_fd, m.o.source, &m.is_blk);
	if (!m.o.bytes_per_sector) m.o.bytes_per_sector = source_sector_size(m.src_fd, m.is_blk);
	m.o.media_flags = m.is_blk ? (FLAG_IMAGE | FLAG_PHYSICAL) : FLAG_IMAGE;
	if (m.is_blk) {
		collect_devinfo(&m);
		if (!m.o.model[0])
			read_sysfs_attr(m.o.source, "model", &m.o.model);
		if (!m.o.serial[0])
			read_sysfs_attr(m.o.source, "serial", &m.o.serial);
#ifdef BLKRAGET
		if (ioctl(m.src_fd, BLKRAGET, &m.old_ra) == 0 &&
		    ioctl(m.src_fd, BLKRASET, (unsigned long)BLK_READAHEAD_SECT) == 0)
			m.have_ra = 1;
#endif
	} else {
		free(m.o.model);
		m.o.model = xstrdup("file");
	}
	m.acquire_size = pad_to_sector(m.media_size, m.o.bytes_per_sector);
	if (m.acquire_size == 0) die("nothing to acquire");
	resolve_segment_size(&m.o, m.acquire_size);
	m.chunk_size = (uint64_t)m.o.sectors_per_chunk * m.o.bytes_per_sector;
	m.chunk_count = (m.acquire_size + m.chunk_size - 1) / m.chunk_size;
	m.sector_count = m.acquire_size / m.o.bytes_per_sector;
	make_guid(m.guid);
	m.started = time(NULL);
	clock_gettime(CLOCK_MONOTONIC, &m.t0);
	build_volume(&m);
	md5_init(&m.md5);
	sha256_init(&m.sha256);
	iso_time(tbuf, sizeof(tbuf), m.started);
	printf("mkewf %s\n\n", VERSION);
	printf("Storage media information:\n");
	printf("Type: %s\n", m.is_blk ? "Device" : "Regular file");
	human_bytes(hs, sizeof(hs), m.media_size);
	printf("Media size: %s (%" PRIu64 " bytes)\n", hs, m.media_size);
	if (m.acquire_size != m.media_size) {
		human_bytes(hs, sizeof(hs), m.acquire_size);
		printf("Acquired size: %s (%" PRIu64 " bytes, last sector zero-padded)\n",
			hs, m.acquire_size);
	}
	printf("Bytes per sector: %" PRIu32 "\n", m.o.bytes_per_sector);
	if (m.is_blk)
		print_devinfo(&m);
	else {
		if (m.o.model[0]) printf("Model: %s\n", m.o.model);
		if (m.o.serial[0]) printf("Serial: %s\n", m.o.serial);
	}
	printf("\nAcquiry started at: %s\n\n", tbuf);
	printf("This could take a while.\n\n");
	{
		int used = m.o.jobs <= 1 ? 1 : (m.o.compression <= 0 ? 2 : m.o.jobs);
		printf("Using %d threads\n\n", used);
	}
	fflush(stdout);
	write_proof_files(m.o.target);
	acquire(&m);
	clock_gettime(CLOCK_MONOTONIC, &t1);
	elapsed = (t1.tv_sec - m.t0.tv_sec) + (t1.tv_nsec - m.t0.tv_nsec) / 1e9;
	done = time(NULL);
	iso_time(tbuf, sizeof(tbuf), done);
	human_duration(dur, sizeof(dur), elapsed);
	if (!m.cancelled) {
		printf("Acquiry completed at: %s\n", tbuf);
		printf("Acquiry took: %s\n\n", dur);
		hex_digest(hs, sizeof(hs), m.md5_sum, 16);
		printf("MD5 hash: %s\n", hs);
		hex_digest(hs, sizeof(hs), m.sha256_sum, 32);
		printf("SHA256 hash: %s\n", hs);
		if (m.nerrors)
			printf("Read errors: %" PRIu32 " (zero-filled)\n", m.nerrors);
		m.logf = fopen(logpath, "wb");
		if (!m.logf) die("cannot write log %s: %s", logpath, strerror(errno));
		m.jsonf = fopen(jsonpath, "wb");
		if (!m.jsonf) die("cannot write JSON %s: %s", jsonpath, strerror(errno));
		write_log(&m, done, elapsed);
		fclose(m.logf);
		m.logf = NULL;
		fclose(m.jsonf);
		m.jsonf = NULL;
		give_to_invoker(logpath);
		give_to_invoker(jsonpath);
	}
#ifdef BLKRASET
	if (m.have_ra)
		(void)ioctl(m.src_fd, BLKRASET, m.old_ra);
#endif
	close(m.src_fd);
	if (g_cancel_r >= 0) close(g_cancel_r);
	if (g_cancel_w >= 0) close(g_cancel_w);
	write_proof_files(m.o.target);
	give_job_files_to_invoker(m.o.target, m.seg_no);
	free(m.table);
	free(m.errors);
	free(m.o.source);
	free(m.o.target);
	free(m.o.case_number);
	free(m.o.evidence_number);
	free(m.o.description);
	free(m.o.examiner);
	free(m.o.notes);
	free(m.o.model);
	free(m.o.serial);
	if (m.fail) {
		printf("\nmkewf: %s\n", m.fail_msg[0] ? m.fail_msg : "acquire failed");
		fflush(stdout);
		return 1;
	}
	if (m.cancelled) {
		printf("\nmkewf: cancelled\n");
		fflush(stdout);
		return g_sig == SIGTERM ? 143 : 130;
	}
	return 0;
}
