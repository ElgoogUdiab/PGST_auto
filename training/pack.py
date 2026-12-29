"""Bundle the active DP arrays and merchant ranker without changing any values."""
import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path
from zipfile import ZipFile, ZipInfo
import zlib

from runner.weights import BUILD, CHECKPOINT, TABLES, verify
from sim99.data import require


def bundle(parts, network, shops, output):
    output = Path(output)
    require(output.resolve() != CHECKPOINT.resolve(), "refusing to replace the shipped checkpoint")
    output.parent.mkdir(parents=True, exist_ok=True)
    require(set(parts) == set(TABLES), "missing or extra tables")
    manifest = dict(format=1, build=BUILD, tables={}, shops=shops, merchant=sha256(network).hexdigest())
    with ZipFile(output, "x") as files:
        for name in TABLES:
            header, block = Path(parts[name]).read_bytes().split(b"\n", 1)
            raw = zlib.decompress(block)
            width = 4 if name == "first" else 2
            manifest["tables"][name] = dict(meta=json.loads(header), width=width,
                sha256=sha256(raw).hexdigest(), bytes=len(raw))
            # Interleave on read so adjacent bytes have similar significance on disk.
            lanes = b"".join(raw[i::width] for i in range(width))
            payload = lzma.compress(lanes, preset=3)
            files.writestr(ZipInfo(name + ".xz"), payload)
            print(name, len(raw), len(payload), flush=True)
        files.writestr(ZipInfo("merchant.json"), network)
        files.writestr(ZipInfo("manifest.json"), json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    print(verify(output), output.stat().st_size, flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("parts", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    bundle({k: args.parts / (k + ".bin") for k in TABLES},
           (args.parts / "merchant.json").read_bytes(),
           json.loads((args.parts / "shops.json").read_text(encoding="utf8")), args.output)


if __name__ == "__main__":
    main()
