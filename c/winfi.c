/* winfi */
/* Written for Windows 10/11 64-bit + MinGW-w64 */
/* Author: Markus Thilo */
/* E-mail: markus.thilo@proton.me */
/* License: MIT */
/*
 * Disk Management-style GUI that runs mkewf.exe then chckewf.exe.
 * Last settings are stored in config.toml next to the executable.
 *
 * Compile (MinGW-w64, Windows 10/11 x86_64):
 *   x86_64-w64-mingw32-windres -O coff --target=pe-x86-64 -o winfi_res.o winfi.rc
 *   x86_64-w64-mingw32-gcc -O2 -mwindows -static -o winfi.exe winfi.c winfi_res.o -lcomctl32 -lcomdlg32 -lgdi32 -lshell32 -lole32
 */

#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#include <ctype.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include <commctrl.h>
#include <commdlg.h>
#include <shlobj.h>
#include <winioctl.h>

#ifdef PATH_MAX
#undef PATH_MAX
#endif
#define PATH_MAX 4096

const char *VERSION = "0.1.0_2026-10-31";

#define IDI_APPICON	2

#define ID_DISKLIST	100
#define ID_REFRESH	101
#define ID_SOURCE	102
#define ID_BROWSESRC	103
#define ID_TARGET	104
#define ID_BROWSETGT	105
#define ID_BROWSEPARENT	106
#define ID_CASE		110
#define ID_EVIDENCE	111
#define ID_EXAMINER	112
#define ID_DESC		113
#define ID_NOTES	114
#define ID_COMP		115
#define ID_JOBS		116
#define ID_SPC		117
#define ID_BPS		118
#define ID_SEG		119
#define ID_RETRIES	120
#define ID_MEDIA	121
#define ID_FLAGS	122
#define ID_VERIFY	130
#define ID_START	131
#define ID_VERIFYONLY	132
#define ID_STATUS	140
#define ID_OUTPUT	141

#define WM_APP_LOG	(WM_APP + 1)
#define WM_APP_DONE	(WM_APP + 2)

#define ST_IDLE		0
#define ST_RUN		1
#define ST_OK		2
#define ST_ERR		3

#define MAX_DISKS	256
#define MAX_PHYS	64
#define KIND_PHYS	0
#define KIND_VOL	1
#define KIND_PART	2
#define OUT_MAX		(256 * 1024)

typedef struct {
	int n;
	int part;
	int kind;
	UINT dtype;
	uint64_t start;
	char path[PATH_MAX];
	char name[80];
	char letters[80];
	char label[128];
	char fs[32];
	char model[256];
	char sizeh[64];
	char bus[32];
	uint32_t sector;
	uint64_t bytes;
} disk_t;

typedef struct {
	HWND hwnd;
	int verify_after;
	int verify_only;
	char mkewf[PATH_MAX + 16];
	char chckewf[PATH_MAX + 16];
	char cmd_mk[PATH_MAX * 2];
	char cmd_ck[PATH_MAX * 2];
} job_t;

static HWND g_hwnd;
static HWND g_disk, g_out, g_status;
static HBRUSH g_brRed, g_brRed2, g_brGreen, g_brBack, g_brRun;
static HFONT g_font, g_fontBold;
static int g_state = ST_IDLE;
static int g_blink;
static int g_busy;
static char g_statustext[512] = "Ready";
static disk_t g_disks[MAX_DISKS];
static int g_ndisks;
static HANDLE g_worker;
static char g_filename_fmt[256] = "%E_%D";
static int g_min_w = 800;
static int g_min_h = 600;

static void human_bytes(char *dst, size_t dstsz, uint64_t n) {
	static const char *u[] = { "B", "KiB", "MiB", "GiB", "TiB", "PiB" };
	double v = (double)n;
	int i = 0;
	while (v >= 1024.0 && i < 5) { v /= 1024.0; i++; }
	if (i == 0) snprintf(dst, dstsz, "%llu B", (unsigned long long)n);
	else snprintf(dst, dstsz, "%.1f %s", v, u[i]);
}

static void get_text(HWND p, int id, char *dst, size_t n) {
	GetDlgItemTextA(p, id, dst, (int)n);
	dst[n - 1] = '\0';
}

static void trim(char *s) {
	char *e;
	while (*s == ' ' || *s == '\t') memmove(s, s + 1, strlen(s));
	e = s + strlen(s);
	while (e > s && (e[-1] == ' ' || e[-1] == '\t' || e[-1] == '\r' || e[-1] == '\n'))
		*--e = '\0';
}

static void quote(char *dst, size_t n, const char *s) {
	if (!s || !s[0]) {
		snprintf(dst, n, "\"\"");
		return;
	}
	if (!strpbrk(s, " \t\"")) {
		snprintf(dst, n, "%s", s);
		return;
	}
	snprintf(dst, n, "\"%s\"", s);
}

static void append_opt(char *cmd, size_t n, const char *flag, const char *val) {
	char q[PATH_MAX + 8];
	if (!val || !val[0]) return;
	quote(q, sizeof(q), val);
	snprintf(cmd + strlen(cmd), n - strlen(cmd), " %s %s", flag, q);
}

static const char *exe_dir(char *dir, size_t n) {
	char *slash;
	GetModuleFileNameA(NULL, dir, (DWORD)n);
	slash = strrchr(dir, '\\');
	if (!slash) slash = strrchr(dir, '/');
	if (slash) slash[1] = '\0';
	else snprintf(dir, n, ".\\");
	return dir;
}

static int file_exists(const char *p) {
	DWORD a = GetFileAttributesA(p);
	return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

static void config_path(char *dst, size_t n) {
	exe_dir(dst, n);
	snprintf(dst + strlen(dst), n - strlen(dst), "config.toml");
}

static void toml_unquote(const char *p, char *dst, size_t n);

static int apply_min_window(const char *s) {
	int w = 0, h = 0;
	if (!s || !s[0]) return 0;
	if (sscanf(s, "%d%*[xX]%d", &w, &h) != 2)
		return 0;
	if (w < 1 || h < 1) return 0;
	g_min_w = w;
	g_min_h = h;
	return 1;
}

static void load_min_window(void) {
	char path[PATH_MAX], line[2048], section[64], key[64], val[PATH_MAX];
	FILE *f;
	char *eq, *p;

	config_path(path, sizeof(path));
	f = fopen(path, "rb");
	if (!f) return;
	section[0] = '\0';
	while (fgets(line, sizeof(line), f)) {
		p = line;
		while (*p == ' ' || *p == '\t') p++;
		if (*p == '#' || *p == '\0' || *p == '\n' || *p == '\r')
			continue;
		if (*p == '[') {
			size_t i = 0;
			p++;
			while (*p && *p != ']' && i + 1 < sizeof(section))
				section[i++] = *p++;
			section[i] = '\0';
			continue;
		}
		if (section[0] && _stricmp(section, "settings") != 0 &&
		    _stricmp(section, "default_settings") != 0)
			continue;
		eq = strchr(p, '=');
		if (!eq) continue;
		*eq = '\0';
		{
			char *e = p + strlen(p);
			while (e > p && (e[-1] == ' ' || e[-1] == '\t'))
				*--e = '\0';
		}
		snprintf(key, sizeof(key), "%s", p);
		toml_unquote(eq + 1, val, sizeof(val));
		if (!strcmp(key, "min_window") && val[0])
			apply_min_window(val);
		else if (!strcmp(key, "min_width") && val[0]) {
			int w = atoi(val);
			if (w > 0) g_min_w = w;
		} else if (!strcmp(key, "min_height") && val[0]) {
			int h = atoi(val);
			if (h > 0) g_min_h = h;
		}
	}
	fclose(f);
}

static void toml_escape(char *dst, size_t n, const char *s) {
	size_t i = 0;
	if (!s) s = "";
	while (*s && i + 2 < n) {
		unsigned char ch = (unsigned char)*s++;
		if (ch == '\\' || ch == '"') {
			if (i + 3 >= n) break;
			dst[i++] = '\\';
			dst[i++] = (char)ch;
		} else if (ch == '\n') {
			if (i + 3 >= n) break;
			dst[i++] = '\\';
			dst[i++] = 'n';
		} else if (ch == '\r' || ch == '\t') {
			continue;
		} else {
			dst[i++] = (char)ch;
		}
	}
	if (n) dst[i < n ? i : n - 1] = '\0';
}

static void toml_unquote(const char *p, char *dst, size_t n) {
	size_t i = 0;
	while (*p == ' ' || *p == '\t') p++;
	if (*p == '"') {
		p++;
		while (*p && *p != '"' && i + 1 < n) {
			if (*p == '\\' && p[1]) {
				p++;
				if (*p == 'n') dst[i++] = '\n';
				else if (*p == 't') dst[i++] = '\t';
				else dst[i++] = *p;
				p++;
			} else {
				dst[i++] = *p++;
			}
		}
	} else if (*p == '\'') {
		p++;
		while (*p && *p != '\'' && i + 1 < n)
			dst[i++] = *p++;
	} else {
		while (*p && *p != '#' && *p != '\n' && *p != '\r' && i + 1 < n)
			dst[i++] = *p++;
		while (i && (dst[i - 1] == ' ' || dst[i - 1] == '\t'))
			i--;
	}
	if (n) dst[i < n ? i : n - 1] = '\0';
}

static void set_combo_text(HWND hwnd, int id, const char *s) {
	int n, i;
	char buf[64];
	if (!s || !s[0]) return;
	n = (int)SendDlgItemMessage(hwnd, id, CB_GETCOUNT, 0, 0);
	for (i = 0; i < n; i++) {
		buf[0] = '\0';
		SendDlgItemMessageA(hwnd, id, CB_GETLBTEXT, (WPARAM)i, (LPARAM)buf);
		if (_stricmp(buf, s) == 0) {
			SendDlgItemMessage(hwnd, id, CB_SETCURSEL, (WPARAM)i, 0);
			return;
		}
	}
}

static void get_combo_text(HWND hwnd, int id, char *dst, size_t n) {
	int i = (int)SendDlgItemMessage(hwnd, id, CB_GETCURSEL, 0, 0);
	dst[0] = '\0';
	if (i < 0) return;
	SendDlgItemMessageA(hwnd, id, CB_GETLBTEXT, (WPARAM)i, (LPARAM)dst);
	dst[n - 1] = '\0';
}

static void save_config(HWND hwnd) {
	char path[PATH_MAX], tmp[PATH_MAX];
	char exam[256], desc[512], notes[512];
	char jobs[32], bps[32], seg[64], retries[32];
	char spc[16], media[32], flags[32];
	char e_exam[512], e_desc[1024], e_notes[1024], e_fmt[256];
	char e_jobs[64], e_bps[64], e_seg[128], e_retries[64];
	char body[16384];
	int comp, verify;
	FILE *f;

	get_text(hwnd, ID_EXAMINER, exam, sizeof(exam)); trim(exam);
	get_text(hwnd, ID_DESC, desc, sizeof(desc)); trim(desc);
	get_text(hwnd, ID_NOTES, notes, sizeof(notes)); trim(notes);
	get_text(hwnd, ID_JOBS, jobs, sizeof(jobs)); trim(jobs);
	get_text(hwnd, ID_BPS, bps, sizeof(bps)); trim(bps);
	get_text(hwnd, ID_SEG, seg, sizeof(seg)); trim(seg);
	get_text(hwnd, ID_RETRIES, retries, sizeof(retries)); trim(retries);
	get_combo_text(hwnd, ID_SPC, spc, sizeof(spc));
	get_combo_text(hwnd, ID_MEDIA, media, sizeof(media));
	get_combo_text(hwnd, ID_FLAGS, flags, sizeof(flags));
	comp = (int)SendDlgItemMessage(hwnd, ID_COMP, CB_GETCURSEL, 0, 0);
	if (comp < 0) comp = 0;
	verify = (int)SendDlgItemMessage(hwnd, ID_VERIFY, BM_GETCHECK, 0, 0) == BST_CHECKED;

	toml_escape(e_exam, sizeof(e_exam), exam);
	toml_escape(e_desc, sizeof(e_desc), desc);
	toml_escape(e_notes, sizeof(e_notes), notes);
	toml_escape(e_fmt, sizeof(e_fmt), g_filename_fmt);
	toml_escape(e_jobs, sizeof(e_jobs), jobs);
	toml_escape(e_bps, sizeof(e_bps), bps);
	toml_escape(e_seg, sizeof(e_seg), seg);
	toml_escape(e_retries, sizeof(e_retries), retries);

	snprintf(body, sizeof(body),
		"# Settings for FallbackImager (winfi)\n"
		"# Portable: this file lives next to winfi.exe.\n"
		"# Updated when a task starts and when the app closes.\n"
		"# filename: %%C = case (-C), %%E = evidence (-E), %%D or %%d = description (-D)\n"
		"# min_window: smallest resizable size, e.g. 800x600\n"
		"\n"
		"[settings]\n"
		"filename = \"%s\"\n"
		"min_window = \"%dx%d\"\n"
		"examiner_name = \"%s\"\n"
		"description = \"%s\"\n"
		"notes = \"%s\"\n"
		"compression = %d\n"
		"jobs = \"%s\"\n"
		"sectors_per_chunk = \"%s\"\n"
		"bytes_per_sector = \"%s\"\n"
		"segment_size = \"%s\"\n"
		"read_error_retries = \"%s\"\n"
		"media = \"%s\"\n"
		"flags = \"%s\"\n"
		"verify = %s\n",
		e_fmt, g_min_w, g_min_h, e_exam, e_desc, e_notes,
		comp, e_jobs, spc, e_bps, e_seg, e_retries, media, flags,
		verify ? "true" : "false");

	config_path(path, sizeof(path));
	snprintf(tmp, sizeof(tmp), "%s.tmp", path);
	f = fopen(tmp, "wb");
	if (!f) return;
	fwrite(body, 1, strlen(body), f);
	fclose(f);
	MoveFileExA(tmp, path, MOVEFILE_REPLACE_EXISTING);
}

static void load_config(HWND hwnd) {
	char path[PATH_MAX], line[2048], section[64], key[64], val[PATH_MAX];
	FILE *f;
	char *eq, *p;

	config_path(path, sizeof(path));
	f = fopen(path, "rb");
	if (!f) return;
	section[0] = '\0';
	while (fgets(line, sizeof(line), f)) {
		p = line;
		while (*p == ' ' || *p == '\t') p++;
		if (*p == '#' || *p == '\0' || *p == '\n' || *p == '\r')
			continue;
		if (*p == '[') {
			size_t i = 0;
			p++;
			while (*p && *p != ']' && i + 1 < sizeof(section))
				section[i++] = *p++;
			section[i] = '\0';
			continue;
		}
		if (section[0] && _stricmp(section, "settings") != 0 &&
		    _stricmp(section, "default_settings") != 0)
			continue;
		eq = strchr(p, '=');
		if (!eq) continue;
		*eq = '\0';
		{
			char *e = p + strlen(p);
			while (e > p && (e[-1] == ' ' || e[-1] == '\t'))
				*--e = '\0';
		}
		snprintf(key, sizeof(key), "%s", p);
		toml_unquote(eq + 1, val, sizeof(val));
		if (!strcmp(key, "filename") && val[0]) {
			snprintf(g_filename_fmt, sizeof(g_filename_fmt), "%.*s",
				(int)sizeof(g_filename_fmt) - 1, val);
		}
		else if (!strcmp(key, "min_window") && val[0])
			apply_min_window(val);
		else if (!strcmp(key, "min_width") && val[0]) {
			int w = atoi(val);
			if (w > 0) g_min_w = w;
		} else if (!strcmp(key, "min_height") && val[0]) {
			int h = atoi(val);
			if (h > 0) g_min_h = h;
		}
		else if (!strcmp(key, "examiner_name"))
			SetDlgItemTextA(hwnd, ID_EXAMINER, val);
		else if (!strcmp(key, "description"))
			SetDlgItemTextA(hwnd, ID_DESC, val);
		else if (!strcmp(key, "notes"))
			SetDlgItemTextA(hwnd, ID_NOTES, val);
		else if (!strcmp(key, "jobs") && val[0])
			SetDlgItemTextA(hwnd, ID_JOBS, val);
		else if (!strcmp(key, "bytes_per_sector"))
			SetDlgItemTextA(hwnd, ID_BPS, val);
		else if (!strcmp(key, "segment_size") && val[0])
			SetDlgItemTextA(hwnd, ID_SEG, val);
		else if ((!strcmp(key, "read_error_retries") || !strcmp(key, "retries")) && val[0])
			SetDlgItemTextA(hwnd, ID_RETRIES, val);
		else if ((!strcmp(key, "sectors_per_chunk") || !strcmp(key, "sectors")) && val[0])
			set_combo_text(hwnd, ID_SPC, val);
		else if (!strcmp(key, "media"))
			set_combo_text(hwnd, ID_MEDIA, val);
		else if (!strcmp(key, "flags"))
			set_combo_text(hwnd, ID_FLAGS, val);
		else if (!strcmp(key, "compression") && val[0]) {
			int c = atoi(val);
			if (c >= 0 && c <= 12)
				SendDlgItemMessage(hwnd, ID_COMP, CB_SETCURSEL, (WPARAM)c, 0);
		} else if (!strcmp(key, "verify")) {
			int on = !_stricmp(val, "true") || !strcmp(val, "1") || !_stricmp(val, "yes");
			SendDlgItemMessage(hwnd, ID_VERIFY, BM_SETCHECK, on ? BST_CHECKED : BST_UNCHECKED, 0);
		}
	}
	fclose(f);
}

static void scrub_text(char *s) {
	char *p;
	for (p = s; *p; p++)
		if (*p == '\r' || *p == '\n' || *p == '\t') *p = ' ';
	while (p > s && p[-1] == ' ') *--p = '\0';
}

static void append_token(char *dst, size_t n, const char *tok) {
	if (!tok || !tok[0]) return;
	if (dst[0]) {
		if (strstr(dst, tok)) return;
		snprintf(dst + strlen(dst), n - strlen(dst), " %s", tok);
	} else {
		snprintf(dst, n, "%s", tok);
	}
}

static HANDLE open_dev(const char *path) {
	return CreateFileA(path, GENERIC_READ,
		FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
		NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, NULL);
}

static const char *kind_name(int kind) {
	if (kind == KIND_PHYS) return "Physical";
	if (kind == KIND_VOL) return "Volume";
	return "Partition";
}

static const char *bus_name(STORAGE_BUS_TYPE t) {
	switch (t) {
	case BusTypeScsi: return "SCSI";
	case BusTypeAtapi: return "ATAPI";
	case BusTypeAta: return "ATA";
	case BusType1394: return "1394";
	case BusTypeSsa: return "SSA";
	case BusTypeFibre: return "Fibre";
	case BusTypeUsb: return "USB";
	case BusTypeRAID: return "RAID";
	case BusTypeiScsi: return "iSCSI";
	case BusTypeSas: return "SAS";
	case BusTypeSata: return "SATA";
	case BusTypeSd: return "SD";
	case BusTypeMmc: return "MMC";
	case BusTypeVirtual: return "Virtual";
	case BusTypeFileBackedVirtual: return "VHD";
	case BusTypeSpaces: return "Spaces";
	case BusTypeNvme: return "NVMe";
	default: return "Disk";
	}
}

static int query_disk(int n, disk_t *d) {
	char path[64];
	HANDLE h;
	GET_LENGTH_INFORMATION gli;
	DISK_GEOMETRY_EX geo;
	STORAGE_PROPERTY_QUERY q;
	unsigned char buf[1024];
	STORAGE_DEVICE_DESCRIPTOR *desc;
	DWORD got = 0;

	memset(d, 0, sizeof(*d));
	d->n = n;
	d->part = -1;
	d->kind = KIND_PHYS;
	snprintf(path, sizeof(path), "\\\\.\\PhysicalDrive%d", n);
	snprintf(d->path, sizeof(d->path), "%s", path);
	snprintf(d->name, sizeof(d->name), "Disk %d", n);
	h = open_dev(path);
	if (h == INVALID_HANDLE_VALUE)
		return 0;
	if (DeviceIoControl(h, IOCTL_DISK_GET_LENGTH_INFO, NULL, 0, &gli, sizeof(gli), &got, NULL))
		d->bytes = (uint64_t)gli.Length.QuadPart;
	if (DeviceIoControl(h, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, NULL, 0, &geo, sizeof(geo), &got, NULL)) {
		d->sector = (uint32_t)geo.Geometry.BytesPerSector;
		if (!d->bytes && geo.DiskSize.QuadPart > 0)
			d->bytes = (uint64_t)geo.DiskSize.QuadPart;
	}
	memset(&q, 0, sizeof(q));
	q.PropertyId = StorageDeviceProperty;
	q.QueryType = PropertyStandardQuery;
	if (DeviceIoControl(h, IOCTL_STORAGE_QUERY_PROPERTY, &q, sizeof(q), buf, sizeof(buf), &got, NULL)) {
		desc = (STORAGE_DEVICE_DESCRIPTOR *)buf;
		snprintf(d->bus, sizeof(d->bus), "%s", bus_name(desc->BusType));
		if (desc->ProductIdOffset && desc->ProductIdOffset < got)
			snprintf(d->model, sizeof(d->model), "%s", (char *)buf + desc->ProductIdOffset);
	}
	CloseHandle(h);
	if (!d->model[0]) snprintf(d->model, sizeof(d->model), "PhysicalDrive%d", n);
	scrub_text(d->model);
	if (!d->bus[0]) snprintf(d->bus, sizeof(d->bus), "Disk");
	if (!d->sector) d->sector = 512;
	human_bytes(d->sizeh, sizeof(d->sizeh), d->bytes);
	return 1;
}

static int query_volume(const char *volname, disk_t *d) {
	char dev[MAX_PATH], paths[1024], *p;
	DWORD need = 0, got = 0;
	HANDLE h;
	GET_LENGTH_INFORMATION gli;
	DISK_GEOMETRY_EX geo;
	unsigned char ebuf[1024];
	VOLUME_DISK_EXTENTS *ext;

	memset(d, 0, sizeof(*d));
	d->n = -1;
	d->part = -1;
	d->kind = KIND_VOL;
	snprintf(dev, sizeof(dev), "%s", volname);
	{
		size_t n = strlen(dev);
		if (n && (dev[n - 1] == '\\' || dev[n - 1] == '/'))
			dev[n - 1] = '\0';
	}
	snprintf(d->path, sizeof(d->path), "%s", dev);

	if (GetVolumePathNamesForVolumeNameA(volname, paths, sizeof(paths), &need)) {
		for (p = paths; *p; p += strlen(p) + 1) {
			char let[8];
			UINT dt;
			if (!(((p[0] >= 'A' && p[0] <= 'Z') || (p[0] >= 'a' && p[0] <= 'z')) && p[1] == ':'))
				continue;
			dt = GetDriveTypeA(p);
			if (dt == DRIVE_REMOTE || dt == DRIVE_NO_ROOT_DIR)
				return 0;
			d->dtype = dt;
			snprintf(let, sizeof(let), "%c:", p[0] >= 'a' ? (char)(p[0] - 32) : p[0]);
			append_token(d->letters, sizeof(d->letters), let);
		}
	}

	GetVolumeInformationA(volname, d->label, sizeof(d->label), NULL, NULL, NULL, d->fs, sizeof(d->fs));
	scrub_text(d->label);
	scrub_text(d->fs);

	h = open_dev(dev);
	if (h != INVALID_HANDLE_VALUE) {
		if (DeviceIoControl(h, IOCTL_DISK_GET_LENGTH_INFO, NULL, 0, &gli, sizeof(gli), &got, NULL))
			d->bytes = (uint64_t)gli.Length.QuadPart;
		if (DeviceIoControl(h, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, NULL, 0, &geo, sizeof(geo), &got, NULL)
		    && geo.Geometry.BytesPerSector)
			d->sector = (uint32_t)geo.Geometry.BytesPerSector;
		if (DeviceIoControl(h, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, NULL, 0, ebuf, sizeof(ebuf), &got, NULL)) {
			ext = (VOLUME_DISK_EXTENTS *)ebuf;
			if (ext->NumberOfDiskExtents >= 1) {
				d->n = (int)ext->Extents[0].DiskNumber;
				d->start = (uint64_t)ext->Extents[0].StartingOffset.QuadPart;
			}
		}
		CloseHandle(h);
	}
	if (!d->bytes && d->letters[0]) {
		ULARGE_INTEGER total;
		char root[8];
		snprintf(root, sizeof(root), "%c:\\", d->letters[0]);
		if (GetDiskFreeSpaceExA(root, NULL, &total, NULL))
			d->bytes = (uint64_t)total.QuadPart;
	}
	if (!d->sector) d->sector = 512;
	human_bytes(d->sizeh, sizeof(d->sizeh), d->bytes);
	if (d->letters[0]) {
		char first[4] = { d->letters[0], d->letters[1], 0, 0 };
		snprintf(d->name, sizeof(d->name), "  %s", first);
	} else if (d->n >= 0)
		snprintf(d->name, sizeof(d->name), "  Vol Disk %d", d->n);
	else
		snprintf(d->name, sizeof(d->name), "  Volume");
	return 1;
}

static int vol_matches_part(const disk_t *v, int disk_n, uint64_t start) {
	int64_t delta;
	if (v->n != disk_n) return 0;
	delta = (int64_t)v->start - (int64_t)start;
	if (delta < 0) delta = -delta;
	return delta < 4096;
}

static void add_unmounted_parts(const disk_t *phys, const disk_t *vols, int nvols, disk_t *parts, int *nparts, int max_parts) {
	HANDLE h;
	DRIVE_LAYOUT_INFORMATION_EX *layout = NULL;
	DWORD sz = 4096, got = 0;
	DWORD i;

	h = open_dev(phys->path);
	if (h == INVALID_HANDLE_VALUE) return;
	for (;;) {
		void *p = realloc(layout, sz);
		if (!p) { free(layout); CloseHandle(h); return; }
		layout = p;
		if (DeviceIoControl(h, IOCTL_DISK_GET_DRIVE_LAYOUT_EX, NULL, 0, layout, sz, &got, NULL))
			break;
		if (GetLastError() != ERROR_INSUFFICIENT_BUFFER) {
			free(layout);
			CloseHandle(h);
			return;
		}
		sz *= 2;
		if (sz > 1u << 20) {
			free(layout);
			CloseHandle(h);
			return;
		}
	}
	CloseHandle(h);
	for (i = 0; i < layout->PartitionCount && *nparts < max_parts; i++) {
		PARTITION_INFORMATION_EX *pe = &layout->PartitionEntry[i];
		disk_t d;
		int v;
		if (pe->PartitionLength.QuadPart <= 0 || pe->PartitionNumber == 0)
			continue;
		if (layout->PartitionStyle == PARTITION_STYLE_MBR) {
			unsigned char t = pe->Mbr.PartitionType;
			if (t == PARTITION_ENTRY_UNUSED || t == PARTITION_EXTENDED || t == PARTITION_XINT13_EXTENDED)
				continue;
		}
		for (v = 0; v < nvols; v++) {
			if (vol_matches_part(&vols[v], phys->n, (uint64_t)pe->StartingOffset.QuadPart))
				break;
		}
		if (v < nvols) continue;
		memset(&d, 0, sizeof(d));
		d.kind = KIND_PART;
		d.n = phys->n;
		d.part = (int)pe->PartitionNumber;
		d.start = (uint64_t)pe->StartingOffset.QuadPart;
		d.bytes = (uint64_t)pe->PartitionLength.QuadPart;
		d.sector = phys->sector;
		snprintf(d.path, sizeof(d.path), "\\\\.\\Harddisk%dPartition%u", phys->n, (unsigned)pe->PartitionNumber);
		snprintf(d.name, sizeof(d.name), "  Part %u", (unsigned)pe->PartitionNumber);
		snprintf(d.model, sizeof(d.model), "%s", phys->model);
		snprintf(d.bus, sizeof(d.bus), "%s", phys->bus);
		human_bytes(d.sizeh, sizeof(d.sizeh), d.bytes);
		parts[(*nparts)++] = d;
	}
	free(layout);
}

static int cmp_child(const void *a, const void *b) {
	const disk_t *x = a, *y = b;
	if (x->n != y->n) {
		if (x->n < 0) return 1;
		if (y->n < 0) return -1;
		return x->n - y->n;
	}
	if (x->start < y->start) return -1;
	if (x->start > y->start) return 1;
	return 0;
}

static void add_disk_row(const disk_t *src) {
	LVITEMA it;
	const char *info;
	if (g_ndisks >= MAX_DISKS) return;
	g_disks[g_ndisks] = *src;
	info = src->kind == KIND_PHYS ? src->model : (src->label[0] ? src->label : src->model);
	memset(&it, 0, sizeof(it));
	it.mask = LVIF_TEXT | LVIF_PARAM;
	it.iItem = g_ndisks;
	it.pszText = g_disks[g_ndisks].name;
	it.lParam = g_ndisks;
	ListView_InsertItem(g_disk, &it);
	ListView_SetItemText(g_disk, g_ndisks, 1, g_disks[g_ndisks].letters);
	ListView_SetItemText(g_disk, g_ndisks, 2, g_disks[g_ndisks].sizeh);
	ListView_SetItemText(g_disk, g_ndisks, 3, (char *)kind_name(src->kind));
	ListView_SetItemText(g_disk, g_ndisks, 4, g_disks[g_ndisks].fs);
	ListView_SetItemText(g_disk, g_ndisks, 5, (char *)info);
	ListView_SetItemText(g_disk, g_ndisks, 6, g_disks[g_ndisks].bus);
	g_ndisks++;
}

static void refresh_disks(HWND hwnd) {
	disk_t *phys, *vols, *parts;
	int nphys = 0, nvols = 0, nparts = 0, i, miss = 0;
	char volname[80];
	HANDLE find;

	g_ndisks = 0;
	ListView_DeleteAllItems(g_disk);
	phys = calloc(MAX_PHYS, sizeof(*phys));
	vols = calloc(MAX_DISKS, sizeof(*vols));
	parts = calloc(MAX_DISKS, sizeof(*parts));
	if (!phys || !vols || !parts) {
		free(phys);
		free(vols);
		free(parts);
		return;
	}

	for (i = 0; i < MAX_PHYS; i++) {
		if (!query_disk(i, &phys[nphys])) {
			if (nphys && ++miss >= 4) break;
			continue;
		}
		miss = 0;
		nphys++;
	}

	find = FindFirstVolumeA(volname, sizeof(volname));
	if (find != INVALID_HANDLE_VALUE) {
		do {
			if (nvols >= MAX_DISKS) break;
			if (query_volume(volname, &vols[nvols]))
				nvols++;
		} while (FindNextVolumeA(find, volname, sizeof(volname)));
		FindVolumeClose(find);
	}
	qsort(vols, (size_t)nvols, sizeof(vols[0]), cmp_child);

	for (i = 0; i < nphys; i++) {
		int v;
		for (v = 0; v < nvols; v++) {
			if (vols[v].n == phys[i].n)
				append_token(phys[i].letters, sizeof(phys[i].letters), vols[v].letters);
		}
		add_unmounted_parts(&phys[i], vols, nvols, parts, &nparts, MAX_DISKS);
	}
	qsort(parts, (size_t)nparts, sizeof(parts[0]), cmp_child);

	for (i = 0; i < nphys; i++) {
		int v, p;
		add_disk_row(&phys[i]);
		for (v = 0; v < nvols; v++) {
			if (vols[v].n == phys[i].n) {
				snprintf(vols[v].model, sizeof(vols[v].model), "%s", phys[i].model);
				if (!vols[v].bus[0])
					snprintf(vols[v].bus, sizeof(vols[v].bus), "%s", phys[i].bus);
				if (!vols[v].sector) vols[v].sector = phys[i].sector;
				add_disk_row(&vols[v]);
			}
		}
		for (p = 0; p < nparts; p++) {
			if (parts[p].n == phys[i].n)
				add_disk_row(&parts[p]);
		}
	}
	for (i = 0; i < nvols; i++) {
		if (vols[i].n < 0)
			add_disk_row(&vols[i]);
	}
	if (!g_ndisks)
		SetWindowTextA(GetDlgItem(hwnd, ID_SOURCE), "");
	free(phys);
	free(vols);
	free(parts);
}

static void add_col(HWND lv, int i, const char *title, int w) {
	LVCOLUMNA c;
	memset(&c, 0, sizeof(c));
	c.mask = LVCF_TEXT | LVCF_WIDTH | LVCF_SUBITEM;
	c.pszText = (char *)title;
	c.cx = w;
	c.iSubItem = i;
	ListView_InsertColumn(lv, i, &c);
}

static HWND mkctl(HWND p, const char *cls, const char *text, DWORD style, int id) {
	HWND h = CreateWindowExA(0, cls, text ? text : "",
		WS_CHILD | WS_VISIBLE | style, 0, 0, 10, 10, p, (HMENU)(INT_PTR)id, GetModuleHandle(NULL), NULL);
	SendMessage(h, WM_SETFONT, (WPARAM)g_font, TRUE);
	return h;
}

static HWND mkedit(HWND p, int id, const char *text) {
	HWND h = CreateWindowExA(WS_EX_CLIENTEDGE, "EDIT", text ? text : "",
		WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL,
		0, 0, 10, 10, p, (HMENU)(INT_PTR)id, GetModuleHandle(NULL), NULL);
	SendMessage(h, WM_SETFONT, (WPARAM)g_font, TRUE);
	return h;
}

static HWND mkcombo(HWND p, int id) {
	HWND h = CreateWindowExA(0, "COMBOBOX", "",
		WS_CHILD | WS_VISIBLE | WS_TABSTOP | CBS_DROPDOWNLIST | WS_VSCROLL,
		0, 0, 10, 10, p, (HMENU)(INT_PTR)id, GetModuleHandle(NULL), NULL);
	SendMessage(h, WM_SETFONT, (WPARAM)g_font, TRUE);
	return h;
}

static void combo_add(HWND p, int id, const char *s) {
	SendDlgItemMessageA(p, id, CB_ADDSTRING, 0, (LPARAM)s);
}

static void place(HWND p, int id, int x, int y, int w, int h) {
	HWND c = GetDlgItem(p, id);
	if (c) MoveWindow(c, x, y, w, h, TRUE);
}

static void place_hwnd(HWND ctl, int x, int y, int w, int ht) {
	if (ctl) MoveWindow(ctl, x, y, w, ht, TRUE);
}

static void set_status(int st, const char *fmt, ...) {
	va_list ap;
	g_state = st;
	va_start(ap, fmt);
	vsnprintf(g_statustext, sizeof(g_statustext), fmt, ap);
	va_end(ap);
	SetWindowTextA(g_status, g_statustext);
	if (st == ST_ERR) {
		g_blink = 1;
		SetTimer(g_hwnd, 1, 400, NULL);
	} else {
		KillTimer(g_hwnd, 1);
		g_blink = 0;
	}
	InvalidateRect(g_status, NULL, TRUE);
}

static int is_progress_line(const char *s) {
	return s && s[0] == '.' && s[1] == '.' && s[2] == '.';
}

static void strip_ansi(char *s) {
	char *d = s;
	if (!s) return;
	while (*s) {
		if (s[0] == '\033' && s[1] == '[') {
			s += 2;
			while (*s && *s != 'K' && *s != 'm') s++;
			if (*s) s++;
			continue;
		}
		if (*s == '\033') {
			s++;
			continue;
		}
		*d++ = *s++;
	}
	*d = '\0';
}

static void append_out(const char *line) {
	char *all;
	int n, start;
	if (!line) return;
	n = GetWindowTextLengthA(g_out);
	all = malloc((size_t)n + strlen(line) + 8);
	if (!all) return;
	GetWindowTextA(g_out, all, n + 1);
	/* Drop the live ...acquired / ...verified line. Writing / Verifying stay. */
	if (n > 0 && (is_progress_line(line) ||
	    strncmp(line, "Writing ", 8) == 0 ||
	    strncmp(line, "Verifying ", 10) == 0)) {
		char *p = all + n;
		while (p > all && (p[-1] == '\n' || p[-1] == '\r')) p--;
		start = (int)(p - all);
		while (start > 0 && all[start - 1] != '\n') start--;
		if (is_progress_line(all + start)) {
			all[start] = '\0';
			n = start;
			while (n > 0 && (all[n - 1] == '\n' || all[n - 1] == '\r'))
				all[--n] = '\0';
		}
	}
	if (n && all[n - 1] != '\n')
		strcat(all, "\r\n");
	strcat(all, line);
	SetWindowTextA(g_out, all);
	SendMessage(g_out, EM_SETSEL, 0, -1);
	SendMessage(g_out, EM_SETSEL, GetWindowTextLengthA(g_out), GetWindowTextLengthA(g_out));
	SendMessage(g_out, EM_SCROLLCARET, 0, 0);
	UpdateWindow(g_out);
	free(all);
}

static void post_log(HWND hwnd, const char *s) {
	char *p = _strdup(s ? s : "");
	if (!p) return;
	SendMessageA(hwnd, WM_APP_LOG, 0, (LPARAM)p);
}

static int run_tool(HWND hwnd, const char *exe, char *cmd) {
	SECURITY_ATTRIBUTES sa;
	HANDLE rd = NULL, wr = NULL;
	STARTUPINFOA si;
	PROCESS_INFORMATION pi;
	char buf[4096], line[PATH_MAX + 64];
	DWORD n, code = 1;
	size_t ln = 0;

	memset(&sa, 0, sizeof(sa));
	sa.nLength = sizeof(sa);
	sa.bInheritHandle = TRUE;
	if (!CreatePipe(&rd, &wr, &sa, 65536)) {
		post_log(hwnd, "winfi: cannot create pipe");
		return 1;
	}
	SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);
	memset(&si, 0, sizeof(si));
	si.cb = sizeof(si);
	si.dwFlags = STARTF_USESTDHANDLES;
	si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
	si.hStdOutput = wr;
	si.hStdError = wr;
	memset(&pi, 0, sizeof(pi));
	if (!CreateProcessA(exe, cmd, NULL, NULL, TRUE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi)) {
		char msg[PATH_MAX + 64];
		snprintf(msg, sizeof(msg), "winfi: cannot start %s", exe);
		post_log(hwnd, msg);
		CloseHandle(rd);
		CloseHandle(wr);
		return 1;
	}
	CloseHandle(wr);
	wr = NULL;
	while (ReadFile(rd, buf, sizeof(buf), &n, NULL) && n) {
		DWORD i;
		for (i = 0; i < n; i++) {
			if (buf[i] == '\r' || buf[i] == '\n') {
				line[ln] = '\0';
				if (ln) {
					strip_ansi(line);
					if (line[0]) post_log(hwnd, line);
				}
				ln = 0;
			} else if (ln + 1 < sizeof(line)) {
				line[ln++] = buf[i];
			}
		}
	}
	if (ln) {
		line[ln] = '\0';
		strip_ansi(line);
		if (line[0]) post_log(hwnd, line);
	}
	WaitForSingleObject(pi.hProcess, INFINITE);
	GetExitCodeProcess(pi.hProcess, &code);
	CloseHandle(pi.hThread);
	CloseHandle(pi.hProcess);
	CloseHandle(rd);
	return (int)code;
}

static DWORD WINAPI worker_main(void *arg) {
	job_t *j = arg;
	int rc = 0;
	if (!j->verify_only) {
		post_log(j->hwnd, j->cmd_mk);
		rc = run_tool(j->hwnd, j->mkewf, j->cmd_mk);
		PostMessageA(j->hwnd, WM_APP_DONE, (WPARAM)rc, 0);
		if (rc != 0 || !j->verify_after) {
			free(j);
			return 0;
		}
	}
	post_log(j->hwnd, j->cmd_ck);
	rc = run_tool(j->hwnd, j->chckewf, j->cmd_ck);
	PostMessageA(j->hwnd, WM_APP_DONE, (WPARAM)rc, 1);
	free(j);
	return 0;
}

static int browse_file(HWND hwnd, int save, char *dst, size_t n, const char *filter) {
	OPENFILENAMEA of;
	char buf[PATH_MAX];
	snprintf(buf, sizeof(buf), "%s", dst);
	memset(&of, 0, sizeof(of));
	of.lStructSize = sizeof(of);
	of.hwndOwner = hwnd;
	of.lpstrFile = buf;
	of.nMaxFile = sizeof(buf);
	of.lpstrFilter = filter;
	of.nFilterIndex = 1;
	of.Flags = OFN_PATHMUSTEXIST | (save ? OFN_OVERWRITEPROMPT : OFN_FILEMUSTEXIST);
	if (save) {
		if (!GetSaveFileNameA(&of)) return 0;
	} else {
		if (!GetOpenFileNameA(&of)) return 0;
	}
	snprintf(dst, n, "%s", buf);
	return 1;
}

static void strip_slash(char *s) {
	size_t n = strlen(s);
	while (n && (s[n - 1] == '\\' || s[n - 1] == '/'))
		s[--n] = '\0';
}

static void path_basename(const char *path, char *dst, size_t n) {
	const char *s = path, *p;
	char tmp[PATH_MAX];
	snprintf(tmp, sizeof(tmp), "%s", path ? path : "");
	strip_slash(tmp);
	s = tmp;
	for (p = tmp; *p; p++)
		if (*p == '\\' || *p == '/') s = p + 1;
	snprintf(dst, n, "%s", s);
}

static int browse_dir(HWND hwnd, char *dst, size_t n) {
	BROWSEINFOA bi;
	LPITEMIDLIST pidl;
	char buf[MAX_PATH];
	memset(&bi, 0, sizeof(bi));
	memset(buf, 0, sizeof(buf));
	bi.hwndOwner = hwnd;
	bi.pszDisplayName = buf;
	bi.lpszTitle = "Target parent";
	bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE;
	pidl = SHBrowseForFolderA(&bi);
	if (!pidl) return 0;
	if (!SHGetPathFromIDListA(pidl, buf)) {
		CoTaskMemFree(pidl);
		return 0;
	}
	CoTaskMemFree(pidl);
	snprintf(dst, n, "%s", buf);
	strip_slash(dst);
	return dst[0] != '\0';
}

#define IDP_OK		1
#define IDP_CANCEL	2
#define IDP_E1		10
#define IDP_E2		11

typedef struct {
	const char *lab1;
	const char *lab2;
	char *buf1;
	char *buf2;
	size_t n1;
	size_t n2;
	int ok;
	int two;
} prompt_t;

static WNDPROC g_prompt_edit_orig;

static LRESULT CALLBACK prompt_edit_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
	if (msg == WM_GETDLGCODE) {
		LRESULT r = CallWindowProcA(g_prompt_edit_orig, hwnd, msg, wp, lp);
		if (wp == VK_RETURN)
			r |= DLGC_WANTMESSAGE;
		return r;
	}
	if (msg == WM_KEYDOWN && wp == VK_RETURN) {
		HWND parent = GetParent(hwnd);
		prompt_t *p = (prompt_t *)GetWindowLongPtrA(parent, GWLP_USERDATA);
		if (p && p->two && GetDlgCtrlID(hwnd) == IDP_E1) {
			HWND e2 = GetDlgItem(parent, IDP_E2);
			if (e2) SetFocus(e2);
			return 0;
		}
		SendMessage(parent, WM_COMMAND, MAKEWPARAM(IDP_OK, BN_CLICKED), 0);
		return 0;
	}
	if (msg == WM_CHAR && (wp == '\r' || wp == '\n'))
		return 0;
	return CallWindowProcA(g_prompt_edit_orig, hwnd, msg, wp, lp);
}

static LRESULT CALLBACK prompt_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
	prompt_t *p = (prompt_t *)GetWindowLongPtrA(hwnd, GWLP_USERDATA);
	switch (msg) {
	case WM_CREATE: {
		CREATESTRUCTA *cs = (CREATESTRUCTA *)lp;
		HFONT font = (HFONT)GetStockObject(DEFAULT_GUI_FONT);
		HWND e1, e2, ok, cancel;
		int y = 12;
		p = (prompt_t *)cs->lpCreateParams;
		SetWindowLongPtrA(hwnd, GWLP_USERDATA, (LONG_PTR)p);
		CreateWindowExA(0, "STATIC", p->lab1, WS_CHILD | WS_VISIBLE | SS_LEFT,
			12, y, 360, 18, hwnd, NULL, cs->hInstance, NULL);
		y += 20;
		e1 = CreateWindowExA(WS_EX_CLIENTEDGE, "EDIT", p->buf1,
			WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL,
			12, y, 360, 22, hwnd, (HMENU)(INT_PTR)IDP_E1, cs->hInstance, NULL);
		SendMessage(e1, WM_SETFONT, (WPARAM)font, TRUE);
		g_prompt_edit_orig = (WNDPROC)SetWindowLongPtrA(e1, GWLP_WNDPROC, (LONG_PTR)prompt_edit_proc);
		y += 30;
		if (p->two) {
			CreateWindowExA(0, "STATIC", p->lab2, WS_CHILD | WS_VISIBLE | SS_LEFT,
				12, y, 360, 18, hwnd, NULL, cs->hInstance, NULL);
			y += 20;
			e2 = CreateWindowExA(WS_EX_CLIENTEDGE, "EDIT", p->buf2,
				WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL,
				12, y, 360, 22, hwnd, (HMENU)(INT_PTR)IDP_E2, cs->hInstance, NULL);
			SendMessage(e2, WM_SETFONT, (WPARAM)font, TRUE);
			SetWindowLongPtrA(e2, GWLP_WNDPROC, (LONG_PTR)prompt_edit_proc);
			y += 34;
		} else {
			y += 8;
		}
		ok = CreateWindowExA(0, "BUTTON", "OK",
			WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON,
			196, y, 80, 24, hwnd, (HMENU)(INT_PTR)IDP_OK, cs->hInstance, NULL);
		cancel = CreateWindowExA(0, "BUTTON", "Cancel",
			WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
			284, y, 88, 24, hwnd, (HMENU)(INT_PTR)IDP_CANCEL, cs->hInstance, NULL);
		SendMessage(ok, WM_SETFONT, (WPARAM)font, TRUE);
		SendMessage(cancel, WM_SETFONT, (WPARAM)font, TRUE);
		SetFocus(e1);
		return 0;
	}
	case WM_COMMAND:
		if (LOWORD(wp) == IDP_OK) {
			if (!p) break;
			GetDlgItemTextA(hwnd, IDP_E1, p->buf1, (int)p->n1);
			p->buf1[p->n1 - 1] = '\0';
			trim(p->buf1);
			if (p->two) {
				GetDlgItemTextA(hwnd, IDP_E2, p->buf2, (int)p->n2);
				p->buf2[p->n2 - 1] = '\0';
				trim(p->buf2);
			}
			if (!p->buf1[0] || (p->two && !p->buf2[0])) {
				MessageBoxA(hwnd, "Please fill in all fields.", "winfi", MB_OK | MB_ICONWARNING);
				return 0;
			}
			p->ok = 1;
			DestroyWindow(hwnd);
			return 0;
		}
		if (LOWORD(wp) == IDP_CANCEL) {
			DestroyWindow(hwnd);
			return 0;
		}
		return 0;
	case WM_CLOSE:
		DestroyWindow(hwnd);
		return 0;
	}
	return DefWindowProcA(hwnd, msg, wp, lp);
}

static int prompt_fields(HWND parent, const char *title,
	const char *lab1, char *b1, size_t n1,
	const char *lab2, char *b2, size_t n2)
{
	WNDCLASSEXA wc;
	HWND dlg;
	MSG msg;
	prompt_t pr;
	RECT r;
	int w = 400, h, x, y;
	static int registered;

	memset(&pr, 0, sizeof(pr));
	pr.lab1 = lab1;
	pr.lab2 = lab2;
	pr.buf1 = b1;
	pr.buf2 = b2;
	pr.n1 = n1;
	pr.n2 = n2;
	pr.two = lab2 && b2 && n2;
	h = pr.two ? 200 : 150;
	if (!registered) {
		memset(&wc, 0, sizeof(wc));
		wc.cbSize = sizeof(wc);
		wc.lpfnWndProc = prompt_proc;
		wc.hInstance = GetModuleHandle(NULL);
		wc.hCursor = LoadCursor(NULL, IDC_ARROW);
		wc.hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1);
		wc.lpszClassName = "WinFIPrompt";
		if (!RegisterClassExA(&wc))
			return 0;
		registered = 1;
	}
	GetWindowRect(parent, &r);
	x = r.left + ((r.right - r.left) - w) / 2;
	y = r.top + ((r.bottom - r.top) - h) / 3;
	if (x < 0) x = 40;
	if (y < 0) y = 40;
	EnableWindow(parent, FALSE);
	dlg = CreateWindowExA(WS_EX_DLGMODALFRAME | WS_EX_TOPMOST, "WinFIPrompt", title,
		WS_POPUP | WS_CAPTION | WS_SYSMENU, x, y, w, h,
		parent, NULL, GetModuleHandle(NULL), &pr);
	if (!dlg) {
		EnableWindow(parent, TRUE);
		return 0;
	}
	ShowWindow(dlg, SW_SHOW);
	UpdateWindow(dlg);
	while (IsWindow(dlg) && GetMessage(&msg, NULL, 0, 0) > 0) {
		if (!IsDialogMessage(dlg, &msg)) {
			TranslateMessage(&msg);
			DispatchMessage(&msg);
		}
	}
	EnableWindow(parent, TRUE);
	SetForegroundWindow(parent);
	return pr.ok;
}

static void sanitize_filename(char *s) {
	char *p, *d;
	for (p = s; *p; p++) {
		if (*p == '/' || *p == '\\' || *p == ':' || *p == '*' || *p == '?' ||
		    *p == '"' || *p == '<' || *p == '>' || *p == '|')
			*p = '_';
	}
	d = s;
	while (*d == ' ' || *d == '.') d++;
	if (d != s) memmove(s, d, strlen(d) + 1);
	p = s + strlen(s);
	while (p > s && (p[-1] == ' ' || p[-1] == '.'))
		*--p = '\0';
	if (!s[0])
		s[0] = '\0';
}

static void format_image_name(char *dst, size_t n,
	const char *cas, const char *ev, const char *desc)
{
	const char *fmt = g_filename_fmt[0] ? g_filename_fmt : "%E_%D";
	size_t i = 0;
	while (*fmt && i + 1 < n) {
		if (fmt[0] == '%' && fmt[1]) {
			const char *rep = NULL;
			char c = fmt[1];
			if (c == '%') {
				dst[i++] = '%';
				fmt += 2;
				continue;
			}
			if (c == 'C') rep = cas;
			else if (c == 'E') rep = ev;
			else if (c == 'D' || c == 'd') rep = desc;
			else {
				dst[i++] = *fmt++;
				continue;
			}
			if (!rep) rep = "";
			while (*rep && i + 1 < n)
				dst[i++] = *rep++;
			fmt += 2;
		} else {
			dst[i++] = *fmt++;
		}
	}
	dst[i] = '\0';
	sanitize_filename(dst);
}

static void apply_target_parent(HWND hwnd) {
	char parent[PATH_MAX], cas[256], ev[256], desc[512], exam[256];
	char name[PATH_MAX], tgt[PATH_MAX];
	if (!browse_dir(hwnd, parent, sizeof(parent)))
		return;
	path_basename(parent, cas, sizeof(cas));
	if (!cas[0])
		return;
	get_text(hwnd, ID_EVIDENCE, ev, sizeof(ev)); trim(ev);
	get_text(hwnd, ID_DESC, desc, sizeof(desc)); trim(desc);
	get_text(hwnd, ID_EXAMINER, exam, sizeof(exam)); trim(exam);
	if (!prompt_fields(hwnd, "Evidence and description",
		"Evidence number (-E)", ev, sizeof(ev),
		"Description (-D)", desc, sizeof(desc)))
		return;
	if (!exam[0]) {
		if (!prompt_fields(hwnd, "Examiner",
			"Examiner name (-e)", exam, sizeof(exam),
			NULL, NULL, 0))
			return;
	}
	SetDlgItemTextA(hwnd, ID_CASE, cas);
	SetDlgItemTextA(hwnd, ID_EVIDENCE, ev);
	SetDlgItemTextA(hwnd, ID_DESC, desc);
	SetDlgItemTextA(hwnd, ID_EXAMINER, exam);
	format_image_name(name, sizeof(name), cas, ev, desc);
	if (name[0]) {
		snprintf(tgt, sizeof(tgt), "%s\\%s", parent, name);
		SetDlgItemTextA(hwnd, ID_TARGET, tgt);
	}
}

static void build_cmds(HWND hwnd, job_t *j) {
	char source[PATH_MAX], target[PATH_MAX], tmp[PATH_MAX], qexe[PATH_MAX + 8];
	char cas[256], ev[256], exam[256], desc[512], notes[512];
	char jobs[32], bps[32], seg[64], retries[32];
	int comp, spc, media, flags;
	const char *spc_s[] = { "16","32","64","128","256","512","1024","2048","4096","8192","16384","32768" };
	const char *media_s[] = { "fixed", "removable", "optical", "memory" };
	const char *flags_s[] = { "physical", "logical" };

	memset(j, 0, sizeof(*j));
	j->hwnd = hwnd;
	j->verify_after = (int)SendDlgItemMessage(hwnd, ID_VERIFY, BM_GETCHECK, 0, 0) == BST_CHECKED;
	exe_dir(tmp, sizeof(tmp));
	snprintf(j->mkewf, sizeof(j->mkewf), "%smkewf.exe", tmp);
	snprintf(j->chckewf, sizeof(j->chckewf), "%schckewf.exe", tmp);
	get_text(hwnd, ID_SOURCE, source, sizeof(source)); trim(source);
	get_text(hwnd, ID_TARGET, target, sizeof(target)); trim(target);
	get_text(hwnd, ID_CASE, cas, sizeof(cas)); trim(cas);
	get_text(hwnd, ID_EVIDENCE, ev, sizeof(ev)); trim(ev);
	get_text(hwnd, ID_EXAMINER, exam, sizeof(exam)); trim(exam);
	get_text(hwnd, ID_DESC, desc, sizeof(desc)); trim(desc);
	get_text(hwnd, ID_NOTES, notes, sizeof(notes)); trim(notes);
	get_text(hwnd, ID_JOBS, jobs, sizeof(jobs)); trim(jobs);
	get_text(hwnd, ID_BPS, bps, sizeof(bps)); trim(bps);
	get_text(hwnd, ID_SEG, seg, sizeof(seg)); trim(seg);
	get_text(hwnd, ID_RETRIES, retries, sizeof(retries)); trim(retries);
	comp = (int)SendDlgItemMessage(hwnd, ID_COMP, CB_GETCURSEL, 0, 0);
	if (comp < 0) comp = 0;
	spc = (int)SendDlgItemMessage(hwnd, ID_SPC, CB_GETCURSEL, 0, 0);
	if (spc < 0) spc = 2;
	media = (int)SendDlgItemMessage(hwnd, ID_MEDIA, CB_GETCURSEL, 0, 0);
	if (media < 0) media = 0;
	flags = (int)SendDlgItemMessage(hwnd, ID_FLAGS, CB_GETCURSEL, 0, 0);
	if (flags < 0) flags = 0;

	quote(qexe, sizeof(qexe), j->mkewf);
	snprintf(j->cmd_mk, sizeof(j->cmd_mk), "%s -c %d -b %s -m %s -M %s",
		qexe, comp, spc_s[spc], media_s[media], flags_s[flags]);
	append_opt(j->cmd_mk, sizeof(j->cmd_mk), "-C", cas);
	append_opt(j->cmd_mk, sizeof(j->cmd_mk), "-E", ev);
	append_opt(j->cmd_mk, sizeof(j->cmd_mk), "-e", exam);
	append_opt(j->cmd_mk, sizeof(j->cmd_mk), "-D", desc);
	append_opt(j->cmd_mk, sizeof(j->cmd_mk), "-N", notes);
	append_opt(j->cmd_mk, sizeof(j->cmd_mk), "-j", jobs);
	append_opt(j->cmd_mk, sizeof(j->cmd_mk), "-P", bps);
	append_opt(j->cmd_mk, sizeof(j->cmd_mk), "-S", seg);
	append_opt(j->cmd_mk, sizeof(j->cmd_mk), "-r", retries);
	append_opt(j->cmd_mk, sizeof(j->cmd_mk), "-t", target);
	append_opt(j->cmd_mk, sizeof(j->cmd_mk), "", source);

	quote(qexe, sizeof(qexe), j->chckewf);
	snprintf(j->cmd_ck, sizeof(j->cmd_ck), "%s", qexe);
	append_opt(j->cmd_ck, sizeof(j->cmd_ck), "-j", jobs);
	append_opt(j->cmd_ck, sizeof(j->cmd_ck), "", target);
}

static int start_job(HWND hwnd, int verify_only) {
	job_t *j;
	char source[PATH_MAX], target[PATH_MAX], tmp[PATH_MAX];
	char cas[256], exam[256], desc[512];
	if (g_busy) return 0;
	get_text(hwnd, ID_SOURCE, source, sizeof(source)); trim(source);
	get_text(hwnd, ID_TARGET, target, sizeof(target)); trim(target);
	get_text(hwnd, ID_CASE, cas, sizeof(cas)); trim(cas);
	get_text(hwnd, ID_EXAMINER, exam, sizeof(exam)); trim(exam);
	get_text(hwnd, ID_DESC, desc, sizeof(desc)); trim(desc);
	if (!cas[0] || !exam[0] || !desc[0]) {
		int focus = !cas[0] ? ID_CASE : (!exam[0] ? ID_EXAMINER : ID_DESC);
		SetFocus(GetDlgItem(hwnd, focus));
		set_status(ST_ERR, "ERROR - case number, description and examiner name are required");
		MessageBoxA(hwnd,
			"Case number, description and examiner name are required.",
			"winfi", MB_OK | MB_ICONWARNING);
		return 0;
	}
	if (!verify_only && !source[0]) {
		set_status(ST_ERR, "ERROR - select a disk or source file");
		return 0;
	}
	if (!target[0]) {
		set_status(ST_ERR, "ERROR - set a target path (without extension)");
		return 0;
	}
	j = calloc(1, sizeof(*j));
	if (!j) return 0;
	build_cmds(hwnd, j);
	j->verify_only = verify_only;
	if (!verify_only && !file_exists(j->mkewf)) {
		set_status(ST_ERR, "ERROR - mkewf.exe not found next to winfi.exe");
		free(j);
		return 0;
	}
	if ((verify_only || j->verify_after) && !file_exists(j->chckewf)) {
		set_status(ST_ERR, "ERROR - chckewf.exe not found next to winfi.exe");
		free(j);
		return 0;
	}
	save_config(hwnd);
	g_busy = 1;
	EnableWindow(GetDlgItem(hwnd, ID_START), FALSE);
	EnableWindow(GetDlgItem(hwnd, ID_VERIFYONLY), FALSE);
	SetWindowTextA(g_out, "");
	exe_dir(tmp, sizeof(tmp));
	set_status(ST_RUN, verify_only ? "Verifying..." : "Acquiring...");
	g_worker = CreateThread(NULL, 0, worker_main, j, 0, NULL);
	if (!g_worker) {
		g_busy = 0;
		EnableWindow(GetDlgItem(hwnd, ID_START), TRUE);
		EnableWindow(GetDlgItem(hwnd, ID_VERIFYONLY), TRUE);
		set_status(ST_ERR, "ERROR - cannot start worker thread");
		free(j);
		return 0;
	}
	CloseHandle(g_worker);
	g_worker = NULL;
	return 1;
}

static void on_done(HWND hwnd, int code, int phase) {
	/* phase 0 = mkewf finished; 1 = chckewf finished (or only verify) */
	if (phase == 0) {
		if (code != 0) {
			g_busy = 0;
			EnableWindow(GetDlgItem(hwnd, ID_START), TRUE);
			EnableWindow(GetDlgItem(hwnd, ID_VERIFYONLY), TRUE);
			if (code == 130 || code == 143)
				set_status(ST_ERR, "ERROR - acquisition cancelled");
			else
				set_status(ST_ERR, "ERROR - mkewf.exe failed (exit %d)", code);
			return;
		}
		if ((int)SendDlgItemMessage(hwnd, ID_VERIFY, BM_GETCHECK, 0, 0) == BST_CHECKED) {
			set_status(ST_RUN, "Verifying...");
			return;
		}
		g_busy = 0;
		EnableWindow(GetDlgItem(hwnd, ID_START), TRUE);
		EnableWindow(GetDlgItem(hwnd, ID_VERIFYONLY), TRUE);
		set_status(ST_OK, "SUCCESS - acquisition finished (verify skipped)");
		return;
	}
	g_busy = 0;
	EnableWindow(GetDlgItem(hwnd, ID_START), TRUE);
	EnableWindow(GetDlgItem(hwnd, ID_VERIFYONLY), TRUE);
	if (code == 0)
		set_status(ST_OK, "SUCCESS - chckewf confirmed identical MD5");
	else if (code == 2)
		set_status(ST_ERR, "ERROR - MD5 hash mismatch");
	else if (code == 130 || code == 143)
		set_status(ST_ERR, "ERROR - verification cancelled");
	else
		set_status(ST_ERR, "ERROR - chckewf.exe failed (exit %d)", code);
}

static void ui_metrics(HWND hwnd, int *row, int *lab, int *btn, int *gap, int *m) {
	HDC dc = GetDC(hwnd);
	TEXTMETRICA tm;
	HFONT old;
	int cw, ch;
	old = SelectObject(dc, g_font ? g_font : GetStockObject(DEFAULT_GUI_FONT));
	GetTextMetricsA(dc, &tm);
	SelectObject(dc, old);
	ReleaseDC(hwnd, dc);
	cw = tm.tmAveCharWidth > 0 ? tm.tmAveCharWidth : 8;
	ch = tm.tmHeight + tm.tmExternalLeading;
	*m = cw;
	if (*m < 8) *m = 8;
	*gap = cw / 2;
	if (*gap < 4) *gap = 4;
	*row = ch + 8;
	if (*row < 22) *row = 22;
	*lab = cw * 18;
	if (*lab < 132) *lab = 132;
	*btn = cw * 14;
	if (*btn < 110) *btn = 110;
}

static void layout(HWND hwnd, int cx, int cy) {
	int m, row, gap, lab, btn, left, leftw, right, rightw, y, split, x;
	int fieldw, wide, pair, x2, acth, bw;
	ui_metrics(hwnd, &row, &lab, &btn, &gap, &m);
	left = m;
	leftw = cx * 48 / 100;
	if (leftw < 620) leftw = 620;
	if (leftw > 800) leftw = 800;
	right = left + leftw + m;
	rightw = cx - right - m;
	if (rightw < lab * 2 + 160) {
		leftw = cx - (lab * 2 + 160) - 3 * m;
		if (leftw < 620) leftw = 620;
		right = left + leftw + m;
		rightw = cx - right - m;
	}
	split = cy / 2;
	y = m;
	place_hwnd(GetDlgItem(hwnd, -10), left, y, lab + 40, row - 4);
	place(hwnd, ID_REFRESH, left + leftw - btn, y, btn, row - 2);
	y += row - 2;
	place(hwnd, ID_DISKLIST, left, y, leftw, split - y - m);
	y = m;
	x = right;
	wide = rightw - lab - gap;
	if (wide < 80) wide = 80;
	fieldw = (rightw - lab * 2 - gap * 3) / 2;
	if (fieldw < 72) fieldw = 72;
	pair = lab + gap + fieldw;
	x2 = x + pair + gap;
	acth = row + 6;

	place_hwnd(GetDlgItem(hwnd, -11), x, y, lab + 40, row - 4);
	y += row - 2;
	place_hwnd(GetDlgItem(hwnd, -20), x, y, lab, row);
	place(hwnd, ID_SOURCE, x + lab + gap, y, rightw - lab - btn - gap * 2, row);
	place(hwnd, ID_BROWSESRC, x + rightw - btn, y, btn, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -21), x, y, lab, row);
	place(hwnd, ID_TARGET, x + lab + gap, y, rightw - lab - btn - gap * 2, row);
	place(hwnd, ID_BROWSETGT, x + rightw - btn, y, btn, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -22), x, y, lab, row);
	place(hwnd, ID_CASE, x + lab + gap, y, rightw - lab - btn - gap * 2, row);
	place(hwnd, ID_BROWSEPARENT, x + rightw - btn, y, btn, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -23), x, y, lab, row);
	place(hwnd, ID_EVIDENCE, x + lab + gap, y, wide - gap, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -25), x, y, lab, row);
	place(hwnd, ID_DESC, x + lab + gap, y, wide - gap, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -24), x, y, lab, row);
	place(hwnd, ID_EXAMINER, x + lab + gap, y, wide - gap, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -26), x, y, lab, row);
	place(hwnd, ID_NOTES, x + lab + gap, y, wide - gap, row);
	y += row + gap * 2;

	place_hwnd(GetDlgItem(hwnd, -27), x, y, lab, row);
	place(hwnd, ID_COMP, x + lab + gap, y, fieldw, row);
	place_hwnd(GetDlgItem(hwnd, -28), x2, y, lab, row);
	place(hwnd, ID_JOBS, x2 + lab + gap, y, fieldw, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -29), x, y, lab, row);
	place(hwnd, ID_SPC, x + lab + gap, y, fieldw, row);
	place_hwnd(GetDlgItem(hwnd, -30), x2, y, lab, row);
	place(hwnd, ID_BPS, x2 + lab + gap, y, fieldw, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -31), x, y, lab, row);
	place(hwnd, ID_SEG, x + lab + gap, y, fieldw, row);
	place_hwnd(GetDlgItem(hwnd, -32), x2, y, lab, row);
	place(hwnd, ID_RETRIES, x2 + lab + gap, y, fieldw, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -33), x, y, lab, row);
	place(hwnd, ID_MEDIA, x + lab + gap, y, fieldw, row);
	place_hwnd(GetDlgItem(hwnd, -34), x2, y, lab, row);
	place(hwnd, ID_FLAGS, x2 + lab + gap, y, fieldw, row);
	y += row + gap * 2;
	place(hwnd, ID_VERIFY, x, y, rightw - gap, row);
	y += row + gap;
	bw = fieldw + lab;
	if (bw > (rightw - gap) / 2) bw = (rightw - gap) / 2;
	place(hwnd, ID_START, x, y, bw, acth);
	place(hwnd, ID_VERIFYONLY, x + bw + gap, y, bw, acth);

	y = split;
	place(hwnd, ID_STATUS, m, y, cx - 2 * m, row + 2);
	y += row + 4;
	place(hwnd, ID_OUTPUT, m, y, cx - 2 * m, cy - y - m);
}

static void create_ui(HWND hwnd) {
	HWND lv;
	int i;
	INITCOMMONCONTROLSEX icc;
	icc.dwSize = sizeof(icc);
	icc.dwICC = ICC_LISTVIEW_CLASSES | ICC_STANDARD_CLASSES;
	InitCommonControlsEx(&icc);

	g_font = (HFONT)GetStockObject(DEFAULT_GUI_FONT);
	g_fontBold = CreateFontA(-14, 0, 0, 0, FW_BOLD, 0, 0, 0, DEFAULT_CHARSET,
		OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, DEFAULT_QUALITY, DEFAULT_PITCH, "Segoe UI");
	g_brRed = CreateSolidBrush(RGB(180, 20, 20));
	g_brRed2 = CreateSolidBrush(RGB(255, 40, 40));
	g_brGreen = CreateSolidBrush(RGB(20, 140, 50));
	g_brRun = CreateSolidBrush(RGB(40, 80, 160));
	g_brBack = CreateSolidBrush(GetSysColor(COLOR_BTNFACE));

	mkctl(hwnd, "STATIC", "Disks and volumes", SS_LEFT, -10);
	mkctl(hwnd, "BUTTON", "Refresh", WS_TABSTOP | BS_PUSHBUTTON, ID_REFRESH);
	lv = CreateWindowExA(WS_EX_CLIENTEDGE, WC_LISTVIEWA, "",
		WS_CHILD | WS_VISIBLE | WS_TABSTOP | LVS_REPORT | LVS_SINGLESEL | LVS_SHOWSELALWAYS,
		0, 0, 10, 10, hwnd, (HMENU)(INT_PTR)ID_DISKLIST, GetModuleHandle(NULL), NULL);
	SendMessage(lv, WM_SETFONT, (WPARAM)g_font, TRUE);
	g_disk = lv;
	ListView_SetExtendedListViewStyle(lv, LVS_EX_FULLROWSELECT | LVS_EX_GRIDLINES | LVS_EX_LABELTIP);
	add_col(lv, 0, "Device", 100);
	add_col(lv, 1, "Letters", 64);
	add_col(lv, 2, "Size", 80);
	add_col(lv, 3, "Type", 74);
	add_col(lv, 4, "FS", 56);
	add_col(lv, 5, "Label / model", 168);
	add_col(lv, 6, "Bus", 56);

	mkctl(hwnd, "STATIC", "Image parameters", SS_LEFT, -11);
	mkctl(hwnd, "STATIC", "Source", SS_LEFT | SS_CENTERIMAGE, -20);
	mkedit(hwnd, ID_SOURCE, "");
	mkctl(hwnd, "BUTTON", "File...", WS_TABSTOP | BS_PUSHBUTTON, ID_BROWSESRC);
	mkctl(hwnd, "STATIC", "Target", SS_LEFT | SS_CENTERIMAGE, -21);
	mkedit(hwnd, ID_TARGET, "");
	mkctl(hwnd, "BUTTON", "Browse...", WS_TABSTOP | BS_PUSHBUTTON, ID_BROWSETGT);
	mkctl(hwnd, "STATIC", "Case * (-C)", SS_LEFT | SS_CENTERIMAGE, -22);
	mkctl(hwnd, "BUTTON", "Target parent", WS_TABSTOP | BS_PUSHBUTTON, ID_BROWSEPARENT);
	mkedit(hwnd, ID_CASE, "");
	mkctl(hwnd, "STATIC", "Evidence (-E)", SS_LEFT | SS_CENTERIMAGE, -23);
	mkedit(hwnd, ID_EVIDENCE, "");
	mkctl(hwnd, "STATIC", "Description * (-D)", SS_LEFT | SS_CENTERIMAGE, -25);
	mkedit(hwnd, ID_DESC, "");
	mkctl(hwnd, "STATIC", "Examiner * (-e)", SS_LEFT | SS_CENTERIMAGE, -24);
	mkedit(hwnd, ID_EXAMINER, "");
	mkctl(hwnd, "STATIC", "Notes (-N)", SS_LEFT | SS_CENTERIMAGE, -26);
	mkedit(hwnd, ID_NOTES, "");
	mkctl(hwnd, "STATIC", "Compression (-c)", SS_LEFT | SS_CENTERIMAGE, -27);
	mkcombo(hwnd, ID_COMP);
	for (i = 0; i <= 12; i++) {
		char b[8];
		snprintf(b, sizeof(b), "%d", i);
		combo_add(hwnd, ID_COMP, b);
	}
	SendDlgItemMessage(hwnd, ID_COMP, CB_SETCURSEL, 6, 0);
	mkctl(hwnd, "STATIC", "Jobs (-j)", SS_LEFT | SS_CENTERIMAGE, -28);
	mkedit(hwnd, ID_JOBS, "0");
	mkctl(hwnd, "STATIC", "Sectors/chunk (-b)", SS_LEFT | SS_CENTERIMAGE, -29);
	mkcombo(hwnd, ID_SPC);
	{
		const char *sp[] = { "16","32","64","128","256","512","1024","2048","4096","8192","16384","32768" };
		for (i = 0; i < 12; i++) combo_add(hwnd, ID_SPC, sp[i]);
	}
	SendDlgItemMessage(hwnd, ID_SPC, CB_SETCURSEL, 2, 0);
	mkctl(hwnd, "STATIC", "Bytes/sector (-P)", SS_LEFT | SS_CENTERIMAGE, -30);
	mkedit(hwnd, ID_BPS, "");
	mkctl(hwnd, "STATIC", "Segment size (-S)", SS_LEFT | SS_CENTERIMAGE, -31);
	mkedit(hwnd, ID_SEG, "/40");
	mkctl(hwnd, "STATIC", "Retries (-r)", SS_LEFT | SS_CENTERIMAGE, -32);
	mkedit(hwnd, ID_RETRIES, "2");
	mkctl(hwnd, "STATIC", "Media (-m)", SS_LEFT | SS_CENTERIMAGE, -33);
	mkcombo(hwnd, ID_MEDIA);
	combo_add(hwnd, ID_MEDIA, "fixed");
	combo_add(hwnd, ID_MEDIA, "removable");
	combo_add(hwnd, ID_MEDIA, "optical");
	combo_add(hwnd, ID_MEDIA, "memory");
	SendDlgItemMessage(hwnd, ID_MEDIA, CB_SETCURSEL, 0, 0);
	mkctl(hwnd, "STATIC", "Flags (-M)", SS_LEFT | SS_CENTERIMAGE, -34);
	mkcombo(hwnd, ID_FLAGS);
	combo_add(hwnd, ID_FLAGS, "physical");
	combo_add(hwnd, ID_FLAGS, "logical");
	SendDlgItemMessage(hwnd, ID_FLAGS, CB_SETCURSEL, 0, 0);

	mkctl(hwnd, "BUTTON", "After acquire, run chckewf.exe (default)",
		WS_TABSTOP | BS_AUTOCHECKBOX, ID_VERIFY);
	SendDlgItemMessage(hwnd, ID_VERIFY, BM_SETCHECK, BST_CHECKED, 0);
	mkctl(hwnd, "BUTTON", "Aquire", WS_TABSTOP | BS_DEFPUSHBUTTON, ID_START);
	mkctl(hwnd, "BUTTON", "Verify", WS_TABSTOP | BS_PUSHBUTTON, ID_VERIFYONLY);

	g_status = CreateWindowExA(WS_EX_CLIENTEDGE, "STATIC", "Ready",
		WS_CHILD | WS_VISIBLE | SS_CENTER | SS_CENTERIMAGE,
		0, 0, 10, 10, hwnd, (HMENU)(INT_PTR)ID_STATUS, GetModuleHandle(NULL), NULL);
	SendMessage(g_status, WM_SETFONT, (WPARAM)g_fontBold, TRUE);
	g_out = CreateWindowExA(WS_EX_CLIENTEDGE, "EDIT", "",
		WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL | ES_MULTILINE | ES_AUTOVSCROLL | ES_READONLY,
		0, 0, 10, 10, hwnd, (HMENU)(INT_PTR)ID_OUTPUT, GetModuleHandle(NULL), NULL);
	SendMessage(g_out, WM_SETFONT, (WPARAM)GetStockObject(ANSI_FIXED_FONT), TRUE);
	SendMessage(g_out, EM_SETLIMITTEXT, OUT_MAX, 0);

	refresh_disks(hwnd);
	load_config(hwnd);
}

static LRESULT CALLBACK wndproc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
	switch (msg) {
	case WM_CREATE:
		g_hwnd = hwnd;
		create_ui(hwnd);
		return 0;
	case WM_SIZE:
		layout(hwnd, LOWORD(lp), HIWORD(lp));
		return 0;
	case WM_GETMINMAXINFO: {
		MINMAXINFO *mm = (MINMAXINFO *)lp;
		mm->ptMinTrackSize.x = g_min_w;
		mm->ptMinTrackSize.y = g_min_h;
		return 0;
	}
	case WM_COMMAND:
		if (HIWORD(wp) == BN_CLICKED) {
			int id = LOWORD(wp);
			if (id == ID_REFRESH)
				refresh_disks(hwnd);
			else if (id == ID_BROWSESRC) {
				char p[PATH_MAX];
				get_text(hwnd, ID_SOURCE, p, sizeof(p));
				if (browse_file(hwnd, 0, p, sizeof(p), "All files\0*.*\0\0"))
					SetDlgItemTextA(hwnd, ID_SOURCE, p);
			} else if (id == ID_BROWSETGT) {
				char p[PATH_MAX];
				get_text(hwnd, ID_TARGET, p, sizeof(p));
				if (browse_file(hwnd, 1, p, sizeof(p), "EWF target (no extension)\0*.*\0\0")) {
					size_t n = strlen(p);
					if (n >= 4 && (p[n - 4] == '.') &&
					    (p[n - 3] == 'E' || p[n - 3] == 'e') &&
					    isalnum((unsigned char)p[n - 2]) && isalnum((unsigned char)p[n - 1]))
						p[n - 4] = '\0';
					SetDlgItemTextA(hwnd, ID_TARGET, p);
				}
			} else if (id == ID_BROWSEPARENT)
				apply_target_parent(hwnd);
			else if (id == ID_START)
				start_job(hwnd, 0);
			else if (id == ID_VERIFYONLY)
				start_job(hwnd, 1);
		}
		return 0;
	case WM_NOTIFY:
		if (((NMHDR *)lp)->idFrom == ID_DISKLIST && ((NMHDR *)lp)->code == LVN_ITEMCHANGED) {
			NMLISTVIEW *nv = (NMLISTVIEW *)lp;
			if ((nv->uNewState & LVIS_SELECTED) && nv->iItem >= 0 && nv->iItem < g_ndisks) {
				disk_t *d = &g_disks[nv->iItem];
				SetDlgItemTextA(hwnd, ID_SOURCE, d->path);
				if (d->sector)
					SetDlgItemInt(hwnd, ID_BPS, d->sector, FALSE);
				SendDlgItemMessage(hwnd, ID_FLAGS, CB_SETCURSEL,
					d->kind == KIND_PHYS ? 0 : 1, 0);
				if (d->dtype == DRIVE_CDROM)
					SendDlgItemMessage(hwnd, ID_MEDIA, CB_SETCURSEL, 2, 0);
				else if (d->dtype == DRIVE_REMOVABLE || _stricmp(d->bus, "USB") == 0)
					SendDlgItemMessage(hwnd, ID_MEDIA, CB_SETCURSEL, 1, 0);
				else if (d->kind == KIND_PHYS || d->kind == KIND_VOL)
					SendDlgItemMessage(hwnd, ID_MEDIA, CB_SETCURSEL, 0, 0);
			}
		}
		return 0;
	case WM_APP_LOG:
		append_out((const char *)lp);
		free((void *)lp);
		return 0;
	case WM_APP_DONE:
		on_done(hwnd, (int)wp, (int)lp);
		return 0;
	case WM_TIMER:
		if (g_state == ST_ERR) {
			g_blink = !g_blink;
			InvalidateRect(g_status, NULL, TRUE);
		}
		return 0;
	case WM_CTLCOLORSTATIC:
		if ((HWND)lp == g_status) {
			HDC dc = (HDC)wp;
			COLORREF bg, fg = RGB(255, 255, 255);
			HBRUSH br = g_brBack;
			if (g_state == ST_OK) {
				bg = RGB(20, 140, 50);
				br = g_brGreen;
			} else if (g_state == ST_ERR) {
				bg = g_blink ? RGB(255, 30, 30) : RGB(140, 0, 0);
				br = g_blink ? g_brRed2 : g_brRed;
			} else if (g_state == ST_RUN) {
				bg = RGB(40, 80, 160);
				br = g_brRun;
			} else {
				bg = GetSysColor(COLOR_BTNFACE);
				fg = GetSysColor(COLOR_BTNTEXT);
			}
			SetBkColor(dc, bg);
			SetTextColor(dc, fg);
			return (LRESULT)br;
		}
		break;
	case WM_DESTROY:
		save_config(hwnd);
		KillTimer(hwnd, 1);
		if (g_fontBold) DeleteObject(g_fontBold);
		if (g_brRed) DeleteObject(g_brRed);
		if (g_brRed2) DeleteObject(g_brRed2);
		if (g_brGreen) DeleteObject(g_brGreen);
		if (g_brRun) DeleteObject(g_brRun);
		if (g_brBack) DeleteObject(g_brBack);
		PostQuitMessage(0);
		return 0;
	}
	return DefWindowProcA(hwnd, msg, wp, lp);
}

static void window_geom(int *x, int *y, int *w, int *h) {
	RECT wa;
	TEXTMETRICA tm;
	HDC dc;
	HFONT old;
	int aw, ah, cw, ch, ww, hh;
	const int minw = g_min_w, minh = g_min_h;

	SystemParametersInfo(SPI_GETWORKAREA, 0, &wa, 0);
	aw = wa.right - wa.left;
	ah = wa.bottom - wa.top;
	dc = GetDC(NULL);
	old = SelectObject(dc, GetStockObject(DEFAULT_GUI_FONT));
	GetTextMetricsA(dc, &tm);
	SelectObject(dc, old);
	ReleaseDC(NULL, dc);
	cw = tm.tmAveCharWidth > 0 ? tm.tmAveCharWidth : 8;
	ch = tm.tmHeight + tm.tmExternalLeading;
	if (ch < 16) ch = 16;
	ww = cw * 160;
	hh = ch * 46;
	if (ww < minw) ww = minw;
	if (hh < minh) hh = minh;
	if (aw > minw && ww > aw - 16) ww = aw - 16;
	if (ah > minh && hh > ah - 16) hh = ah - 16;
	if (ww < minw) ww = minw;
	if (hh < minh) hh = minh;
	*w = ww;
	*h = hh;
	*x = wa.left + (aw - ww) / 2;
	*y = wa.top + (ah - hh) / 2;
	if (*x < wa.left) *x = wa.left;
	if (*y < wa.top) *y = wa.top;
}

int WINAPI WinMain(HINSTANCE inst, HINSTANCE prev, LPSTR cmd, int show) {
	WNDCLASSEXA wc;
	HWND hwnd;
	MSG msg;
	char title[80];
	(void)prev;
	(void)cmd;
	CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
	memset(&wc, 0, sizeof(wc));
	wc.cbSize = sizeof(wc);
	wc.style = CS_HREDRAW | CS_VREDRAW;
	wc.lpfnWndProc = wndproc;
	wc.hInstance = inst;
	wc.hCursor = LoadCursor(NULL, IDC_ARROW);
	wc.hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1);
	wc.lpszClassName = "WinFI";
	wc.hIcon = LoadIconA(inst, MAKEINTRESOURCEA(IDI_APPICON));
	if (!wc.hIcon)
		wc.hIcon = LoadIcon(NULL, IDI_APPLICATION);
	wc.hIconSm = (HICON)LoadImageA(inst, MAKEINTRESOURCEA(IDI_APPICON),
		IMAGE_ICON, GetSystemMetrics(SM_CXSMICON), GetSystemMetrics(SM_CYSMICON), 0);
	if (!RegisterClassExA(&wc)) {
		MessageBoxA(NULL, "Cannot register window class", "winfi", MB_OK | MB_ICONERROR);
		CoUninitialize();
		return 1;
	}
	{
		INITCOMMONCONTROLSEX icc;
		icc.dwSize = sizeof(icc);
		icc.dwICC = ICC_LISTVIEW_CLASSES | ICC_STANDARD_CLASSES | ICC_WIN95_CLASSES;
		InitCommonControlsEx(&icc);
	}
	snprintf(title, sizeof(title), "FallbackImager for Windows  %s", VERSION);
	{
		int wx, wy, ww, wh;
		load_min_window();
		window_geom(&wx, &wy, &ww, &wh);
		hwnd = CreateWindowExA(0, "WinFI", title,
			WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN,
			wx, wy, ww, wh,
			NULL, NULL, inst, NULL);
	}
	if (!hwnd) {
		char err[96];
		snprintf(err, sizeof(err), "Cannot create window (error %lu)", (unsigned long)GetLastError());
		MessageBoxA(NULL, err, "winfi", MB_OK | MB_ICONERROR);
		CoUninitialize();
		return 1;
	}
	/* MinGW often passes nCmdShow=0 (SW_HIDE) on Explorer double-click. */
	if (show <= SW_HIDE)
		show = SW_SHOWNORMAL;
	ShowWindow(hwnd, show);
	UpdateWindow(hwnd);
	SetForegroundWindow(hwnd);
	while (GetMessage(&msg, NULL, 0, 0) > 0) {
		if (!IsDialogMessage(hwnd, &msg)) {
			TranslateMessage(&msg);
			DispatchMessage(&msg);
		}
	}
	CoUninitialize();
	return (int)msg.wParam;
}
