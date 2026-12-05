# Section 6: window (GUI), driven from code with the window hidden

Scripts: ../gui_stress.py, ../gui_followup.py. Output: gui_results.txt, ../E_gui_console.txt.

## Findings
None. (Two harness mistakes on the first pass were re-run correctly: the memory reading and the replace-report case.)

## Checked and fine
- Import: all 19 designs under examples/ (2 examples + 17 stress) load in the Design tab, motors listed, 7 s in total.
- Cancel part-way through a 3,000-run study: status "Cancelled", process ends, Run button re-enabled, no partial report.
- Second run while one is going: Run button disabled, a direct second run() is ignored, the first finishes "Done".
- Replace an existing report: asked "Replace the report?"; answering no starts nothing, yes starts the run.
- Close the window during a run: asks "Stop the running simulation and close?", the simulation process ends.
- 20 runs in a row (n=20) all "Done"; window memory over 10 more runs 113 -> 108 MB (no growth).
- Weather settings: all 4 models x 7 sources give a summary and arguments without error; only advanced passes a source; the Weather window opens.
- Reports tab: 262 reports opened and stepped through 3 charts each, 0 problems (161 s).
- Resize: minimum size enforced at 1101x641; 3000x2000 clamped to the screen; all three tabs redraw.
- Find designs over the whole of OneDrive: 26 designs in 1.1 s, no duplicates, stop honoured within 0.4 s.

## Not done
- Visual check of layout at each size (no screenshots; checked for errors only).
- Typing into the form by keyboard; the Weather window's fields per model/source were not inspected widget by widget.
