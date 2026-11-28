# Changelog

Newest first. Dates are release dates.

ComfyUI's H3 layout changed shape once so far: `PackedLayout.__init__`
dropped its `frame_count` parameter along with the restriction that
rejected any keyframe anchor other than the first or last frame. That
landed in ComfyUI 0.34.0. Every release through 0.33.4 has the older
layout. Each entry below says which of the two it works with.

## 0.8.0 - 2026-11-28

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

Upscaling a finished chain, a second way to hold the previous clip, and
Geiru drop. Make the chain at a resolution your card can sample, then
upscale it without reopening the joins.

### Chaining

- **Masked hold.** A new `hold` setting on Motion Context. `pinned` is
  the old way and stays the default. `masked` writes the previous clip's
  frames straight into this clip's latent and locks them with a noise
  mask of 0, so nothing is redrawn and it costs no extra time. It needs
  `context_latent` wired, and Motion Context's new `latent` output wired
  into the sampler instead of the empty latent. Masked hold is Roycho's
  method, from seitanism's MultiRef.
- **Geiru drop.** One on/off switch on Motion Context. On, the previous
  clip's last 17 frames are skipped and the frames just before them are
  carried over, since H3's last frames come out slightly degraded. A new
  `geiru_drop` output carries the setting to Trim and Save Latent, so it
  is set in one place only. Trim then also cuts this clip's last 17
  frames, and Save Latent records it for Chain Upscale. From Roycho's
  Geiru Context.
- **sound_release** (masked hold, Geiru drop on). How gently the carried
  sound hands over to the new sound. Stops pops on noisy sound like water
  or wind. Default 12, 0 switches at once.
- **Trim `level_first_frame`** (on by default). H3 draws the first new
  frame after a pinned join about 5% too bright, so it flashed. Trim now
  brings that one frame to the brightness and color of the frame after
  it, area by area. Nothing is cut, so length and sync are unchanged.
- **Save Latent records the chain.** Optional `pin_frames`, `prompt` and
  `geiru_drop` inputs, written into the latent file, so Chain Upscale
  knows the pin, each clip's prompt and the Geiru drop without being
  told.
- **Load Latent** gains a `shot` output: the clip being made, counting
  from 1, for picking per-shot prompts or settings.

### Upscaling

- **H3 Chain Upscale (experimental).** One node, one panel, one clip per
  run. It reads each clip's low-res latent from the chain folder,
  upscales it in tiles sized from free VRAM, refines it with the
  previous clip's finished upscale held in its head with a noise mask of
  0 and noise shared across the overlap, saves its own upscale for the
  next clip, and decodes to PNG frames on disk. Every clip after the
  first is decoded with the previous clip's last steps in front of it,
  which stops the bright flash a cold start gave at each join. Stopped
  runs resume, finished clips are skipped, and redoing a clip marks the
  next one out of date.
- **Quick movie.** Upscaling never joins the movie; the panel's button
  does, once every clip is current. Each clip's video gets a keyframe
  exactly where the movie cuts it, so the movie is made by copying the
  clip videos, with nothing decoded or compressed again. A 4K movie takes
  seconds. Sound is rebuilt from the clips with a 20 ms fade at each cut,
  and matches the low-res chain's length.
- **Video settings.** H.264, H.265 or ProRes 422 HQ, with `crf`
  (default 14), `encoder_speed`, `audio_kbps` and GPU encoding on NVIDIA
  cards with a CPU fallback. The `quality` setting is gone. A wired
  `soundtrack` can replace the movie's sound.
- **Refine settings built in.** `sampler_name`, `start_noise` (default
  63) and `upscale_steps` (default 4) are on the node. The `sampler`,
  `sigmas` and `cfg` inputs are gone.
- **The panel.** Chain picker, a clip strip colored by state, one main
  button that does the next thing the chain needs, a player with join
  markers, frame stepping, join looping, slow motion, full view and frame
  drag, and folding Chain, Upscale, Refine and Video cards.
- **H3 Chain Prompt.** Hands each clip its recorded prompt, so clip 3 is
  refined with clip 3's prompt. The panel keeps it in step.
- **Make and upscale in one queue.** Wire Save Latent's `latent_path`
  into Chain Upscale and each clip is upscaled right after it is saved.
  `follow_save_latent` turns that off without unwiring.
- **Geiru drop is read from the chain.** Chains saved with Save Latent's
  `geiru_drop` wired need nothing set. `geiru_drop_last` is only for
  chains that do not record it, such as ones made with Roycho's Geiru
  Context Suite.
- **A second pass.** Chain Upscale can read another upscale's output as
  its chain, for two smaller steps or more than 4x.
- **H3 Disk Decode.** Decodes any H3 latent to PNG frames on disk, then
  builds an MP4, so a large clip never has to fit in RAM. Resumes when
  stopped.
- The separate ComfyUI-H3-Disk-Upscale pack is replaced by these. Remove
  it from `custom_nodes`.
- Credits: Roycho (roycho87) for the masked hold, Geiru drop and
  pre-release testing, drozbay for the ComfyUI layout and mask path work
  the pack stands on, and bbaudio-2025 (Comfyui-MMH3-UltimateUpscale)
  and PlagueKind (H3 Ultimate Upscale (LD), ComfyUI-PlagueKind-Nodes
  1.6.0) for the refine code Chain Upscale ports.

### Other nodes

- **H3 Sparse Hold (experimental).** With ComfyUI's Model Sparse
  Attention, runs the join dense: the held head and the frames right
  after it see every token exactly, and the rest of the clip stays
  sparse. Goes between Model Sparse Attention and the sampler.
- **H3 Start Noise.** Sigmas for a refine pass from a start noise in
  percent and a step count. Replaces BasicScheduler and Split Sigmas for
  the refine. Defaults 63% and 4 steps, the tested setting.
- **H3 Motion Context Badge.** Shows the pack's badge on the canvas.
- **H3 Refine Blend, H3 Join Match, and H3 Sigmas Tail stay for 0.8 and retire in 1.0**, along with any
  other node built only for the pinned hold. Masked hold and Chain
  Upscale's refine cover what it did.

### Encoding fixes

- Clip and movie videos are encoded with frame threads instead of slice
  threads, so x264 no longer splits each frame into slices.
- CPU encodes use B-frames again. The keyframe forced at each cut closes
  the group, so the quick movie still joins cleanly.
- H.265 is always written with closed groups (`open-gop=0`), so every
  clip can be copy joined, the last one included.

### Docs and tests

- Every hover tip rewritten to read plainly the first time.
- README: Motion Context settings, masked hold, Geiru drop, the Chain
  Upscale panel and wiring, the quick movie, timing dialogue with Geiru
  drop, and the file list brought up to date.
- Tests: `_upscale_plan_test.py`, `_upscale_node_test.py`,
  `_disk_plan_test.py` and `_geiru_drop_test.py` (no ComfyUI needed),
  `_video_out_test.py` (needs PyAV, adds a B-frame copy join for H.264
  and H.265), and `_disk_torch_test.py` (needs ComfyUI's Python).

## 0.7.1 - 2026-10-17

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

- H3 Join Match: `tuning: auto` now tells locked-off shots from moving
  ones reliably. The cutoff was a first guess in 0.7.0 and sat too low,
  so every shot was read as moving and got the cautious settings. It is
  now set from test chains of a locked-off shot, a tracking shot and a
  slow orbit, which landed well apart.
- H3 Refine Blend: the `tuning` widget is gone. Across all three test
  chains the one-step refine moved the clip by about the same amount, so
  auto picked the same 22 frame ramp every time. `blend_frames` is used
  as set, default 22. Saved workflows still load; the extra value is
  ignored.
- Portable latents, by Pendair (PR #53). Save Latent reports its file as
  `ui.latents` (`filename`, `subfolder`,
  `type: "output"`), the same shape as stock Save Latent, so the file shows
  in `/history` and can be fetched through `/view`. Its output is
  unchanged.
- Load Latent gains an optional `folder` widget, `output` (default) or
  `input`. `input` loads one named file from ComfyUI's input folder, e.g.
  uploaded with `POST /upload/image`. Same containment rule as output; index
  0 still loads nothing. The widget is last, so saved workflows load
  unchanged.
- Smoke test: the `IS_CHANGED` check compares resolved, case-normalized
  paths, so it passes when `%TEMP%` differs from its realpath (casing,
  short names, junctions) on Windows.

## 0.7.0 - 2026-10-17

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

Three experimental nodes for drift down long chains. They reduce it, they
don't remove it, and their behavior and defaults may change in later
versions.

- **H3 Refine Blend.** Holds the pinned frames exactly as sampled and
  blends in a one-step refined version of the rest of the clip, so each
  clip re-reads the references instead of only copying the previous one.
  `tuning: auto` picks the ramp length from how far the refine moved the
  clip. The Chain node keeps its `clip_index` in step when it shares their
  canvas group; on the first clip the whole clip is refined. With
  `use_refine` off the second sampler does not run at all.
- **H3 Join Match.** After sampling, removes the step in average, spread
  and fine detail between the previous clip's last frames and this clip's
  first new frames. `tuning: auto` reads whether the shot is locked-off or
  moving and sets its guards. Made for still shots; moving shots are
  mostly left alone.
- **H3 Sigmas Tail.** Reshapes the last few noise levels before zero so
  the final step adds less sharpness.
- Load Latent has an optional `stock_format` toggle. On, it outputs a
  standard H3 video+audio latent that stock nodes accept. Off, the
  default, keeps the Motion Context-only format.
- Example workflow replaced. It is Ref2VA only now; the FL2VA path is
  gone. It is wired with all three new nodes at their recommended
  settings, and includes a character reference image
  (`example_workflows/character.png`), an example prompt, and the Ref2VA
  prompt-writing system prompt as a note.
- Recommended `audio_context_length` is now 18, down from 24.
- README: new "Reducing drift (experimental)" section. Corrected the note
  on how H3 rounds its audio grid, and the audio continuation figures.
- `node.zip` added to `.gitignore`.

## 0.6.2 - 2026-09-06

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

- Chain `segments` treats a blank value as 0. Graphs saved when the
  button row was the only widget stored `""` there; after `segments` was
  added that empty string failed INT validation.
- Example workflow: both Chain nodes (fl2va and ref2va) now store
  `segments` 0 instead of that leftover blank.

## 0.6.1 - 2026-09-05

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

- The mock harness no longer uses `importlib.import_module` (that YARA
  hit flagged 0.5.x/0.6.0). `tests/` still ships, including the smoke
  test, seam probe, freeze detect, and level step.
- Clear latents and slot-exists POST routes require Origin to match Host
  (CSRF). Latent paths must stay inside ComfyUI's output folder.

## 0.6.0 - 2026-09-03

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

- Chain is Approve on a loop: it advances Load/Save, then queues, then
  keeps going. At Load 0 / Save 1 with no clip 1 on disk it generates
  that first clip instead of walking into a missing file. `segments` is
  how many clips that loop runs (0 = until Stop). Reset sets 0/1 and
  does not delete files. Clear latents deletes numbered chain slots;
  custom filenames are left alone.

## 0.5.1 - 2026-09-02

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

- Example workflow updated.

## 0.5.0 - 2026-09-02

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

#25 by feigo313 is why Load 0 is first-clip/no-context, so Motion Context
stays enabled from the first clip, and why the Chain node exists: walking
those indices with run-on-change queues twice and skips slots.

- Load Latent `clip_index` 0 is first-clip/no-context: nothing is read,
  Motion Context passes the original conditioning through, and
  `trim_frames` is 0. Leave the node enabled. The chain is Load 0 / Save 1,
  then Load 1 / Save 2. Positive indices still load that exact slot.
  The old load-newest meaning of index 0 is gone.
- H3 Motion Context Chain node: Approve advances Load/Save then queues
  once, Run/Re-roll repeats the current slot (use it instead of
  ComfyUI's Run), Chain auto-approves from the current indices, Reset
  sets 0/1 without queuing. Load, Save, and Chain must share one canvas
  group or the buttons do nothing. Button clicks do not open the node
  menu. Do not use queue "run on change" to walk indices.
- Save Latent can overwrite a slot that Load still has memory-mapped on
  Windows (os error 1224). Load copies tensors off the file first, and
  Save writes through a temp file.

## 0.4.0 - 2026-08-26

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

ComfyUI now places keyframe anchors at any frame itself, so the two
runtime patches this pack carried are gone. Nothing in ComfyUI is
modified any more.

- `patch_layout.py` and `patch_payload.py` removed. The node builds plain
  keyframe dicts and hands them to stock code.
- `layout_contract.py` added. It proves, once before the first render,
  that anchors sit where the arithmetic says and that the pinned audio
  window is placed literally from a fractional, negative anchor index.
  No stock node can produce such an index, so nothing upstream tests it,
  and an integer cast added later would move the pinned sound silently.
  If a check fails the node refuses and names what moved.
- The pinned audio is a keyframe rather than a reference block. A Ref2VA
  graph's reference list is left untouched.
- Add Guide for MiniMax H3 anchors survive alongside a chained head,
  including ones carrying their own audio. Guides landing inside the
  pinned head are dropped with a warning, as `first_frame` anchors are.
- Other packs may patch the layout without this one standing down, since
  it no longer competes for that code. If it finds the constructor
  wrapped it says who by and checks the behavior anyway.
- Anchor and audio window coordinates are identical to 0.3.1, verified
  against the real upstream layout on both shapes.

## 0.3.1 - 2026-08-14

Works with both H3 layouts.

Fixed the crash on the newer layout, reported in #12 by javawock7618 and
#8 by azra1l. The patch had passed `frame_count` unconditionally, so its
self-test raised `TypeError` and the node refused to run.

- The patch reads the layout constructor's signature and adapts, rather
  than assuming either shape. Verified against the real upstream file on
  both: identical anchor and audio window coordinates to the last bit.
- Keyframe audio latents are no longer dropped from the payload. The
  newer layout lets a keyframe carry audio of its own, and rebuilding the
  list from references alone filled every audio conditioning row with the
  wrong content.
- Pinned anchors pair with the correct rows when a stock anchor that
  carries audio but no picture shares the graph.
- The mixed keyframe guard is retired on the newer layout, where stock
  compensates untagged keyframes for reference blocks itself. A Ref2VA
  graph carrying a stock anchor is now supported rather than refused.
- The test harness fakes both layout shapes.

## 0.3.0 - 2026-08-11

Works with the older H3 layout only. Refuses to run on the newer one.

- **Seam Probe node.** Measures join quality inline in the graph: lag,
  correlation, RMS step and floor level step across the join. Passes
  clip B through unchanged so it can sit inline without rewiring.
- **last_frame passthrough.** An fl2va graph's own anchors used to be
  replaced outright. A last-frame anchor now survives a chained head,
  tagged so it gets the same reference compensation as the pinned run.
  Anchors falling inside the pinned head are dropped with a warning,
  since the pinned run already decides those frames.
- Conditioning carrying keyframes resolved against a different clip
  length is refused rather than rendered at the wrong frame.

## 0.2.0 - 2026-08-09

Works with the older H3 layout only. First release published to the
ComfyUI registry.

- **Reference mode support.** `patch_layout.py` was rewritten to locate
  reference blocks by segment table rather than by recomputing cursor
  arithmetic, which made multiple reference blocks work cleanly. Ref2VA
  graphs can carry their own image, video and audio references alongside
  a chained head.
- **Latent picture path.** The pinned run is sliced straight out of the
  previous clip's latent, skipping the decode and re-encode round trip
  that dulls the picture a little more at every link.
- **Patches install on first use, not at import.** Having the pack in
  `custom_nodes` now changes nothing until a Motion Context node
  actually runs.
- **Coexistence detection.** A second copy of the patch, vendored into
  another pack, recognizes the first and stands down instead of
  wrapping it.
- The payload patch is gated on this pack's own markers, so unrelated H3
  graphs stay bit-identical to stock.
- Two settings exposed; everything with only one correct answer was
  removed from the UI.
- `freeze_detect.py` and `level_step.py` added to the measurement
  scripts.
- The example workflow was replaced with an fl2va / ref2va one.

## Initial release - 2026-08-06

Works with the older H3 layout only. Not published to the registry; no
version number, as `pyproject.toml` came later.

Clip chaining for MiniMax H3 with audio continuation rather than
imitation. Four nodes: Motion Context, Trim, Save Latent, Load Latent.
The pinned audio window is placed so it ends at the join and reaches
backwards, which is what makes the model continue a soundtrack instead
of starting something that merely resembles it.
