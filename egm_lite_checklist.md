# EGM-Lite checklist: 1440p and quality fixes for waveform_argparse.py

**Task:** Improve the output quality of
[waveform_argparse.py](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py)
for YouTube. The work covers correct BT.709 color, one lossy step fewer, a
1440p default with YouTube's recommended bitrate, pixel sizes that follow the
resolution, zoom without jitter at 1440p, -14 LUFS for the video's audio, and
docs that match the code.

**Review baseline:** commit `25c7aab`. The working tree was clean except for
the untracked `egm_lite_alternatives.md` and `egm_lite_checklist.md`, which are
not part of the review input.

All `L…` links below point into `waveform_argparse.py` unless they name another
file.

## Change targets

### Color and slide composition

- [x] **Compose each slide in one ffmpeg call** in
  [compose_slide](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L353-L392),
  with exactly one RGB→YUV conversion, done explicitly. *(spec review fix 1)*
  The filter order is:
  1. Decode the source; swscale reads its own tags, so a JPEG's full-range
     BT.601 is honored.
  2. `format=rgb24` drops alpha, the same way the JPEG step did.
  3. `split` into fg scale and bg scale+boxblur.
  4. `overlay=format=gbrp`.
  5. `scale=out_color_matrix=bt709:out_range=tv`, then `format=yuv444p`.
     This is the single explicit conversion.
  6. `eq` and `vignette` from `look_filters`.
  7. `format=yuv420p`.
  8. `setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv`.
  9. Write the raw still to MKV.
  - Update the docstring, which promises "pixel-identical" output.
  - Remove `JPEG_QUALITY`
    ([L63-L64](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L63-L64)).
- [x] **`--force-rgba` is kept but has no effect.** *(spec review fix 5)*
  - Its only use was the fg overlay format
    ([L385](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L385)),
    and that layer never had alpha after the JPEG step.
  - The flag stays so existing commands keep working. Its help and the README
    say it has no effect and is kept for compatibility.
- [x] **Tag the encoded stream as BT.709** in
  [segment_command](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1431-L1432).
  - Add
    `-colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv`
    for all encoders.
  - The join uses `-c copy`, so the tags carry through.
- [x] **Keep BT.709 through the segment graph.**
  [⚠️ UNVERIFIED] It isn't confirmed that the format conversions ffmpeg 8.0
  inserts automatically keep BT.709 limited range around:
  - `zoompan`;
  - the RGBA overlays (logo, title card, solid bar);
  - the `gbrp` glass chain
    ([L969-L988](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L969-L988));
  - `drawtext`.

  First check: the E2 variants. Only if a variant fails: add an explicit
  `scale=out_color_matrix=bt709:out_range=tv` before the `format=yuv420p`
  that follows the failing RGB/GBR stage.
- [x] **Remove leftover references to the JPEG step.** *(spec review fix 10)*
  - The memory comment "Two short single-frame ffmpeg runs"
    ([L453](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L453)).
  - The temp-dir prefix `wave_jpeg_`
    ([L1761](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1761)).

### Resolution, bitrate and supersampling

- [x] **Make 2560×1440 the default resolution**
  ([L1529-L1530](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1529-L1530)).
- [x] **Add `--bitrate auto` as the default**
  ([L1570](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1570)).
  *(spec review fix 7)*
  - It resolves in `make_settings` by output height:

    | Output height | Bitrate |
    |---|---|
    | ≥ 2160 | 40M |
    | ≥ 1440 | 16M |
    | otherwise | 8M |

    These are YouTube's SDR recommendations at 24–30 fps.
  - An explicit value overrides it. `--bitrate ""` still selects CRF.
- [x] **Supersampling floor of 4× up to 1440p.** *(spec review fix 3)*
  - Add `MIN_AUTO_SUPERSAMPLE = 4` and `MAX_FLOOR_SUPERSAMPLE_WIDTH = 10240`.
  - New rule in `Settings.supersample`
    ([L198-L203](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L198-L203)):
    `cap = 7680 // width`. If `width * 4 <= 10240`, the cap becomes
    `max(4, cap)`. The effective value is `min(zoom_supersample, cap)`.

    | Output | Supersample |
    |---|---|
    | 1080p | 4× (unchanged) |
    | 1440p | 4× (was 3×) |
    | 4K | 2× (unchanged) |
    | 8K | 1× (unchanged) |
  - An explicit `--zoom-supersample` below the cap is still honored.

### Pixel sizes that follow the resolution

- [x] **Argument defaults become `None`** and are resolved in
  [make_settings](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1675-L1741).
  *(spec review fix 6)*
  - The scale factor is `px = height / 1080`.
  - Scaled flags and their 1080p defaults:
    - `--bar-height` 120
    - `--text-size` 114
    - `--glass-inset` 16
    - `--glass-refraction` 28
    - `--bar-blur` 20
    - `--blur` 10
    - `--glass-blur` 4 (stays a float)
  - The check is `is None`, so an explicit `0` still turns a feature off.
  - Integer defaults are rounded and given a minimum of 1 only when they come
    from scaling.
  - `--glass-refraction` is still clamped to 0..127.
  - `default_logo_size`
    ([L1668-L1672](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1668-L1672))
    scales its `20` margin, its `40` threshold and `LOGO_SIZE` by the same
    factor.
- [x] **Scale the fixed pixel constants by `px_scale`, stored on `Settings`.**
  - `TEXT_BORDER` and `TEXT_MIN_GAP`: `build_drawtext_options`,
    `measure_text` and `fit_bar_text` take a `border` (and `min_gap`)
    parameter.
  - `LOGO_MARGIN`
    ([L1250](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1250),
    [L1255](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1255)).
  - `GLASS_SHADOW` spread and offset
    ([L906](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L906),
    [L963](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L963)):
    both places use the same scaled values from one helper.
  - In `prepare_glass`
    ([L874-L902](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L874-L902)):
    the bevel minimum `6`, the rim line `1.2`/`1.4` and the glow falloff `7`.

- [x] **Fix the glass bar failing on odd refraction values** (a bug that
  predates this work, found while implementing; you approved option 1).
  - Symptom: an odd `--glass-refraction` (e.g. 27 at 1080p, or 37, the
    scaled 1440p default) makes `fillborders` fail with "Failed to configure
    input pad".
  - Fix: in
    [prepare_glass](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L893-L897),
    round the capture area's top and left down to even pixels and its width
    and height up to even, so the YUV 4:2:0 crops line up.
  - Verify: rerun the original repro (1080p `--glass-refraction 27`) and E1
    at the 1440p default.

- [x] **Fix the pulse logo effect crashing at some logo sizes** (a bug that
  predates this work; you approved it as a fix).
  - Symptom: glass/pulse at 1080p fails in the original script; blur/pulse
    and solid/pulse fail at 1440p.
  - First find the cause, then fix it in `logo_filter` / `prepare_logo`.
  - Verify: the same matrix of bar styles × pulse at 1080p and 1440p exits 0.
- [x] **E3 outcome accepted as option A** (you decided): keep 4×, which is no
  regression from today. Add a TODO to the README describing the measured
  residual jitter and the true sub-pixel zoom as future work.

### Audio

- [x] **Encode the video's audio at -14 LUFS** and keep the saved podcast
  file at `--audio-target-lufs` (-16), in
  [prepare_audio](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1499-L1517).
  - Add `--audio-video-lufs` (default -14).
  - A second `enhance_audio.enhance` pass on the original input uses
    `dataclasses.replace(opts, target_lufs=...)`.
  - When the two targets are equal, reuse the first result.
  - `--no-audio-enhance` is unchanged.
  - No change to `enhance_audio.py`.

### Docs

- [x] **Make the help text match the real defaults**
  ([L1534-L1576](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1534-L1576)).
  *(spec review fix 4)*
  - `--bar-style` glass
  - `--glass-tint-alpha` 0.6
  - `--end-screen` 10
  - `--title-card-duration` 6
  - pixel flags read "scaled with the height"
  - `--bitrate` auto (with its tiers)
  - `--width`/`--height` 2560/1440
  - `--zoom-supersample`: the floor rule
    ([L1550](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1550))
  - `--logo-size`
    ([L1562](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1562))
  - `--force-rgba`: no effect
  - Docstrings that mention the 7680-px cap
    ([L200](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L200),
    [L662-L663](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L662-L663)).
- [x] **Update [README.md](waveform_slideshow_custom_text_and_backgrounds/README.md):**
  - argument tables
  - pixel scaling
  - `--bitrate auto`
  - `--audio-video-lufs`
  - the supersample floor
  - `--force-rgba`
  - "How it works" step 1 (no JPEG)
  - a note on BT.709 output
  - stale defaults
  - Performance notes for 1440p

## Verification

There's no test suite in the repo. Verification is a syntax check plus the
empirical renders below, run in the session scratchpad.

- [x] `python3 -m py_compile waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py`
- [x] **E1: smoke test.** *(spec review fix 9)*
  - Inputs:
    - 6 generated images (detailed `testsrc2`, plus one portrait and one PNG
      with alpha);
    - a 40 s `sine`+`anoisesrc` audio track.
  - Renders:
    - at the 1440p default, one each with the glass, blur and solid bar
      styles;
    - the logo effects glow, pulse and ring;
    - with a title card;
    - once at 1080p.
  - Pass:
    - every run exits 0;
    - `ffprobe` shows the expected size and BT.709 limited tags;
    - the printed command contains `-b:v 16M` (or `8M`);
    - the stream bitrate is within 50–110% of the target.
- [x] **E2: color accuracy.** *(spec review fix 2)*
  - Variants:
    - (a) a solid `#20c040` PNG with no look effects and no zoom;
    - (b) the same as a JPEG;
    - (c) the default look with zoom on, compared with a reference: the same
      source graded in the new order by a separate ffmpeg command;
    - (d) the solid bar, sampled against `--bar-color` converted with BT.709;
    - (e) the bar text color `#ffb000`, sampled inside a glyph.
  - Pass: every channel within ±3, plus BT.709/tv tags on the slide still
    (checked with `ffprobe`).
- [x] **E3: zoom smoothness at 1440p** — FAILED its pass criterion (and so does the original script at 1080p); outcome accepted as option A, TODO in the README. (the [⏳ ACK] risk). *(spec review fix 9)*
  - Source: a still with one sharp vertical black/white edge.
  - Per frame, the average brightness (`signalstats` YAVG) of a crop across
    the edge gives the edge's position to a fraction of a pixel.
  - Pass:
    - all frame-to-frame changes have the same sign;
    - each change differs from the median change by at most 0.3 px.
  - Run for `in`, `out`, `pan`, and a corner zoom from `mix` with a fixed
    seed.
  - Run each at the 4× floor, and once at `--zoom-supersample 3` for
    comparison.
- [x] **E4: memory at 1440p.** *(spec review fix 9)*
  - Method:
    - sample the RSS of every `ffmpeg` process every 0.5 s with `ps`;
    - record `vm_stat` swapouts before and after.
  - Pass:
    - the peak per process stays at or below the `render_video` estimate
      ([L1485](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L1485));
    - there are no new swapouts.
- [x] **E5: audio loudness.** *(spec review fix 8)*
  - Pass:
    - the video's WAV before AAC is about -14 LUFS (±0.5) with true peak
      ≤ -1 dBTP;
    - the saved `_enhanced` file is about -16 LUFS (±0.5) with true peak
      ≤ -1 dBTP.
  - The final MP4's true peak is recorded for information.
    [⚠️ UNVERIFIED] If it is above -0.5 dBTP, the fallback is to run the
    video pass with a 0.5 dB lower ceiling.

## Implementation notes (exec, in progress)

- **Keep BT.709 through the segment graph:** E2 passed without the explicit
  `scale` fallback. However, ffmpeg 8 writes the frames' own color tags and
  ignores `-color_primaries`/`-color_trc` when frames say "unknown", and some
  graph filters drop those tags. So `setparams` (BT.709) is also applied at
  the end of the segment graph.
- **The slide conversion uses `flags=accurate_rnd+full_chroma_int`.** Without
  it, a solid PNG color was off by 5 levels; with it, by at most 3.
- **E2 results** (decoded as BT.709 limited range with accurate rounding):

  | Variant | Measured | Expected |
  |---|---|---|
  | PNG | `1ec03d` | `20c040` |
  | JPEG | `1fc13e` | `1fc13e` (the JPEG's own decode) |
  | Default look + zoom | `0ac72e` | `0ac72e` (reference) |
  | Solid bar | `ffb001` | `ffb000` |
  | Text | `feb101` | `ffb000` |
  | Glass (no tint) | `00d220` | green with saturation boost |

  The slide still and the MP4 carry full BT.709/tv tags.
- **E4:** peak RSS per ffmpeg process at 1440p is 1412 MB with 4× (1212 MB
  with 3×; the original script at 1440p used 1206 MB). With the title card:
  3731 MB (the original at 1440p: 3520 MB). No swapouts. The `render_video`
  estimate already undershot in the original script (~0.7 GB estimated vs
  0.85 GB measured at 1080p); not changed.
- **E5:** the saved file is at -16.0 LUFS / -7.8 dBTP and the MP4 at
  -14.0 LUFS / -6.0 dBTP. The test signal did not reach the limiter.
- **E1:** passes for:
  - glass + glow + title card at 1440p (tags OK, 14.3 Mb/s at a 16M target);
  - solid/ring and glass/none at 1440p (13.6 Mb/s);
  - glass at 1080p (7.2 Mb/s at an 8M target).

  The pulse effect failed with the blur and solid bars at 1440p (and glass at
  1080p in the original script).
  - Cause: for an odd logo size, the pulse canvas was padded by
    `2 * (margin // 2)`, which came out 1 px smaller than the crop window
    (`Invalid too big … size 553`).
  - Fixed by padding to exactly the crop size.
  - Now passes with glass, blur and solid at 1440p and 1080p, and without a
    bar.
- **E3 FAILED for every camera move at 3×, 4× and the original script at
  1080p** (frame-to-frame steps reverse direction; deviation up to 0.5–0.7 px).
  6× improves pan (p95 deviation 0.04 px, no reversals) but not zoom-in.
  Escalated.

## Risks and assumptions

- [⚠️ UNVERIFIED] **Automatic format conversions** in the segment graph keep
  BT.709 limited range. Checked by E2; the fallback is an explicit `scale`.
- [⏳ ACK] **4× supersampling at 1440p** removes jitter and fits in memory.
  Checked by E3 and E4.
- [⚠️ UNVERIFIED] **Width limits:** `zoompan`/`scale` accept 10240-px-wide
  frames. The first E1 render shows whether they do.
- [⚠️ UNVERIFIED] **AAC true-peak overshoot** at -14 LUFS. Checked by E5.
- **Visible change:** existing renders will look slightly different. You
  accepted this.

## Accepted CONTEST rationales

- **[11] No new tags for slide-still tag carry-through or the output color
  flags.** Both are checked directly: E1 checks the output tags with
  `ffprobe`, and E2 checks the slide-still tags and the pixels end to end.

## Excluded before review (agreed during planning)

- Thumbnails and chapters: dropped by you.
- Captions: YouTube generates them automatically.
- Shorts, the audio visualizer, the `-prio_speed` encoder option and other
  speed tuning.
- `fit_bar_text` ffmpeg run count, `prepare_glass` speed, and fail-fast
  shutdown when a segment fails.

---

### 🔍 Assumption Lifecycle Legend:

- `[⚠️ UNVERIFIED]`: Siloed external contract. Requires indisputable evidence
  to verify.
- `[⏳ ACK]`: Acknowledged assumption. Factual evidence unavailable; risk
  accepted and opaque-box empirical test strictly scheduled.
