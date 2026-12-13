"""Merge the Indonesian leagues (indonesia.json.gz) into a decoded EA FC 27 squad database.

The database size never changes: rows go into the spare capacity every table already has.
Row ids and name ids are assigned against the EA database being patched, so the pack keeps
working when EA publishes a new roster. Any problem raises ValueError; nothing is half-applied.
"""
import gzip
import json
import struct
from pathlib import Path

PACK_PATH = Path(__file__).parent / "indonesia.json.gz"

# obfuscated column names used by the squad database
TEAM, KIT_TEAM, LEAGUE, PLAYER, ROW_ID = "mCXg", "qljg", "aQrQ", "ykFq", "JMld"
PLAYERS, LINKS, TEAMS, TEAM_LEAGUES, LEAGUES, KITS, NAMES = "CZUM", "RrqT", "lyxL", "qdZF", "onMQ", "GdtI", "bneD"
NAME_ID, NAME_TEXT, KIT_ID = "FuiB", "vIys", "DPYU"
NAME_FIELDS = ("tHlO", "QCfa", "Vqpv", "HDYx")
NAME_BASE = 46000  # player name ids from here on point into the NAMES table
NATIONAL_LEAGUES = {79, 2137}  # stored value = id + 1; national team links are kept


def _crc_table():
    table = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7 if c & 0x80000000 else c << 1) & 0xFFFFFFFF
        table.append(c)
    return table


CRC_TABLE = _crc_table()


def crc(data):
    value = 0xFFFFFFFF
    for byte in data:
        value = ((value << 8) & 0xFFFFFFFF) ^ CRC_TABLE[(value >> 24) ^ byte]
    return value


class Table:
    def __init__(self, db, name, start, end):
        self.name, self.start, self.end = name, start, end
        self.size = struct.unpack_from("<I", db, start + 4)[0]
        self.capacity, count = struct.unpack_from("<HH", db, start + 0x10)
        self.fields = {}
        position = start + 0x24
        for _ in range(db[start + 0x18]):
            kind, offset, raw, depth = struct.unpack_from("<II4sI", db, position)
            self.fields[raw.decode("latin1")] = (kind, offset, depth)
            position += 16
        self.records = position
        self.rows = [bytes(db[position + i * self.size:position + (i + 1) * self.size]) for i in range(count)]
        tail = position + self.capacity * self.size
        self.keys = []
        if tail + 8 <= end - 4:
            names = list(self.fields)
            self.keys = [names[struct.unpack_from("<I", db, tail + 8 + i * 8)[0]] for i in range(db[tail + 4])]
        self.sorted = bool(self.keys) and all(self.key(a) <= self.key(b) for a, b in zip(self.rows, self.rows[1:]))
        self.changed = False

    def layout(self):
        return [self.size] + [[name, *field] for name, field in self.fields.items()]

    def get(self, row, name):
        kind, offset, depth = self.fields[name]
        if kind == 0:
            return row[offset // 8:(offset + depth) // 8].split(b"\0", 1)[0].decode("utf-8", "replace")
        return (int.from_bytes(row, "little") >> offset) & ((1 << depth) - 1)

    def set(self, row, name, value):
        kind, offset, depth = self.fields[name]
        if kind == 0:
            raw, size = value.encode("utf-8"), depth // 8
            if len(raw) >= size:
                raise ValueError(f"{self.name}.{name} text too long")
            return row[:offset // 8] + raw + bytes(size - len(raw)) + row[offset // 8 + size:]
        if not 0 <= value < 1 << depth:
            raise ValueError(f"{self.name}.{name}={value} does not fit")
        number = int.from_bytes(row, "little")
        return ((number & ~(((1 << depth) - 1) << offset)) | value << offset).to_bytes(self.size, "little")

    def key(self, row):
        return tuple(self.get(row, name) for name in self.keys)

    def column(self, name):
        return {self.get(row, name) for row in self.rows}


def read_tables(db):
    if db[:4] != b"DB\x00\x08" or struct.unpack_from("<I", db, 8)[0] != len(db):
        raise ValueError("not a squad database")
    count = struct.unpack_from("<I", db, 0x10)[0]
    base = 0x18 + count * 8 + 4
    entries = [struct.unpack_from("<4sI", db, 0x18 + i * 8) for i in range(count)]
    starts = sorted(base + offset for _, offset in entries) + [len(db)]
    return {raw.decode("latin1"): Table(db, raw.decode("latin1"), base + offset, starts[starts.index(base + offset) + 1])
            for raw, offset in entries}


def write_tables(db, tables):
    out = bytearray(db)
    for table in tables.values():
        if not table.changed:
            continue
        if len(table.rows) > table.capacity:
            raise ValueError(f"table {table.name} is full: {len(table.rows)} > {table.capacity}")
        if table.sorted:
            table.rows.sort(key=table.key)
            keys = [table.key(row) for row in table.rows]
            if len(set(keys)) != len(keys):
                raise ValueError(f"duplicate key in {table.name}")
        blob = b"".join(table.rows).ljust(table.capacity * table.size, b"\0")
        out[table.records:table.records + len(blob)] = blob
        struct.pack_into("<H", out, table.start + 0x12, len(table.rows))
        struct.pack_into("<I", out, table.start + 0x20, crc(out[table.start:table.start + 0x20]))
        struct.pack_into("<I", out, table.end - 4, crc(out[table.start + 0x24:table.end - 4]))
    return bytes(out)


def load_pack(path=PACK_PATH):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return json.load(file)


def merge(db, pack):
    tables = read_tables(db)
    for name, layout in pack["layouts"].items():
        if name not in tables or tables[name].layout() != layout:
            raise ValueError(f"EA changed the layout of table {name}")
    teams, leagues = set(pack["teams"]), set(pack["leagues"])
    if teams & tables[TEAMS].column(TEAM) or leagues & tables[LEAGUES].column(LEAGUE):
        raise ValueError("EA now uses an Indonesian team or league id")

    # names: reuse EA's entry when the text exists, otherwise append a new one
    names = tables[NAMES]
    name_ids = {}
    for row in names.rows:
        name_ids.setdefault(names.get(row, NAME_TEXT), names.get(row, NAME_ID))
    next_name = max(names.column(NAME_ID), default=-1) + 1

    def with_names(row, texts):
        nonlocal next_name
        for field, text in texts.items():
            if text not in name_ids:
                name_ids[text] = next_name
                names.rows.append(names.set(names.set(bytes(names.size), NAME_ID, next_name), NAME_TEXT, text))
                names.changed = True
                next_name += 1
            row = players.set(row, field, NAME_BASE + name_ids[text])
        return row

    # players: new ones are added, players EA already has keep EA's row (only the listed fields change)
    players = tables[PLAYERS]
    index = {players.get(row, PLAYER): i for i, row in enumerate(players.rows)}
    added = set()
    for player in pack["players"]:
        pid = player["id"]
        if pid in index:
            for field, value in player["set"].items():
                players.rows[index[pid]] = players.set(players.rows[index[pid]], field, value)
        else:
            players.rows.append(with_names(bytes.fromhex(player["row"]), player["names"]))
            added.add(pid)
    players.changed = True

    # a player who joins an Indonesian club leaves the club EA has him in
    links, team_leagues = tables[LINKS], tables[TEAM_LEAGUES]
    national = {team_leagues.get(row, TEAM) for row in team_leagues.rows
                if team_leagues.get(row, LEAGUE) in NATIONAL_LEAGUES}
    moving = {links.get(bytes.fromhex(row), PLAYER) for row in pack["rows"][LINKS]}
    links.rows = [row for row in links.rows
                  if links.get(row, PLAYER) not in moving or links.get(row, TEAM) in national]

    for name, rows in pack["rows"].items():
        table = tables[name]
        counters = {}

        def fresh(field):
            if field not in counters:
                counters[field] = max(table.column(field), default=-1)
            counters[field] += 1
            return counters[field]

        own_id = table.keys[0] if len(table.keys) == 1 and table.keys[0] not in (
            TEAM, KIT_TEAM, LEAGUE, PLAYER, ROW_ID) else None
        used = table.column(own_id) if own_id else set()
        known = table.column(PLAYER) if PLAYER in table.fields and name != LINKS else set()
        for row in map(bytes.fromhex, rows):
            if known and table.get(row, PLAYER) in known:
                continue
            if ROW_ID in table.fields:
                row = table.set(row, ROW_ID, fresh(ROW_ID))
            if name == KITS:
                row = table.set(row, KIT_ID, fresh(KIT_ID))
            if own_id:
                if table.get(row, own_id) in used:
                    row = table.set(row, own_id, max(used) + 1)
                used.add(table.get(row, own_id))
            table.rows.append(row)
        table.changed = True

    # field changes on rows EA already has (national team kits, ball, manager)
    for change in pack["edits"]:
        table = tables[change["table"]]
        for i, row in enumerate(table.rows):
            if all(table.get(row, field) == value for field, value in change["where"].items()):
                for field, value in change["set"].items():
                    row = table.set(row, field, value)
                table.rows[i] = row
                table.changed = True

    missing = moving - players.column(PLAYER)
    if missing:
        raise ValueError(f"{len(missing)} linked players are missing")
    merged = write_tables(db, tables)
    if len(merged) != len(db):
        raise ValueError("database size changed")
    return merged
