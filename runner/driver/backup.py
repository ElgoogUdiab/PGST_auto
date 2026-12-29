"""Read the tagged GVAS format used by PGST 1.0.2."""
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

SAVE = Path.home() / "AppData/LocalLow/AllianceArts/PUKEY_GODDESS_SHOT_TRICK/ChallengeData.sav"


class Reader(BytesIO):
    def take(self, size):
        if size < 0 or size > 4194304 or len(data := self.read(size)) != size:
            raise ValueError("Invalid or incomplete GVAS data")
        return data

    def number(self):
        return int.from_bytes(self.take(4), "little", signed=True)

    def count(self, limit=65536):
        n = self.number()
        if not 0 <= n <= limit:
            raise ValueError("Invalid GVAS count")
        return n

    def string(self):
        n = self.number()
        data = self.take(n if n >= 0 else -2 * n)
        return data.decode("utf-8" if n >= 0 else "utf-16-le").removesuffix("\0")

    def descriptor(self, depth=0):
        if depth > 10:
            raise ValueError("Nested type too deep")
        return self.string(), [self.descriptor(depth + 1) for _ in range(self.count(8))]

    def value(self, desc, flags=0, depth=0):
        kind, args = desc
        if kind == "IntProperty":
            return self.number()
        if kind in ("NameProperty", "EnumProperty", "StrProperty"):
            return self.string()
        if kind == "BoolProperty":
            return bool(flags & 16)
        if kind == "ArrayProperty":
            return [self.value(args[0], depth=depth + 1) for _ in range(self.count())]
        if kind == "MapProperty":
            if self.number():
                raise ValueError("Unexpected map deletions")
            return {str(self.value(args[0])): self.value(args[1]) for _ in range(self.count())}
        if kind == "StructProperty":
            if args[0][0] == "DateTime":
                ticks = int.from_bytes(self.take(8), "little")
                return (datetime(1, 1, 1) + timedelta(microseconds=ticks // 10)).isoformat()
            return self.fields(depth + 1)
        raise ValueError(f"Unsupported property {kind}")

    def fields(self, depth=0):
        if depth > 12:
            raise ValueError("Nested structure too deep")
        result = {}
        while (name := self.string()) != "None":
            desc = self.descriptor()
            length = self.number()
            flags = self.take(1)[0]
            if flags & ~24:
                raise ValueError(f"Unsupported flags for {name}")
            payload = Reader(self.take(length))
            result[name] = payload.value(desc, flags, depth)
            if payload.tell() != length:
                raise ValueError(f"Size mismatch for {name}")
        return result


def parse(data):
    r = Reader(data)
    if r.take(8) != b"GVAS\x03\x00\x00\x00":
        raise ValueError("Expected GVAS version 3")
    r.take(18)
    r.string()
    if r.number() != 3:
        raise ValueError("Unknown custom version format")
    r.take(20 * r.count())
    if r.string() != "/Script/Bacchus.BCS_SaveGame" or r.take(1) != b"\0":
        raise ValueError("Unexpected PGST save class")
    return r.fields()


def backup(folder, round_no):
    src = SAVE
    data = src.read_bytes()
    if len(data) > 4194304 or parse(data).get("GameLevel") != 5 or src.read_bytes() != data:
        raise ValueError("连战存档不稳定，停止")
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"before-{round_no:02}.sav"
    with dest.open("xb") as out:
        out.write(data)
    if dest.read_bytes() != data:
        raise ValueError("备份校验失败")
    return str(dest)
