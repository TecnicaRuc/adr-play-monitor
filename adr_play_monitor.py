"""ADR play monitor: an as-played log, built from ADR's "last played" stamps.

ADR 4 keeps no play history we can read (its own Log.DB stays empty), but every time
it plays a file it stamps that file's row with the time, to the millisecond, in the
LastDateTime field of:
    Jingles.DB   program jingles (PROG - ...), station jingles (JE_...), separators
                 (CT0...), hour signals (SH..), ad indicatives
    Musica1.DB   the auto-play music library (songs here = the playlist is on air)
    Rm.DB / Spots.DB   programs/replays and ads: NOT stamped today; watched anyway
Only the LAST play of each file is kept, so this script polls those tables and writes
every new stamp to a daily CSV. It only READS ADR's files.

Gaps: a file played twice within one poll interval is logged once (its later play);
nothing before the monitor started can be recovered. Times are ADR's clock: the
Rucrec recordings run about 9.7 s behind it (measured 2026-12-10).

This file is self-contained (Python 3.8+, standard library only), so it can be copied
to any PC that can read ADR's DATA share. install.bat next to it sets it up to run in
the background, without a window, and to come back after a restart.

  python adr_play_monitor.py run [--data DIR] [--out DIR] [--interval 15] [--once]
      (defaults can also come from settings.json next to this file)
  python adr_play_monitor.py report 2026-12-10 [23] [--out DIR]

Output (--out, default adr_plays\\ next to this file): YYYY\\MM\\adr_plays_YYYYMMDD.csv
with adr_time, kind (jingle/music/rm/spot), file, artist, title, duration_s, seen_at;
state.json (last stamp seen per row, so a restart neither repeats nor loses plays
that are still the latest) and monitor.log (start, hourly "alive", read errors).
"""
import argparse
import csv
import datetime as dt
import json
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA = r"\\10.0.0.3\adr4\DATA"
DEFAULT_OUT = os.path.join(HERE, "adr_plays")
FAST = {"Jingles.DB": "jingle", "Musica1.DB": "music"}   # read every poll
SLOW = {"Rm.DB": "rm", "Spots.DB": "spot"}               # read every 4th poll
COLUMNS = ["adr_time", "kind", "file", "artist", "title", "duration_s", "seen_at"]
FIRST_RUN_BACK = dt.timedelta(hours=24)   # first ever run: keep stamps this recent


# --- Paradox .DB reader (the subset ADR's tables need) --------------------------- #
ALPHA, DATE, SHORTINT, LONGINT, LOGICAL, TIME, TIMESTAMP, AUTOINC = \
    0x01, 0x02, 0x03, 0x04, 0x09, 0x14, 0x15, 0x16


def read_table(path):
    """-> (field names, rows). Values: str for text, int for numbers/dates,
    bool for logicals, hex str for anything else (timestamps), '' when blank."""
    with open(path, "rb") as f:
        data = f.read()
    record_size = struct.unpack_from("<H", data, 0x00)[0]
    header_size = struct.unpack_from("<H", data, 0x02)[0]
    file_blocks = struct.unpack_from("<H", data, 0x0C)[0]
    num_fields = struct.unpack_from("<H", data, 0x21)[0]
    block_size = data[0x05] * 1024
    fields = [(data[0x78 + i * 2], data[0x79 + i * 2]) for i in range(num_fields)]
    idx = data.find(b"\x00\x01\x00\x02\x00\x03\x00", 0x80)
    if idx == -1:
        raise ValueError(f"field names not found in {path}")
    parts = [s for s in data[0x80:idx + 1].split(b"\x00") if s]
    names = [p.decode("latin-1") for p in parts[-num_fields:]]
    if len(names) < num_fields:
        raise ValueError(f"only {len(names)} of {num_fields} field names in {path}")

    def decode(ftype, raw):
        if not any(raw):
            return ""
        if ftype == ALPHA:
            return raw.split(b"\x00")[0].decode("cp1252", "replace").rstrip()
        if ftype in (LONGINT, AUTOINC, DATE, TIME):
            n = struct.unpack(">I", raw[:4])[0]
            return n - 0x80000000 if n & 0x80000000 else None
        if ftype == SHORTINT:
            n = struct.unpack(">H", raw[:2])[0]
            return n - 0x8000 if n & 0x8000 else None
        if ftype == LOGICAL:
            return bool(raw[0] & 0x7F)
        return raw.hex()

    rows = []
    for b in range(file_blocks):
        base = header_size + b * block_size
        if base + 6 > len(data):
            break
        _next, _blk, add_size = struct.unpack_from("<hhh", data, base)
        if add_size < 0:
            continue
        for r in range(add_size // record_size + 1):
            rec = data[base + 6 + r * record_size: base + 6 + (r + 1) * record_size]
            if len(rec) < record_size:
                continue
            vals, pos = [], 0
            for ftype, fsize in fields:
                vals.append(decode(ftype, rec[pos:pos + fsize]))
                pos += fsize
            rows.append(vals)
    return names, rows


def paradox_ts(hexval):
    """Paradox TIMESTAMP (8 bytes as hex) -> datetime, or None."""
    if not hexval or len(hexval) != 16:
        return None
    b = bytearray(bytes.fromhex(hexval))
    b[0] ^= 0x80
    ms = struct.unpack(">d", bytes(b))[0]
    try:
        return dt.datetime(1, 1, 1) + dt.timedelta(milliseconds=ms) - dt.timedelta(days=1)
    except (OverflowError, ValueError):
        return None


def read_stamps(path):
    """{row id: (stamp, file, artist, title, duration_s)} for rows with a real stamp."""
    names, rows = read_table(path)
    i_id, i_file, i_ts = names.index("Id"), names.index("Nome ficheiro"), names.index("LastDateTime")
    i_art, i_tit = names.index("Interprete"), names.index("Tema")
    i_ms = names.index("Tempo MS") if "Tempo MS" in names else None
    out = {}
    for r in rows:
        t = paradox_ts(r[i_ts])
        if t is None or t.year < 2000:
            continue
        ms = r[i_ms] if i_ms is not None and isinstance(r[i_ms], int) else None
        out[r[i_id]] = (t, r[i_file], r[i_art], r[i_tit], round(ms / 1000, 1) if ms else "")
    return out


# --- output ----------------------------------------------------------------------- #
def day_file(out, day):
    return os.path.join(out, f"{day:%Y}", f"{day:%m}", f"adr_plays_{day:%Y%m%d}.csv")


def append_plays(out, plays):
    """plays: [(stamp, kind, file, artist, title, dur, seen_at)] -> daily CSVs."""
    by_day = {}
    for p in sorted(plays):
        by_day.setdefault(p[0].date(), []).append(p)
    for day, ps in by_day.items():
        path = day_file(out, day)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        new = not os.path.exists(path)
        with open(path, "a", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            if new:
                w.writerow(COLUMNS)
            for t, kind, fich, art, tit, dur, seen in ps:
                w.writerow([t.isoformat(sep=" ", timespec="milliseconds"), kind, fich, art, tit, dur,
                            seen.isoformat(sep=" ", timespec="seconds")])


def load_state(out):
    p = os.path.join(out, "state.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    return {tbl: {int(k): dt.datetime.fromisoformat(v) for k, v in d.items()} for tbl, d in raw.items()}


def save_state(out, state):
    p = os.path.join(out, "state.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({tbl: {str(k): v.isoformat() for k, v in d.items()} for tbl, d in state.items()}, f)
    os.replace(tmp, p)


def log(out, msg):
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    if sys.stdout:   # None under pythonw
        print(line, flush=True)
    with open(os.path.join(out, "monitor.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def single_instance(out):
    """Hold a lock on <out>\\monitor.lock for the life of the process. Returns the
    open file (keep it), or None if another copy already holds it."""
    f = open(os.path.join(out, "monitor.lock"), "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


# --- commands --------------------------------------------------------------------- #
def poll(data_dir, tables, state, first_run):
    """Read the given tables; return new plays and update state in place."""
    now = dt.datetime.now()
    plays = []
    for tbl, kind in tables.items():
        stamps = read_stamps(os.path.join(data_dir, tbl))
        old = state.setdefault(tbl, {})
        for rid, (t, fich, art, tit, dur) in stamps.items():
            prev = old.get(rid)
            if prev is not None and t <= prev:
                continue
            old[rid] = t
            if prev is None and first_run and t < now - FIRST_RUN_BACK:
                continue   # an old last-play, not something we just saw happen
            plays.append((t, kind, fich, art, tit, dur, now))
    return plays


def cmd_run(args):
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    lock = single_instance(out)
    if lock is None:
        if sys.stdout:
            print(f"Already running for {out}; nothing to do.")
        return
    if not args.once:   # lets install.bat stop the running copy before updating it
        with open(os.path.join(out, "monitor.pid"), "w") as f:
            f.write(str(os.getpid()))
    state = load_state(out)
    first = state is None
    state = state or {}
    log(out, f"started (pid {os.getpid()}): reading {args.data} every {args.interval:g}s"
             + (" — first run: keeping only stamps from the last 24 h" if first else ""))
    n, total, errors, last_beat = 0, 0, 0, time.monotonic()
    while True:
        tables = dict(FAST, **(SLOW if n % 4 == 0 else {}))
        try:
            plays = poll(args.data, tables, state, first and n == 0)
            if plays:
                append_plays(out, plays)
                total += len(plays)
                if sys.stdout:
                    for t, kind, fich, *_ in sorted(plays):
                        print(f"   {t:%Y-%m-%d %H:%M:%S.%f}"[:-3] + f"  {kind:6} {fich}", flush=True)
            save_state(out, state)
            if errors:
                log(out, f"reading works again after {errors} failed poll(s)")
            errors = 0
        except Exception as ex:   # share hiccup, file mid-write: try again next poll
            errors += 1
            if errors in (1, 10) or errors % 240 == 0:
                log(out, f"poll failed ({errors} in a row): {type(ex).__name__}: {ex}")
        n += 1
        if args.once:
            log(out, f"done: {total} play(s) logged" + (" — READING ADR FAILED" if errors else ""))
            sys.exit(1 if errors else 0)
        if time.monotonic() - last_beat >= 3600:
            log(out, f"alive: {total} play(s) logged since start")
            last_beat = time.monotonic()
        time.sleep(args.interval)


def cmd_report(args):
    day = dt.date.fromisoformat(args.date)
    path = day_file(args.out, day)
    if not os.path.exists(path):
        raise SystemExit(f"No log for {day}: {path}")
    with open(path, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    hours = [args.hour] if args.hour is not None else sorted({int(r["adr_time"][11:13]) for r in rows})
    for h in hours:
        hr = [r for r in rows if int(r["adr_time"][11:13]) == h]
        music = [r for r in hr if r["kind"] == "music"]
        print(f"== {day} {h:02d}h: {len(hr)} plays, {len(music)} from the music library")
        for r in sorted(hr, key=lambda r: r["adr_time"]):
            print(f"   {r['adr_time'][11:23]}  {r['kind']:6} {r['file']}")
        # songs from the library after the hour's opening minutes = the playlist was on air
        late = [r for r in music if r["adr_time"][14:16] >= "05"]
        if len(late) >= 3:
            print(f"   -> {len(late)} library songs after :05: the auto-play playlist filled this hour")


def load_settings():
    """settings.json next to this file (written by install.bat) overrides the defaults:
    {"data": "...", "out": "...", "interval": 15}."""
    global DEFAULT_DATA, DEFAULT_OUT, DEFAULT_INTERVAL
    p = os.path.join(HERE, "settings.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8-sig") as f:
            s = json.load(f)
        DEFAULT_DATA = s.get("data", DEFAULT_DATA)
        DEFAULT_OUT = s.get("out", DEFAULT_OUT)
        DEFAULT_INTERVAL = float(s.get("interval", DEFAULT_INTERVAL))


DEFAULT_INTERVAL = 15.0


def main():
    load_settings()
    ap = argparse.ArgumentParser(description="As-played log from ADR's last-played stamps.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--data", default=DEFAULT_DATA, help=f"ADR's DATA folder (default {DEFAULT_DATA})")
    p.add_argument("--out", default=DEFAULT_OUT, help=f"where the logs go (default {DEFAULT_OUT})")
    p.add_argument("--interval", type=float, default=DEFAULT_INTERVAL, help="seconds between polls")
    p.add_argument("--once", action="store_true", help="poll once and exit (for testing)")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("report")
    p.add_argument("date"); p.add_argument("hour", nargs="?", type=int)
    p.add_argument("--out", default=DEFAULT_OUT)
    p.set_defaults(fn=cmd_report)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
