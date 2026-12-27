# Digital VCD queries for agents

Use the offline CLI for simulation and Insight captures. No GUI or installation is required when running from source with `py -3 -m hqbuddy`. Use the explicit file path. Output is one JSON object. Rows follow columns in order.

- Known symptom and signal names: go straight to the event query. Predicate and clock signals are included automatically.
- Unknown names: use `hqbuddy -vcd sim.vcd --match valid` for a header-only substring search. Pass full paths if ambiguous. Unique leaf names can omit the bus range. Page names or summary with --offset and --limit (default 20, maximum 200).
- Unknown symptom: use `hqbuddy -vcd sim.vcd` for duration, changes, last values and first X/Z ticks. This scans the trace. Initial X values are common during reset. Check again with reset released.
- Input handshake: `hqbuddy -vcd sim.vcd --clock clk --pre --when "rst_n=1,valid=1,ready=0" --signals data,state`. Inspect held inputs just before the rising tick. The row tick labels the rising edge while the values precede it, so the sampled clock is 0. Omit --pre for settled outputs.
- Trigger: `hqbuddy -vcd capture.vcd --when "rose(trigger_event)" --signals state,data`. Without a clock each timestamp is a sample. Edges compare consecutive samples and require known 0 and 1.
- Unknown data: `hqbuddy -vcd sim.vcd --clock clk --when "rst_n=1,unknown(data)"`. Other predicates include fell(done), changed(state) and state=0x3.
- Snapshot: `hqbuddy -vcd sim.vcd --at 120 --signals data,state`. Use raw integer ticks. A request before the first tick reports only the lower bound to avoid scanning the entire trace. Multiply by timescale for physical time only when present.

Use --nth 2 for the second matching sample, including consecutive level matches. Context defaults to --before 4 --after 4 (combined maximum 200). For a table from the first rising edge use --clock clk --before 0 --after 15 --signals data. Select up to 64 signals. Values are binary strings with x/z preserved. Null means no recorded value. Intermediate changes within a tick are collapsed. A missing match is a successful query with matched=false. Exit 2 means a query or input error. Report the sampling mode and tick alongside findings.

For Python automation, iterate `hqbuddy.vcd.iter_vcd_samples(path, signals=["data", "ready"])` for settled (tick, values) pairs. Keys match the requested names. Dump initialization and aliases are supported. Read the timescale from the selected file. Insight X normalizes fractional periods in signals.vcd to integer femtosecond timestamps, rounding each absolute timestamp. The raw vendor file stays unchanged.
