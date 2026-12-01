# waveform_argparse.py: performance and YouTube improvements

> **BLUF:** Fix correctness and quality first (Option A), then add YouTube
> metadata outputs (Option C). Speed-ups (Option B) need a profile before
> anything changes: by the README's own numbers the render already runs at
> about 90% of the hardware encoder's limit, so the realistic gain is about
> 10–20%. A 1440p upload (Option D) gives the biggest visible quality gain,
> but costs render time and makes motion smoothness worse unless the
> supersample cap is raised.

## Alternatives Considered

### Option A: Quality and correctness fixes (recommended first)

- **Color tagging and range (verified in a scratch test).** Slides go
  through JPEG intermediates in
  [compose_slide](waveform_slideshow_custom_text_and_backgrounds/waveform_argparse.py#L353-L392).
  The VideoToolbox output then comes out as full-range (`yuvj420p`/`pc`)
  BT.601, with primaries and transfer marked `unknown`. A player that
  assumes BT.709 decodes source `#20c040` as `#11a939`, a visible green
  shift. Fix: convert explicitly to BT.709 limited range at the final
  `format=` and tag the encode with `-colorspace bt709 -color_primaries bt709
  -color_trc bt709 -color_range tv`.
- **One lossy generation fewer.** The fg/bg JPEGs at `-q:v 2` are a lossy
  step that isn't needed. Composing directly from the source in one ffmpeg
  call is also faster: one process instead of two per image.
- **Bitrate.** The `6M` default is below YouTube's recommended 8 Mbps for
  1080p30 SDR. VideoToolbox H.264 needs more bits than x264 for the same
  quality. Suggest 10–12M, or `vt_hevc`.
- **Help text out of sync with the code.** `--bar-style` (default glass, but
  the README says blur), `--bar-tint-alpha` (0.75 vs 0.6),
  `--glass-tint-alpha` (0.6, help says 0.25), `--end-screen` (10, help says
  20) and `--title-card-duration` (6, help says 4).
- **Loudness target.** YouTube turns loud tracks down but never turns quiet
  ones up, so -16 LUFS plays about 2 dB quieter than other videos. Suggest
  -14 for the video's track and keep -16 for the saved podcast file.

### Option B: Pure speed-ups (measure before changing anything)

- **Profile first:** time one segment with `-f null -` (no encoder) against
  the real encode. If the two are close, the encoder is the bottleneck and
  only the encoder settings below can help.
- `h264_videotoolbox -prio_speed 1` (available in the installed ffmpeg 8.0).
  [⚠️ UNVERIFIED] effect on speed and quality on the M2.
- Merge the two ffmpeg calls in `compose_slide` (shared with Option A).
- The supersampled zoom (each frame cropped from a 4× source and scaled back
  down) is probably the largest CPU cost. A 3× supersample, with an A/B check
  for visible jitter, may be acceptable. [⚠️ UNVERIFIED]
- Small items: `fit_bar_text` can start up to 40 ffmpeg runs, and
  `prepare_glass` runs about 1 s of pure Python. Both are one-off costs and
  low value.
- Fail fast: when one segment fails, `die()` inside the executor waits for
  every other running ffmpeg process to finish before exiting.

### Option C: YouTube discoverability outputs (cheap, high value)

- **Chapters file:** write `<output>.chapters.txt` (`0:00 Intro`,
  `0:44 one`, …) from the `--multi-text` windows, ready to paste into the
  video description. YouTube needs the first chapter at 0:00, at least 3
  chapters and at least 10 s per chapter.
- **Thumbnail:** export a 1280×720 JPEG under 2 MB (title card composited on
  a chosen slide), via an optional `--thumbnail` flag.
- **Shorter intro:** the 6 s title card is a retention risk in the first
  30 s. Suggest 3 s.

### Option D: Larger features (each its own task)

- **1440p upload:** videos uploaded at 1440p or higher get YouTube's
  higher-quality VP9/AV1 encodes, even for viewers watching at 1080p. The
  `--width/--height` options already allow it, but `MAX_SUPERSAMPLE_WIDTH`
  then caps the supersample at 3, below the "smooth at ≥4" threshold. Render
  time grows about 1.8×.
- **Audio visualizer:** a subtle waveform or spectrum in the bar
  (`showwaves`/`showfreqs`). The repo is named after a waveform, but the
  script doesn't draw one.
- **Captions:** an SRT file from Whisper. This adds an external dependency
  (the script is standard-library only today).
- **Shorts:** vertical 1080×1920 cuts of chosen time ranges.
