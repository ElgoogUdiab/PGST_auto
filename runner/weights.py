"""Read one deterministic, portable checkpoint. No pickle or numeric runtime."""
from array import array
from functools import cache
from hashlib import sha256
import json
import lzma
from pathlib import Path
import sys
from zipfile import ZipFile

from sim99.data import require
from . import ROOT

BUILD = "9c657b7870bdf0cb08d55b69c1507cf6adcf12938b225bd1109d7616cc5aa082"
CHECKPOINT = ROOT / "checkpoint" / "guarded.pgst"
DIGEST = "0c108487caae1b0c62a37ebf522ded2c70abaae5a5ea2fbdc8525c557a1c6f7b"
SHAPES = ("start2", "start3", "rescue2", "rescue3", "kiss2", "kiss3")
PHASES = {"start2": 9, "rescue2": 13, "rescue3": 13, "kiss2": 19, "kiss3": 19}
TABLES = (
    "first", "standard", "series", "late",
    *("supply/" + name for name in ("supply4", "supply5", "kiss")),
    *("regular/" + name for name in SHAPES),
    *("early/" + name for name in SHAPES),
    *(f"early/{name}-{phase}" for name in PHASES for phase in range(4)),
)


def file_hash(path):
    digest = sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def manifest_for(path):
    with ZipFile(path) as files:
        meta = json.loads(files.read("manifest.json"))
        require(meta["format"] == 1 and meta["build"] == BUILD and
                set(meta["tables"]) == set(TABLES), "checkpoint manifest mismatch")
        expected = {"manifest.json", "merchant.json"} | {name + ".xz" for name in TABLES}
        require(sorted(files.namelist()) == sorted(expected), "unexpected checkpoint files")
    return meta


@cache
def manifest():
    require(file_hash(CHECKPOINT) == DIGEST, "checkpoint checksum mismatch")
    return manifest_for(CHECKPOINT)


def read_array(name, *, path=CHECKPOINT):
    spec = (manifest() if path == CHECKPOINT else manifest_for(path))["tables"][name]
    code = "f" if name == "first" else "H"
    values = array(code)
    width = values.itemsize
    require(spec["width"] == width and 0 < spec["bytes"] <= 80_000_000, "unsupported array size")
    with ZipFile(path) as files:
        payload = files.read(name + ".xz")
    decoder = lzma.LZMADecompressor(memlimit=1 << 27)
    lanes = decoder.decompress(payload, max_length=spec["bytes"] + 1)
    require(len(lanes) == spec["bytes"] and decoder.eof and not decoder.unused_data, "truncated table")
    raw = bytearray(len(lanes))
    n = len(lanes) // width
    for i in range(width):
        raw[i::width] = lanes[n * i:n * (i + 1)]
    require(sha256(raw).hexdigest() == spec["sha256"], "table checksum mismatch")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return spec["meta"], values


def network(*, path=CHECKPOINT):
    info = manifest() if path == CHECKPOINT else manifest_for(path)
    with ZipFile(path) as files:
        raw = files.read("merchant.json")
    require(sha256(raw).hexdigest() == info["merchant"], "network checksum mismatch")
    return json.loads(raw)


def verify(path=CHECKPOINT):
    for name in TABLES:
        read_array(name, path=path)
    require(network(path=path)["build"] == BUILD, "incompatible merchant")
    return file_hash(path)


if __name__ == "__main__":
    print(verify(), CHECKPOINT.name)
