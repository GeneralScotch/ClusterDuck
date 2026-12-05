# Section 4 Weather: findings (agent D)

Folder: C:/Users/jacke/AppData/Local/Temp/claude/s/972587744402/scratchpad/stress/D_weather
Helpers: fake.py (fake Open-Meteo / Wyoming service + in-process CLI runner; modes ok, netdown, timeout, garbage, empty,
http429, rawnet, rawtimeout, incomplete, badstatus, jsonlist, jsonnull, jsonerr, notimes, nostation, noglobal, ukvblank, allmissing),
r.sh (one run: `r.sh NAME MODE design args...`, -n 20 --no-breakdown), localnet.py (REAL wd.fetch against a misbehaving
127.0.0.1 server, no internet), hi_alt.py (profile smoothness above the data top), agl_msl.py. Logs: logs/*.log, outputs: out/*,
test files: csv/ lv/ sv/ pg/.
Command pattern for the fake runs: `python fake.py ok -- <design.ork> <options> -n 20 --no-breakdown -o out/<name>`;
real runs: `python fake.py real -- ...` (same, real downloader).

## 1. Findings

### D1  crash  A truncated or malformed HTTP answer gives a traceback (http.client.IncompleteRead / BadStatusLine)
`weatherdata.fetch` only catches HTTPError, URLError, OSError and ValueError, and the CLI only catches ValueError/OSError.
`http.client.IncompleteRead` (body shorter than Content-Length: a flaky connection) and `BadStatusLine` derive from
`http.client.HTTPException`, so they escape as a traceback.
Reproduce (real fetch, local server 127.0.0.1 that sends 10 bytes of a 5000-byte body; no internet):
`python localnet.py truncated -- examples/stress/single_motor.ork --weather advanced --site mrc -n 5 --no-breakdown -o out/ln_trunc`
Expected: "Error: could not reach ...". Observed traceback, last lines:
```
  File ".../http/client.py", line 644, in _safe_read
    raise IncompleteRead(data, amt-len(data))
http.client.IncompleteRead: IncompleteRead(10 bytes read, 4990 more expected)
```
Same for a fake get raising BadStatusLine (`python fake.py badstatus -- ...`).
Evidence: logs/localnet_truncated.log, logs/x_incomplete.log, logs/x_badstatus.log. Suggested fix point: catch http.client.HTTPException in fetch().

### D2  crash  Hand-edited/damaged weather.json with a wrong-typed `elevation` or `data_top` gives a traceback
`load()` catches (OSError, ValueError, KeyError, TypeError) only while building the objects; `elevation` and `data_top` are not
type-checked, so the failure surfaces later in cli.advanced_weather (`abs(settings.altitude - elevation)`) or Advanced.top().
Reproduce: sv/strelev.json (`"elevation":"high"`), sv/strtop.json (`"data_top":"x"`):
`python fake.py ok -- examples/stress/single_motor.ork --weather advanced --weather-source saved --weather-file sv/strelev.json -n 20 --no-breakdown -o out/x`
Expected: "could not be read as saved weather". Observed:
```
    elif abs(settings.altitude - elevation) > 100:
TypeError: unsupported operand type(s) for -: 'float' and 'str'
```
(strtop: `TypeError: unsupported operand type(s) for -: 'str' and 'float'`.) Evidence: logs/s_strelev.log, logs/s_strtop.log.
Low likelihood (needs a damaged file), but a "corrupt weather.json" is explicitly in the plan.

### D3  wrong result  Custom CSV accepts a negative wind speed and silently reverses the wind
`read_custom` has no sign check on `wind_speed_ms` (multilayer `--wind-levels` refuses negatives). Row `0,10,-3,270`
means 3 m/s blowing the other way (from 90 deg); no warning.
Reproduce: csv/neg_speed.csv: `python fake.py ok -- examples/stress/single_motor.ork --weather advanced --weather-source custom --weather-file csv/neg_speed.csv -n 20 --no-breakdown -o out/c_neg_speed`
Expected: error like multilayer's "speed ... must not be negative". Observed: runs normally (logs/c_neg_speed.log, exit 0).
Related minor: `wind_from_deg` values outside 0-360 (-90, 450) are accepted (harmless, they wrap).

### D4  misleading or missing message  Weather options are silently ignored unless `--weather advanced` is also given
`--weather-source ensemble --site mrc` (or `--weather-file day.csv`) without `--weather advanced` flies basic weather
(auto -> basic), exit 0, no download, no note. The run header says "wind 3 m/s from 270 deg". Likewise `--weather basic
--weather-source ensemble`, `--weather multilayer --weather-source forecast --site mrc`, and `--weather advanced --wind-levels ...`
(ignored without a note; only `--wind` gets "Note: --wind not used").
Reproduce: `python fake.py ok -- examples/stress/single_motor.ork --weather-source ensemble --site mrc -n 20 --no-breakdown -o out/o_auto_src_ens`
Evidence: logs/o_auto_src_ens.log, o_basic_src.log, o_multi_src.log, o_auto_file.log, o_adv_levels.log.
Expected: either `auto` choosing advanced when a source/site/file is given, or a "not used" note.

### D5  misleading message  Ensemble with fewer runs than members flies only the first n+1 members; report still says "51 members"
Real ECMWF download (out/real_ens, -n 20): runs.csv `weather_member` holds 21 distinct members (0..20); 30 members never fly,
no note, and the report's weather row says "ECMWF ensemble ... 51 members". With more runs than members (-n 120, 121 runs,
same cached download, out/real_ens120) members are reused cyclically: members 0-16 fly 3 runs, the other 34 fly 2 (uneven weights;
member 0 = the control gets the extra weight). No warning in either case.
Commands: `python fake.py real -- examples/stress/single_motor.ork --weather advanced --weather-source ensemble --site mrc --launch-date "2026-12-06 12:00" -n 20|120 --no-breakdown -o out/real_ens|real_ens120`
(Order of members follows the run number, so it is not a random sample either, but the code's `member = np.arange(n) % members` is deliberate.)

### D6  misleading message  A nonexistent --wind-levels file is reported as a bad typed level
`--wind-levels lv/nonexistent.csv` -> "--wind-levels: wind level 'lv/nonexistent.csv' should be altitude, speed, direction and, if
wanted, turbulence". Same when a CSV path is followed by typed levels (`--wind-levels lv/good.csv 0,3,270`; the path is then parsed as a level).
Expected "file not found" / "give either one CSV or typed levels". Evidence: logs/ml_e_nofile.log, ml_e_csv_plus_typed.log.

### D7  misleading message  Saved weather.json errors show raw Python text
Messages for damaged saved files: `could not be read as saved weather: 'members'` (missing key), `'NoneType' object is not
subscriptable` (JSON null), `list indices must be integers or slices, not str` (JSON list), `Request.__init__() got an unexpected
keyword argument 'bogus'`, `Permission denied: 'sv'` (a folder given). All end cleanly with exit 'Error:' (no traceback) apart from D2.
Evidence: logs/s_nomembers.log, s_jsonnull.log, s_jsonlist.log, s_badrequest.log, s_dir.log.

### D8  misleading message  Sounding station: any digits accepted, and a real "nonexistent station" test was inconclusive
- `--station 99999` and `--station 3354` (no leading zero) are accepted and sent to Wyoming; the heading is then only
  "balloon sounding" (no station name, since STATIONS has no entry). The README lists six UK stations.
- Real run with `--station 99999` (download 9): "Error: weather.uwyo.edu refused the request: Too Busy". The first real run of
  the nearest station (Watnall) also gave "Too Busy" (download 4) and then worked at the next attempt, so Wyoming's "Too Busy"
  is intermittent and I cannot tell whether a bad station ever gives a more useful message. With fake servers a bad station gives
  "no sounding table was found: the station may have no balloon for that time" (clear).
Evidence: logs/real_badstation.log, logs/real_snd.log, logs/st_99999.log, logs/st_00000.log, logs/n_nostation.log.

### D9  cosmetic  A negative first --wind-levels altitude cannot be typed
`--wind-levels -50,3,270 500,7,290` -> argparse "expected at least one argument" (the value looks like an option); `"--wind-levels= -50,3,270"`
gives "unrecognized arguments". A CSV with `-50,3,270` works (logs/ml_negalt_csv.log). Only matters for sites below sea level.

### D10  cosmetic  Custom CSV leniency and an obscure delimiter message
Accepted silently: rows with fewer or more cells than the header (csv/ragged.csv), a repeated column name
(`altitude_m,temperature_c,altitude_m`, csv/dup_col.csv; the later column overwrites), `altitude_m` only (standard air and calm,
csv/alt_only.csv). A semicolon-delimited file gives "the columns are ... altitude_m is required and 'altitude_m;temperature_c;...' is not one
of them" (csv/semicolon.csv), and a decimal comma gives "'3,5' is not a number" - correct but does not say "use commas".

### D11  cosmetic  No progress while a download hangs
Local server that never answers (localnet.py hang): the run prints "Downloading weather..." then nothing for 120 s (60 s timeout
for the UKV, then 60 s for the global model), then a clean error. Bounded, no hang, no traceback, but silent. Evidence: logs/localnet_hang.log.

### D12  cosmetic  Wording around the Florida default
- examples/demo_cluster.ork holds no launch site at all (plain-text .ork with no latitude/longitude), so advanced weather says
  "this weather needs the launch site: give --lat and --lon", not the Florida message. I made florida.ork (single_motor with 28.61, -80.60)
  to test the Florida refusal: refused for forecast, ensemble, past and sounding-by-site with
  "the design's launch site is OpenRocket's default, in Florida: give --lat and --lon"; neither message mentions `--site`.
- `--lat 28.5 --lon -80.5` (explicit Florida) is accepted, which is right.

## 2. Checked and fine
- Every model with every source ran and made a report: basic; multilayer (design levels, typed, CSV); advanced with forecast,
  ensemble, past, sounding, custom, saved, standard (logs/m_*.log, c_*.log, s_good.log). `advanced`+`standard` gives the same apogee as `basic` with no wind
  (16611 m nominal on high_altitude), a good consistency check.
- Weather chart present in the report for multilayer and advanced (incl. auto-multilayer from the design), absent for basic.
- All 8 --site fields: request coordinates equal the SITES table, runs complete (logs/site_*.log). `--site` with `--lat/--lon` refused; `--lat` alone refused.
- All 6 sounding stations: right station id and name in the heading (logs/st_*.log); nearest station for Twycross is Watnall;
  non-digit `--station abc` refused at parse time.
- Forecast model choice (real downloads): 1 day ahead = Met Office UKV 2 km with global model above 6 km; 3 days = Met Office global 10 km; 10 days = NOAA GFS
  (logs/real_fc_1d.log, real_fc_3d.log, real_fc_10d.log). 25 days ahead: clear error
  "NOAA GFS: api.open-meteo.com refused the request: Parameter 'start_hour' is out of allowed range from 2026-09-03 to 2026-12-20".
  UKV blank -> falls back to the global model with "not used: Met Office UKV 2 km: ..." in the report (out/ukvblank).
- Florida default refused (see D12); past before March 2022 refused ("past forecasts run from 2022-03-01 to today..."); past with no date, with a future date, with `--weather-model ukv` refused;
  ensemble for a past launch, `ecmwf` for a forecast, `ukv` for an ensemble, sounding for a future launch, forecast for a past time: all give a clear, specific error.
  Launch time 13:40 rounds to 14:00.
- Past date, ensemble, forecast and sounding real data parse and fly (apogee 1.75-1.80 km); real forecast and sounding profiles inspected: monotonic, plausible, no jump
  at the UKV/global join near 6 km.
- Cache: second identical run uses out/<x>/weather.json with no download ("Using the weather already saved ... (downloaded ...)"), `--weather-refresh` downloads again
  (real, download 7), a new time/site/source/model re-downloads, a corrupt, empty or JSON-list weather.json in the output folder is quietly replaced by a new download.
- No network: a fake get raising the same WeatherError the real fetch raises (unreachable, timeout, HTTP 429, garbage/HTML/empty body, JSON null/list/error object,
  no times) always ends with "Error: ..." and exit status, never a traceback or hang (logs/n_*.log, x_*.log). Real fetch against a local misbehaving server: HTTP 500, 429,
  HTML body, dropped connection, hung server all give clear errors (logs/localnet_a.log; only the truncated body fails, D1).
- Custom CSV: missing altitude column, unknown column, speed without direction, NaN/inf in any column, text cell, empty file, header-only file, duplicate altitudes, 0 K temperature,
  0 hPa pressure: all refused with a specific message naming the file and line. Unsorted rows are sorted; negative altitudes, blank cells, BOM and upper-case headers work.
- Saved weather.json: empty, corrupt, truncated, wrong version, empty/missing members, mismatched column lengths, NaN, reversed altitudes, negative temperature, text pressure,
  JSON null/list, missing/folder file all give "could not be read as saved weather" (D2 and D7 aside). A saved elevation far from the design's altitude gives the site-altitude warning.
- Multilayer `--wind-levels`: typed, `;`-separated, CSV (header and `#` comments allowed); refused: too few/many numbers, text, negative speed or turbulence, NaN/inf, duplicate altitude
  ("two wind levels are at 0 m"). Unsorted levels are sorted. `--launch-temp` outside -90..60 C and `--launch-pressure` outside 200..1100 hPa refused; -40 C/1050 hPa runs.
  Speeds of 300 m/s and directions of 720 or -90 are accepted without comment.
- `--altitude-ref agl` vs `msl`: levels 0 m/500 m at a 110 m site: msl gives 3.82 m/s at the site and holds 7 m/s above 390 m; agl gives 3.00 m/s at the site and 7 m/s from 500 m
  (agl_msl.py, logs/agl_msl.log); the design's saved level can be flipped with `--altitude-ref agl` (logs/ml_design_agl.log).
- Weather above the top of the data (high_altitude, apogee 16.6 km standard; the plan quotes 13.4 km, which is OpenRocket's figure, not what ClusterDuck gives for this design):
  real forecast (data to 29.9 km) and real sounding (28 km) cover the flight; data ending at 6 km (UKV only, global model unreachable) or at 3 km (CSV): wind is held at the last value,
  temperature and pressure fade linearly to the standard atmosphere over 3 km, all continuous at the top (hi_alt.py: no step above the data top larger than the neighbouring steps;
  logs/hi_alt_fake.log), and the report warns "flights climb to 18891 m above the site, past the end of the weather data at 5890 m; above it the wind is held constant" plus
  "no weather above 6000 m: ...". The Weather chart's height axis reaches above the median apogee in all cases (out/h_real_fc/weather.png, out/h_csv_short/weather.png).
  Note the warning does not mention the temperature fade, and holding the last wind to 84 km removes the jet stream when only UKV data are available (documented behaviour).
- Real sounding saved as 2566 points to 27983 m; sounding pages from a saved file (.html, .txt) work; pages with no table or one line are refused clearly.

## 3. Not done
- A true "nonexistent station" answer from Wyoming (D8): the download budget ran out, and both real Wyoming attempts in the last few minutes returned "Too Busy" at least once.
- Real 3-day/10-day downloads at a second site, past dates in 2022-03 (edge) and a past date near today: only the one past date (2025-06-10) was fetched. The 2022-03-01 00:00 edge
  passed the date check (fake service answered the wrong hour, so it is not evidence for the real archive).
- The Weather window/GUI forms (tests/test_weather.py already covers them); `--weather-file <https URL>` for a sounding (would fetch an arbitrary address; not exercised).
- Studies were -n 20 (n 120 for the ensemble); no 300-run weather studies, and the `--sweep`/breakdown extra studies were switched off (`--no-breakdown`) to save time.
- Clock-dependent cases (forecast exactly 48 h and 7 days ahead, sounding at 00 UTC boundaries) rely on tests/test_weather.py rather than reruns.
- Nothing in the project folder was edited. Importing clusterduck from my scripts may have refreshed __pycache__ files there.

## 4. Real downloads used: 10
1 forecast 2026-12-06 12:00 mrc (UKV + global); 2 ECMWF ensemble; 3 past 2025-06-10; 4 sounding nearest station (Wyoming "Too Busy", nothing returned);
5 forecast +3 days (Met Office global); 6 forecast +10 days (GFS); 7 `--weather-refresh` of #1; 8 sounding nearest station (Watnall, worked);
9 sounding `--station 99999` ("Too Busy"); 10 forecast +25 days (refused by Open-Meteo, clear message). Reruns using out/<x>/weather.json cost nothing.
