# FallbackImager

Acquire and verify EnCase 6 EWF/E01 images. A fallback when commercial
tools are missing, broken, or not allowed.

Version 1.1.1 (Stable). Linux TUI/CLI and Windows GUI. Does not use
libewf. Chunks use libdeflate zlib. MD5 is stored in the image. SHA-256
of the same bytes is written next to the image (EnCase 6 has no SHA-256
field).

Stable release. Provided AS IS, without warranty of any kind. Use at
your own risk. No liability for data loss, evidence issues, or other
damages, except where United States or European Union law does not
allow that limit. You are responsible for lawful use, validation, and
chain of custody. Software write-blocking is not a hardware
write-blocker. See [DISCLAIMER](DISCLAIMER) and [LICENSE](LICENSE).

After a Linux install, the man pages are the reference for each command
(`man fallbackimager`). This README is the same facts in one place,
plus Windows and build notes.

## Tools

| Tool | Platform | Role | Manual |
| --- | --- | --- | --- |
| `mkewf` / `mkewf_win.exe` | Linux / Windows | Acquire a file or device as EnCase 6 E01 | `mkewf(1)` |
| `chckewf` / `chckewf_win.exe` | Linux / Windows | Verify an E01 (structure, zlib, MD5) | `chckewf(1)` |
| `fallbackimager` | Linux | TUI/CLI frontend for mkewf, chckewf and blckd | `fallbackimager(1)` |
| `make-fbimage` | Linux | Debian stable boot image for a portable drive | `make-fbimage(1)` |
| `blckd` | Linux | Background software write-blocker for newly attached disks | `blckd(8)` |
| `blockdevsro` | Linux | One-shot: set unmounted block devices read-only | `blockdevsro(8)` |
| `winfi.exe` | Windows 10/11 | Same job from a portable GUI folder | Help in the GUI |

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

The zip stays if the run fails or is cancelled. `.txt` / `.json`
reports from an aborted acquire are not kept. After a successful
acquire, an aborted verify leaves the acquire log. Every `chckewf`
run appends the verify log to `<image>.txt` and `<image>.json`, or
creates those files if missing. `-w` is accepted for compatibility.

If the source is a disk, partition or volume, `mkewf` also writes
vendor, model, revision, serial, WWN, bus, labels, filesystem and
UUIDs to `<target>.txt` and `<target>.json` when the system reports
them. Linux and Windows use the same field names.

If `mkewf` has to run as root to read the source, the image and
sidecars are given to the user who started the job. `chckewf` always
runs as that user and can then append to those files.

## Linux

Needs Python 3.13 or newer (Debian stable 3.13; also 3.14),
`python3-curses`, and `gcc`. Runtime Python is the standard library
only: see [requirements.txt](requirements.txt) (`pip install -r` is a
no-op). `./make-bin.sh` builds mkewf, chckewf, blckd and blockdevsro
for this host (the machine where gcc and fallbackimager run). It
fetches libdeflate 1.22 once and links it statically into mkewf and
chckewf, so no libdeflate package is needed at runtime.

```
sudo apt install python3 python3-curses gcc curl
./make-bin.sh
./fallbackimager.sh
```

`./fallbackimager.sh` runs `python3 fallbackimager/`. With no `-m`/`-k`
the TUI starts. Other flags prefill the main screen.

Config files are looked up in this order: `~/.config/fallbackimager`,
`/etc/fallbackimager`, then the source tree. `[settings]` is written to
`~/.config/fallbackimager/config.toml`. `[definitions]` (including
`target_path` and `start_writeblocker`) is not rewritten. Case number,
evidence number, description, source and target paths are not stored.
Leaving the TUI always stops blckd.

To install on an Arch or Debian host (not the boot image):

```
./make-bin.sh
sudo ./install-linux.sh
```

That puts `fallbackimager`, `make-fbimage`, `mkewf`, and `chckewf` in
`/usr/bin`, `blckd` and `blockdevsro` in `/usr/sbin`, man pages in
`/usr/share/man`, the Python tree in `/usr/lib/fallbackimager`, and the
TOML templates in `/etc/fallbackimager`. `winfi` and Windows
executables are not installed. `PREFIX` and `DESTDIR` work as usual
(`PREFIX=/usr/local sudo ./install-linux.sh`).

Arch AUR: `packaging/arch/PKGBUILD` is a `fallbackimager-git` package
(`makepkg -si` from that directory after the PKGBUILD is on the AUR).
Needs Python 3.13+. When you want to publish:
`./packaging/arch/push-aur.sh` (`--dry-run` prepares files and does
not push). It builds the Linux tools only. Python on Arch already
includes curses.

Debian `.deb` (python3 >= 3.13, needs `dpkg-deb`):

```
./make-bin.sh --deb
sudo dpkg -i dist/fallbackimager_*.deb
```

`./packaging/debian/make-deb.sh` does the same (`--skip-build` reuses
binaries already built by `./make-bin.sh`).

### TUI and CLI

Acquire (TUI Make EWF, or `-m` / `--mkewf`) needs case number, evidence
number, examiner and description. Notes are optional. If `-C` / Case is
omitted, the target directory name is used. If that name is empty,
mkewf is not started. Examiner defaults to the login name in uppercase.

Target (`-t`) is a directory, a file path without `.E01`, or a
destination block device. If omitted, the current directory is used.
If `-t` does not exist and `-C` is omitted, that path is created as the
case directory.

SOURCE is optional. If omitted, blckd starts, you plug in a source
drive, then select it from the list (Up/Down, Enter). If SOURCE is
given, it is a block device or a file.

```
fallbackimager
fallbackimager -h
fallbackimager -m -D "PC01 HD01" -E EV1 /dev/sda
fallbackimager -m -k -t /cases/26-001 -D "PC01 HD01" -E EV1
fallbackimager -k -t case/image
```

From a checkout, use `./fallbackimager.sh` the same way.

`-m` / `--mkewf` runs mkewf without the TUI. `-k` / `--chckewf` runs
chckewf without the TUI. Both together run mkewf first, then chckewf
(appends `<target>.txt` and `<target>.json`). Media type
is `--media_type` (short `-m` is make). Config is `--config` only
(`-c` is compression). Full option list: `man fallbackimager`.

Esc and Ctrl+C ask to quit the TUI. A second press confirms. During a
job, `[ Stop ]` or Ctrl+C asks for confirmation, then aborts. Enter
does not abort a running acquire or verify. Esc during a job asks to
quit. Arrow keys, Tab and Shift+Tab
move between fields and buttons. Tab jumps from field to field.
In Source and Target it completes a path only when a partial path is
already typed. After the last match, or if the field ends with a space,
Tab moves on.
Dialogs use the same keys. Mouse works when the terminal supports it.

### Boot image (portable drive)

`make-fbimage` (or `python3 make-fbimage.py` from a checkout) builds a
Debian stable USB image. The last argument is the target: an image
file, or a whole disk (not a partition). Config is looked up in
`~/.config/fallbackimager`, `/etc/fallbackimager`, then
`make-fbimage.config.toml` in the project directory. CLI flags are
written back to the user file, or to the project file when that is the
copy that was loaded. The target is not stored.

GPT layout is EFI, then the system partition. A file target is sized
to those partitions (`-z` / `-o`, or the config) and has no data
partition. `-s` / `--size` sets the image file size; it is refused
for a physical block device, and when it is smaller than EFI plus
system. A whole disk (not a partition, e.g. `/dev/sdb` not
`/dev/sdb1`) is partitioned in place. Confirm overwrite with arrow
keys (starts on No). You are offered a data partition for the
image(s); `-a` accepts without asking.

If already root, no sudo. Otherwise sudo is used for an image file and
for a whole disk (password at most once, only if sudo needs one). Needs
`debootstrap`, `debian-archive-keyring`, `parted`, `gcc`, and the filesystem tools.
`make-fbimage` builds a Debian amd64 USB that boots on any amd64 machine.
It compiles its own `mkewf`, `chckewf` and `blockdevsro` into
`build/fbimage` on every run, with baseline `x86-64` flags, separate
from `./make-bin.sh`. The binaries are marked for baseline amd64 so
they start on Intel Celeron and older AMD.
Pass `--download` to fetch Debian
into `/var/cache/debootstrap` (or `-l`). Later runs reuse that cache.
The builder checks that the Debian tree has the runtime packages
(`python3`, `file`, `procps`, `util-linux`, `ntfs-3g`, and the rest)
and installs any that are missing.

```
sudo apt install debootstrap debian-archive-keyring parted dosfstools e2fsprogs ntfs-3g
make-fbimage -h
make-fbimage --download /tmp/fbimage.raw
make-fbimage --download /dev/sdX
```

On boot the media runs `blockdevsro` (mounted boot disk stays writable)
and then the acquire dialog. Other disks are offered for imaging. If a
data partition is on the boot media you can save there or plug in
another drive. The image only gets `fallbackup.py`, its Python helpers,
`mkewf`, `chckewf`, and `blockdevsro` (not the TUI or `blckd`). Full
option list: `man make-fbimage`.

### Low-level CLI

```
mkewf -t case/image /dev/sdX
chckewf case/image
blckd
blockdevsro
```

`blckd` and `blockdevsro` install to `/usr/sbin`. Use the full path if
sbin is not on `PATH`. See `man mkewf`, `man chckewf`, `man 8 blckd`
and `man 8 blockdevsro`.

## Windows

![image info](./screenshot_winfi.png)

Build on Linux with MinGW-w64:

```
./make-exe.sh
```

That writes a static portable folder `winfi/` and `WinFI_v<VERSION>.zip`.
The zip name uses the `VERSION` string in `c/winfi.c` (not the Linux
`__version__.py`). The zip unpacks to a `WinFI/` folder with a flat
layout: `winfi.exe`, `mkewf_win.exe`, `chckewf_win.exe`, `mkewf_win.c`,
`chckewf_win.c`, `README.md`, `LICENSE`, `DISCLAIMER`. No MinGW DLLs.
Run `winfi.exe` as Administrator.

`winfi.exe` launches `mkewf_win.exe` and `chckewf_win.exe` from the same
folder. Source may be a file, `\\.\PhysicalDriveN`, `\\.\X:` or a volume.
Make EWF needs a source, a target path, case number, examiner and
description. Evidence and notes are optional. Browse parent uses the
folder name as the case number. Make and check EWF runs chckewf
after mkewf.

There are no Windows man pages. Use Help in `winfi.exe`, or
`mkewf_win.exe -h` / `chckewf_win.exe -h` from a console.

## Hashes and format

- EnCase 6 E01 only. Segment names `.E01` .. `.E99`, then `.EAA`, ...
- Default segment split is `/40` (image size divided by 40, rounded to
  1 GiB). `/1` writes one segment.
- Compression `-c` is libdeflate 0..12 (default 6). 0 none, 1 fastest,
  2-5 fast, 7-9 high, 10-12 ultra/slowest. Level 0 stores raw.
- Jobs `-j` is the total thread count. `0` or `auto` is max(3, CPUs/2).
- MD5 of the acquired bytes is stored in the EWF hash and digest
  sections. SHA-256 of the same bytes is in `<target>.txt` and, on
  success, `<target>.json`.
- For a disk, partition or volume, those sidecars also record device
  identity (model, serial, labels, filesystem, UUIDs) when available.

## Help

After install:

```
man fallbackimager
man make-fbimage
man mkewf
man chckewf
man 8 blckd
man 8 blockdevsro
```

From a checkout:

```
man -l man/man1/fallbackimager.1
./fallbackimager.sh -h
python3 make-fbimage.py -h
./mkewf -h
./chckewf -h
./blckd -h
./blockdevsro -h
```

On Windows: Help in `winfi.exe`, or `mkewf_win.exe -h` / `chckewf_win.exe -h`
from a console.

## License

MIT. See [LICENSE](LICENSE). The short notice above is the help-text
form. The full US and EU text is [DISCLAIMER](DISCLAIMER).

Author: Markus Thilo, markus.thilo@proton.me

https://codeberg.org/markusthilo/FallbackImager
