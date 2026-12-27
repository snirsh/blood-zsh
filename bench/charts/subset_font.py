#!/usr/bin/env python3
"""Cut a TrueType font down to the characters the charts use and write it as WOFF 1.

Usage: subset_font.py IN.ttf OUT.woff CHARACTERS
Standard library only. Drops hinting and OpenType layout; keeps the copyright and licence names.
"""
import struct
import sys
import zlib


def tables(data):
    count = struct.unpack(">H", data[4:6])[0]
    out = {}
    for i in range(count):
        tag, _, offset, length = struct.unpack(">4sIII", data[12 + 16 * i:28 + 16 * i])
        out[tag.decode()] = data[offset:offset + length]
    return out


def char_to_glyph(cmap):
    for i in range(struct.unpack(">H", cmap[2:4])[0]):
        offset = struct.unpack(">I", cmap[8 + 8 * i:12 + 8 * i])[0]
        if struct.unpack(">H", cmap[offset:offset + 2])[0] == 12:
            groups = struct.unpack(">I", cmap[offset + 12:offset + 16])[0]
            found = {}
            for g in range(groups):
                first, last, gid = struct.unpack(">III", cmap[offset + 16 + 12 * g:offset + 28 + 12 * g])
                found.update((c, gid + c - first) for c in range(first, last + 1))
            return found
    raise SystemExit("subset_font: no format 12 cmap")


def components(glyph):
    """Yield (offset of the glyph index, glyph index) for each part of a composite glyph."""
    if len(glyph) < 10 or struct.unpack(">h", glyph[:2])[0] >= 0:
        return
    at, flags = 10, 0x20
    while flags & 0x20:
        flags, gid = struct.unpack(">HH", glyph[at:at + 4])
        yield at + 2, gid
        at += 8 if flags & 1 else 6
        at += 2 if flags & 8 else 4 if flags & 0x40 else 8 if flags & 0x80 else 0


def subset(data, text):
    t = tables(data)
    long_loca = struct.unpack(">h", t["head"][50:52])[0]
    count = struct.unpack(">H", t["maxp"][4:6])[0]
    loca = struct.unpack(f">{count + 1}{'I' if long_loca else 'H'}", t["loca"][:(count + 1) * (4 if long_loca else 2)])
    if not long_loca:
        loca = [2 * v for v in loca]
    glyph = lambda g: t["glyf"][loca[g]:loca[g + 1]]

    cmap = char_to_glyph(t["cmap"])
    chars = sorted(set(map(ord, text)))
    missing = [chr(c) for c in chars if c not in cmap]
    if missing:
        raise SystemExit(f"subset_font: the font lacks {missing}")
    order = [0]
    for c in chars:
        if cmap[c] not in order:
            order.append(cmap[c])
    for g in order:                       # grows while it is walked: parts of parts are kept too
        order += [p for _, p in components(glyph(g)) if p not in order]
    new_id = {g: i for i, g in enumerate(order)}

    glyf, offsets = b"", [0]
    for g in order:
        body = bytearray(glyph(g))
        for at, part in components(bytes(body)):
            body[at:at + 2] = struct.pack(">H", new_id[part])
        glyf += bytes(body) + b"\0" * (-len(body) % 4)
        offsets.append(len(glyf))

    metrics = struct.unpack(">H", t["hhea"][34:36])[0]
    def advance(g):
        m = min(g, metrics - 1)
        width = struct.unpack(">H", t["hmtx"][4 * m:4 * m + 2])[0]
        side = 4 * g + 2 if g < metrics else 4 * metrics + 2 * (g - metrics)
        return struct.pack(">H", width) + t["hmtx"][side:side + 2]

    groups = b"".join(struct.pack(">III", c, c, new_id[cmap[c]]) for c in chars)
    names = []
    total, base = struct.unpack(">HH", t["name"][2:6])
    for i in range(total):
        r = struct.unpack(">6H", t["name"][6 + 12 * i:18 + 12 * i])
        if r[0] == 3 and r[3] in (0, 1, 2, 4, 6, 13, 14):
            names.append((r[:4], t["name"][base + r[5]:base + r[5] + r[4]]))
    records, strings = b"", b""
    for key, value in names:
        records += struct.pack(">6H", *key, len(value), len(strings))
        strings += value

    return {
        "OS/2": t["OS/2"],
        "cmap": struct.pack(">HHHHI", 0, 1, 3, 10, 12) + struct.pack(">HHIII", 12, 0, 16 + len(groups), 0, len(chars)) + groups,
        "glyf": glyf,
        "head": t["head"][:8] + b"\0" * 4 + t["head"][12:50] + struct.pack(">h", 1) + t["head"][52:],
        "hhea": t["hhea"][:34] + struct.pack(">H", len(order)),
        "hmtx": b"".join(map(advance, order)),
        "loca": struct.pack(f">{len(offsets)}I", *offsets),
        "maxp": t["maxp"][:4] + struct.pack(">H", len(order)) + t["maxp"][6:],
        "name": struct.pack(">HHH", 0, len(names), 6 + len(records)) + records + strings,
        "post": struct.pack(">I", 0x00030000) + t["post"][4:32],
    }


def checksum(data):
    data += b"\0" * (-len(data) % 4)
    return sum(struct.unpack(f">{len(data) // 4}I", data)) & 0xFFFFFFFF


def woff(t):
    count = len(t)
    power = 1 << (count.bit_length() - 1)
    sfnt = struct.pack(">IHHHH", 0x00010000, count, 16 * power, power.bit_length() - 1, 16 * (count - power))
    at = 12 + 16 * count
    for tag in sorted(t):
        sfnt += struct.pack(">4sIII", tag.encode(), checksum(t[tag]), at, len(t[tag]))
        at += len(t[tag]) + -len(t[tag]) % 4
    total = at
    whole = sfnt + b"".join(t[tag] + b"\0" * (-len(t[tag]) % 4) for tag in sorted(t))
    t["head"] = t["head"][:8] + struct.pack(">I", (0xB1B0AFBA - checksum(whole)) & 0xFFFFFFFF) + t["head"][12:]
    head = dict(t, head=t["head"][:8] + b"\0" * 4 + t["head"][12:])

    directory, body, at = b"", b"", 44 + 20 * count
    for tag in sorted(t):
        packed = zlib.compress(t[tag], 9)
        packed = packed if len(packed) < len(t[tag]) else t[tag]
        directory += struct.pack(">4sIIII", tag.encode(), at + len(body), len(packed), len(t[tag]), checksum(head[tag]))
        body += packed + b"\0" * (-len(packed) % 4)
    size = at + len(body)
    return struct.pack(">4sIIHHIHHIIIII", b"wOFF", 0x00010000, size, count, 0, total, 1, 0, 0, 0, 0, 0, 0) + directory + body


if __name__ == "__main__":
    source, target, text = sys.argv[1:]
    with open(source, "rb") as f:
        out = woff(subset(f.read(), text))
    with open(target, "wb") as f:
        f.write(out)
    print(f"{target}: {len(set(text))} characters, {len(out)} bytes")
