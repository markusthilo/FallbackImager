/* winfi */
/* Written for Windows 10/11 64-bit + MinGW-w64 */
/* Author: Markus Thilo */
/* E-mail: markus.thilo@proton.me */
/* License: MIT */
/*
 * Windows GUI for FallbackImager. Lists physical disks, volumes and
 * partitions, then runs mkewf_win.exe and/or chckewf_win.exe from the
 * same folder. config.toml has [definitions] (not rewritten by the app)
 * and [settings] (last-run options). Browse parent uses target_path
 * and creates any extra directories in that template.
 * mkewf_win.exe and chckewf_win.exe write <target>.progs.zip next to
 * the image (original names: exe, .c, LICENSE inside the zip).
 *
 * winfi does not write EWF itself. It builds mkewf_win.exe /
 * chckewf_win.exe command lines and streams their stdout. The proof zip
 * is written by those tools, not by this GUI.
 * Abort deletes new .txt/.json reports from an acquire; after a
 * successful acquire, an aborted verify restores those sidecars.
 * The zip stays.
 *
 * This file:
 *   control IDs, disk/job structs
 *   config.toml [definitions] + [settings] load/save
 *   disk enumeration (CreateFile / IOCTL_DISK / volume mounts)
 *   progress / help windows
 *   hidden child process
 *   main window layout and message loop
 *
 * Build with ./make-exe.sh.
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

const char *VERSION = "1.1.1_2026-12-24";

/* Dialog / control IDs. Negative IDs in layout() are static labels. */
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
#define ID_VERIFY	130
#define ID_START	131
#define ID_VERIFYONLY	132
#define ID_HELP		133
#define ID_QUIT		134
#define ID_STATUS	140
#define ID_INFO_OUT	200
#define ID_INFO_STOP	201
#define ID_INFO_CLOSE	202
#define ID_INFO_STATUS	203
#define ID_HELP_TEXT	210
#define ID_HELP_QUIT	211

#define WM_APP_LOG	(WM_APP + 1)	/* worker posted one stdout line */
#define WM_APP_DONE	(WM_APP + 2)	/* wParam=exit, lParam=0 mkewf / 1 chckewf */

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

/* One row in the disk list: physical disk, volume, or unmounted partition. */
typedef struct {
	int n;			/* PhysicalDrive number, or -1 */
	int part;
	int kind;		/* KIND_PHYS / KIND_VOL / KIND_PART */
	UINT dtype;
	uint64_t start;		/* partition byte offset on the disk */
	char path[PATH_MAX];	/* \\.\PhysicalDriveN or \\.\X: */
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

/* One acquire/verify run. The worker thread owns this until it exits. */
typedef struct {
	HWND hwnd;
	int verify_after;
	int verify_only;
	int write_report;
	char mkewf[PATH_MAX + 16];
	char chckewf[PATH_MAX + 16];
	char cmd_mk[PATH_MAX * 2];
	char cmd_ck[PATH_MAX * 2];
} job_t;

static HWND g_hwnd;
static HWND g_disk, g_out;
static HWND g_info, g_info_status, g_info_stop, g_info_close;
static WNDPROC g_info_stop_orig;
static HWND g_help, g_help_text, g_help_quit;
static HBRUSH g_brRed, g_brRed2, g_brGreen, g_brBack, g_brRun;
static HFONT g_font, g_fontBold;
static int g_state = ST_IDLE;
static int g_blink;
static int g_busy;
static volatile LONG g_abort;
static int g_user_abort;
static int g_info_running;
static HANDLE g_child_proc;
static CRITICAL_SECTION g_proclock;
static char g_statustext[512] = "";
static int g_verify_after;
static int g_info_verify;
static char g_target_base[PATH_MAX];
static FILETIME g_job_started;
static char *g_snap_txt, *g_snap_json;
static size_t g_snap_txt_len, g_snap_json_len;
static int g_snap_ready, g_snap_txt_had, g_snap_json_had;
static disk_t g_disks[MAX_DISKS];
static int g_ndisks;
static HANDLE g_worker;
static char g_target_path[256] = "%E_%D_backup/%E_%D";	/* Browse parent; not rewritten */
static int g_min_w = 640;
static int g_min_h = 640;

/* --- Helpers, config.toml, disk list --- */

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

static int jobs_is_auto(const char *s) {
	if (!s || !s[0]) return 1;
	if (_stricmp(s, "auto") == 0) return 1;
	return strcmp(s, "0") == 0;
}

static void set_jobs_field(HWND hwnd, const char *s) {
	char buf[32];
	snprintf(buf, sizeof(buf), "%s", s ? s : "");
	trim(buf);
	SetDlgItemTextA(hwnd, ID_JOBS, jobs_is_auto(buf) ? "auto" : buf);
}

static void normalize_jobs_field(HWND hwnd) {
	char jobs[32];
	get_text(hwnd, ID_JOBS, jobs, sizeof(jobs));
	trim(jobs);
	set_jobs_field(hwnd, jobs);
}

static void jobs_arg(HWND hwnd, char *dst, size_t n) {
	get_text(hwnd, ID_JOBS, dst, n);
	trim(dst);
	if (jobs_is_auto(dst))
		snprintf(dst, n, "0");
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

static void tool_path(char *dst, size_t n, const char *dir,
	const char *primary, const char *alt)
{
	char p[PATH_MAX];
	snprintf(p, sizeof(p), "%s%s", dir, primary);
	if (file_exists(p) || !alt || !alt[0]) {
		snprintf(dst, n, "%s", p);
		return;
	}
	snprintf(p, sizeof(p), "%s%s", dir, alt);
	if (file_exists(p)) {
		snprintf(dst, n, "%s", p);
		return;
	}
	snprintf(dst, n, "%s%s", dir, primary);
}

static void config_path(char *dst, size_t n) {
	exe_dir(dst, n);
	snprintf(dst + strlen(dst), n - strlen(dst), "config.toml");
}

static void toml_unquote(const char *p, char *dst, size_t n);

static int is_def_section(const char *s) {
	return !_stricmp(s, "definitions") || !_stricmp(s, "defnitions");
}

static int is_set_section(const char *s) {
	return !_stricmp(s, "settings") || !_stricmp(s, "default_settings");
}

static void set_target_path_fmt(const char *val) {
	if (!val || !val[0]) return;
	snprintf(g_target_path, sizeof(g_target_path), "%.*s",
		(int)sizeof(g_target_path) - 1, val);
}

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
		if (section[0] && !is_def_section(section) && !is_set_section(section))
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
		else if (!strcmp(key, "target_path") && val[0])
			set_target_path_fmt(val);
		else if (!strcmp(key, "filename") && val[0] && is_def_section(section))
			set_target_path_fmt(val);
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

/* Write config.toml next to winfi.exe. [definitions] is copied back as loaded. */
static void save_config(HWND hwnd) {
	char path[PATH_MAX], tmp[PATH_MAX];
	char exam[256], desc[512], notes[512];
	char jobs[32], bps[32], seg[64], retries[32];
	char spc[16], media[32];
	char e_exam[512], e_desc[1024], e_notes[1024], e_fmt[256];
	char e_jobs[64], e_bps[64], e_seg[128], e_retries[64];
	char body[16384];
	int comp;
	FILE *f;

	get_text(hwnd, ID_EXAMINER, exam, sizeof(exam)); trim(exam);
	get_text(hwnd, ID_DESC, desc, sizeof(desc)); trim(desc);
	get_text(hwnd, ID_NOTES, notes, sizeof(notes)); trim(notes);
	jobs_arg(hwnd, jobs, sizeof(jobs));
	get_text(hwnd, ID_BPS, bps, sizeof(bps)); trim(bps);
	get_text(hwnd, ID_SEG, seg, sizeof(seg)); trim(seg);
	get_text(hwnd, ID_RETRIES, retries, sizeof(retries)); trim(retries);
	get_combo_text(hwnd, ID_SPC, spc, sizeof(spc));
	get_combo_text(hwnd, ID_MEDIA, media, sizeof(media));
	comp = (int)SendDlgItemMessage(hwnd, ID_COMP, CB_GETCURSEL, 0, 0);
	if (comp < 0) comp = 0;

	toml_escape(e_exam, sizeof(e_exam), exam);
	toml_escape(e_desc, sizeof(e_desc), desc);
	toml_escape(e_notes, sizeof(e_notes), notes);
	toml_escape(e_fmt, sizeof(e_fmt), g_target_path);
	toml_escape(e_jobs, sizeof(e_jobs), jobs);
	toml_escape(e_bps, sizeof(e_bps), bps);
	toml_escape(e_seg, sizeof(e_seg), seg);
	toml_escape(e_retries, sizeof(e_retries), retries);

	/* [definitions] is written back unchanged. [settings] is last-run only. */
	snprintf(body, sizeof(body),
		"# Settings for FallbackImager (winfi)\n"
		"# Portable: this file lives next to winfi.exe.\n"
		"#\n"
		"# [definitions] is not changed by the application.\n"
		"#   min_window: smallest resizable size, e.g. 640x640\n"
		"#   target_path: used when Browse parent is selected.\n"
		"#     %%C = case (-C), %%E = evidence (-E), %%D or %%d = description (-D)\n"
		"#     Slashes in the template create extra directories under the parent.\n"
		"#\n"
		"# [settings] is updated when a task starts and when the app closes.\n"
		"# Case number, evidence number, source and target paths are not stored.\n"
		"# Examiner, description and notes are last-run values.\n"
		"\n"
		"[definitions]\n"
		"min_window = \"%dx%d\"\n"
		"target_path = \"%s\"\n"
		"\n"
		"[settings]\n"
		"examiner_name = \"%s\"\n"
		"description = \"%s\"\n"
		"notes = \"%s\"\n"
		"compression = %d\n"
		"jobs = \"%s\"\n"
		"sectors_per_chunk = \"%s\"\n"
		"bytes_per_sector = \"%s\"\n"
		"segment_size = \"%s\"\n"
		"read_error_retries = \"%s\"\n"
		"media = \"%s\"\n",
		g_min_w, g_min_h, e_fmt, e_exam, e_desc, e_notes,
		comp, e_jobs, spc, e_bps, e_seg, e_retries, media);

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
	int got_target = 0, got_min = 0;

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
		if (section[0] && !is_def_section(section) && !is_set_section(section))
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
		if (is_def_section(section)) {
			if ((!strcmp(key, "target_path") || !strcmp(key, "filename")) && val[0]) {
				set_target_path_fmt(val);
				got_target = 1;
			} else if (!strcmp(key, "min_window") && val[0] && apply_min_window(val))
				got_min = 1;
			else if (!strcmp(key, "min_width") && val[0]) {
				int w = atoi(val);
				if (w > 0) { g_min_w = w; got_min = 1; }
			} else if (!strcmp(key, "min_height") && val[0]) {
				int h = atoi(val);
				if (h > 0) g_min_h = h;
			}
			continue;
		}
		if ((!strcmp(key, "filename") || !strcmp(key, "target_path")) && val[0] && !got_target)
			set_target_path_fmt(val);
		else if (!strcmp(key, "min_window") && val[0] && !got_min)
			apply_min_window(val);
		else if (!strcmp(key, "min_width") && val[0] && !got_min) {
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
			set_jobs_field(hwnd, val);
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
		else if (!strcmp(key, "compression") && val[0]) {
			int c = atoi(val);
			if (c >= 0 && c <= 12)
				SendDlgItemMessage(hwnd, ID_COMP, CB_SETCURSEL, (WPARAM)c, 0);
		}
	}
	fclose(f);
	normalize_jobs_field(hwnd);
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

/* Physical disks, then volumes, then unmounted partitions under each disk. */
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

static const int k_disk_col_w[] = { 100, 64, 80, 74, 56, 168, 56 };
#define DISK_COLS	((int)(sizeof(k_disk_col_w) / sizeof(k_disk_col_w[0])))

static void add_col(HWND lv, int i, const char *title, int w) {
	LVCOLUMNA c;
	memset(&c, 0, sizeof(c));
	c.mask = LVCF_TEXT | LVCF_WIDTH | LVCF_SUBITEM;
	c.pszText = (char *)title;
	c.cx = w;
	c.iSubItem = i;
	ListView_InsertColumn(lv, i, &c);
}

static void size_disk_columns(HWND lv, int width) {
	int i, total = 0, used = 0, inner;
	if (!lv || width < 40) return;
	for (i = 0; i < DISK_COLS; i++)
		total += k_disk_col_w[i];
	if (total < 1) return;
	inner = width - GetSystemMetrics(SM_CXVSCROLL) - 4;
	if (inner < total / 2) inner = width;
	for (i = 0; i < DISK_COLS; i++) {
		int cw = (k_disk_col_w[i] * inner) / total;
		if (cw < 36) cw = 36;
		if (i == DISK_COLS - 1)
			cw = inner - used;
		if (cw < 36) cw = 36;
		ListView_SetColumnWidth(lv, i, cw);
		used += cw;
	}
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

static HDWP g_hdwp;

static void place_hwnd(HWND ctl, int x, int y, int w, int ht) {
	if (!ctl) return;
	if (g_hdwp)
		g_hdwp = DeferWindowPos(g_hdwp, ctl, NULL, x, y, w, ht,
			SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
	else
		MoveWindow(ctl, x, y, w, ht, TRUE);
}

static void place(HWND p, int id, int x, int y, int w, int h) {
	place_hwnd(GetDlgItem(p, id), x, y, w, h);
}

static int text_px(HDC dc, const char *s) {
	SIZE sz;
	if (!s || !s[0]) return 0;
	if (!GetTextExtentPoint32A(dc, s, (int)strlen(s), &sz))
		return 0;
	return sz.cx;
}

static int ctl_text_px(HDC dc, HWND hwnd, int id) {
	char t[80];
	HWND c = GetDlgItem(hwnd, id);
	if (!c) return 0;
	GetWindowTextA(c, t, (int)sizeof(t));
	return text_px(dc, t);
}

static int max_ctl_text(HDC dc, HWND hwnd, const int *ids, int n, int pad, int minw) {
	int i, w, best = minw;
	for (i = 0; i < n; i++) {
		w = ctl_text_px(dc, hwnd, ids[i]) + pad;
		if (w > best) best = w;
	}
	return best;
}

static void paint_status(HWND ctl) {
	if (ctl && IsWindow(ctl)) {
		SetWindowTextA(ctl, g_statustext);
		InvalidateRect(ctl, NULL, TRUE);
	}
}

static LRESULT status_color(HDC dc) {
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

static void set_status(int st, const char *fmt, ...) {
	va_list ap;
	g_state = st;
	va_start(ap, fmt);
	vsnprintf(g_statustext, sizeof(g_statustext), fmt, ap);
	va_end(ap);
	paint_status(g_info_status);
	if (st == ST_ERR) {
		g_blink = 1;
		if (g_hwnd) SetTimer(g_hwnd, 1, 400, NULL);
	} else {
		if (g_hwnd) KillTimer(g_hwnd, 1);
		g_blink = 0;
	}
}

static int is_progress_line(const char *s) {
	return s && s[0] == '.' && s[1] == '.' && s[2] == '.';
}

/* Remove a trailing ...acquired / ...verified line. Writing / Verifying stay. */
static void drop_trailing_progress(char *all, int *n) {
	char *p;
	int start;
	if (!all || !n || *n <= 0) return;
	p = all + *n;
	while (p > all && (p[-1] == '\n' || p[-1] == '\r')) p--;
	start = (int)(p - all);
	while (start > 0 && all[start - 1] != '\n' && all[start - 1] != '\r')
		start--;
	if (!is_progress_line(all + start))
		return;
	all[start] = '\0';
	*n = start;
	while (*n > 0 && (all[*n - 1] == '\n' || all[*n - 1] == '\r'))
		all[--*n] = '\0';
}

static void clear_live_progress(void) {
	char *all;
	int n;
	if (!g_out || !IsWindow(g_out)) return;
	n = GetWindowTextLengthA(g_out);
	if (n <= 0) return;
	all = malloc((size_t)n + 8);
	if (!all) return;
	GetWindowTextA(g_out, all, n + 1);
	drop_trailing_progress(all, &n);
	SetWindowTextA(g_out, all);
	SendMessage(g_out, EM_SETSEL, 0, -1);
	SendMessage(g_out, EM_SETSEL, GetWindowTextLengthA(g_out), GetWindowTextLengthA(g_out));
	SendMessage(g_out, EM_SCROLLCARET, 0, 0);
	UpdateWindow(g_out);
	free(all);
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
	int n;
	if (!line || !g_out || !IsWindow(g_out)) return;
	n = GetWindowTextLengthA(g_out);
	all = malloc((size_t)n + strlen(line) + 8);
	if (!all) return;
	GetWindowTextA(g_out, all, n + 1);
	drop_trailing_progress(all, &n);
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
	if (!PostMessageA(hwnd, WM_APP_LOG, 0, (LPARAM)p))
		free(p);
}

static void set_child_proc(HANDLE h) {
	EnterCriticalSection(&g_proclock);
	if (g_child_proc) {
		CloseHandle(g_child_proc);
		g_child_proc = NULL;
	}
	if (h && h != INVALID_HANDLE_VALUE)
		DuplicateHandle(GetCurrentProcess(), h, GetCurrentProcess(),
			&g_child_proc, 0, FALSE, DUPLICATE_SAME_ACCESS);
	LeaveCriticalSection(&g_proclock);
}

static void kill_child(void) {
	EnterCriticalSection(&g_proclock);
	if (g_child_proc)
		TerminateProcess(g_child_proc, 130);
	LeaveCriticalSection(&g_proclock);
}

static int file_written_since(const char *path, const FILETIME *since) {
	WIN32_FILE_ATTRIBUTE_DATA ad;
	if (!GetFileAttributesExA(path, GetFileExInfoStandard, &ad))
		return 0;
	return CompareFileTime(&ad.ftLastWriteTime, since) >= 0;
}

static void delete_if_new(const char *path) {
	if (file_written_since(path, &g_job_started))
		DeleteFileA(path);
}

static int slurp_sidecar(const char *path, char **out, size_t *len, int *had) {
	FILE *f;
	char *p = NULL;
	size_t cap = 0, n = 0;

	*out = NULL;
	*len = 0;
	*had = 0;
	f = fopen(path, "rb");
	if (!f)
		return 0;
	*had = 1;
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

static void free_sidecar_snap(void) {
	free(g_snap_txt);
	free(g_snap_json);
	g_snap_txt = g_snap_json = NULL;
	g_snap_txt_len = g_snap_json_len = 0;
	g_snap_ready = g_snap_txt_had = g_snap_json_had = 0;
}

static void snapshot_sidecars(const char *base) {
	char p[PATH_MAX + 8];

	free_sidecar_snap();
	if (!base || !base[0])
		return;
	snprintf(p, sizeof(p), "%s.txt", base);
	if (slurp_sidecar(p, &g_snap_txt, &g_snap_txt_len, &g_snap_txt_had) != 0)
		return;
	snprintf(p, sizeof(p), "%s.json", base);
	if (slurp_sidecar(p, &g_snap_json, &g_snap_json_len, &g_snap_json_had) != 0) {
		free_sidecar_snap();
		return;
	}
	g_snap_ready = 1;
}

static void restore_sidecar(const char *path, int had, const char *buf, size_t len) {
	FILE *f;

	if (!had) {
		DeleteFileA(path);
		return;
	}
	f = fopen(path, "wb");
	if (!f)
		return;
	if (len)
		fwrite(buf, 1, len, f);
	fclose(f);
}

static void delete_abort_reports(const char *base) {
	char p[PATH_MAX + 24];
	if (!base || !base[0]) return;
	if (g_snap_ready) {
		snprintf(p, sizeof(p), "%s.txt", base);
		restore_sidecar(p, g_snap_txt_had, g_snap_txt, g_snap_txt_len);
		snprintf(p, sizeof(p), "%s.json", base);
		restore_sidecar(p, g_snap_json_had, g_snap_json, g_snap_json_len);
		free_sidecar_snap();
		return;
	}
	snprintf(p, sizeof(p), "%s.txt", base);
	delete_if_new(p);
	snprintf(p, sizeof(p), "%s.json", base);
	delete_if_new(p);
}

/* --- Progress window, help, child process --- */

static void destroy_info(void) {
	HWND h = g_info;
	g_out = NULL;
	g_info_status = NULL;
	g_info_stop = NULL;
	g_info_close = NULL;
	g_info = NULL;
	g_info_running = 0;
	if (h && IsWindow(h))
		DestroyWindow(h);
}

static void set_actions(HWND hwnd, int on) {
	if (!hwnd || !IsWindow(hwnd)) return;
	EnableWindow(GetDlgItem(hwnd, ID_START), on);
	EnableWindow(GetDlgItem(hwnd, ID_VERIFY), on);
	EnableWindow(GetDlgItem(hwnd, ID_VERIFYONLY), on);
}

static void finish_main(HWND parent) {
	g_busy = 0;
	if (parent && IsWindow(parent)) {
		EnableWindow(parent, TRUE);
		set_actions(parent, 1);
		SetForegroundWindow(parent);
	}
}

static void close_info(HWND parent) {
	destroy_info();
	finish_main(parent);
}

static int confirm_abort(HWND owner) {
	HWND box = owner;
	if (g_info && IsWindow(g_info))
		box = g_info;
	return MessageBoxA(box,
		g_info_verify
			? "Are you sure you want to abort the verification?"
			: "Are you sure you want to abort the acquisition?",
		"winfi", MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2) == IDYES;
}

static int abort_run(HWND parent) {
	if (g_user_abort)
		return 1;
	if (!g_info_running) {
		close_info(parent);
		return 1;
	}
	if (!confirm_abort(parent))
		return 0;
	g_user_abort = 1;
	InterlockedExchange(&g_abort, 1);
	kill_child();
	delete_abort_reports(g_target_base);
	close_info(parent);
	set_status(ST_IDLE, "Stopped");
	return 1;
}

static void info_set_finished(void) {
	clear_live_progress();
	g_info_running = 0;
	if (g_info_stop && IsWindow(g_info_stop))
		ShowWindow(g_info_stop, SW_HIDE);
	if (g_info_close && IsWindow(g_info_close)) {
		SendMessage(g_info_close, BM_SETSTYLE, BS_DEFPUSHBUTTON, TRUE);
		ShowWindow(g_info_close, SW_SHOW);
		EnableWindow(g_info_close, TRUE);
		SetFocus(g_info_close);
	}
}

static void layout_info(HWND hwnd, int cx, int cy) {
	int m = 8, row = 26, btnw = 110, btnh = 28, y;
	(void)hwnd;
	if (cx < 80) cx = 80;
	if (cy < 80) cy = 80;
	if (g_info_status)
		MoveWindow(g_info_status, m, m, cx - 2 * m, row, TRUE);
	y = cy - m - btnh;
	if (g_info_stop)
		MoveWindow(g_info_stop, cx - m - btnw, y, btnw, btnh, TRUE);
	if (g_info_close)
		MoveWindow(g_info_close, cx - m - btnw, y, btnw, btnh, TRUE);
	if (g_out)
		MoveWindow(g_out, m, m + row + 4, cx - 2 * m, y - (m + row + 8), TRUE);
}

/* Enter on Stop must not abort; mouse click still does. */
static LRESULT CALLBACK info_stop_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
	if ((msg == WM_KEYDOWN || msg == WM_KEYUP) && wp == VK_RETURN)
		return 0;
	if (msg == WM_CHAR && (wp == '\r' || wp == '\n'))
		return 0;
	if (msg == WM_GETDLGCODE) {
		LRESULT r = CallWindowProcA(g_info_stop_orig, hwnd, msg, wp, lp);
		return r & ~(DLGC_DEFPUSHBUTTON | DLGC_UNDEFPUSHBUTTON);
	}
	return CallWindowProcA(g_info_stop_orig, hwnd, msg, wp, lp);
}

static LRESULT CALLBACK info_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
	switch (msg) {
	case WM_SIZE:
		layout_info(hwnd, LOWORD(lp), HIWORD(lp));
		return 0;
	case WM_GETMINMAXINFO: {
		MINMAXINFO *mm = (MINMAXINFO *)lp;
		mm->ptMinTrackSize.x = 420;
		mm->ptMinTrackSize.y = 280;
		return 0;
	}
	case WM_COMMAND:
		if (HIWORD(wp) == BN_CLICKED) {
			if (LOWORD(wp) == ID_INFO_STOP)
				abort_run(g_hwnd);
			else if (LOWORD(wp) == ID_INFO_CLOSE)
				close_info(g_hwnd);
		} else if (LOWORD(wp) == IDOK && g_info_running) {
			/* Enter must not abort a running acquire or verify. */
			return 0;
		}
		return 0;
	case WM_KEYDOWN:
		if (g_info_running && wp == VK_RETURN)
			return 0;
		break;
	case WM_CLOSE:
		if (g_info_running)
			abort_run(g_hwnd);
		else
			close_info(g_hwnd);
		return 0;
	case WM_DESTROY:
		if (g_info == hwnd) {
			g_out = NULL;
			g_info_status = NULL;
			g_info_stop = NULL;
			g_info_close = NULL;
			g_info = NULL;
			g_info_running = 0;
		}
		return 0;
	case WM_CTLCOLORSTATIC:
		if ((HWND)lp == g_info_status)
			return status_color((HDC)wp);
		break;
	}
	return DefWindowProcA(hwnd, msg, wp, lp);
}

static int open_info(HWND parent, int verify_only) {
	WNDCLASSEXA wc;
	RECT r;
	int w = 720, h = 480, x, y;
	static int registered;

	if (!registered) {
		memset(&wc, 0, sizeof(wc));
		wc.cbSize = sizeof(wc);
		wc.style = CS_HREDRAW | CS_VREDRAW;
		wc.lpfnWndProc = info_proc;
		wc.hInstance = GetModuleHandle(NULL);
		wc.hCursor = LoadCursor(NULL, IDC_ARROW);
		wc.hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1);
		wc.lpszClassName = "WinFIInfo";
		wc.hIcon = LoadIconA(GetModuleHandle(NULL), MAKEINTRESOURCEA(IDI_APPICON));
		if (!RegisterClassExA(&wc) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS)
			return 0;
		registered = 1;
	}
	GetWindowRect(parent, &r);
	x = r.left + ((r.right - r.left) - w) / 2;
	y = r.top + ((r.bottom - r.top) - h) / 3;
	if (x < 0) x = 40;
	if (y < 0) y = 40;
	g_info_verify = verify_only;
	g_info = CreateWindowExA(0, "WinFIInfo",
		verify_only ? "Verification" : "Acquisition",
		WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_THICKFRAME | WS_VISIBLE,
		x, y, w, h, parent, NULL, GetModuleHandle(NULL), NULL);
	if (!g_info)
		return 0;
	g_info_status = CreateWindowExA(WS_EX_CLIENTEDGE, "STATIC", g_statustext,
		WS_CHILD | WS_VISIBLE | SS_CENTER | SS_CENTERIMAGE,
		0, 0, 10, 10, g_info, (HMENU)(INT_PTR)ID_INFO_STATUS, GetModuleHandle(NULL), NULL);
	SendMessage(g_info_status, WM_SETFONT, (WPARAM)g_fontBold, TRUE);
	g_out = CreateWindowExA(WS_EX_CLIENTEDGE, "EDIT", "",
		WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL | ES_MULTILINE | ES_AUTOVSCROLL | ES_READONLY,
		0, 0, 10, 10, g_info, (HMENU)(INT_PTR)ID_INFO_OUT, GetModuleHandle(NULL), NULL);
	SendMessage(g_out, WM_SETFONT, (WPARAM)GetStockObject(ANSI_FIXED_FONT), TRUE);
	SendMessage(g_out, EM_SETLIMITTEXT, OUT_MAX, 0);
	g_info_stop = CreateWindowExA(0, "BUTTON", "Stop",
		WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
		0, 0, 10, 10, g_info, (HMENU)(INT_PTR)ID_INFO_STOP, GetModuleHandle(NULL), NULL);
	SendMessage(g_info_stop, WM_SETFONT, (WPARAM)g_font, TRUE);
	g_info_stop_orig = (WNDPROC)SetWindowLongPtrA(g_info_stop, GWLP_WNDPROC,
		(LONG_PTR)info_stop_proc);
	g_info_close = CreateWindowExA(0, "BUTTON", "Close",
		WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
		0, 0, 10, 10, g_info, (HMENU)(INT_PTR)ID_INFO_CLOSE, GetModuleHandle(NULL), NULL);
	SendMessage(g_info_close, WM_SETFONT, (WPARAM)g_font, TRUE);
	ShowWindow(g_info_close, SW_HIDE);
	{
		RECT cr;
		GetClientRect(g_info, &cr);
		layout_info(g_info, cr.right, cr.bottom);
	}
	EnableWindow(parent, FALSE);
	g_info_running = 1;
	ShowWindow(g_info, SW_SHOW);
	UpdateWindow(g_info);
	SetForegroundWindow(g_info);
	return 1;
}

static const char k_help_body[] =
	"winfi is the Windows GUI of FallbackImager. It writes and checks\r\n"
	"EnCase 6 EWF/E01 images with mkewf_win.exe and chckewf_win.exe\r\n"
	"from the same folder. It does not use libewf. Last settings are\r\n"
	"stored in config.toml next to winfi.exe.\r\n"
	"\r\n"
	"Disks and volumes\r\n"
	"Refresh the list, then click a disk, volume or partition to fill\r\n"
	"Source, bytes per sector and media type. mkewf stores physical\r\n"
	"for disks, volumes and partitions, logical only for files.\r\n"
	"File... always opens a file picker for Source.\r\n"
	"\r\n"
	"Target\r\n"
	"Output path without extension (.E01 is added). Browse target\r\n"
	"picks a name. Browse parent picks a folder, uses the folder name\r\n"
	"as the case number, asks for evidence and description, and builds\r\n"
	"the path from [definitions] target_path in config.toml:\r\n"
	"  %C = case    %E = evidence    %D = description\r\n"
	"Slashes in target_path create extra directories under the parent.\r\n"
	"[definitions] is not changed by the application.\r\n"
	"\r\n"
	"Required for acquisition: case number, examiner, description.\r\n"
	"Evidence and notes are optional.\r\n"
	"\r\n"
	"Options\r\n"
	"Compression (-c): libdeflate 0-12. 0 none, 1 fastest, 2-5 fast,\r\n"
	"6 default, 7-9 high, 10-12 ultra/slowest. Incompressible chunks\r\n"
	"stay raw.\r\n"
	"Jobs (-j): worker threads. auto (0) uses max(3, CPUs/2).\r\n"
	"Sectors/chunk (-b), bytes/sector (-P), segment size (-S).\r\n"
	"A leading slash such as /40 splits the image into that many\r\n"
	"segments. Retries (-r) on read errors. Media (-m) is stored in\r\n"
	"the EWF header. mkewf stores physical for disks, volumes and\r\n"
	"partitions, logical only for files.\r\n"
	"\r\n"
	"Make EWF\r\n"
	"Writes an EnCase 6 E01 image. MD5 is stored in the image.\r\n"
	"SHA-256 is written to <target>.txt and, on success, .json.\r\n"
	"For a disk, partition or volume, those files also record\r\n"
	"model, serial, labels, filesystem and UUIDs when Windows\r\n"
	"reports them.\r\n"
	"Every mkewf run writes itself, mkewf_win.c and LICENSE into\r\n"
	"<target>.progs.zip next to the E?? files. That zip stays if\r\n"
	"the job fails.\r\n"
	"\r\n"
	"Make and check EWF\r\n"
	"Writes the image, then checks it with chckewf.\r\n"
	"chckewf appends the verify log to <target>.txt and\r\n"
	"<target>.json, or creates those files if missing.\r\n"
	"\r\n"
	"Check EWF\r\n"
	"Checks an existing image. Uses Target if set, otherwise asks\r\n"
	"for an .E01 file. chckewf appends the verify log to\r\n"
	"<target>.txt and <target>.json, or creates those files.\r\n"
	"Every chckewf run writes itself, chckewf_win.c and LICENSE\r\n"
	"into <target>.progs.zip. chckewf checks\r\n"
	"structure and compression, recomputes MD5 and SHA-256, and\r\n"
	"compares MD5 to the stored value. SHA-256 is printed only\r\n"
	"(not stored in EnCase 6).\r\n"
	"\r\n"
	"While a job runs, a progress window shows the tool output.\r\n"
	"Stop or closing that window asks for confirmation, then aborts.\r\n"
	"Enter does not abort a running acquire or verify.\r\n"
	".txt / .json reports from an aborted acquire are not kept.\r\n"
	"After a successful acquire, an aborted verify leaves the\r\n"
	"acquire log. <target>.progs.zip in the target directory stays.\r\n"
	"\r\n"
	"Quit and the window X close winfi.\r\n"
	"\r\n"
	"Disclaimer\r\n"
	"Stable release. Provided AS IS, without warranty of any kind.\r\n"
	"Use at your own risk. No liability for data loss, evidence\r\n"
	"issues, or other damages, except where United States or\r\n"
	"European Union law does not allow that limit. You are\r\n"
	"responsible for lawful use, validation, and chain of custody.\r\n"
	"Software write-blocking is not a hardware write-blocker.\r\n"
	"See DISCLAIMER and LICENSE.\r\n"
	"\r\n"
	"See README.md, DISCLAIMER and LICENSE in the FallbackImager\r\n"
	"tree or next to winfi.exe.\r\n";

static void destroy_help(void) {
	HWND h = g_help;
	g_help_text = NULL;
	g_help_quit = NULL;
	g_help = NULL;
	if (h && IsWindow(h))
		DestroyWindow(h);
}

static void layout_help(HWND hwnd, int cx, int cy) {
	int m = 8, btnw = 72, btnh = 26, y;
	HDC dc;
	HFONT old;
	(void)hwnd;
	if (cx < 80) cx = 80;
	if (cy < 80) cy = 80;
	dc = GetDC(hwnd);
	old = SelectObject(dc, g_font ? g_font : GetStockObject(DEFAULT_GUI_FONT));
	btnw = text_px(dc, "Quit") + 24;
	if (btnw < 56) btnw = 56;
	SelectObject(dc, old);
	ReleaseDC(hwnd, dc);
	y = cy - m - btnh;
	if (g_help_text)
		MoveWindow(g_help_text, m, m, cx - 2 * m, y - m - 4, TRUE);
	if (g_help_quit)
		MoveWindow(g_help_quit, cx - m - btnw, y, btnw, btnh, TRUE);
}

static LRESULT CALLBACK help_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
	switch (msg) {
	case WM_SIZE:
		layout_help(hwnd, LOWORD(lp), HIWORD(lp));
		return 0;
	case WM_GETMINMAXINFO: {
		MINMAXINFO *mm = (MINMAXINFO *)lp;
		mm->ptMinTrackSize.x = 420;
		mm->ptMinTrackSize.y = 320;
		return 0;
	}
	case WM_COMMAND:
		if (HIWORD(wp) == BN_CLICKED && LOWORD(wp) == ID_HELP_QUIT)
			destroy_help();
		return 0;
	case WM_CLOSE:
		destroy_help();
		return 0;
	case WM_DESTROY:
		if (g_help == hwnd) {
			g_help_text = NULL;
			g_help_quit = NULL;
			g_help = NULL;
		}
		return 0;
	}
	return DefWindowProcA(hwnd, msg, wp, lp);
}

static void open_help(HWND parent) {
	WNDCLASSEXA wc;
	RECT r;
	int w = 560, h = 520, x, y;
	char text[4096];
	static int registered;

	if (g_help && IsWindow(g_help)) {
		SetForegroundWindow(g_help);
		return;
	}
	if (!registered) {
		memset(&wc, 0, sizeof(wc));
		wc.cbSize = sizeof(wc);
		wc.style = CS_HREDRAW | CS_VREDRAW;
		wc.lpfnWndProc = help_proc;
		wc.hInstance = GetModuleHandle(NULL);
		wc.hCursor = LoadCursor(NULL, IDC_ARROW);
		wc.hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1);
		wc.lpszClassName = "WinFIHelp";
		wc.hIcon = LoadIconA(GetModuleHandle(NULL), MAKEINTRESOURCEA(IDI_APPICON));
		if (!RegisterClassExA(&wc) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS)
			return;
		registered = 1;
	}
	GetWindowRect(parent, &r);
	x = r.left + ((r.right - r.left) - w) / 2;
	y = r.top + ((r.bottom - r.top) - h) / 3;
	if (x < 0) x = 40;
	if (y < 0) y = 40;
	g_help = CreateWindowExA(0, "WinFIHelp", "Help",
		WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_THICKFRAME | WS_VISIBLE,
		x, y, w, h, parent, NULL, GetModuleHandle(NULL), NULL);
	if (!g_help)
		return;
	g_help_text = CreateWindowExA(WS_EX_CLIENTEDGE, "EDIT", "",
		WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL | ES_MULTILINE |
		ES_AUTOVSCROLL | ES_READONLY,
		0, 0, 10, 10, g_help, (HMENU)(INT_PTR)ID_HELP_TEXT, GetModuleHandle(NULL), NULL);
	SendMessage(g_help_text, WM_SETFONT, (WPARAM)g_font, TRUE);
	snprintf(text, sizeof(text), "FallbackImager for Windows  %s\r\n\r\n%s",
		VERSION, k_help_body);
	SetWindowTextA(g_help_text, text);
	g_help_quit = CreateWindowExA(0, "BUTTON", "Quit",
		WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON,
		0, 0, 10, 10, g_help, (HMENU)(INT_PTR)ID_HELP_QUIT, GetModuleHandle(NULL), NULL);
	SendMessage(g_help_quit, WM_SETFONT, (WPARAM)g_font, TRUE);
	{
		RECT cr;
		GetClientRect(g_help, &cr);
		layout_help(g_help, cr.right, cr.bottom);
	}
	ShowWindow(g_help, SW_SHOW);
	UpdateWindow(g_help);
	SetForegroundWindow(g_help);
}

/* Run mkewf.exe or chckewf.exe hidden; stream stdout into the progress window. */
static int run_tool(HWND hwnd, const char *exe, char *cmd) {
	SECURITY_ATTRIBUTES sa;
	HANDLE rd = NULL, wr = NULL;
	STARTUPINFOA si;
	PROCESS_INFORMATION pi;
	char buf[4096], line[PATH_MAX + 64];
	DWORD n, code = 1;
	size_t ln = 0;

	if (InterlockedCompareExchange(&g_abort, 0, 0))
		return 130;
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
	set_child_proc(pi.hProcess);
	if (InterlockedCompareExchange(&g_abort, 0, 0)) {
		TerminateProcess(pi.hProcess, 130);
	}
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
	set_child_proc(NULL);
	CloseHandle(pi.hThread);
	CloseHandle(pi.hProcess);
	CloseHandle(rd);
	if (InterlockedCompareExchange(&g_abort, 0, 0))
		return 130;
	return (int)code;
}

static DWORD WINAPI worker_main(void *arg) {
	job_t *j = arg;
	int rc = 0;
	if (!j->verify_only) {
		post_log(j->hwnd, j->cmd_mk);
		rc = run_tool(j->hwnd, j->mkewf, j->cmd_mk);
		if (InterlockedCompareExchange(&g_abort, 0, 0)) {
			free(j);
			return 0;
		}
		if (rc == 0 && j->verify_after)
			snapshot_sidecars(g_target_base);
		PostMessageA(j->hwnd, WM_APP_DONE, (WPARAM)rc, 0);
		if (rc != 0 || !j->verify_after) {
			free(j);
			return 0;
		}
	}
	if (InterlockedCompareExchange(&g_abort, 0, 0)) {
		free(j);
		return 0;
	}
	post_log(j->hwnd, j->cmd_ck);
	rc = run_tool(j->hwnd, j->chckewf, j->cmd_ck);
	if (InterlockedCompareExchange(&g_abort, 0, 0)) {
		free(j);
		return 0;
	}
	PostMessageA(j->hwnd, WM_APP_DONE, (WPARAM)rc, 1);
	free(j);
	return 0;
}

static int is_device_path(const char *p) {
	/* \\.\PhysicalDriveN, \\.\X:, \\?\Volume{...} — not a file dialog path */
	if (!p || !*p) return 0;
	if (p[0] == '\\' && p[1] == '\\' && (p[2] == '.' || p[2] == '?') && p[3] == '\\')
		return 1;
	return 0;
}

static int browse_file(HWND hwnd, int save, char *dst, size_t n, const char *filter) {
	OPENFILENAMEA of;
	char buf[PATH_MAX];
	char initdir[PATH_MAX];
	DWORD attr;

	memset(buf, 0, sizeof(buf));
	initdir[0] = '\0';
	if (dst && dst[0] && !is_device_path(dst)) {
		attr = GetFileAttributesA(dst);
		if (attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY))
			snprintf(initdir, sizeof(initdir), "%s", dst);
		else if (save || (attr != INVALID_FILE_ATTRIBUTES && !(attr & FILE_ATTRIBUTE_DIRECTORY)))
			snprintf(buf, sizeof(buf), "%s", dst);
	}
	memset(&of, 0, sizeof(of));
	of.lStructSize = sizeof(of);
	of.hwndOwner = hwnd;
	of.lpstrFile = buf;
	of.nMaxFile = sizeof(buf);
	of.lpstrFilter = filter;
	of.nFilterIndex = 1;
	of.lpstrInitialDir = initdir[0] ? initdir : NULL;
	of.Flags = OFN_EXPLORER | OFN_HIDEREADONLY | OFN_NOCHANGEDIR | OFN_PATHMUSTEXIST |
		(save ? OFN_OVERWRITEPROMPT : OFN_FILEMUSTEXIST);
	if (save) {
		if (!GetSaveFileNameA(&of)) return 0;
	} else {
		if (!GetOpenFileNameA(&of)) return 0;
	}
	snprintf(dst, n, "%s", buf);
	return 1;
}

static void strip_ewf_ext(char *p) {
	size_t n = strlen(p);
	if (n >= 4 && p[n - 4] == '.' &&
	    (p[n - 3] == 'E' || p[n - 3] == 'e') &&
	    isalnum((unsigned char)p[n - 2]) && isalnum((unsigned char)p[n - 1]))
		p[n - 4] = '\0';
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
	bi.lpszTitle = "Browse parent";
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

/* Keep / and \ as directories. Sanitize each path component. */
static void sanitize_rel_path(char *s) {
	char *start, *p;
	for (p = s; *p; p++) {
		if (*p == '/')
			*p = '\\';
	}
	start = s;
	for (p = s; ; p++) {
		if (*p == '\\' || *p == '\0') {
			char save = *p;
			*p = '\0';
			sanitize_filename(start);
			if (save == '\\') {
				size_t n = strlen(start);
				start[n] = '\\';
				memmove(start + n + 1, p + 1, strlen(p + 1) + 1);
				p = start + n;
				start = p + 1;
			} else
				break;
		}
	}
	p = s;
	while (*p == '\\') p++;
	if (p != s) memmove(s, p, strlen(p) + 1);
	p = s + strlen(s);
	while (p > s && p[-1] == '\\')
		*--p = '\0';
}

static int ensure_parent_dirs(const char *file_path) {
	char dir[PATH_MAX];
	char *slash;
	int rc;

	if (!file_path || !file_path[0])
		return 0;
	snprintf(dir, sizeof(dir), "%s", file_path);
	for (slash = dir; *slash; slash++) {
		if (*slash == '/')
			*slash = '\\';
	}
	slash = strrchr(dir, '\\');
	if (!slash || slash == dir)
		return 1;
	*slash = '\0';
	if (!dir[0] || (dir[1] == ':' && dir[2] == '\0'))
		return 1;
	rc = SHCreateDirectoryExA(NULL, dir, NULL);
	return rc == ERROR_SUCCESS || rc == ERROR_ALREADY_EXISTS ||
		rc == ERROR_FILE_EXISTS;
}

static void format_image_name(char *dst, size_t n,
	const char *cas, const char *ev, const char *desc)
{
	char cbuf[256], ebuf[256], dbuf[512];
	const char *fmt = g_target_path[0] ? g_target_path : "%E_%D";
	size_t i = 0;

	snprintf(cbuf, sizeof(cbuf), "%s", cas ? cas : "");
	snprintf(ebuf, sizeof(ebuf), "%s", ev ? ev : "");
	snprintf(dbuf, sizeof(dbuf), "%s", desc ? desc : "");
	sanitize_filename(cbuf);
	sanitize_filename(ebuf);
	sanitize_filename(dbuf);

	while (*fmt && i + 1 < n) {
		if (fmt[0] == '%' && fmt[1]) {
			const char *rep = NULL;
			char c = fmt[1];
			if (c == '%') {
				dst[i++] = '%';
				fmt += 2;
				continue;
			}
			if (c == 'C') rep = cbuf;
			else if (c == 'E') rep = ebuf;
			else if (c == 'D' || c == 'd') rep = dbuf;
			else {
				dst[i++] = *fmt++;
				continue;
			}
			while (*rep && i + 1 < n)
				dst[i++] = *rep++;
			fmt += 2;
		} else {
			dst[i++] = *fmt++;
		}
	}
	dst[i] = '\0';
	sanitize_rel_path(dst);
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
		if (!ensure_parent_dirs(tgt)) {
			MessageBoxA(hwnd, "Cannot create the target directories.",
				"winfi", MB_OK | MB_ICONWARNING);
			return;
		}
		SetDlgItemTextA(hwnd, ID_TARGET, tgt);
	}
}

/* Build the mkewf / chckewf command lines from the form fields. */
static void build_cmds(HWND hwnd, job_t *j, int write_report) {
	char source[PATH_MAX], target[PATH_MAX], tmp[PATH_MAX], qexe[PATH_MAX + 8];
	char cas[256], ev[256], exam[256], desc[512], notes[512];
	char jobs[32], bps[32], seg[64], retries[32];
	int comp, spc, media;
	const char *spc_s[] = { "16","32","64","128","256","512","1024","2048","4096","8192","16384","32768" };
	const char *media_s[] = { "fixed", "removable", "optical", "memory" };

	memset(j, 0, sizeof(*j));
	j->hwnd = hwnd;
	j->write_report = write_report;
	exe_dir(tmp, sizeof(tmp));
	tool_path(j->mkewf, sizeof(j->mkewf), tmp, "mkewf_win.exe", "mkewf.exe");
	tool_path(j->chckewf, sizeof(j->chckewf), tmp, "chckewf_win.exe", "chckewf.exe");
	get_text(hwnd, ID_SOURCE, source, sizeof(source)); trim(source);
	get_text(hwnd, ID_TARGET, target, sizeof(target)); trim(target);
	get_text(hwnd, ID_CASE, cas, sizeof(cas)); trim(cas);
	get_text(hwnd, ID_EVIDENCE, ev, sizeof(ev)); trim(ev);
	get_text(hwnd, ID_EXAMINER, exam, sizeof(exam)); trim(exam);
	get_text(hwnd, ID_DESC, desc, sizeof(desc)); trim(desc);
	get_text(hwnd, ID_NOTES, notes, sizeof(notes)); trim(notes);
	jobs_arg(hwnd, jobs, sizeof(jobs));
	get_text(hwnd, ID_BPS, bps, sizeof(bps)); trim(bps);
	get_text(hwnd, ID_SEG, seg, sizeof(seg)); trim(seg);
	get_text(hwnd, ID_RETRIES, retries, sizeof(retries)); trim(retries);
	comp = (int)SendDlgItemMessage(hwnd, ID_COMP, CB_GETCURSEL, 0, 0);
	if (comp < 0) comp = 0;
	spc = (int)SendDlgItemMessage(hwnd, ID_SPC, CB_GETCURSEL, 0, 0);
	if (spc < 0) spc = 2;
	media = (int)SendDlgItemMessage(hwnd, ID_MEDIA, CB_GETCURSEL, 0, 0);
	if (media < 0) media = 0;

	quote(qexe, sizeof(qexe), j->mkewf);
	snprintf(j->cmd_mk, sizeof(j->cmd_mk), "%s -c %d -b %s -m %s",
		qexe, comp, spc_s[spc], media_s[media]);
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
	/* -w is accepted; chckewf always appends <target>.txt/.json. */
	snprintf(j->cmd_ck + strlen(j->cmd_ck), sizeof(j->cmd_ck) - strlen(j->cmd_ck), " -w");
	append_opt(j->cmd_ck, sizeof(j->cmd_ck), "", target);
	(void)write_report;
}

static int start_job(HWND hwnd, int verify_only, int verify_after, int write_report) {
	job_t *j;
	char source[PATH_MAX], target[PATH_MAX];
	char cas[256], exam[256], desc[512];
	if (g_busy) return 0;
	get_text(hwnd, ID_SOURCE, source, sizeof(source)); trim(source);
	get_text(hwnd, ID_TARGET, target, sizeof(target)); trim(target);
	get_text(hwnd, ID_CASE, cas, sizeof(cas)); trim(cas);
	get_text(hwnd, ID_EXAMINER, exam, sizeof(exam)); trim(exam);
	get_text(hwnd, ID_DESC, desc, sizeof(desc)); trim(desc);
	if (!verify_only && !source[0]) {
		SetFocus(GetDlgItem(hwnd, ID_SOURCE));
		MessageBoxA(hwnd, "Select a disk or source file.", "winfi", MB_OK | MB_ICONWARNING);
		return 0;
	}
	if (!target[0]) {
		SetFocus(GetDlgItem(hwnd, ID_TARGET));
		MessageBoxA(hwnd, "Set a target path (without extension).", "winfi", MB_OK | MB_ICONWARNING);
		return 0;
	}
	if (!verify_only && (!cas[0] || !exam[0] || !desc[0])) {
		int focus = !cas[0] ? ID_CASE : (!exam[0] ? ID_EXAMINER : ID_DESC);
		SetFocus(GetDlgItem(hwnd, focus));
		MessageBoxA(hwnd,
			"Case number, description and examiner name are required.",
			"winfi", MB_OK | MB_ICONWARNING);
		return 0;
	}
	if (!ensure_parent_dirs(target)) {
		MessageBoxA(hwnd, "Cannot create the target directories.",
			"winfi", MB_OK | MB_ICONWARNING);
		return 0;
	}
	j = calloc(1, sizeof(*j));
	if (!j) return 0;
	build_cmds(hwnd, j, write_report);
	j->verify_only = verify_only;
	j->verify_after = verify_after;
	g_verify_after = verify_after;
	if (!verify_only && !file_exists(j->mkewf)) {
		MessageBoxA(hwnd, "mkewf_win.exe not found next to winfi.exe.", "winfi", MB_OK | MB_ICONERROR);
		free(j);
		return 0;
	}
	if ((verify_only || verify_after) && !file_exists(j->chckewf)) {
		MessageBoxA(hwnd, "chckewf_win.exe not found next to winfi.exe.", "winfi", MB_OK | MB_ICONERROR);
		free(j);
		return 0;
	}
	save_config(hwnd);
	snprintf(g_target_base, sizeof(g_target_base), "%s", target);
	free_sidecar_snap();
	GetSystemTimeAsFileTime(&g_job_started);
	InterlockedExchange(&g_abort, 0);
	g_user_abort = 0;
	g_busy = 1;
	set_actions(hwnd, 0);
	set_status(ST_RUN, verify_only ? "Verifying..." : "Acquiring...");
	if (!open_info(hwnd, verify_only)) {
		g_busy = 0;
		set_actions(hwnd, 1);
		free(j);
		return 0;
	}
	g_worker = CreateThread(NULL, 0, worker_main, j, 0, NULL);
	if (!g_worker) {
		destroy_info();
		finish_main(hwnd);
		MessageBoxA(hwnd, "Cannot start worker thread.", "winfi", MB_OK | MB_ICONERROR);
		free(j);
		return 0;
	}
	CloseHandle(g_worker);
	g_worker = NULL;
	return 1;
}

static int start_verify(HWND hwnd) {
	char target[PATH_MAX];
	if (g_busy) return 0;
	get_text(hwnd, ID_TARGET, target, sizeof(target));
	trim(target);
	if (!target[0]) {
		if (!browse_file(hwnd, 0, target, sizeof(target),
			"EWF image (*.E01)\0*.E01;*.e01\0All files\0*.*\0\0"))
			return 0;
		trim(target);
		if (!target[0])
			return 0;
		strip_ewf_ext(target);
		SetDlgItemTextA(hwnd, ID_TARGET, target);
	}
	return start_job(hwnd, 1, 0, 1);
}

static void on_done(HWND hwnd, int code, int phase) {
	/* phase 0 = mkewf finished; 1 = chckewf finished (or only verify) */
	(void)hwnd;
	if (g_user_abort) {
		delete_abort_reports(g_target_base);
		return;
	}
	if (phase == 0) {
		if (code != 0) {
			if (code == 130 || code == 143)
				set_status(ST_ERR, "ERROR - acquisition cancelled");
			else
				set_status(ST_ERR, "ERROR - mkewf_win.exe failed (exit %d)", code);
			info_set_finished();
			return;
		}
		if (g_verify_after) {
			clear_live_progress();
			g_info_verify = 1;
			if (g_info)
				SetWindowTextA(g_info, "Verification");
			set_status(ST_RUN, "Verifying...");
			return;
		}
		set_status(ST_OK, "SUCCESS - acquisition finished (verify skipped)");
		info_set_finished();
		return;
	}
	if (code == 0)
		set_status(ST_OK, "SUCCESS - chckewf confirmed identical MD5");
	else if (code == 2)
		set_status(ST_ERR, "ERROR - MD5 hash mismatch");
	else if (code == 130 || code == 143)
		set_status(ST_ERR, "ERROR - verification cancelled");
	else
		set_status(ST_ERR, "ERROR - chckewf_win.exe failed (exit %d)", code);
	info_set_finished();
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
	if (*gap < 3) *gap = 3;
	*row = ch + 6;
	if (*row < 20) *row = 20;
	*lab = cw * 16;
	if (*lab < 108) *lab = 108;
	*btn = cw * 14;
	if (*btn < 96) *btn = 96;
}

static int param_block_h(int row, int gap, int acth, int m) {
	int y = 0;
	y += (row + gap) * 7;
	y += gap;
	y += (row + gap) * 4;
	y += gap;
	y += acth + gap;
	y += row + m;
	return y;
}

/* Disks take leftover height; options keep a fixed block at the bottom. */
static void layout(HWND hwnd, int cx, int cy) {
	static const int left_labs[] = { -20, -21, -22, -23, -24, -25, -26, -27, -29, -31, -33 };
	static const int right_labs[] = { -28, -30, -32 };
	static const int side_btns[] = { ID_REFRESH, ID_BROWSESRC, ID_BROWSETGT, ID_BROWSEPARENT };
	static const int hq_btns[] = { ID_HELP, ID_QUIT };
	int m, row, gap, lab, labr, btn, y, x, xopt2, w, optw, wide, acth, bw, hqw, listh, ph;
	HDC dc;
	HFONT old;

	ui_metrics(hwnd, &row, &lab, &btn, &gap, &m);
	dc = GetDC(hwnd);
	old = SelectObject(dc, g_font ? g_font : GetStockObject(DEFAULT_GUI_FONT));
	lab = max_ctl_text(dc, hwnd, left_labs, (int)(sizeof(left_labs) / sizeof(left_labs[0])), 8, lab);
	labr = max_ctl_text(dc, hwnd, right_labs, (int)(sizeof(right_labs) / sizeof(right_labs[0])), 8, 64);
	btn = max_ctl_text(dc, hwnd, side_btns, (int)(sizeof(side_btns) / sizeof(side_btns[0])), 20, btn);
	hqw = max_ctl_text(dc, hwnd, hq_btns, (int)(sizeof(hq_btns) / sizeof(hq_btns[0])), 24, 56);
	SelectObject(dc, old);
	ReleaseDC(hwnd, dc);

	acth = row + 4;
	ph = param_block_h(row, gap, acth, m);
	x = m;
	w = cx - 2 * m;
	if (w < 200) w = 200;
	y = m;
	optw = g_min_w / 4;
	if (optw < 72) optw = 72;
	xopt2 = x + w - labr - gap - optw;
	if (xopt2 < x + lab + gap + optw + gap)
		xopt2 = x + lab + gap + optw + gap;

	g_hdwp = BeginDeferWindowPos(50);
	place_hwnd(GetDlgItem(hwnd, -10), x, y, lab + 80, row - 4);
	place(hwnd, ID_REFRESH, x + w - btn, y, btn, row - 2);
	y += row - 2;
	listh = cy - y - ph - m;
	if (listh < 72) listh = 72;
	place(hwnd, ID_DISKLIST, x, y, w, listh);
	y += listh + m;

	wide = w - lab - gap;
	if (wide < 64) wide = 64;

	place_hwnd(GetDlgItem(hwnd, -20), x, y, lab, row);
	place(hwnd, ID_SOURCE, x + lab + gap, y, w - lab - btn - gap * 2, row);
	place(hwnd, ID_BROWSESRC, x + w - btn, y, btn, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -21), x, y, lab, row);
	place(hwnd, ID_TARGET, x + lab + gap, y, w - lab - btn - gap * 2, row);
	place(hwnd, ID_BROWSETGT, x + w - btn, y, btn, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -22), x, y, lab, row);
	place(hwnd, ID_CASE, x + lab + gap, y, w - lab - btn - gap * 2, row);
	place(hwnd, ID_BROWSEPARENT, x + w - btn, y, btn, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -23), x, y, lab, row);
	place(hwnd, ID_EVIDENCE, x + lab + gap, y, wide, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -24), x, y, lab, row);
	place(hwnd, ID_EXAMINER, x + lab + gap, y, wide, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -25), x, y, lab, row);
	place(hwnd, ID_DESC, x + lab + gap, y, wide, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -26), x, y, lab, row);
	place(hwnd, ID_NOTES, x + lab + gap, y, wide, row);
	y += row + gap * 2;

	place_hwnd(GetDlgItem(hwnd, -27), x, y, lab, row);
	place(hwnd, ID_COMP, x + lab + gap, y, optw, row);
	place_hwnd(GetDlgItem(hwnd, -28), xopt2, y, labr, row);
	place(hwnd, ID_JOBS, xopt2 + labr + gap, y, optw, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -29), x, y, lab, row);
	place(hwnd, ID_SPC, x + lab + gap, y, optw, row);
	place_hwnd(GetDlgItem(hwnd, -30), xopt2, y, labr, row);
	place(hwnd, ID_BPS, xopt2 + labr + gap, y, optw, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -31), x, y, lab, row);
	place(hwnd, ID_SEG, x + lab + gap, y, optw, row);
	place_hwnd(GetDlgItem(hwnd, -32), xopt2, y, labr, row);
	place(hwnd, ID_RETRIES, xopt2 + labr + gap, y, optw, row);
	y += row + gap;
	place_hwnd(GetDlgItem(hwnd, -33), x, y, lab, row);
	place(hwnd, ID_MEDIA, x + lab + gap, y, optw, row);
	y += row + gap * 2;

	bw = (w - gap * 2) / 3;
	if (bw < 80) bw = 80;
	place(hwnd, ID_START, x, y, bw, acth);
	place(hwnd, ID_VERIFY, x + bw + gap, y, bw, acth);
	place(hwnd, ID_VERIFYONLY, x + bw * 2 + gap * 2, y, w - bw * 2 - gap * 2, acth);
	y += acth + gap;
	place(hwnd, ID_HELP, x + w - hqw * 2 - gap, y, hqw, row);
	place(hwnd, ID_QUIT, x + w - hqw, y, hqw, row);
	if (g_hdwp) {
		EndDeferWindowPos(g_hdwp);
		g_hdwp = NULL;
	}
	size_disk_columns(g_disk, w);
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
	add_col(lv, 0, "Device", k_disk_col_w[0]);
	add_col(lv, 1, "Letters", k_disk_col_w[1]);
	add_col(lv, 2, "Size", k_disk_col_w[2]);
	add_col(lv, 3, "Type", k_disk_col_w[3]);
	add_col(lv, 4, "FS", k_disk_col_w[4]);
	add_col(lv, 5, "Label / model", k_disk_col_w[5]);
	add_col(lv, 6, "Bus", k_disk_col_w[6]);

	mkctl(hwnd, "STATIC", "Source", SS_LEFT | SS_CENTERIMAGE, -20);
	mkedit(hwnd, ID_SOURCE, "");
	mkctl(hwnd, "BUTTON", "File...", WS_TABSTOP | BS_PUSHBUTTON, ID_BROWSESRC);
	mkctl(hwnd, "STATIC", "Target", SS_LEFT | SS_CENTERIMAGE, -21);
	mkedit(hwnd, ID_TARGET, "");
	mkctl(hwnd, "BUTTON", "Browse target", WS_TABSTOP | BS_PUSHBUTTON, ID_BROWSETGT);
	mkctl(hwnd, "STATIC", "Case * (-C)", SS_LEFT | SS_CENTERIMAGE, -22);
	mkctl(hwnd, "BUTTON", "Browse parent", WS_TABSTOP | BS_PUSHBUTTON, ID_BROWSEPARENT);
	mkedit(hwnd, ID_CASE, "");
	mkctl(hwnd, "STATIC", "Evidence (-E)", SS_LEFT | SS_CENTERIMAGE, -23);
	mkedit(hwnd, ID_EVIDENCE, "");
	mkctl(hwnd, "STATIC", "Examiner * (-e)", SS_LEFT | SS_CENTERIMAGE, -24);
	mkedit(hwnd, ID_EXAMINER, "");
	mkctl(hwnd, "STATIC", "Description * (-D)", SS_LEFT | SS_CENTERIMAGE, -25);
	mkedit(hwnd, ID_DESC, "");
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
	mkedit(hwnd, ID_JOBS, "auto");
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

	mkctl(hwnd, "BUTTON", "Make EWF", WS_TABSTOP | BS_PUSHBUTTON, ID_START);
	mkctl(hwnd, "BUTTON", "Make and check EWF", WS_TABSTOP | BS_DEFPUSHBUTTON, ID_VERIFY);
	mkctl(hwnd, "BUTTON", "Check EWF", WS_TABSTOP | BS_PUSHBUTTON, ID_VERIFYONLY);
	mkctl(hwnd, "BUTTON", "Help", WS_TABSTOP | BS_PUSHBUTTON, ID_HELP);
	mkctl(hwnd, "BUTTON", "Quit", WS_TABSTOP | BS_PUSHBUTTON, ID_QUIT);

	refresh_disks(hwnd);
	load_config(hwnd);
}

static LRESULT CALLBACK wndproc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {	/* main window */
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
				p[0] = '\0';
				if (browse_file(hwnd, 0, p, sizeof(p), "All files\0*.*\0\0")) {
					SetDlgItemTextA(hwnd, ID_SOURCE, p);
				}
			} else if (id == ID_BROWSETGT) {
				char p[PATH_MAX];
				get_text(hwnd, ID_TARGET, p, sizeof(p));
				if (browse_file(hwnd, 1, p, sizeof(p), "EWF target (no extension)\0*.*\0\0")) {
					strip_ewf_ext(p);
					SetDlgItemTextA(hwnd, ID_TARGET, p);
				}
			} else if (id == ID_BROWSEPARENT)
				apply_target_parent(hwnd);
			else if (id == ID_START)
				start_job(hwnd, 0, 0, 0);
			else if (id == ID_VERIFY)
				start_job(hwnd, 0, 1, 1);
			else if (id == ID_VERIFYONLY)
				start_verify(hwnd);
			else if (id == ID_HELP)
				open_help(hwnd);
			else if (id == ID_QUIT)
				SendMessage(hwnd, WM_CLOSE, 0, 0);
		} else if (LOWORD(wp) == ID_JOBS && HIWORD(wp) == EN_KILLFOCUS)
			normalize_jobs_field(hwnd);
		return 0;
	case WM_NOTIFY:
		if (((NMHDR *)lp)->idFrom == ID_DISKLIST && ((NMHDR *)lp)->code == LVN_ITEMCHANGED) {
			NMLISTVIEW *nv = (NMLISTVIEW *)lp;
			if ((nv->uNewState & LVIS_SELECTED) && nv->iItem >= 0 && nv->iItem < g_ndisks) {
				disk_t *d = &g_disks[nv->iItem];
				SetDlgItemTextA(hwnd, ID_SOURCE, d->path);
				if (d->sector)
					SetDlgItemInt(hwnd, ID_BPS, d->sector, FALSE);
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
			if (g_info_status) InvalidateRect(g_info_status, NULL, TRUE);
		}
		return 0;
	case WM_CTLCOLORSTATIC:
		break;
	case WM_CLOSE:
		if (g_busy || g_info) {
			if (!abort_run(hwnd))
				return 0;
		}
		DestroyWindow(hwnd);
		return 0;
	case WM_DESTROY:
		if (g_info_running) {
			g_user_abort = 1;
			InterlockedExchange(&g_abort, 1);
			kill_child();
			delete_abort_reports(g_target_base);
		}
		destroy_info();
		destroy_help();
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

int WINAPI WinMain(HINSTANCE inst, HINSTANCE prev, LPSTR cmd, int show) {	/* GUI entry */
	WNDCLASSEXA wc;
	HWND hwnd;
	MSG msg;
	char title[80];
	(void)prev;
	(void)cmd;
	CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
	InitializeCriticalSection(&g_proclock);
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
		DeleteCriticalSection(&g_proclock);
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
		DeleteCriticalSection(&g_proclock);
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
		if ((g_info && IsDialogMessage(g_info, &msg)) ||
			(g_help && IsDialogMessage(g_help, &msg)) ||
			IsDialogMessage(hwnd, &msg))
			continue;
		TranslateMessage(&msg);
		DispatchMessage(&msg);
	}
	DeleteCriticalSection(&g_proclock);
	CoUninitialize();
	return (int)msg.wParam;
}
