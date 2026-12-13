#!/usr/bin/env python3
"""Build middleware/indonesia.json.gz from two squad files: the EA squad the Indonesian one was made from, and the
Indonesian one.   usage: make_indonesia_pack.py EA_SQUAD INDONESIA_SQUAD REVISION"""
import gzip
import json
import struct
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "middleware"))
import indonesia as ind  # noqa: E402


def load(path):
    data = Path(path).read_bytes()
    start = data.index(b"DB\x00\x08")
    return ind.read_tables(data[start:start + struct.unpack_from("<I", data, start + 8)[0]])


def main():
    old, new = load(sys.argv[1]), load(sys.argv[2])
    pack = {"revision": int(sys.argv[3]), "players": [], "rows": {}, "edits": []}
    pack["leagues"] = sorted(new[ind.LEAGUES].column(ind.LEAGUE) - old[ind.LEAGUES].column(ind.LEAGUE))
    pack["teams"] = sorted(new[ind.TEAMS].column(ind.TEAM) - old[ind.TEAMS].column(ind.TEAM))
    names = new[ind.NAMES]
    text = {names.get(r, ind.NAME_ID): names.get(r, ind.NAME_TEXT) for r in names.rows}
    used = {ind.PLAYERS, ind.NAMES}
    for name, table in new.items():
        if name == ind.NAMES:
            continue
        before, after = Counter(old[name].rows), Counter(table.rows)
        added = [r for r in table.rows if not before[r]]
        removed = [r for r in old[name].rows if not after[r]]
        if name == ind.PLAYERS:
            was = {table.get(r, ind.PLAYER): r for r in old[name].rows}
            linked = {new[ind.LINKS].get(r, ind.PLAYER) for r in new[ind.LINKS].rows
                      if new[ind.LINKS].get(r, ind.TEAM) in pack["teams"]}
            for row in table.rows:
                pid = table.get(row, ind.PLAYER)
                if row == was.get(pid) and pid not in linked:
                    continue
                pack["players"].append({
                    "id": pid, "row": row.hex(),
                    "names": {f: text[table.get(row, f) - ind.NAME_BASE] for f in ind.NAME_FIELDS
                              if table.get(row, f) - ind.NAME_BASE in text},
                    "set": {f: table.get(row, f) for f in table.fields
                            if pid in was and table.get(row, f) != table.get(was[pid], f)}})
            continue
        if not added:
            continue
        used.add(name)
        team = ind.TEAM if ind.TEAM in table.fields else ind.KIT_TEAM if ind.KIT_TEAM in table.fields else None
        fresh = []
        for row in added:
            key = table.keys
            same = [r for r in removed if key and table.key(r) == table.key(row)]
            if name != ind.LINKS and team and table.get(row, team) not in pack["teams"] and same:
                pack["edits"].append({"table": name, "where": {f: table.get(row, f) for f in key},
                                      "set": {f: table.get(row, f) for f in table.fields
                                              if table.get(row, f) != table.get(same[0], f)}})
            else:
                assert not team or table.get(row, team) in pack["teams"], (name, "row outside the Indonesian clubs")
                fresh.append(row.hex())
        pack["rows"][name] = fresh
    pack["layouts"] = {name: new[name].layout() for name in sorted(used)}
    with open(ind.PACK_PATH, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as file:
        file.write(json.dumps(pack, ensure_ascii=False, separators=(",", ":")).encode())
    print(f"teams {len(pack['teams'])} leagues {len(pack['leagues'])} players {len(pack['players'])} "
          f"edits {len(pack['edits'])} rows { {n: len(r) for n, r in pack['rows'].items()} } "
          f"size {ind.PACK_PATH.stat().st_size}")


if __name__ == "__main__":
    main()
