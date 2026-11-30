# Chart data

The project website's charts are drawn from the four tables here by `charts.py`, which uses only the
Python 3 standard library:

```
python3 data/charts/charts.py OUTDIR          # writes the seven SVG charts into OUTDIR
python3 data/charts/charts.py --sources       # which table each chart reads
```

The same tables always give the same SVG bytes. The tables hold exactly the values the charts plot, and
nothing else. They are numbers plus a few short words (clip, resolution, series name). All measurements were
made on the S905L board, and VMAF v0.6.1 was computed against the decoded source.

| table | columns | chart | from |
|---|---|---|---|
| `rd.csv` | `clip, resolution, series, setting, kbit_s, vmaf` | the four quality-against-bitrate charts | `REPORT.md` (600-frame clips), `TUNING.md` "Full-clip confirmation (600 frames)", `re/STICK-REPORT.md` section 6 |
| `stream60.csv` | `series, t_s, min, value, max` | the 60-minute stream | `STREAM.md` |
| `soak_1080.csv` | `series, t_s, min, value, max` | the 31-minute 1080p soak | `REPORT.md` "Sustained run" |
| `soak_720_ucodeb.csv` | `series, t_s, min, value, max` | the 5-minute 720p soak with ucode B | `FIRMWARE2.md` "Short soak" |

`rd.csv`:
- One row per encode.
- `series` is one of the following:
  - `hw_cbr` and `hw_cqp`: the hardware before tuning;
  - `x264_ultrafast`, `x264_superfast`, `x264_veryfast`, `x264_medium`;
  - CS:GO 1080p only: `tuned_cqp`, `tuned_cbr_qmax46`, `tuned_cbr_qmax40` and `before_cbr_qmax40`.
    `qmax` is the QP cap of the CBR run.
- `setting` is the CBR target in kbit/s, or the QP for constant-QP series.
- `kbit_s` is the actual video bitrate, and `vmaf` is the mean VMAF over the clip.

`stream60.csv`:
- `bitrate_1s_kbps`: the range (`min`, `max`) of the 1-second bitrate windows at the receiving side in each
  10-second bucket. `t_s` is the bucket's middle, in seconds of video.
- `bitrate_10s_kbps`: the 10-second windows.
- `lag_max_ms`: the encoder's largest lag behind the wall clock in each 10 seconds.

`soak_*.csv`:
- `run_end`: `t_s` is the wall-clock time of the last frame.
- `bitrate_kbps`, `qp` and `lag_s`: per bucket (10 s for the 1080p run, 2 s for the 720p run), the `min`, mean
  (`value`) and `max`. The series are, in order:
  - the 1-second bitrate windows (a sliding window of 30 frames, placed at its last frame);
  - the per-frame QP;
  - the lag behind real time (frame time minus (frame index + 1) / 30 s).
- `temp_c`, `henc_cpu_pct` (of one core) and `board_cpu_pct` (of the 4 cores): the 5-second samples. The
  sample taken after the encoder exited is dropped.

How they were made: a private step derived these tables from the runs' per-frame logs, receiver logs, CPU and
temperature samples, and the RD result table. Those logs are not published. Means and lags are rounded to 6
decimals. The rounding does not change the drawn charts.

Licence: `charts.py` and these tables are GPL-2.0-or-later, like the documentation they come from (see
`LICENSE`).
