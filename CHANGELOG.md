# Changelog

Newest first. Dates are release dates.

ComfyUI's H3 layout changed shape once so far: `PackedLayout.__init__`
dropped its `frame_count` parameter along with the restriction that
rejected any keyframe anchor other than the first or last frame. That
landed in ComfyUI 0.34.0. Every release through 0.33.4 has the older
layout. Each entry below says which of the two it works with.

## Unreleased

- **Upload a clip to the scene bar.** A video of your own becomes the clip
  being made, and the next clip continues from it. Press + in the scene bar,
  then Upload a clip..., or drop a video on the scene bar. It is sized to the
  clip: scaled to fill, cropped from the middle, and brought to 24 fps,
  dropping frames from a faster video or drawing in-between frames for a
  slower one with the frame interpolation model. If it is longer
  than the clip length, an editor lets you pick which seconds to use; if it
  is shorter, the clip is made shorter to fit. Describe reads the
  References first, then 6 to 12 frames taken across the clip in order and,
  with an optional faster-whisper model in models/whisper, what was said
  with times; it matches the clip's people and things to the references,
  names them, and writes the shot beat by beat, its subjects, its speech and
  its sound (system prompt `clip.txt`). Pictures added in the editor go
  into References. That becomes the clip's prompt, which
  Story and the enhancer read. It is encoded with the video and audio VAEs
  into the chain's latent, with the description's conditioning captured
  beside it, so the hold and Upscale refine work as with any clip. New: `nexus_import.py`, `tests/_nexus_import_test.py`.

## 1.4.0 - 2026-12-31

Works with the same ComfyUI versions as 1.0.0.

- **Every prompt you render is saved.** Your prompt and Enhanced prompt each
  keep their own list of the last 50, with a number box to step through them.
  Queueing a run saves the prompt **Render with** is set to. Enhancing no
  longer saves one by itself, and editing a saved prompt leaves it as it was.
  Thanks to pooshda on Reddit for the idea.
- **Sync to chain:** write your prompts ahead of time, one for each clip.
  **Save** adds a prompt to its list without a render, and with **Sync to
  chain** on, every new clip of the chain uses the next one. After the last
  prompt the chain can stop, loop back to the first, or repeat the last. You
  can edit and add prompts while the chain runs.
- **Undo** for both prompts brings back what Enhance replaced, or a prompt you
  deleted.
- **Render with** is above the two prompt boxes now, and the box that gets
  rendered is highlighted.
- **Fixed: Story kept old dialogue when you asked for something new.** Lines
  waiting from the clip before were spoken first, even after Rewrite, an
  edited beat or a steer, and a new seed couldn't change them. Now that clip's
  dialogue is written again, including the end of a sentence the last clip
  stopped in the middle of. Dialogue you typed yourself is always kept.
- **Fixed: Story gave people each other's lines in Reference mode** when the
  person in your second reference spoke first. The LLM mixed up their
  reference's number with the order people speak in. Now everyone has one
  number for both, in Enhance too, and every line names who says it. If a clip
  came out swapped, rewrite it and the clips after it.
- **Fixed: Story's plan could miss who is in a clip** when you typed dialogue
  without empty lines. It now knows which clip each line is spoken in, so the
  people talking are there.
- **Describe and Story free the card when Basalt runs out of room for a
  picture.** Basalt unloads, ComfyUI's models leave the card, and it tries once
  more by itself. If that doesn't help, the message says the card is full. It
  used to say the model can't see pictures.
- **Any LLM server of your own can be unloaded before a render**, if it says it
  can. Until now only Basalt could. The README has the two things a server
  needs for it. Thanks to Patrick-81 for the idea (#83).
- **A steer for every clip.** Steer clip held one steer at a time. Now each
  clip has its own, so you can write them all before you press Chain. The clips
  that have one are listed under the box, and the planner knows the later ones,
  so the story leads up to them. Together with dialogue in blocks, you can
  direct the whole film ahead. Thanks to default_user_here on Reddit for the
  idea.
- **Rewrite** adds 1 to the LLM seed, so it writes something new each time. A
  seed you changed yourself is used as it is. Each clip's card shows the seed
  its prompt was written with.
- **Saved voices.** Press **Voice** under the low-res player, drag over a part
  where someone speaks, and name them. Later clips in Reference mode then
  follow that voice. The References tab lists the chain's voices, each with a
  switch, and Enhance writes them into the prompt so only the voice is
  followed, not the room or the words. Story picks them by itself: each clip
  gets the voices of the people who speak in it, and no others.
- **Fixed: sound references had the wrong number when a reference video's own
  sound was on.** H3 counts that sound first, so your first sound file is
  Audio 2, but Nexus, Enhance and Story called it Audio 1. If your prompt names
  a sound by its number, check it against the References tab.
- Running with Your prompt empty now says so, and points to **Render with**
  when Enhanced prompt has text.

## 1.3.0 - 2026-12-29

Works with the same ComfyUI versions as 1.0.0.

- **Time lyrics in Nexus.** With an audio track loaded and the Prompt tab on
  Story, a button under the waveform listens to the song and puts a time on
  every line of your lyrics. With no lyrics typed it writes a first draft of
  what it hears. It uses HeartTranscriptor by HeartMuLa, a model made for
  singing: about 3 GB, downloaded once, and only when you press Download. It
  leaves the graphics card when it's done.
- **Your lyrics under the waveform.** Every line sits where it is sung: drag
  it to move it, double-click to hear it. Guesses are orange. **Tap** (or T)
  as each line starts to time them by ear, with or without the model. **Undo**
  takes any of it back.
- **Follow**, on the audio track: zooms in and scrolls the waveform and lyrics
  by as the track plays. Zoom has its own buttons now, and the waveform is
  drawn finer up close.
- **More room, most of all in full screen.** Drag the bar above the audio track
  up for a taller waveform and lyrics, or down for taller players. **Hide
  buttons** folds the track's buttons away, a click on Scene bar or Clips folds
  the clips, and a player shown alone no longer keeps an empty row under its
  buttons.
- **Help is rewritten.** It has steps, tables, tips and warnings in place of
  plain gray text, its topics are in five groups, there's a Common questions
  topic, and a setting's name in it opens that setting.
- **Load and save .lrc files**, with a time on every word too if you want.
- **Story cuts a sung line at the right word.** When a line runs from one clip
  into the next, each clip gets the words really sung in it, once the words
  have times. The Story node does the same with an .lrc that has word times.
- **Lock all and Unlock all** in Story's plan, above the beats, with a count of
  how many are locked.
- **Fixed: outside full screen, the line under the mouse on the audio track
  drifted away from it** the further right you went, and the Start and End
  handles had to be grabbed beside where they were drawn.
- **Fixed: Rewrite dropped the clips after it without asking.** It asks in the
  button again and wants a second click, as Start over does.

## 1.2.0 - 2026-12-28

Works with the same ComfyUI versions as 1.0.0.

- **Online services as the LLM.** Under Enhancer, next to llama-server and My
  own server, pick Online service: OpenRouter, ChatGPT, Gemini, Claude, or
  Other for any more that speak the OpenAI chat API. It needs an API key and a
  model name, and Find models lists them, with the free ones marked for
  OpenRouter. A busy service is asked again by itself. Enhance, Describe and
  Story all use it, nothing loads on your computer, and no extra package is
  needed. Your prompts and reference pictures are sent to the service you
  pick. See Online services in the README.
- **The Story node can pick its LLM too.** Its LLM section now has the same
  three choices as Nexus: llama-server, My own server or Online service. It is
  still one setup, so a change on either node shows on both right away.
- **The Story node shows what the LLM sees in your references.** Describe has
  it look at a picture or video right away and write the note. Descriptions it
  makes by itself while writing show in the box too, ready to change.
- **Describe and Enhance show how they're going**, with a Stop button: how long
  it has been and, for an online service, what it is waiting for.
- **Pick the size of reference pictures.** Reference size now has Match, Size
  and Max. Size asks for a short side from 256 to 2048, so big pictures don't
  need shrinking by hand to find the balance between detail and speed. Thanks
  to osi1880vr for the idea (#76).
- **An API key for each server.** Your own server and every service keep
  their own key, so switching between them doesn't mean typing it again.
- **Enhance and Story catch references that don't exist.** When the LLM
  writes about a picture, video or sound you didn't add, such as calling the
  clip an edit of a video there isn't, it is asked once more. If that doesn't
  help, the panel says what to fix.
- **Fixed: Ollama ignored Thinking off** and thought before every answer,
  which made Enhance and Story slower and could cut answers off. Thanks to
  artokun for finding it, and for the Claude pull request (#77).

## 1.1.2 - 2026-12-27

Works with the same ComfyUI versions as 1.0.0.

- **Fixed: Nexus cleared the model from RAM after every clip, also on the
  24 GB and 32 GB+ memory settings,** which are meant to keep it there, so
  the next clip loaded it again. After a clip or an upscale it now leaves only
  the graphics card. ComfyUI can still push it out when RAM runs short. 8 GB
  and 16 GB clear both, as before. Thanks to traithanhnam90 for the report.

## 1.1.1 - 2026-12-27

Works with the same ComfyUI versions as 1.0.0.

- **Fixed: Chain on an audio track could stop with an error on the last
  clip** ("the previous clip's sound is too short to hold 65 audio steps").
  Nexus shortens the last clip to fit the end of the track, and could make it
  too short to hold the clip before it. The error now names the right clip and
  a length that works. Thanks to osi1880vr for the report (#75).
- **Fixed: the low-res chain movie lost its last 17 frames with Geiru drop
  on.** Nexus now keeps each clip's ending, picture and sound, and the movie
  plays the last clip's. Leave Geiru drop on for the last clip: turning it off
  there puts a 17-frame jump at the join before it. In a chain made before this
  version, run only the last clip again, with the same seed and settings.
  Thanks to jason-mightynice for the report (#74).
- **Fixed: after Clear latents, a new film's chain movie could end with old
  clips.** Nexus's Clear latents left the low-res clip videos behind. It now
  deletes them too, so save a copy of any you want first. The chain movie,
  upscales, saved copies and files you named yourself are kept.
- **Clear upscales, next to Clear latents.** Deletes every clip's upscale,
  leftovers from an old film included, and tells you how much space it frees
  before the second click. The upscaled movie and saved copies are kept.
- **Chain names can be in any language.** Japanese, Chinese, Korean and
  accented letters became underscores, so two projects with names of the same
  length shared one folder. A chain already saved in such a folder, `___` for
  example, still opens from its workflow. In a new one, type the underscores.
- **Story reads Japanese and Chinese dialogue marks.** Lines written with the
  wide colon (`：`) lost their speaker, and were left out when the LLM wrote
  them.
- **Enter no longer saves a preset name half typed** in Japanese, Chinese or
  Korean.
- **Nexus stays in full screen when you add files.** References, first and
  last frames and audio tracks are picked in a menu inside the panel, from
  ComfyUI's input and output folders, with small previews and search. Story's
  Add picture uses it too. Browse PC still opens your computer's own window.
- **Start over asks in the button,** not in a popup.
- **The Live preview switch stays as you set it,** for every workflow, preset
  and new Nexus node on this ComfyUI. It still starts off.

## 1.1.0 - 2026-12-27

Works with the same ComfyUI versions as 1.0.0.

- **Live preview in Nexus.** Switch it on above the low-res player and watch
  the new clip take shape there while it samples: the whole new part,
  looping at its real speed, step by step. It starts off, needs no other
  pack, and never changes the clip. It is rough and blurry by default; with
  `taeh3.safetensors` in `models/vae_approx` it is sharp (see the README).
  Thanks to crombobularBoop for asking and Witsfool, whose own version
  showed how well it works.
- **Less stutter when you drag the workflow with big references loaded.**
  The reference pictures and videos in Nexus and Story, and Nexus's first and
  last frame, are now shown as small copies instead of the full-size files.
  H3 still gets the originals. Thanks to Roycho for finding the cause and the
  fix.
- **Security: reference pictures have to be ordinary picture files.** Nexus and
  Story no longer open formats that make another program run.

## 1.0.2 - 2026-12-27

Works with the same ComfyUI versions as 1.0.0.

**Security fixes. Please update, above all if your ComfyUI can be reached
from a network or runs on a rented machine.**

- **Extra flags take speed, memory and sampling flags only.** Anything else
  is refused and named in the panel. For other flags, start llama-server
  yourself and pick My own server.
- **My own server takes a plain address only,** and no longer follows a
  server that sends it on to another address.
- **Paths on another computer are refused** in latent paths, unless they are
  in your own output folder, so an output folder on a NAS still works.
- **Messages in the panels no longer show full folder paths,** and media
  files have to be real video or sound files.

## 1.0.1 - 2026-12-26

Works with the same ComfyUI versions as 1.0.0.

- **Nexus lists every sampler and scheduler your ComfyUI has**, including
  the ones other packs add, such as RES4LYF's `beta57`, `bong_tangent` and
  `res_2m`. One a workflow asks for that you don't have is marked missing
  and stops the run with a message, instead of being swapped for another.
- **Low-res quality (CRF)**, in Nexus's Video section, for the low-res
  clips' own video files. It was fixed at 16, which is still the default.
- **Basalt gives its memory back before a render.** With Basalt set as your
  own server, Nexus and Story tell it to unload its model, and it loads
  again when it's next needed. A switch under the server address turns this
  off.
- **Type to search for a LoRA** in Nexus. Click a LoRA's name and type any
  part of it, or of its folder. Thanks to crombobularBoop for the idea.
- **API key, model name and longest answer for your own LLM server**, under
  its address in Nexus. The model name is for online services and servers
  with several models. The key stays on this computer and is only sent to
  that address. Thanks to mike0019799 for asking for the key and longer
  answers.
- **Thinking switch** in Nexus's Enhancer section, for Enhance and Story.
  Until now only the Story node had it.
- **Enhance has room to think.** With Thinking on, answers were cut off
  because the thinking used up the space for the prompt.
- **Text boxes keep growing at the bottom of the column.** Drag a box's handle
  to the bottom edge and hold it there: the column moves up as the box gets
  taller.
- **Fixed: "Fetch timeout" after a minute.** Newer ComfyUI versions drop any
  request that takes longer than 60 seconds, so a long Enhance or a big chain
  movie finished but its result never reached the panel. The pack's requests
  now wait as long as they need.
- **Fixed: Nexus's clips could be locked on Windows.** Another user of the
  same computer couldn't open them, and with ComfyUI's output on a network
  drive the run could stop with "Access is denied" or WinError 59. Clips
  made before this update keep their old permissions. To open them up, run
  `icacls "C:\path\to\output\Nexus" /reset /T /C` once as the user that runs
  ComfyUI. Thanks to jason-mightynice and osi1880vr for tracking it
  down.
- **Fixed: Motion Context stopped with "latent output is not wired" inside
  loops** such as Easy Use's for loop, although it was wired. In a loop,
  Save Latent now also records each clip's LoRAs and H3 Chain Prompt says
  when a clip has no prompt. Thanks to jurgenprins for the report and Rfxan
  for finding the cause.

## 1.0.0 - 2026-12-25

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

**Coming from 0.9: delete H3 Motion Context and H3 Motion Context Trim, add
them again and rewire them.** Both lost settings, and ComfyUI stores a
node's settings by position, so the old values land in the wrong boxes,
sometimes without an error. Chains already on disk still work.

**New: H3 Motion Context Nexus**, the whole job in one node. Models, prompt,
clips, chaining, upscale, movie and players, with nothing to wire. It runs
the same code as the separate nodes, which all stay.

- Three modes: Text, First / Last and Reference (pictures, video, sound and
  RefMods).
- Every run of a clip is kept as a take. Switch between takes at any time;
  each keeps its own upscale.
- Low-res and upscaled players side by side, linked if you like, with joins
  marked and a pixel viewer.
- **Audio track:** load one song, voice or other sound and it plays under
  the whole chain. Every clip finds its own part, H3 makes the picture to
  it, and finished clips and movies carry the original sound.
- Low-res refine, upscale, 48 fps, sharpening and the movie are built in.
  Auto upscale can run on Approve or on every take.
- **Story** is built in: switch the Prompt tab from Single clip to Story.
- **Enhancer:** rewrites the prompt and describes your pictures with an LLM
  on your own machine, through llama.cpp or any server that speaks the
  OpenAI chat API.
- Custom sigmas, ComfyUI's attention backends, Sage and Sparse Attention
  (Sol-Attn, Spark or SLA). Spark needs ComfyUI 0.48.0 or newer.
- A Memory setting plans for an 8, 16, 24 or 32 GB card. Auto reads yours.
- **Plugins:** a node from another pack can run on every Nexus clip, with
  its own section in the panel. Roycho's Geiru protection is the first. The
  README has the rules for pack authors.
- Presets, LoRAs with trigger words, a run timer, full screen, looks, and a
  Help section found by search.

**New: H3 Motion Context Story.** A local LLM writes a whole chained film
from one idea: the plan, the dialogue and every clip's prompt, each picking
up from what the last clip really ended on. One node, one output.

- Dialogue is written for you, or taken word for word from your own lines.
- Every beat and prompt can be edited. Beats you edit are locked, and the
  plan is built around them. A steer changes the next clip only.
- References can be added or swapped partway through a film.
- **Music video:** your lyrics in place of dialogue, sung to your song.
- Carries on a chain whose first clips were made without it.
- Needs a capable LLM with a vision file. Qwen4 35B A3B is recommended. See
  README, Story, Which LLM.

**Removed**

- **The pinned hold**, and the `hold` setting with it. The masked hold is
  the only one now. It redraws nothing and costs no extra tokens.
- **Chaining from frames.** Motion Context's `context_frames`,
  `context_audio`, `audio_vae` and `vae` inputs are gone. Chain from the
  latent, with Save Latent and Load Latent.
- **Trim's `level_first_frame`.** It fixed the bright first frame the pinned
  hold caused.
- **H3 Refine Blend, H3 Join Match and H3 Sigmas Tail**, as announced in
  0.8. Delete them if a workflow still has them.

**Chain Upscale**

- **Sharpen**, in the Video card. Crisps up the finished frames: soft edges
  get sharper, crisp ones are left alone (contrast adaptive sharpening,
  AMD's RCAS). 0 is off, 0.35 is gentle, 1 the strongest.
- **Much faster decode and 48 fps on 8 and 16 GB cards.** Models now leave
  the graphics card and RAM before those steps. On an 8 GB card, one clip's
  48 fps step with FILM went from 590 seconds to 80. 24 and 32 GB cards keep
  the RAM copy, as in 0.9.3.
- **The player no longer slows a render down.** A video open in the panel,
  even paused, took graphics card time from H3. While anything is queued or
  running it now shows a still picture, and the video comes back
  afterwards. Press play or click a tile to watch one anyway.
- **LoRAs behind an If/Else Switch are recorded with the clip.** Before,
  the clip was saved as having none, so "from the clip" refined it without
  them and nothing said so. Clips made that way need a new low-res run, or
  LoRAs set to "from the wire".
- Replacing the upscale model or a recorded LoRA with another file of the
  same name marks the clips made with it out of date.
- **Stop** only stops this panel's own run, or takes it out of the queue if
  it is still waiting.
- **Redo clip** checks the run is good before it deletes anything.
- A file that can't be deleted, such as one open in a player, is named in
  an error instead of being skipped without a word.

**The Chain node**

- Only its own finished run moves the chain on. Before, any other workflow
  finishing could.
- It stops if the workflow, the folder or the clip numbers change during a
  run, or if it can't tell whether clip 1 exists.
- `segments` can be wired from a number node.
- **Clear latents** shows the folder and asks you to confirm.

**Sparse Hold**

- **Works with `spark-attn`.** Spark reorders the picture before it picks
  what to look at, so on 0.9 the rows kept at full attention were not the
  join, and nothing said so. The join now stays in place.
- Refuses `sink_conditioning` set to `text_and_audio`, which leaves the join
  out when the clip has references.

**H3 Disk Decode** remembers which video VAE made its frames, and won't
resume a decode with a different one. Frames saved by an older version need
a new `output_name`.

## 0.9.3 - 2026-12-09

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

- **Chain Upscale keeps the model in RAM with Dynamic VRAM.** Chain
  Upscale frees the graphics card before the upscale, after the refine
  and before the decode. It did that with a full unload, which with
  ComfyUI's Dynamic VRAM also drops the model's RAM copy, so every clip
  read the whole model from disk again. Dynamic VRAM models now give up
  only their VRAM and keep their RAM copy, so the next clip loads from
  RAM. Every other model unloads fully, as before, and a ComfyUI
  without Dynamic VRAM works exactly as it did. Reported by jetian.

## 0.9.2 - 2026-12-06

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

- Example workflows are split again. FL2VA loads the `fl2va` checkpoint
  and Image to Video, with Save Latent's conditioning from that node.
  Ref2VA loads the `ref2va` checkpoint and Reference to Video, with Save
  Latent's conditioning from that node.

## 0.9.1 - 2026-12-05

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

- README: how to turn on another pack's upscale protection. Put that
  pack's node in the upscale workflow and set it to protect the upscale.
  For the Geiru adapter, that is MC and Upscale or Upscale Only.

## 0.9.0 - 2026-12-05

Requires ComfyUI 0.34.0 or newer. Use 0.3.1 on anything older.

- **Masked hold is the default.** New Motion Context nodes start on
  `masked`. Workflows saved on 0.8 keep `pinned` until changed; ones from
  before 0.8 have no hold saved and load as `masked`. Pinned is still
  there, and is the only hold for chaining from frames.
- **Masked hold stops when its latent output is unwired**, saying to wire
  it into the sampler's `latent_image` or set hold to pinned. Unwired, the
  sampler got the empty latent and the chain lost its join with no error.

48 fps. H3 makes 24 frames a second; a frame interpolation model can draw
a new one between every pair for smoother motion.

- **Frame rate** (24 or 48) and **Smoothing** (the model) in Chain
  Upscale's Video card, and on H3 Disk Decode. They use ComfyUI's own
  frame interpolation nodes (Load and Run Frame Interpolation Model,
  ComfyUI 0.20.1 and newer), with a RIFE or FILM model from
  `models/frame_interpolation`. `rife_v4.26_heavy` is picked first when
  it is there. Nothing is copied into this pack.
- Frames are handed to the model a few at a time, so RAM use stays small
  at any size or length. The stock node holds every frame in RAM, which
  can run a long clip out of memory.
- The PNG frames on disk stay 24 fps; the new frames are made on the way
  into the video. Switching the rate or the model re-encodes, and
  nothing is upscaled again. A stopped Disk Decode still resumes.
- Each video comes out with exactly twice as many frames, so it is as
  long as at 24 and the sound stays in sync.
- The movie still joins by copying, with no frame lost at a join. Each
  clip holds the frame on the far side of its join, so the frame between
  the two sides is made inside the clip. The cut keyframe moves with it.
- The player steps frames, marks joins and loops joins at the video's
  own frame rate.
- If ComfyUI changes how its frame interpolation nodes work, the node
  refuses to make a 48 fps video and says why, rather than writing a
  wrong one.
- A hard cut inside a clip is held, not blended: the frame before the cut
  is shown twice instead of a muddy mix of two shots. Brightness is
  taken out of the comparison, so strobes and flashes are not cuts. The
  log lists the cuts held. Suggested by Roycho.
- ComfyUI's console progress bar for each batch of frames is hidden; the
  node logs one line per clip.
- Chain Upscale's "mixes Geiru drop" error now names which clips were
  made with it on and off, and which to remake. README: keep Geiru drop
  the same for every clip, the last one included.
- **Clips carry their own conditioning and LoRAs.** Save Latent gets an
  optional `conditioning` input (the plain Reference to Video
  conditioning) and stores it in the clip's file, checked by reading it
  back. It also records the LoRAs on the model that made the clip, with
  their strengths and order, read from the workflow being run. Chain
  Upscale refines each clip with its own conditioning, so the upscale
  workflow needs no text encoder, H3 Chain Prompt or reference images,
  and the text encoder never loads.
- **LoRAs: from the clip / from the wire** on Chain Upscale. From the
  clip, the default: the wired model's LoRAs are removed on a copy and
  each clip's own are applied from `models/loras` at its recorded
  strengths. From the wire: the wired model is used as it is. Clips made
  before this use the wired model and conditioning, as before. The
  conditioning input moved to optional; saved workflows load unchanged.
- **Fixed: "Origin does not match Host."** With ComfyUI reached over https
  or through a proxy (RunPod, a tunnel, a reverse proxy), every request
  from the Chain Upscale panel and the Chain node's Clear latents was
  refused, so the panel never loaded. A Host with no port was read as
  port 80, which never matches an https page. Now a missing port follows
  the browser's scheme, the browser's own same-origin mark is accepted,
  and a proxy's X-Forwarded-Host counts. Requests from other sites are
  still refused, and the error now names both addresses.
- **1x scale.** Keeps the clip's size and skips the upscale model, for a
  detail pass with the refine, 48 fps smoothing, or both. The model
  picker greys out at 1x, and changing it redoes nothing.
- **Clips made on their own.** A folder of single clips saved with no pin
  used to be refused. The panel now names them and offers **Upscale
  separately**, which sets the new **Joins** setting to separate: each
  clip is upscaled alone, and the movie puts them end to end with hard
  cuts. Clips of different sizes can't make one movie, and the panel
  says so.
- **Save to output.** A **Save** button in the player copies the clip or
  movie on screen to `output/video` with a numbered name later runs
  never overwrite. **Save copies** (Video card) does it for every video
  the node makes, once per version, so each take of a single clip is
  kept.
- **Fixed: Sparse Hold in Chain Upscale.** Fed H3 Sparse Hold's model,
  Chain Upscale used the low-res run's `hold_frames`, which has nothing to
  do with the clip being upscaled: clip 1 ran its start dense for nothing,
  and later clips could run their join plain sparse. Chain Upscale now
  sets the dense join for each clip from that clip's own held frames.
- **Voices with the masked hold.** `audio_context_length` now works with
  the masked hold too. The held sound stays locked in as before; a longer
  setting also pins the previous clip's earlier sound as a reference just
  before the clip, so a clip with several speakers can carry all of them
  on, not only whoever spoke in the last second. Up to the held length,
  nothing changes.
- **Fixed: the old upscale playing after a new low-res take.** Making a
  clip again at the same index left its old upscale in the player. Chain
  Upscale now deletes a clip's old upscale as soon as it sees a new
  low-res take. Copies saved to `output/video` stay.
- **Fixed: Chain Upscale upscaling on every queue.** With `latent_path`
  unwired, running the rest of the workflow (the Chain node's Run or
  Re-roll, say) also started an upscale, and failed with "no clips" on a
  chain folder that had none yet. It now only upscales when its panel
  runs it, or when it follows Save Latent with Follow on. Otherwise it
  skips itself and says so. API tools can turn on `run_upscale` to ask
  for an upscale.
- **Trim `last_clip`** (off by default). Turn it on for the last clip of a
  chain: with Geiru drop on, its last 17 frames are kept instead of cut,
  since nothing comes after it. Only that clip's ending changes; leave
  Geiru drop on in Motion Context. Added as Trim's last setting, so saved
  workflows load unchanged.
- Chain Upscale's Geiru drop setting is greyed out while following a Save
  Latent that has `geiru_drop` wired, since every clip records it. A
  chain of one clip so far reads Geiru drop from that clip, so clip 1's
  movie cut lands where clip 2 will need it.
- `tests/cut_probe.py`: shows which frames of a video 48 fps would hold
  as scene cuts.
- Masked hold logs any audio keyframes on the incoming conditioning that
  it drops (the held sound decides how the clip's sound starts).
- **Geiru drop's description names both reasons:** H3's last frames come
  out a little degraded, and the motion at the end of a clip winds down,
  which slows or stiffens the motion after the join. No change in
  behavior.
- **Protection from other packs.** Another pack can protect each clip's
  carried frames during Chain Upscale's refine, for example Roycho's
  Geiru Motion Context Adapter. Nothing is wired:
  - Load Latent and Motion Context put a note on the latent (`h3mc`):
    where the chain is saved, the clip, the hold, which steps are held
    and the Geiru drop. The samples are unchanged, and nothing in this
    pack needs it. Load Latent only names a chain folder when it is one.
  - Save Latent records the other pack's protection settings for each
    clip from that note.
  - Chain Upscale protects only when that pack's node is in the upscale
    workflow, wired or not, from the panel, a whole-workflow run or the
    API. Its settings there decide, so they can be changed at upscale
    time; each clip's saved settings are handed to it, and the node
    decides what to keep (the Geiru adapter keeps each clip's source
    clip, and leaves clips saved fully off alone).
  - Changed protection remakes the clips it changes, and the panel shows
    which clips saved protection settings and which were refined with
    it.
  - The places other packs depend on are marked `H3MC-HOOK` in the code.
    With no other pack involved, nothing changes and existing upscales
    stay valid.
- Smoothing's model is only checked at 48 fps, so a workflow saved with a
  model this machine does not have still runs at 24.
- At 48 fps, separate clips are smoothed one at a time when the movie is
  made from frames, so the cut between them stays hard, the same as when
  it is copied.
- LoRAs from the clip: a finished clip no longer looks out of date while
  the wired model's LoRAs are loaded.
- The path of a video already saved to output comes back with the system's
  own separators.
- Tests: `_frame_smooth_test.py`, `_frame_rate_node_test.py` (separate
  clips at 48 fps included) and `_upscale_guard_test.py`, no ComfyUI
  needed, and 48 fps cases in `_video_out_test.py`.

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

- The mock harness no longer imports modules by name (the registry's scan
  flagged 0.5.x/0.6.0 for it). `tests/` still ships, including the smoke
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
