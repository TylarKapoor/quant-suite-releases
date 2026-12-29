"""Unpack one Inno Setup 6.7 installer: python -I inno.py setup.exe out-dir

Reads the offset table, the two header blocks (file entries, file locations) and the solid LZMA2 chunk, undoes the
CALL/JMP transform on programs, and checks every file against the SHA-256 the installer holds for it. Nothing is run.
"""
import hashlib
import json
import lzma
import re
import struct
import sys
from pathlib import Path

exe = Path(sys.argv[1]).read_bytes()
out = Path(sys.argv[2])
MAGIC = b"rDlPtS\xcd\xe6\xd7\x7b\x0b\x2a"
at = exe.rfind(MAGIC)
version = struct.unpack_from("<I", exe, at + 12)[0]
print("offset table at", at, "version", version)
if version >= 2:
    total, off_exe, size_exe, crc_exe, off0, off1 = struct.unpack_from("<qqIiqq", exe, at + 16)
else:
    total, off_exe, size_exe, crc_exe, off0, off1 = struct.unpack_from("<IIIiII", exe, at + 16)
print("setup-0 at", off0, "setup-1 at", off1, "file size", len(exe), "expected", total)
sid = exe[off0:off0 + 64].split(b"\0")[0]
print("data:", sid)


def crc(b):
    import zlib
    return zlib.crc32(b) & 0xFFFFFFFF


def block(pos):
    """A header block: CRC, stored size (4 or 8 bytes), compressed flag; then 4 KB pieces, each after its CRC."""
    for size_fmt, n in (("<q", 8), ("<I", 4)):
        want = struct.unpack_from("<I", exe, pos)[0]
        head = exe[pos + 4:pos + 4 + n + 1]
        if crc(head) == want:
            stored = struct.unpack(size_fmt, head[:n])[0]
            packed = head[n]
            p, end, data = pos + 4 + n + 1, pos + 4 + n + 1 + stored, bytearray()
            while p < end:
                c = struct.unpack_from("<I", exe, p)[0]
                piece = exe[p + 4:min(p + 4 + 4096, end)]
                if crc(piece) != c:
                    raise SystemExit("a header piece is damaged")
                data += piece
                p += 4 + len(piece)
            data = bytes(data)
            if packed:
                prop, dic = data[0], struct.unpack_from("<I", data, 1)[0]
                lc, rest = prop % 9, prop // 9
                f = [{"id": lzma.FILTER_LZMA1, "dict_size": max(dic, 4096), "lc": lc, "lp": rest % 5, "pb": rest // 5}]
                data = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=f).decompress(data[5:])
            return data, end
    return None


# the first block starts a little after the 64-byte name (an encryption header stands between in newer versions)
pos = None
for skip in range(64, 400):
    got = block(off0 + skip)
    if got:
        pos = off0 + skip
        break
if pos is None:
    raise SystemExit("no header block found")
entries, after = got
locations, _ = block(after)
print("header blocks:", len(entries), "and", len(locations), "bytes, first at +", pos - off0)

# file entries: a run of length-prefixed UTF-16 strings; the destination is the one that starts with {app}\
names = []
for m in re.finditer(rb"\{\0a\0p\0p\0\}\0\\\0", entries):
    s = m.start()
    n = struct.unpack_from("<I", entries, s - 4)[0]
    if 0 < n < 2000 and n % 2 == 0:
        text = entries[s:s + n].decode("utf-16-le", "replace")
        names.append((s, text))
print(len(names), "destinations")

# file locations: fixed-size records, each with its SHA-256; find the record size that makes sense of them all
rec = None
for size in range(60, 140):
    if len(locations) % size == 0:
        count = len(locations) // size
        if abs(count - len(names)) <= 60:
            rec = (size, count)
            print("record size candidate", size, "for", count, "files")
            break
size, count = rec


def read_loc(i):
    b = locations[i * size:(i + 1) * size]
    first, last = struct.unpack_from("<ii", b, 0)
    start, sub, orig, packed = struct.unpack_from("<qqqq", b, 8)
    return {"first": first, "last": last, "start": start, "sub": sub, "size": orig, "packed": packed, "sha": b[40:72], "rest": b[72:]}


locs = [read_loc(i) for i in range(count)]
print("chunks:", sorted({(x["start"], x["packed"]) for x in locs})[:5], "largest file", max(x["size"] for x in locs))


def undo_calls(data):
    """Programs are stored with their CALL and JMP targets made absolute: make them relative again."""
    b = bytearray(data)
    i, n = 0, len(b)
    while i < n:
        j8, j9 = b.find(0xE8, i), b.find(0xE9, i)
        if j8 < 0 and j9 < 0:
            break
        j = min(x for x in (j8, j9) if x >= 0)
        if 0x10000 - (j % 0x10000) < 5 or j + 5 > n:
            i = j + 1
            continue
        hi = b[j + 4]
        if hi in (0x00, 0xFF):
            rel = ((b[j + 1] | b[j + 2] << 8 | b[j + 3] << 16) - ((j + 5) & 0xFFFFFF)) & 0xFFFFFF
            b[j + 1], b[j + 2], b[j + 3] = rel & 0xFF, rel >> 8 & 0xFF, rel >> 16 & 0xFF
            if rel & 0x800000:
                b[j + 4] = hi ^ 0xFF
        i = j + 5
    return bytes(b)


chunks = {}
for x in locs:
    key = x["start"]
    if key in chunks:
        continue
    p = off1 + key
    if exe[p:p + 4] != b"zlb\x1a":
        raise SystemExit("a chunk doesn't start as expected")
    raw = exe[p + 4:p + 4 + x["packed"]]
    d = raw[0]
    dic = 0xFFFFFFFF if d == 40 else (2 | d & 1) << (d // 2 + 11)
    chunks[key] = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2, "dict_size": dic}]).decompress(raw[1:])
print("unpacked", sum(map(len, chunks.values())) // 1_000_000, "MB")

files = []
for x in locs:
    data = chunks[x["start"]][x["sub"]:x["sub"] + x["size"]]
    ok = hashlib.sha256(data).digest() == x["sha"]
    if not ok:
        fixed = undo_calls(data)
        if hashlib.sha256(fixed).digest() == x["sha"]:
            data, ok = fixed, True
    files.append((data, ok))
print("verified by SHA-256:", sum(ok for _d, ok in files), "of", count)
if not all(ok for _d, ok in files):
    raise SystemExit("not every file in the installer could be verified, so nothing is made of it")

# which location each destination has: an int that follows its strings. Find the offset that gives every index once.
ends = [s for s, _t in names]
best = None
for delta in range(0, 400):
    seen = []
    for (s, t) in names:
        p = s + len(t.encode("utf-16-le")) + delta
        if p + 4 > len(entries):
            break
        v = struct.unpack_from("<i", entries, p)[0]
        seen.append(v)
    good = len({v for v in seen if 0 <= v < count})
    if best is None or good > best[0]:
        best = (good, delta, seen)
print("names matched to files:", best[0], "at +", best[1])
written, listing = 0, {}
for (s, name), v in zip(names, best[2]):
    if not 0 <= v < count:
        continue
    data, ok = files[v]
    rel = name.replace("{app}\\", "").replace("\\", "/")
    if rel.startswith("/") or ".." in rel.split("/"):
        continue
    if Path(name).suffix == "" and rel.endswith("*"):
        continue
    if rel in listing:
        print("a second entry for", rel, "points at a file of", len(data), "bytes: a shortcut or a run entry, left out")
        continue
    target = out / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    listing[rel] = {"size": len(data), "verified": ok}
    written += 1
(out.parent / "listing.json").write_text(json.dumps(listing, indent=1))
print("written", written)
if written < count:
    raise SystemExit(f"only {written} of the installer's {count} files were found by name, so nothing is made of it")
