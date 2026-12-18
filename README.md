# ADR play monitor

> **Replaced by [ADR monitor](https://github.com/TecnicaRuc/adr-monitor)** (December 2026), which does what this monitor and the ADR change monitor did, in one process. This repository is kept for reference; install `adr-monitor` instead.

ADR 4 has no play history we can read (its own log, `Log.DB`, stays empty), but every time it
plays a jingle or a song it writes the time into that file's row, to the millisecond. ADR only
keeps the *last* play of each file, so this monitor reads those tables every 15 seconds and
appends every new play to a daily CSV. It only reads ADR's files; it never writes to them.

What it can see:

| ADR table | what's in it | stamped? |
|---|---|---|
| `Jingles.DB` | program jingles (`PROG - ...`), station jingles (`JE_...`), separators (`CT0...`), hour signals (`SH..`), ad indicatives | yes |
| `Musica1.DB` | the auto-play music library: songs here mean the playlist was on air | yes |
| `Rm.DB`, `Spots.DB` | programs/replays, ads | no (watched in case that changes) |

Times are ADR's clock. The Rucrec recordings run about 9.7 s behind it (measured 2026-12-10).
If the same file plays twice within one 15 s poll, only the later play is logged.

## Install (any Windows PC that can open `\\10.0.0.3\adr4\DATA`)

Logged on as the user that is normally logged on there, open **PowerShell** and run:

```powershell
iwr https://raw.githubusercontent.com/TecnicaRuc/adr-play-monitor/main/install.bat -OutFile $env:TEMP\adrmon_install.bat; & $env:TEMP\adrmon_install.bat
```

or, in **cmd** (Windows 10 and later):

```bat
curl -L -o %TEMP%\adrmon_install.bat https://raw.githubusercontent.com/TecnicaRuc/adr-play-monitor/main/install.bat && %TEMP%\adrmon_install.bat
```

(Or copy this repository to the PC and double-click `install.bat`.) It:

1. finds Python 3.8+, or installs Python from python.org for that user only;
2. copies the monitor to `C:\ADR_Play_Monitor` and checks that ADR's database can be read;
3. creates the Task Scheduler task **ADR Play Monitor**, which starts the monitor every 5
   minutes without a window. A copy that's already running makes the new one exit at once, so
   it just keeps one copy alive: after a restart or a crash it's back within 5 minutes of the
   user logging on.

Run `install.bat` again to update; `install.bat uninstall` removes the task (the logs stay).

## Output

`C:\ADR_Play_Monitor\adr_plays\`:

- `YYYY\MM\adr_plays_YYYYMMDD.csv`: `adr_time, kind (jingle/music/rm/spot), file, artist, title, duration_s, seen_at`
- `monitor.log`: start, an hourly "alive" line, and read errors
- `state.json`: the last stamp seen per file, so a restart neither repeats nor loses plays

One hour at a glance:

```
python C:\ADR_Play_Monitor\adr_play_monitor.py report 2026-12-10 23
```

If more than two library songs play after :05, the report says the auto-play playlist filled
that hour, which means the show didn't air.
