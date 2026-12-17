#!/usr/bin/env python3
"""Emit a C file with the tool source and LICENSE baked in as byte arrays."""
import sys
from pathlib import Path


def array(name: str, data: bytes) -> str:
    lines = [f"const unsigned char {name}[] = {{"]
    if not data:
        lines.append("\t0")
    else:
        for i in range(0, len(data), 16):
            chunk = ", ".join(f"0x{b:02x}" for b in data[i : i + 16])
            lines.append(f"\t{chunk},")
    lines.append("};")
    lines.append(f"const unsigned int {name}_len = {len(data)};")
    return "\n".join(lines)


def main() -> None:
    if len(sys.argv) != 4:
        sys.stderr.write(f"usage: {sys.argv[0]} OUT.c SOURCE LICENSE\n")
        sys.exit(2)
    out, src, lic = (Path(p) for p in sys.argv[1:])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "/* generated; do not edit */\n"
        + array("g_proof_src", src.read_bytes())
        + "\n"
        + array("g_proof_license", lic.read_bytes())
        + "\n",
        encoding="ascii",
        newline="\n",
    )


if __name__ == "__main__":
    main()
