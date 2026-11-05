# FallbackImager

Forensic acquire and verify for EnCase 6 EWF/E01. A fallback when commercial
tools are missing, broken, or not allowed.

Version 0.7. Linux TUI and Windows GUI. Does not use libewf. Chunks use
libdeflate zlib only. MD5 is stored in the image. SHA-256 is always computed
and written next to the image (EnCase 6 has no SHA-256 field).

Work in progress. Use at your own risk.

## Tools

| Tool | Platform | Role |
| --- | --- | --- |
| `mkewf` / `mkewf.exe` | Linux / Windows | Acquire a file or device as EnCase 6 E01 |
| `chckewf` / `chckewf.exe` | Linux / Windows | Verify an E01 (structure, zlib, MD5) |
| `blckd` | Linux | Background software write-blocker for newly attached disks |
| `blockdevsro` | Linux | One-shot: set unmounted block devices read-only |
| Linux TUI (`./fbtui.sh`) | Linux | Disks, options, acquire / verify |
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
./fbtui.sh
```

`./fbtui.sh` runs `python3 fallbackimager/`. On first launch the bundled
`fallbackimager/config.toml` is copied to
`~/.config/fallbackimager/config.toml`. `[definitions]` (including
`target_path` for an existing Target directory and `start_writeblocker` for whether
the TUI starts with blckd on) is not rewritten. `[settings]` is
updated when a task starts and when the TUI closes. Case number,
evidence number, source and target paths are not stored. Leaving the
TUI always stops blckd.

CLI (see `./mkewf -h` and `./chckewf -h`):

```
./mkewf -t case/image /dev/sdX
./chckewf -w case/image
./blckd
```

Acquire needs case number, examiner and description in the TUI. Evidence
and notes are optional.

Esc and Ctrl+C ask to quit. A second press confirms. During a job they
abort the tool, then leave. Mouse works when the terminal supports it.

## Windows

Build on Linux with MinGW-w64:

```
./make-exe.sh
```

That writes a static portable folder `winfi/` and `winfi_v<VERSION>.zip`.
The zip unpacks to a `winfi/` folder with a flat layout:
`winfi.exe`, `mkewf_win.exe`, `chckewf_win.exe`, `mkewf_win.c`,
`chckewf_win.c`, `README.md`, `LICENSE`. No MinGW DLLs. Run `winfi.exe`
as Administrator.

`winfi.exe` launches `mkewf_win.exe` and `chckewf_win.exe` from the same
folder. Source may be a file, `\\.\PhysicalDriveN`, `\\.\X:` or a volume.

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
./mkewf -h
./chckewf -h
./blckd -h
./blockdevsro -h
./fwrite -h
./fbtui.sh -h
```

On Windows: Help in `winfi.exe`, or `mkewf_win.exe -h` / `chckewf_win.exe -h`
from a console.

## License

MIT. See [LICENSE](LICENSE).

Author: Markus Thilo, markus.thilo@proton.me

https://codeberg.org/markusthilo/FallbackImager
