/* Write <target>.progs.zip with original tool names (ZIP store).
 * Merges into an existing zip so acquire then verify keep both tools.
 * Needs libdeflate.h for CRC-32. Include after stdio/stdlib/string/stdint. */

#ifndef PROOFZIP_H
#define PROOFZIP_H

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define PROOF_ZIP_MAX 16

typedef struct {
	char name[128];
	unsigned char *data;
	size_t len;
	int owned;
} proof_zip_mem;

static uint16_t proof_u16(const unsigned char *p) {
	return (uint16_t)(p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t proof_u32(const unsigned char *p) {
	return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
		((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void proof_put_u16(unsigned char *p, unsigned v) {
	p[0] = (unsigned char)v;
	p[1] = (unsigned char)(v >> 8);
}

static void proof_put_u32(unsigned char *p, unsigned v) {
	p[0] = (unsigned char)v;
	p[1] = (unsigned char)(v >> 8);
	p[2] = (unsigned char)(v >> 16);
	p[3] = (unsigned char)(v >> 24);
}

static void proof_dos_now(uint16_t *d, uint16_t *t) {
	time_t now = time(NULL);
	struct tm tm_buf;
#ifdef _WIN32
	struct tm *tm = localtime(&now);
	if (tm)
		tm_buf = *tm;
	else
		memset(&tm_buf, 0, sizeof(tm_buf));
#else
	if (localtime_r(&now, &tm_buf) == NULL)
		memset(&tm_buf, 0, sizeof(tm_buf));
#endif
	{
		int year = tm_buf.tm_year + 1900;
		int mon = tm_buf.tm_mon + 1;
		int day = tm_buf.tm_mday;
		if (year < 1980)
			year = 1980;
		if (mon < 1)
			mon = 1;
		if (day < 1)
			day = 1;
		*d = (uint16_t)(((year - 1980) << 9) | (mon << 5) | day);
		*t = (uint16_t)((tm_buf.tm_hour << 11) | (tm_buf.tm_min << 5)
			| (tm_buf.tm_sec / 2));
	}
}

static const char *proof_zip_basename(const char *path, const char *fallback) {
	const char *s, *b;
	if (!path || !path[0])
		return fallback;
	s = strrchr(path, '/');
	b = strrchr(path, '\\');
	if (b && (!s || b > s))
		s = b;
	s = s ? s + 1 : path;
	if (!s[0] || strcmp(s, "exe") == 0)
		return fallback;
	return s;
}

static int proof_zip_slurp(const char *path, unsigned char **out, size_t *len) {
	FILE *f;
	unsigned char *p = NULL;
	size_t cap = 0, n = 0;

	f = fopen(path, "rb");
	if (!f)
		return -1;
	for (;;) {
		size_t r;
		if (n + 65536 > cap) {
			size_t ncap = cap ? cap * 2 : (size_t)1 << 20;
			unsigned char *q = (unsigned char *)realloc(p, ncap);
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
	*out = p;
	*len = n;
	return 0;
}

static void proof_zip_free(proof_zip_mem *m, int n) {
	int i;
	for (i = 0; i < n; i++) {
		if (m[i].owned)
			free(m[i].data);
		m[i].data = NULL;
		m[i].owned = 0;
		m[i].len = 0;
	}
}

static int proof_zip_put(proof_zip_mem *m, int *n, int cap,
	const char *name, unsigned char *data, size_t len, int owned)
{
	int i;
	if (!name || !name[0] || !data)
		return -1;
	for (i = 0; i < *n; i++) {
		if (strcmp(m[i].name, name) == 0) {
			if (m[i].owned)
				free(m[i].data);
			m[i].data = data;
			m[i].len = len;
			m[i].owned = owned;
			return 0;
		}
	}
	if (*n >= cap)
		return -1;
	snprintf(m[*n].name, sizeof(m[*n].name), "%s", name);
	m[*n].data = data;
	m[*n].len = len;
	m[*n].owned = owned;
	(*n)++;
	return 0;
}

static int proof_zip_load(const char *path, proof_zip_mem *m, int *n, int cap) {
	unsigned char *buf = NULL;
	size_t len = 0, i, eocd = (size_t)-1;
	uint32_t cd_off, cd_size;
	int entries, e;

	*n = 0;
	if (proof_zip_slurp(path, &buf, &len) != 0)
		return -1;
	if (len < 22) {
		free(buf);
		return -1;
	}
	for (i = len - 22; i > 0; i--) {
		if (proof_u32(buf + i) == 0x06054b50u) {
			eocd = i;
			break;
		}
		if (len - i > 65535 + 22)
			break;
	}
	if (eocd == (size_t)-1 && proof_u32(buf) == 0x06054b50u)
		eocd = 0;
	if (eocd == (size_t)-1) {
		free(buf);
		return -1;
	}
	entries = proof_u16(buf + eocd + 10);
	cd_size = proof_u32(buf + eocd + 12);
	cd_off = proof_u32(buf + eocd + 16);
	if ((size_t)cd_off + (size_t)cd_size > len) {
		free(buf);
		return -1;
	}
	i = cd_off;
	for (e = 0; e < entries && e < cap; e++) {
		uint16_t method, namelen, extra, comment;
		uint32_t local_off, uncomp, comp;
		size_t data_off, name_n;
		unsigned char *copy;
		if (i + 46 > (size_t)cd_off + (size_t)cd_size || proof_u32(buf + i) != 0x02014b50u)
			break;
		method = proof_u16(buf + i + 10);
		comp = proof_u32(buf + i + 20);
		uncomp = proof_u32(buf + i + 24);
		namelen = proof_u16(buf + i + 28);
		extra = proof_u16(buf + i + 30);
		comment = proof_u16(buf + i + 32);
		local_off = proof_u32(buf + i + 42);
		if (method != 0 || local_off + 30 > len)
			goto next;
		name_n = namelen;
		if (name_n >= sizeof(m[0].name))
			name_n = sizeof(m[0].name) - 1;
		{
			uint16_t loc_name = proof_u16(buf + local_off + 26);
			uint16_t loc_extra = proof_u16(buf + local_off + 28);
			data_off = (size_t)local_off + 30 + loc_name + loc_extra;
		}
		if (data_off + uncomp > len || comp != uncomp)
			goto next;
		copy = (unsigned char *)malloc(uncomp ? uncomp : 1);
		if (!copy) {
			free(buf);
			proof_zip_free(m, *n);
			*n = 0;
			return -1;
		}
		if (uncomp)
			memcpy(copy, buf + data_off, uncomp);
		memcpy(m[*n].name, buf + i + 46, name_n);
		m[*n].name[name_n] = '\0';
		m[*n].data = copy;
		m[*n].len = uncomp;
		m[*n].owned = 1;
		(*n)++;
	next:
		i += 46u + namelen + extra + comment;
	}
	free(buf);
	return 0;
}

static int proof_zip_write(const char *path, proof_zip_mem *m, int n) {
	FILE *f;
	unsigned char hdr[46];
	uint32_t *crc, *off;
	uint32_t cd_off, cd_size;
	uint16_t dos_date, dos_time;
	int i;
	char tmp[4096];

	if (n < 1)
		return -1;
	crc = (uint32_t *)calloc((size_t)n, sizeof(uint32_t));
	off = (uint32_t *)calloc((size_t)n, sizeof(uint32_t));
	if (!crc || !off) {
		free(crc);
		free(off);
		return -1;
	}
	if (snprintf(tmp, sizeof(tmp), "%s.tmp", path) >= (int)sizeof(tmp)) {
		free(crc);
		free(off);
		return -1;
	}
	f = fopen(tmp, "wb");
	if (!f) {
		free(crc);
		free(off);
		return -1;
	}
	proof_dos_now(&dos_date, &dos_time);
	for (i = 0; i < n; i++) {
		size_t nl = strlen(m[i].name);
		long pos = ftell(f);
		if (pos < 0 || nl == 0 || nl > 127) {
			fclose(f);
			free(crc);
			free(off);
			remove(tmp);
			return -1;
		}
		off[i] = (uint32_t)pos;
		crc[i] = libdeflate_crc32(0, m[i].data, m[i].len);
		memset(hdr, 0, 30);
		proof_put_u32(hdr, 0x04034b50u);
		proof_put_u16(hdr + 4, 20);
		proof_put_u16(hdr + 10, dos_time);
		proof_put_u16(hdr + 12, dos_date);
		proof_put_u32(hdr + 14, crc[i]);
		proof_put_u32(hdr + 18, (uint32_t)m[i].len);
		proof_put_u32(hdr + 22, (uint32_t)m[i].len);
		proof_put_u16(hdr + 26, (uint16_t)nl);
		if (fwrite(hdr, 1, 30, f) != 30 ||
		    fwrite(m[i].name, 1, nl, f) != nl ||
		    (m[i].len && fwrite(m[i].data, 1, m[i].len, f) != m[i].len)) {
			fclose(f);
			free(crc);
			free(off);
			remove(tmp);
			return -1;
		}
	}
	{
		long pos = ftell(f);
		if (pos < 0) {
			fclose(f);
			free(crc);
			free(off);
			remove(tmp);
			return -1;
		}
		cd_off = (uint32_t)pos;
	}
	for (i = 0; i < n; i++) {
		size_t nl = strlen(m[i].name);
		memset(hdr, 0, 46);
		proof_put_u32(hdr, 0x02014b50u);
		proof_put_u16(hdr + 4, 20);
		proof_put_u16(hdr + 6, 20);
		proof_put_u16(hdr + 12, dos_time);
		proof_put_u16(hdr + 14, dos_date);
		proof_put_u32(hdr + 16, crc[i]);
		proof_put_u32(hdr + 20, (uint32_t)m[i].len);
		proof_put_u32(hdr + 24, (uint32_t)m[i].len);
		proof_put_u16(hdr + 28, (uint16_t)nl);
		proof_put_u32(hdr + 42, off[i]);
		if (fwrite(hdr, 1, 46, f) != 46 || fwrite(m[i].name, 1, nl, f) != nl) {
			fclose(f);
			free(crc);
			free(off);
			remove(tmp);
			return -1;
		}
	}
	{
		long pos = ftell(f);
		if (pos < 0) {
			fclose(f);
			free(crc);
			free(off);
			remove(tmp);
			return -1;
		}
		cd_size = (uint32_t)pos - cd_off;
	}
	memset(hdr, 0, 22);
	proof_put_u32(hdr, 0x06054b50u);
	proof_put_u16(hdr + 8, (uint16_t)n);
	proof_put_u16(hdr + 10, (uint16_t)n);
	proof_put_u32(hdr + 12, cd_size);
	proof_put_u32(hdr + 16, cd_off);
	if (fwrite(hdr, 1, 22, f) != 22 || fclose(f) != 0) {
		free(crc);
		free(off);
		remove(tmp);
		return -1;
	}
	free(crc);
	free(off);
	remove(path);
	if (rename(tmp, path) != 0) {
		remove(tmp);
		return -1;
	}
	return 0;
}

static int write_progs_zip(const char *zip_path, const char *exe_path,
	const char *exe_name, const char *src_name,
	const unsigned char *src, unsigned src_len, int speak)
{
	proof_zip_mem mem[PROOF_ZIP_MAX];
	int n = 0;
	unsigned char *exe = NULL, *lic = NULL;
	size_t exe_len = 0, lic_len = 0;
	char lic_path[4096];
	const char *slash, *bslash, *sep;
	int have_lic = 0;

	memset(mem, 0, sizeof(mem));
	proof_zip_load(zip_path, mem, &n, PROOF_ZIP_MAX);

	if (!exe_path || proof_zip_slurp(exe_path, &exe, &exe_len) != 0)
		goto fail;
	if (proof_zip_put(mem, &n, PROOF_ZIP_MAX, exe_name, exe, exe_len, 1) != 0) {
		free(exe);
		goto fail;
	}
	if (!src || !src_len || !src_name)
		goto fail;
	if (proof_zip_put(mem, &n, PROOF_ZIP_MAX, src_name,
			(unsigned char *)src, src_len, 0) != 0)
		goto fail;

	slash = exe_path ? strrchr(exe_path, '/') : NULL;
	bslash = exe_path ? strrchr(exe_path, '\\') : NULL;
	sep = slash;
	if (bslash && (!sep || bslash > sep))
		sep = bslash;
	if (sep && (size_t)(sep - exe_path + 1 + 8) < sizeof(lic_path)) {
		memcpy(lic_path, exe_path, (size_t)(sep - exe_path + 1));
		memcpy(lic_path + (sep - exe_path + 1), "LICENSE", 8);
		if (proof_zip_slurp(lic_path, &lic, &lic_len) == 0)
			have_lic = 1;
	}
	if (!have_lic) {
		if (!g_proof_license_len)
			goto fail;
		lic = (unsigned char *)g_proof_license;
		lic_len = g_proof_license_len;
	}
	if (proof_zip_put(mem, &n, PROOF_ZIP_MAX, "LICENSE", lic, lic_len, have_lic) != 0) {
		if (have_lic)
			free(lic);
		goto fail;
	}
	if (proof_zip_write(zip_path, mem, n) != 0)
		goto fail;
	proof_zip_free(mem, n);
	if (speak)
		printf("Forensic proof: %s\n", zip_path);
	return 0;
fail:
	proof_zip_free(mem, n);
	return -1;
}

#endif
