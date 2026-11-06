# FallbackImager

Forensic acquire and verify for EnCase 6 EWF/E01. A fallback when commercial
tools are missing, broken, or not allowed.

Version 1.0.0. Linux TUI/CLI and Windows GUI. Does not use libewf. Chunks
use libdeflate zlib only. MD5 is stored in the image. SHA-256 is always
computed and written next to the image (EnCase 6 has no SHA-256 field).

Work in progress. Use at your own risk.

## Tools

| Tool | Platform | Role |
| --- | --- | --- |
| `mkewf` / `mkewf.exe` | Linux / Windows | Acquire a file or device as EnCase 6 E01 |
| `chckewf` / `chckewf.exe` | Linux / Windows | Verify an E01 (structure, zlib, MD5) |
| `blckd` | Linux | Background software write-blocker for newly attached disks |
| `blockdevsro` | Linux | One-shot: set unmounted block devices read-only |
| Linux TUI/CLI (`./fallbackimager.sh`) | Linux | Disks, options, acquire / verify, or `-m`/`-k` without the TUI |
| `winfi.exe` | Windows 10/11 | Same job from a portable GUI folder |

`blckd` and `blockdevsro` are not hardware write-blockers. Do not mount
evidence disks.

## Forensic proof next to the image

Every `mkewf` or `chckewf` run writes the running tool, its C source and
`LICENSE` into `<target>.progs.zip` next to the E?? files. Names inside
the zip are the originals (`mkewf` / `mkewf.c` / `LICENSE` on Linux,
`mkewf_win.exe` / `mkewf_win.c` / `LICENSE` on Windows; `chckewf` the
same way). Acquire then verify add to the same zip. Source is linked
into the binary, so this works wherever the tool is copied or launched.
`LICENSE` is taken from next to the tool, or from the copy built into
the binary.

The zip stays if the run fails or is cancelled. `.txt` / `.json` /
`.chck` reports from an aborted job are not kept. `chckewf -w` writes
`<image>.chck.txt` and `<image>.chck.json` only.

## Linux

Needs Python 3.11+ (Debian stable: python3 / 3.13), `python3-curses`,
`gcc`, and `libdeflate`. No pip packages.

```
sudo apt install python3 python3-curses gcc libdeflate-dev
./make-c.sh
./fallbackimager.sh
```

`./fallbackimager.sh` runs `python3 fallbackimager/`. With no `-m`/`-k`
the TUI starts. On first launch the bundled
`fallbackimager/config.toml` is copied to
`~/.config/fallbackimager/config.toml`. `[definitions]` (including
`target_path` for an existing Target directory and `start_writeblocker`
for whether the TUI and `--mkewf` start with blckd on) is not rewritten.
`[settings]` is updated when a task starts and when the TUI closes.
Case number, evidence number, description, source and target paths are
not stored. Leaving the TUI always stops blckd.

Acquire (TUI Make EWF, or `-m` / `--mkewf`) needs case number, evidence
number, examiner and description. Notes are optional. If `-C` / Case is
omitted, the target directory name is used. If that name is empty,
mkewf is not started. Examiner defaults to the login name in uppercase.

Target (`-t`) is a directory, a file path without `.E01`, or a
destination block device. If omitted, the current directory is used.
If `-t` does not exist and `-C` is omitted, that path is created as the
case directory.

SOURCE is optional. If omitted, blckd starts, you plug in a source
drive, then type the kernel name (`sda`, `sda1`, ...) at the `/dev/:`
prompt. If SOURCE is given, it is a block device or a file.

```
./fallbackimager.sh
./fallbackimager.sh -h
./fallbackimager.sh -m -D "PC01 HD01" -E EV1 /dev/sda
./fallbackimager.sh -m -k -t /cases/26-001 -D "PC01 HD01" -E EV1
./fallbackimager.sh -k -t case/image
```

`-m` / `--mkewf` runs mkewf without the TUI. `-k` / `--chckewf` runs
chckewf without the TUI. Both together run mkewf first, then chckewf
`-w` (writes `<target>.chck.txt` and `<target>.chck.json`). Media type
is `--media_type` (short `-m` is make). Config is `--config` only
(`-c` is compression).

### Boot image (portable drive)

`python3 make-fbimage.py` builds a Debian stable USB image. Config is
`make-fbimage.config.toml` in the project directory, or
`~/.config/fallbackimager/make-fbimage.config.toml` if that file exists.
CLI flags are written back to that file. GPT layout is
always EFI, then the system partition. `--data` adds a third partition
that mkewf can use as the acquire target.

Needs root, `debootstrap`, `parted`, and the filesystems tools. Build
the C tools first (`./make-c.sh`). Image size is `-s`, then
`[defaults] image_size` in `make-fbimage.config.toml` (4GiB), then the
size of `-t`. Pass `--download` to fetch Debian
into `/var/cache/debootstrap` (or `-l`). Later runs reuse that cache.

```
sudo apt install debootstrap parted dosfstools e2fsprogs ntfs-3g
python3 make-fbimage.py -h
python3 make-fbimage.py --download -i fallbackimager.img -s 16GiB
python3 make-fbimage.py --download --data -o 8GiB -i fallbackimager.img -t /dev/sdX
```

On boot the media runs `blockdevsro` (mounted boot disk stays writable)
and then the acquire dialog. Every other disk is offered to mkewf. If a
data partition is on the boot media you can use it or attach another
drive. The image only gets `fallbackup.py`, its Python helpers, `mkewf`,
`chckewf`, and `blockdevsro` (not the TUI or `blckd`/`fwrite`).

Low-level CLI (see `./mkewf -h` and `./chckewf -h`):

```
./mkewf -t case/image /dev/sdX
./chckewf -w case/image
./blckd
```

Esc and Ctrl+C ask to quit the TUI. A second press confirms. During a
job they abort the tool, then leave. Mouse works when the terminal
supports it.

## Windows

Build on Linux with MinGW-w64:

```
./make-exe.sh
```

That writes a static portable folder `winfi/` and `winfi_v<VERSION>.zip`.
The zip name uses the `VERSION` string in `c/winfi.c` (not the Linux
`__version__.py`). The zip unpacks to a `winfi/` folder with a flat
layout: `winfi.exe`, `mkewf_win.exe`, `chckewf_win.exe`, `mkewf_win.c`,
`chckewf_win.c`, `README.md`, `LICENSE`. No MinGW DLLs. Run `winfi.exe`
as Administrator.

`winfi.exe` launches `mkewf_win.exe` and `chckewf_win.exe` from the same
folder. Source may be a file, `\\.\PhysicalDriveN`, `\\.\X:` or a volume.
Make EWF needs a source, a target path, case number, examiner and
description. Evidence and notes are optional. Browse parent uses the
folder name as the case number. Make and check EWF runs chckewf `-w`
after mkewf.

## Hashes and format

- EnCase 6 E01 only. Segment names `.E01` .. `.E99`, then `.EAA`, ...
- Default segment split is `/40` (image size divided by 40, rounded to
  1 GiB). `/1` writes one segment.
- Compression `-c` is libdeflate 0..12 (default 6). Level 0 stores raw.
- Jobs `-j` is the total thread count. `0` or `auto` is max(3, CPUs/2).
- MD5 of the acquired bytes is stored in the EWF hash and digest
  sections. SHA-256 of the same bytes is in `<target>.txt` and, on
  success, `<target>.json`.

## Help

```
./fallbackimager.sh -h
python3 make-fbimage.py -h
./mkewf -h
./chckewf -h
./blckd -h
./blockdevsro -h
./fwrite -h
```

On Windows: Help in `winfi.exe`, or `mkewf_win.exe -h` / `chckewf_win.exe -h`
from a console.

## License

MIT. See [LICENSE](LICENSE).

Author: Markus Thilo, markus.thilo@proton.me

https://codeberg.org/markusthilo/FallbackImager
