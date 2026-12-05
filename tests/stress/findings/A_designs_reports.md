# Agent A: sections 1 (designs, motors) and 5 (reports, files)

S = this folder. Counts: 3 crash, 3 message, 3 cosmetic, 0 wrong result.

## Crash
- A1 Truncated .ork zip: traceback `zipfile.BadZipFile` from ork.py load_xml (`--info S/broken/truncated.ork`, also zip_trunc_tail.ork, zip_header_only.ork). Only ET.ParseError is turned into OrkError.
- A2 Corrupt zip data / truncated or bad gzip .ork: tracebacks `zlib.error` (zip_bitflip.ork, gz_bad.ork) and `EOFError` (gz_trunc.ork). Evidence S/binfo.
- A3 Output folder path of ~215+ characters crashes after the whole study: 259 chars -> report.py:1153 os.makedirs WinError 206; 237 chars -> report.py:1031 _png open() FileNotFoundError, half-written folder. 214 chars works. Evidence S/out/long.log, S/out/long238.log.

## Misleading or missing message
- A4 Corrupt/garbage/empty .eng given with --motors is skipped silently; result is a GENERIC curve and a hint to update the motor database (S/routes/corrupt_only.txt, garbage_only.txt). Missing paths do warn.
- A5 A user .eng (or --motor) of the wrong diameter is dropped silently and the message blames the database (`single_motor.ork --motors examples/demo_D12_approx.eng --motor D12`; `--motor C6` on demo_cluster).
- A6 A mount with no motor in the chosen configuration is dropped silently (S/broken/mount_nomotor_one.ork).

## Cosmetic
- A7 Configurations listed by uuid only, so --config by number is guesswork (Houdiniv5 has three).
- A8 `--config ""` and `--motor ""` silently ignored; non-numeric `<diameter>abc</diameter>` read without a message; motors with a configid not matching the declared configuration accepted, configuration named "deadbeef".
- A9 Final "Report:" path printed as `Fus?e test ? ? ??` for accented/CJK folders when stdout is redirected (folder itself correct).

## Checked and fine
--info on 2 examples, 17 stress, 10 Downloads designs; clear errors for not-XML, empty, zip without rocket, non-OpenRocket XML, truncated XML, no mounts, empty configuration, unknown motor, blank designation, missing file; --config by number/id/name and bad values listed; every thrust-curve route (own .eng, fingerprint, database, loose match + warning, other maker + warning, guessed + warning in report); --no-motor-database, --motor, missing --motors path; all 134 report.html parse, all PNGs valid; all 4 chart views for 127 reports with chart data (7 old reports without chart data are told to re-run); output folders with spaces/accents/CJK; runs.csv columns match settings (weather_member only for ensembles; descent columns only with a recovery device and not with --no-descent).

## Not done
GUI overwrite confirmation (GUI-only); real Tk Reports tab (logic reproduced without window); --update-motors (changes the project database); --weather advanced (network); default results/ output; corrupt .rse; read-only output folders; only 10 Downloads designs.
