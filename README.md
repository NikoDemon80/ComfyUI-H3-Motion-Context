# H3 Motion Context

Chain MiniMax H3 clips so motion and sound keep going across the cut.

Generate clip A. Its saved latent goes into this node. Generate clip B. B
picks up where A left off: same motion, same speed, same
direction, and the same audio continued rather than a new take that
sounds similar. Repeat as long as you like.

There are two ways to use the pack:

- **H3 Motion Context Nexus** is the whole job in one node: models, prompt,
  clips, chaining, upscale, movie and players. See "Nexus, the all-in-one
  node" below.
- **The separate nodes** go into your own workflow. The rest of this README
  is about those, and how chaining works is the same in both.

Nothing on disk is edited and nothing in ComfyUI is modified. The nodes
check their arithmetic against the live ComfyUI code before the first
render, and if an update breaks an assumption they refuse to run and say
what moved. A loud failure beats a bad render you don't notice.

Requires ComfyUI 0.34.0 or newer, which is where H3 gained arbitrary
keyframe anchors. Version 0.3.1 runs on that and on everything older;
see [CHANGELOG.md](CHANGELOG.md).

## 中文 · 日本語 · 한국어

A short start in each language. The buttons in the panel are in English, so
their names are kept as they are.

<details>
<summary><b>简体中文</b></summary>

**这是什么？** 用 MiniMax H3 逐段生成视频，并把各段连成一条长视频。下一段会从上一段结束的地方继续：动作、速度、方向和声音都会接上，而不是重新开始。画面直接通过 latent 传到下一段，不经过反复解码和编码，因此能减少长视频中的偏色和模糊。

**安装**

1. 需要 ComfyUI 0.34.0 或更新版本。
2. 把本节点包的文件夹放进 `ComfyUI/custom_nodes/`，然后重启 ComfyUI。
3. Nexus 是为 ComfyUI 的经典节点界面设计的，请关闭 Nodes 2.0。

**快速开始**

1. 在空白画布上添加 **H3 Motion Context Nexus** 节点，不需要连线。
2. 在 **Model** 中选择扩散模型、文本编码器、视频 VAE 和音频 VAE。
3. 在 **Your prompt** 中写下动作、镜头和声音。
4. 点击 **Run/Re-roll** 生成一段视频，结果会在 Low-res 播放器中播放。
5. 满意就点击 **Approve**，保留这一段并生成下一段；或者点击 **Chain**，让它自动继续。
6. 最后点击 **Upscale** 放大，再点击 **Create movie** 合成完整视频。

**提示**

- 放大功能需要另外安装 [Comfyui-MMH3-UltimateUpscale](https://github.com/bbaudio-2025/Comfyui-MMH3-UltimateUpscale) 及其模型，见 [Requirements](#requirements)。
- 文件保存在 `output/Nexus/<chain 名称>`。从 1.1.1 版开始，chain 名称可以使用中文。
- 按 Ctrl K 可以搜索设置和帮助。

</details>

<details>
<summary><b>日本語</b></summary>

**これは何？** MiniMax H3 で作ったクリップをつなげて、長い動画にするノードパックです。次のクリップは、前のクリップが終わったところから続きます。動き、速さ、向き、音がそのまま引き継がれ、最初からやり直しにはなりません。映像は latent のまま次のクリップへ渡され、デコードと再エンコードを繰り返さないので、長くつなげたときの色ずれやぼやけを抑えられます。

**インストール**

1. ComfyUI 0.34.0 以降が必要です。
2. このパックのフォルダを `ComfyUI/custom_nodes/` に入れて、ComfyUI を再起動します。
3. Nexus は ComfyUI の従来のノード表示向けに作られています。Nodes 2.0 はオフにしてください。

**はじめかた**

1. 空のキャンバスに **H3 Motion Context Nexus** を追加します。配線は不要です。
2. **Model** で、拡散モデル、テキストエンコーダー、映像用 VAE、音声用 VAE を選びます。
3. **Your prompt** に、動き、カメラ、音を書きます。
4. **Run/Re-roll** を押すとクリップが作られ、Low-res プレーヤーで再生されます。
5. よければ **Approve** を押します。そのクリップを残して、次のクリップを作ります。**Chain** を押すと、自動で続けて作ります。
6. 最後に **Upscale** で高解像度にし、**Create movie** で 1 本の動画にまとめます。

**ヒント**

- アップスケールには、別途 [Comfyui-MMH3-UltimateUpscale](https://github.com/bbaudio-2025/Comfyui-MMH3-UltimateUpscale) とそのモデルが必要です。[Requirements](#requirements) をご覧ください。
- ファイルは `output/Nexus/<chain 名>` に保存されます。1.1.1 以降は、chain 名に日本語を使えます。
- Ctrl K で、設定とヘルプを検索できます。

</details>

<details>
<summary><b>한국어</b></summary>

**무엇인가요?** MiniMax H3로 만든 클립을 이어 붙여 긴 영상을 만드는 노드 팩입니다. 다음 클립은 이전 클립이 끝난 지점에서 이어집니다. 움직임, 속도, 방향, 소리가 그대로 이어지며 처음부터 다시 시작하지 않습니다. 화면을 latent 그대로 다음 클립에 넘기고 디코딩과 재인코딩을 반복하지 않으므로, 길게 이어도 색 변화와 흐려짐이 줄어듭니다.

**설치**

1. ComfyUI 0.34.0 이상이 필요합니다.
2. 이 팩의 폴더를 `ComfyUI/custom_nodes/`에 넣고 ComfyUI를 다시 시작합니다.
3. Nexus는 ComfyUI의 기존 노드 화면에 맞춰 만들어졌습니다. Nodes 2.0은 꺼 주세요.

**시작하기**

1. 빈 캔버스에 **H3 Motion Context Nexus**를 추가합니다. 선을 연결할 필요가 없습니다.
2. **Model**에서 디퓨전 모델, 텍스트 인코더, 비디오 VAE, 오디오 VAE를 선택합니다.
3. **Your prompt**에 동작, 카메라, 소리를 적습니다.
4. **Run/Re-roll**을 누르면 클립이 만들어지고 Low-res 플레이어에서 재생됩니다.
5. 마음에 들면 **Approve**를 누릅니다. 그 클립을 남기고 다음 클립을 만듭니다. **Chain**을 누르면 자동으로 계속 만듭니다.
6. 마지막으로 **Upscale**로 해상도를 높이고, **Create movie**로 하나의 영상으로 합칩니다.

**도움말**

- 업스케일에는 [Comfyui-MMH3-UltimateUpscale](https://github.com/bbaudio-2025/Comfyui-MMH3-UltimateUpscale)과 해당 모델을 따로 설치해야 합니다. [Requirements](#requirements)를 참고하세요.
- 파일은 `output/Nexus/<chain 이름>`에 저장됩니다. 1.1.1부터 chain 이름에 한글을 쓸 수 있습니다.
- Ctrl K로 설정과 도움말을 검색할 수 있습니다.

</details>

## Why this exists

ComfyUI can anchor a still or a short clip at any frame of an H3
generation, with the Add Guide for MiniMax H3 node. If that is all you
need, use it. You do not need this pack for it.

Chaining is a different problem, and two parts of it are still unsolved
by anything else.

**The picture goes out to pixels and back at every link.** Add Guide takes
images and encodes them. Chain through it and every join costs a decode, a
resize and a re-encode. That round trip is where the color drift and the
softening down a long chain come from. This pack slices the previous
clip's tail straight out of its latent, so the carried frames are the same
numbers they were, bit for bit.

**The sound restarts instead of continuing.** Add Guide anchors audio
starting at a frame and running forward. To actually continue a
soundtrack, the carried window has to END at the join and reach backwards
into the sound that already played. That is the difference between the
model continuing your track and the model writing something that sounds
like it, and on anything with a beat you hear it immediately.

Everything else here follows from those two: the Trim node that removes
the carried head from the delivery, the Save/Load Latent pair that carries
a clip across without touching pixels, the Seam Probe that measures
whether a join is a real continuation or a convincing imitation, and
Chain Upscale, which takes a finished chain to a higher resolution
without reopening the joins.

Audio was the harder half, and it's the more useful half, since H3
generates picture and sound together. See "Why the audio needed work"
below if you care how.

## Install

Drop the folder in `ComfyUI/custom_nodes/` and restart. At startup you'll
just see:

```
h3_motion_context: nodes registered. ComfyUI is not modified; the layout
checks run on the first use of a Motion Context node.
```

Having the pack installed changes nothing about your other H3 workflows,
and nothing runs until you actually chain a clip. The first time you do,
you'll see:

```
h3_motion_context: ComfyUI H3 layout checks passed, anchors and pinned audio will land where intended
```

Anything else and the node refuses to run. The reason is logged.

On ComfyUI 0.33.4 or older the node says so and points you at version
0.3.1, which runs on both. That is read from the layout code itself
rather than a version number, so a nightly or a fork gets the right
answer.

Upscaling needs one more pack and a model file; see "Requirements" under
"Upscaling a chain".

If you had the separate ComfyUI-H3-Disk-Upscale pack installed, remove
it. This pack replaces it.

## Nexus, the all-in-one node

Add **H3 Motion Context Nexus** to an empty canvas. Nothing needs wiring.

1. Under **Model**, pick the diffusion model (or a GGUF), the text encoder,
   the video VAE and the audio VAE.
2. Write the action, the camera and the sound in **Your prompt**.
3. Press **Run/Re-roll**. The clip plays in the Low-res player.
4. Press **Approve** to keep it and make the next clip, or **Chain** to
   keep going on its own.
5. Press **Upscale**, then **Create movie**.

Every section has hover tips, and the **Help** section covers each part.
Ctrl K searches settings and help together.

- **Modes:** Text, First / Last (start picture, end picture or both) and
  Reference (pictures, video, sound and RefMods).
- **Reference size:** Match sizes reference pictures to the clip, Max keeps
  up to 2048 on the short side, and Size lets you pick anything from 256 to
  2048. Bigger keeps more detail but makes every step slower, so Size is
  there to find the balance. Pictures are never enlarged, and your files
  aren't changed.
- **Adding files:** references, first and last frames and audio tracks are
  picked in a menu inside Nexus, so it stays in full screen. It shows
  ComfyUI's input and output folders, newest first. A file picked in output
  is copied into `input/from_output`. To have a folder of your own there,
  put it in `ComfyUI/input`. **Browse PC** opens your computer's own file
  window, which leaves full screen. Dropping and pasting work too.
- **Takes:** every run of a clip is kept. Switch between them at any time;
  each keeps its own upscale.
- **Upload a clip:** a video of your own can be the clip being made, and the
  next clip continues from it as from one Nexus made. Press **+** in the
  scene bar, then **Upload a clip...**, or drop a video file on the scene
  bar. It is scaled to fill the clip's width and height and cropped from
  the middle. A faster video is brought to 24 fps by dropping frames by
  time, as Load Video (VHS) does at a forced rate; a slower one gets
  in-between frames drawn first, with the frame interpolation model Upscale
  uses for 48 fps (without one, its frames repeat).
  - Longer than the clip length: drag the highlighted part over the video
    to pick which seconds become the clip. It loops while you pick.
  - Shorter: the clip is made shorter, to the longest clip length that fits
    (17k+5 frames). A video too short to be held by the next clip is
    refused and says how long it needs to be.
  - **References** in the editor are the panel's reference pictures. Add
    the people and things in the clip there (+, or drop pictures on it);
    they go into References, so Describe and the clips after it name them
    the same way, and later clips in Reference mode can use them.
  - **Describe** asks the enhancer's LLM about the picked part. It reads
    the References first (each picture and its note), then frames taken
    evenly across the picked part in order (about two a second, 6 to 12)
    with their times, and, with a Whisper model, what was said. It matches
    each person, animal and object to the reference that shows it and
    names it after the reference's note, or gives it a name, and writes
    four sections: PROMPT (the shot, beat by beat, with the camera),
    SUBJECTS (each one, its reference and its look), SPEECH (each line with
    its time and speaker) and SOUND. Its system prompt is
    `prompts/clip.txt` ("Describe an uploaded clip"); a saved one of your
    own takes its place like the others. What is in the box becomes the
    clip's prompt: Story and the enhancer read it to know who is in the
    film and what happened.
  - **Transcript (optional):** with the faster-whisper package in
    ComfyUI's Python and a faster-whisper model folder in
    `ComfyUI/models/whisper` (for example `Systran/faster-whisper-large-v3`
    or a large-v3-turbo CTranslate2 conversion), Describe gets what was said
    with times. Nothing is downloaded for you. Without them Describe says so
    and goes on without it. The model is loaded for the one clip and let go
    after.
  - **Add as clip N** queues it like a run. The video and audio VAEs encode
    it into the chain's latent for that clip, and the text encoder captures
    the description as its conditioning, so Upscale refine works on it like
    on any clip. A take is kept and the clip plays in the scene bar. Nothing
    is sampled, so it takes seconds once the models are loaded.
    Without sound the clip gets silence.
- **Audio track:** one song, voice or other sound under the whole chain.
  Pick where clip 1 starts and every later clip finds its own part, held
  frames and Geiru drop included. Finished clips and movies carry the
  original sound, not the model's copy of it. The waveform under the
  players zooms, scrubs, loops and plays each join, and Start and End
  drag into place.
- **Making room:** drag the bar above the audio track up for a taller waveform
  and lyrics, down for taller players, and double-click it to put it back.
  **Hide buttons**, at the bar's right end, leaves only the waveform and the
  lyrics. Click **Scene bar** or **Clips** under a player to fold the clips
  away. Drag between the columns for their widths. Full screen remembers its
  own sizes.
- **Custom sigmas** (Clip, More settings): type the main pass's noise levels
  yourself, for models made for an exact list. It replaces Steps and
  Scheduler, and **Fill from scheduler** gives you their numbers to start
  from. The refine and the upscale keep their own steps.
- **Samplers and schedulers** (Clip, More settings): everything your ComfyUI
  has, including what other packs add, such as RES4LYF's `beta57`,
  `bong_tangent` and `res_2m`. One a workflow asks for that you don't have
  is marked missing, never swapped for another.
- **Low-res quality (CRF)** (Video) sets how the low-res clips' own video
  files are saved: 16 unless you change it, 10 to 14 if they go to an
  editor. It applies to new takes, and never changes the chain or the
  upscale, which work from the saved latent.
- **Live preview:** the switch above the low-res player. See
  [Live preview](#live-preview).
- **Refine, upscale, 48 fps and sharpen** are built in, with the same code
  as the separate nodes.
- **Story:** switch the Prompt tab from Single clip to Story and an LLM writes
  the whole chain from one idea. See [Story in Nexus](#story-in-nexus).
- **Time lyrics:** finds when each line and word of your song is sung, so
  every clip of a music video gets its own words. See
  [Timing the lyrics](#timing-the-lyrics).
- **Saved prompts:** every prompt you render is saved with the workflow. Your
  prompt and Enhanced prompt each keep their last 50, and a number box under
  each steps through them. **Save** adds one without a render.
- **Sync to chain** (under each prompt): every new clip of the chain uses the
  next saved prompt, so you can write them all first and press **Chain**.
  After the last one the chain stops, loops or repeats the last prompt.
- **Enhancer:** rewrites your prompt and describes your pictures with an
  LLM on your own machine (llama.cpp, or any server that speaks the OpenAI
  chat API) or at an [online service](#online-services). **Extra flags** under the enhancer's settings adds your own
  llama-server flags to its start line (see Story, Which LLM).
- **Speed and memory:** Sage, ComfyUI's attention backends and Sparse
  Attention (Sol-Attn, Spark or SLA). The join is kept at full attention
  without any setup. **Memory** plans for an 8, 16, 24 or 32 GB card.
- **Files** go in `output/Nexus/<chain folder>`.

Nexus is built for ComfyUI's classic node look. Parts of it, scrolling
among them, do not work under Nodes 2.0, and a bar at the top says so while
it is on.

Some options need another pack:

| For | Install |
|---|---|
| Upscaling | [Comfyui-MMH3-UltimateUpscale](https://github.com/bbaudio-2025/Comfyui-MMH3-UltimateUpscale) and its model, see "Requirements" below |
| GGUF models | ComfyUI-GGUF |
| Sage Attention, Chunk FeedForward | KJNodes (Sage also needs a recent `sageattention`) |
| RefMods | ComfyUI-MiniMaxH3Mod |
| Spark in Sparse Attention | ComfyUI 0.48.0 or newer |
| Geiru protection | Roycho's Geiru Context Suite |

### Live preview

Switch on **Live preview** above the low-res player, and the clip being made
shows there while it samples. After every step you see the whole new part so
far, looping at its real speed, through the main pass and the low-res refine.
The finished clip then takes its place. The x hides it for that run. The
switch stays as you set it, for every workflow and preset.

- **Rough** is what you get by default: small and blurry, but enough to see
  the motion and stop a bad clip early. It is worked out on the CPU and
  costs next to nothing.
- **Sharp** needs `taeh3.safetensors` (about 23 MB), madebyollin's tiny H3
  decoder, in `ComfyUI/models/vae_approx`. Get it from
  [madebyollin/taehv](https://github.com/madebyollin/taehv/tree/main/safetensors).
  Kijai's older 2D file has the same name and does not work here. Sharp
  shows up to 12 frames, and fewer when making them takes more than a tenth
  of a step. On an 8 GB card it added about half a second a step to a 192
  frame, 0.41 MP clip (about 4%). If the graphics card runs out of memory
  for it, the rest of that clip's preview is rough.
- The first steps are mostly noise. That is what the clip looks like then.
- It never changes the clip: the same seed gives the same result with it on
  or off, and an error in the preview never stops a run.

### Saved voices

H3 makes up a voice for whoever speaks, and it can drift from clip to clip.
Save the voice once and later clips follow it:

1. Play a clip where they speak and press **Voice** under the low-res player.
2. Drag over a part where only they talk (1 to 15 seconds, 3 to 10 is plenty)
   and press **Play** to hear it.
3. Type their name, the one your prompt uses, and press **Save voice**.

The References tab lists the chain's voices, each with the number H3 knows it
by, a switch, and buttons to play, rename and delete it. They're sound files in
`output/Nexus/<chain>/voices`, so each chain has its own, and Clear latents
leaves them alone. Saving under a name that's already there replaces that voice.

- Reference mode only, and H3 takes 3 sounds at most. Your own sound files go
  first, and voices fill what's left.
- They aren't used with an audio track, which is the whole sound already.
- H3 hears every sound it's given, even one the prompt never names, so in Single
  clip switch off the voice of anyone who doesn't speak in the clip. The same
  goes for your own sound files.
- **Story** picks them itself: save each voice under the person's name in the
  plan, and every clip written after that gets the voices of the people who
  speak in it, and no others. Each clip's card lists them. When there are too
  many, the people who say the most get theirs.
- Enhance and Story write them into the prompt as voice references. If you write the
  whole prompt yourself, use `[audio reference]` as the task type, give the
  voice `reference` in retention_analysis, and say whose voice `<Audio 1>` is
  where they speak. `fully_copy` or `partially_copy` would put the recording
  itself in your clip, room and words included.

H3 numbers sounds in a fixed order: the reference videos' own sound, then your
sound files, then voices. With one video whose sound is on, your first sound
file is `<Audio 2>`. The panel shows the right numbers.

### Plugins

A plugin is a node from another pack that Nexus runs on every clip, right
before sampling. Install the pack and the plugin gets its own section after
Speed and memory, with an on/off switch. Do not put its node in the
workflow: Nexus runs it, and stops if it finds the node there too. Roycho's
Geiru protection is the first.

For pack authors, this is plugin spec version 1. The node needs:

- A `NEXUS_PLUGIN` dictionary on its class (fields below).
- A `model` and a `latent` input. Nexus fills both.
- A function that returns `(model, latent)` as its first two outputs.
- Every other input to be a plain setting with a default: INT, FLOAT,
  BOOLEAN, STRING or a list of choices. A node that needs any other wire
  cannot be a plugin.
- To cope with empty hidden inputs (`graph`, `unique_id` and the like).
- A setting that names an earlier clip to read to be called `source_clip`,
  so remaking that clip makes the later ones sample again.

| Field | What it is |
|---|---|
| `name` | Required. The section's title. |
| `touches` | Required. What it changes: any of `attention`, `model`, `noise`, `latent`, `conditioning`, `upscale_head`. Two plugins that share one get a warning. |
| `version` | The spec version it was written for. Nexus refuses a newer one than it knows. |
| `icon` | One SVG path, drawn in a 16 by 16 box with a stroke and no fill. |
| `order` | Setting names in the order to show them. |
| `always_on` | BOOLEAN settings that are always on and never shown. |
| `lock_when` | Settings greyed out, at their default, while another setting has one of the listed values: `{"blocks": {"block_mode": ["lighting blocks"]}}`. |

Plugins run in name order, after the hold and Sparse Hold. A plugin cannot
change the prompt: it is already encoded by then. One that also guards the
upscale keeps the `h3mc_upscale_guard` classmethod (see "Protection from
other packs") and lists `upscale_head` in `touches`. Only one of those can
be on at a time.

## Wiring

```
MiniMaxH3ImageToVideo / MiniMaxH3ReferenceToVideo (or the t2v path)
  -> H3 Motion Context      <- previous clip's latent (picture + sound)
       conditioning -> guider
       latent       -> sampler, in place of the empty latent
  ...
  decoded IMAGE + AUDIO
  -> H3 Motion Context Trim         <- wire trim_frames and geiru_drop across
  -> Create Video / save
```

Wire `trim_frames` into the Trim node. The carried frames come back at the
start of the new clip and have to come off before you concatenate, picture
and sound together. Wire `geiru_drop` across too, so Trim follows the
Geiru drop switch (see below).

The main sampler takes its conditioning from Motion Context. Every other
sampler takes the plain conditioning, straight from the Reference to
Video or Image to Video node: a low-res refine pass after the main
sampler, and Chain Upscale. Save Latent's `conditioning` input takes the
plain conditioning too.

### How the hold works

Motion Context writes the previous clip's last frames and their sound
straight into this clip's latent and locks them with a noise mask of 0. The
model reads them as finished frames, so nothing is redrawn and it costs no
extra tokens or time. This is Roycho's method, from seitanism's MultiRef.

Two things have to be wired:

- `context_latent`, from Load Latent.
- Motion Context's `latent` output into the sampler's `latent_image`,
  instead of the empty latent. That output carries the held frames. Left
  unwired, the node stops with an error saying so.

### Geiru drop

H3's last frames come out a little degraded, and the motion at the end of
a clip winds down, the way the model was trained to finish a clip. Carried
into the next clip, that slows down or stiffens the motion after the join.
Geiru drop drops the previous clip's last 17 frames so they are made
again: the previous clip is treated as ending 17 frames early, and the
frames just before those are carried over instead. 17 frames is one
whole latent cycle, so the arithmetic stays exact.

It is one switch, `geiru_drop` on Motion Context. Its `geiru_drop`
output carries the setting to the two nodes that need to know:

- **Trim** then also cuts this clip's last 17 frames, picture and sound,
  because the next clip carries on from before them. Turn on Trim's
  `last_clip` for the last clip, which nothing comes after, to keep its
  ending.
- **Save Latent** records it, so Chain Upscale matches it without being
  told.

Turn it on or off in one place and the rest follows. From Roycho's Geiru
Context.

**Keep it the same for every clip of a chain, the last one included.**
The switch on a clip decides where that clip carries on from in the clip
before it. Turning it off for the last clip makes that clip carry on from
the previous clip's very end, past the frames the rest of the chain
skips, so that join no longer lines up. Chain Upscale refuses a chain
that mixes the two, naming the clips to remake. The upscaled movie keeps
the last clip's ending anyway, and so does Nexus's low-res chain movie:
Nexus keeps each clip's cut ending beside it and plays the last clip's at
the end. For a low-res movie made with Trim, turn
on Trim's `last_clip` for the last clip only: its final 17 frames are
then kept, picture and sound. Trim cannot tell which clip is last on its
own. `last_clip` changes nothing but that clip's ending, so leave Geiru
drop on in Motion Context.

`sound_release` (with Geiru drop on) sets how gently the carried
sound hands over to the new sound. It stops pops on noisy sound like
water or wind. 12 is the default, 0 switches at once. With Geiru drop off
there is no room for a handover, so the sound switches at once.

### Carrying the previous clip across

The previous clip reaches the node as a latent, but you can't wire the sampler
straight into `context_latent`. ComfyUI will call it a circular
connection, and it's right: the latent you want is from the previous run,
not this one. Two helper nodes move it across runs through a
file:

```
this run:   SamplerCustomAdvanced -> H3 Motion Context Save Latent
next run:   H3 Motion Context Load Latent -> context_latent
```

Both have a `clip_index` and the numbers mean what they say. On Load, the
clip you're continuing FROM. On Save, the clip this one IS. First clip:
Load 0, Save 1. Making clip 2 from clip 1: Load 1, Save 2. Load also
outputs `shot`, the clip being made counting from 1, for picking
per-shot prompts or settings.

Load 0 does not read a file. Motion Context then passes the incoming
conditioning through and reports `trim_frames` 0, so you can leave the
node enabled for the first clip. Do not mute it.

Do not use queue **run on change** to walk the chain. Each index change is
a separate graph edit, so two widgets incrementing will queue two runs and
skip slots. Use **H3 Motion Context Chain** instead of ComfyUI's Run
button.

The Chain node needs to know which Load and Save it drives. With one of
each in the workflow it finds them by itself, inside subgraphs too. With
more than one, put the Chain node, its Load and its Save in one **canvas
group** (one of those colored boxes you draw around nodes), with exactly
one Load and one Save in it. Until it has a pair, the node says so and its
buttons do nothing. Keep `clip_index` on Load and Save as a number box, not
a wire.

- **Run/Re-roll** is the Run button for this graph. It queues at the
  current Load/Save indices and does not advance them. First clip: leave
  Load 0 / Save 1 and click it. Hate the result? Click it again; the
  retry overwrites that slot.
- **Approve** advances both indices, then queues the next clip once.
- **Chain** is Approve on a loop. After a finished clip it bumps
  Load/Save and keeps going, so a 0/1 clip you already made becomes 1/2
  rather than a re-roll. The exception is Load 0 / Save 1 with no clip 1
  on disk: it generates that first clip, then auto-approves. **segments**
  is how many clips that loop runs: 5 means five clips then stop, 0 means
  keep going until you click **Stop** or reach clip 9999. Stop lets a
  submitted clip finish. Only this controller's own successful prompt
  advances the chain. An error in some other part of the workflow does not
  stop it; the node says so while it renders. An error in something Save
  Latent needs does.
- **Reset** sets Load 0 / Save 1. It does not queue and does not delete
  files.
- **Clear latents** shows the Load folder first. Click **Confirm Clear**
  within eight seconds to delete numbered chain slots
  (`clip_00001.safetensors` and so on) in that folder. The queue must
  be idle. Select a folder under output, not a single file, the output
  root or an input file. Non-slot names and the indices stay put.

Files are named the obvious way, `clip_00002.safetensors` is clip 2.

Auto-saved files (Save at 0) get a trailing underscore
(`clip_00002_.safetensors`) because they're numbered by run, not by clip,
and indexed loading skips them on purpose.

You can also point the loader at a specific file when `clip_index` is
greater than 0; the file is loaded and the index is ignored. Index 0
never reads a file. Latent paths have to stay inside ComfyUI's output
folder.

By default the loader's output is only for `context_latent`. Don't wire
it into a decode node. Turn on `stock_format` if you want a standard H3
latent that stock nodes accept instead. Stock Save/Load Latent won't work
here, it can't handle H3's paired video/audio latent.

The latent carries both streams, so with it wired you don't need to load
the previous clip's video at all. The carried frames are sliced straight
out of it rather than decoded to pixels and encoded again, so they're
exactly what the model made instead of a reconstruction. Nothing shifts
the color or the contrast, so there's no seam to see, and it's faster.

Nothing to set for any of that. Resolution has to match between clips,
since a latent can't be resized; if it doesn't, the node refuses and names
both resolutions.

#### What Save Latent records

Save Latent has four optional inputs. Each one is written into the
clip's latent file, so Chain Upscale can read it later without you
setting anything:

- `pin_frames`: wire Motion Context's `trim_frames`. The carried-over
  length.
- `geiru_drop`: wire Motion Context's `geiru_drop`.
- `prompt`: wire the prompt text. For H3 Chain Prompt.
- `conditioning`: wire the plain Reference to Video conditioning, not
  Motion Context's output. The clip carries its own encoded prompt and
  reference images, so Chain Upscale needs no text encoder, no H3 Chain
  Prompt and no reference images.

Save Latent also records the LoRAs on the model that made the clip, with
their strengths, in the order they were applied. Nothing to wire: they
are read from the workflow being run, following the sampler's model back
through its LoRA loaders. ComfyUI's stock LoRA loaders and the ones that
keep a list of LoRAs with a strength and an on/off switch are read. Behind
ComfyUI's If/Else Switch, only the side that is on counts. If a
loader cannot be read, the clip is still saved, with a warning, and
Chain Upscale can still use LoRAs from its own wire.

Save Latent also records another pack's upscale protection for the clip,
when a node from that pack put one on the latent (see "Protection from
other packs" under "Upscaling a chain"). Nothing to wire.

Wire all four if you might upscale the chain later.

If the conditioning holds something that cannot be stored, Save Latent
stops before writing and says where. After saving, it reads the
conditioning back from the file and checks it is the same; if not, the
clip is saved without it and the run stops, rather than carry a
conditioning that is not its own.

#### Portable latents

The latent file can also travel through ComfyUI's HTTP API, for tools
that drive ComfyUI remotely and keep their own copy of every clip.

- **Save** reports its file in the run's history the same way stock Save
  Latent does (`outputs.<node>.latents`: `filename`, `subfolder`,
  `type: "output"`), so a client can fetch it with `GET /view`.
- **Load** has an optional `folder` widget, `output` (the default, the
  chain behavior above) or `input`. With `input`, `latent_path` names one
  file in ComfyUI's input folder, for example one sent with
  `POST /upload/image`. Index 0 still loads nothing; above 0 that file is
  loaded. Paths that leave the input folder are refused.

Workflows saved before `folder` existed load unchanged and keep reading
from output.

### Reference mode

Put this node after `MiniMaxH3ReferenceToVideo` and wire it as above. Your
reference blocks (image, video, video with audio, audio) are left alone,
and there is nothing to configure.

### Alongside Add Guide

Anchor whatever you like with Add Guide for MiniMax H3 and put this node
after it. Both survive: the carried head decides how the clip starts, the
guide decides what happens where you put it.

Guides anchored inside the carried head are dropped with a warning, for
the same reason a `first_frame` anchor is. So are guides that carry only
sound: the held sound decides how the clip's sound starts.

### Keeping a last-frame target

Wire `last_frame` on the stock conditioning node as usual and put this
node after it. The anchor is kept alongside the head: the
carried run decides how the clip starts, your image decides where it
ends. It keeps the coordinates ComfyUI gave it, including the shift
references apply, so it stays put whatever else is in the graph.

A `first_frame` anchor is dropped, with a warning. The carried head owns
those frames, and a second picture at the same instant would fight it.

## Settings

**context_length** - frames of the previous clip's picture to carry over.
5, 22, 39 or 56. Those are the lengths that are a whole number of latent
steps, which is why the others aren't offered. 5 is just barely fluid, 22
is nearly seamless. Longer windows carry more motion but they come off
the front of the delivered clip, so 56 spends 2.3 seconds of every render
on frames you throw away. **Use 22.**

**audio_context_length** - how much of the previous clip's sound the model
hears, in frames, counted back from its end. The sound under the held
frames is always locked into the clip, whatever this is set to. A longer
value also gives the model the earlier part as a reference that ends
exactly where the held sound starts. That brings back voices: in a clip
with more than one speaker, the held second at the end may only have one of
them. Try 120 (5 seconds) or more. 18 is the default, and adds nothing
extra. So does 0, or anything no longer than the held frames (22, or 39
with Geiru drop on). Longer costs a little time and VRAM.

**geiru_drop** - on or off, off by default. See "Geiru drop" above.

**sound_release** (with Geiru drop on) - how gently the carried sound hands
over. 12 is the default.

**match_tail** (on Trim) - leave it on. H3 rounds its audio grid to the
nearest step, so every clip carries about 8ms too much or too little
sound, and that error stacks at every join.

**last_clip** (on Trim) - on for the last clip of a chain only. See "Geiru
drop" above.

## Low-res refine

A refine pass adds some noise back onto a finished clip and cleans it
again. **H3 Start Noise** makes the sigmas for it from a start noise in
percent and a step count, in place of BasicScheduler and Split Sigmas.
63% and 4 steps is the tested setting.

```
model -> H3 Start Noise -> refine sampler, sigmas
main sampler -> refine sampler, latent (with noise added)
```

## Sparse attention

ComfyUI's Model Sparse Attention lets each part of the picture look
closely at only the parts it scores as relevant. A chained clip's join
suffers under it, because the frames right after the join see the
carried head only in part. **H3 Sparse Hold** runs the
join dense: the carried head and the frames right after it see every
token exactly, and the rest of the clip stays sparse.

```
Load Diffusion Model -> Model Sparse Attention -> H3 Sparse Hold -> sampler
Motion Context trim_frames -> Sparse Hold hold_frames
```

`dense_after` is how far past the join the frames stay dense: 24 frames
is a second. It works with Model Sparse Attention's `sol-attn`,
`spark-attn` (ComfyUI 0.48.0 and newer) and `sla` methods. `vsa` reorders
the picture before attention and is refused, and so is setting
`sink_conditioning` to `text_and_audio`, which leaves the join out when the
clip has references.

`spark-attn` groups similar parts of the picture together before it picks
what to look at closely. Sparse Hold keeps the join out of that grouping,
so it stays in place and runs dense. If your card runs Spark in a way that
cannot do this (possible on RTX 20 cards), the run stops and says to use
`sol-attn`.

Dense attention (flash, sage and the like) needs nothing.

Sparse Hold's model can feed the low-res sampler, a low-res refine pass
and H3 Chain Upscale alike. Chain Upscale ignores `hold_frames`, which
comes from the low-res run and not the clip being upscaled: it sets the
dense join itself for each clip, from that clip's own held frames (the
pin plus any Geiru drop; none for clip 1), and keeps `dense_after`.

## Upscaling a chain

Make the chain at a resolution your card can sample, then upscale it
with **H3 Chain Upscale**. Upscaling each clip on its own reopens the
joins, because each upscale invents its own fine detail. This node keeps
them closed, and decodes straight to disk so a 4x clip never has to fit
in RAM.

For each clip it:

- reads the clip's low-res latent straight from the chain folder
- upscales it in tiles sized from free VRAM
- refines it in tiles stepped together, with the same noise as the
  previous clip across the frames they share, and with the previous
  clip's finished upscale of those frames written into its head and held
  there with a noise mask of 0. H3 reads mask-0 frames clean, the same
  way it reads a keyframe, so the refine continues their detail,
  and the clip's own frames are drawn right next to the real ones. The
  held frames are part of the clip, so they cost no extra tokens. (Credit
  to Roycho for finding how H3 treats masked frames.) With refine off,
  nothing is held, so the head is faded in from the previous clip
  instead.
- saves its own upscale for the next clip
- decodes it to PNG frames on disk and writes the clip's video. Every
  clip after the first is decoded with the previous clip's last latent
  steps before the overlap in front of it, then those frames are dropped.
  The video VAE builds each frame from the ones before it, so a clip
  decoded from a cold start comes out a little brighter for its first
  frames, which showed as a flash at every join.

**Memory between steps.** Chain Upscale clears the graphics card before the
decode and before 48 fps. On 8 and 16 GB cards the models leave RAM too, so
those steps get all the room. On 24 and 32 GB cards, models under ComfyUI's
Dynamic VRAM keep their RAM copy and load again from there. Nexus treats
the model the same way after each clip and each upscale. It also runs
ComfyUI's usual between-nodes clean-up before it samples a clip and before
the low-res refine, since it does both inside one node.

Upscaling never joins the movie. Line the clips up, then press the movie
button once.

**Geiru drop.** A chain saved with Save Latent's `geiru_drop` wired
records it, and the upscale follows it: it holds the same frames the
low-res chain held, decodes the lead-in from just before them, and the
movie leaves out each clip's last 17 frames, picture and sound, since the
next clip never continued from them. Nothing to set. Each clip's own
video keeps its full length, tail included.

For a chain that does not record it, such as one made with Roycho's
Geiru Context Suite (drop_last 17), set **Geiru drop** in the Upscale
card to 17. Leave it off for chains made without a drop. When the chain
records it, that row is greyed out and the recorded value is used. A
chain of one clip so far reads it from that clip, so clip 1 is cut in
the right place before clip 2 exists. The row is also greyed out while
following a Save Latent with `geiru_drop` wired, since every clip will
record it.
(Credit to Roycho, Geiru Context Suite.)

### Requirements

- [Comfyui-MMH3-UltimateUpscale](https://github.com/bbaudio-2025/Comfyui-MMH3-UltimateUpscale)
  installed. The node uses its upscaler code.
- A `minimax_h3_latent_upscaler_3d` `.safetensors` checkpoint in
  `ComfyUI/models/latent_upscale_models`.

### Wiring

```
H3 model                              -> model
plain Reference to Video conditioning -> conditioning (only for clips that did not record it)
H3 video VAE                          -> vae
H3 audio VAE                          -> audio_vae (for chain audio)
an audio file (optional)              -> soundtrack
Save Latent latent_path (optional)    -> latent_path (one queue, below)
```

The refine's sampler, start noise and steps are set on the node itself,
so there is no sampler or sigmas to wire.

Pick the chain in the panel. Nothing else needs wiring: no Load or Save
Latent nodes.

The upscale needs to know the chain's pin, the Motion Context
`context_length`. Chains saved with Save Latent's `pin_frames` wired
record it (see "What Save Latent records" above). Chains saved without it
show a **Pin** setting in the Chain card instead; set it to the
`context_length` you used.

### Clips that carry their own conditioning and LoRAs

Clips saved with Save Latent's `conditioning` wired carry everything the
refine needs from them. The upscale workflow is then just the H3 model,
the video and audio VAEs, and H3 Chain Upscale: no text encoder, which
never loads, no H3 Chain Prompt, no reference images, and no LoRA
loaders.

**LoRAs** in the Refine card picks where the refine's LoRAs come from:

- **from the clip** (the default): each clip is refined with the LoRAs
  and strengths it was made with. The node copies the wired model,
  removes every LoRA on the copy, and applies the clip's from
  `models/loras` with ComfyUI's own LoRA code. The wired model itself is
  not changed. Attention and speed patches (Sage, sparse attention, H3
  Sparse Hold) stay. A chain whose LoRAs change from clip to clip gets
  the right ones for every clip.
- **from the wire:** the wired model is used exactly as it is, and the
  clips' LoRAs are ignored. For upscaling with other LoRAs on purpose,
  such as a detail LoRA the low-res pass never had. The clips'
  conditioning is still used.

Clips with no LoRA record (made before this) always use the wired model.
A recorded LoRA file that is no longer in `models/loras` stops the run,
naming it. A file that changed since the clip was made is used, with a
warning. With "from the clip", anything else that changes the model's
weights the way a LoRA does, such as some model merge nodes, is removed
too; use "from the wire" for those.

The Chain card says what the selected clip carries. A second pass reads
the conditioning and LoRAs the first pass carried into its upscales.

### Protection from other packs

Another node pack can protect the refine of each clip's carried frames,
for example Roycho's Geiru Motion Context Adapter (Geiru Context Suite),
which works against drift down a long chain. To get it, put that pack's
node in the upscale workflow (wired or not) and set it to protect the
upscale; for the Geiru adapter that is MC and Upscale or Upscale Only.

For pack authors: the hand-off is marked `H3MC-HOOK` in the code. In
short, a node class with a classmethod
`h3mc_upscale_guard(settings, recorded=None)` offers protection. It gets
its settings in the upscale run by name, and the settings it saved with
the clip (or None), and returns an object with `active`, `source_clip`,
`key()` and `for_upscale(source clip's upscaled video, clip index)`, or
None. The record it puts on the latent's `h3mc` note is
`{"class": node class name, "settings": {settings by name}}` under
`upscale_guard`. The rest of the note says what Motion Context did and
where the chain is saved.

### Prompts for each clip

For clips that do not carry their conditioning, the refine re-reads each
clip's own prompt, so clip 3 has to be refined with clip 3's prompt. Let
the chain remember them:

- **Low-res workflow:** wire the prompt text into Save Latent's `prompt`
  input. Each clip's file records the prompt it was made with.
- **Upscale workflow:** **H3 Chain Prompt** -> your text encoder ->
  Reference to Video -> H3 Chain Upscale's `conditioning`.

The panel sets H3 Chain Prompt to the clip it is about to run before every
run, including skipped clips, redos and restarts, so the
prompt cannot fall out of step with the clip. It works anywhere in the
workflow; it does not have to share a group with Chain Upscale. A second
pass reads the prompts the first pass carried into its upscales.

For a chain saved without prompts, drive your own list of prompts with
H3 Chain Prompt's `clip_index` output (it counts from 1) and leave its
`prompt` output unwired. If the `prompt` output is wired and a clip
recorded no prompt, the node refuses and names the clip rather than
refining it with an empty prompt.

### Make and upscale in one queue

One workflow can make each clip and upscale it in the same run. Wire H3
Motion Context Save Latent's `latent_path` output into H3 Chain Upscale's
`latent_path` input. That one wire:

- makes the upscale run after the save, every time
- upscales the clip just saved: the chain and clip come from the file
  Save Latent wrote, so Approve, Chain and Run/Re-roll on the Motion
  Context Chain node all just work, re-rolls included
- switches the panel to follow Save Latent. Its upscale buttons are off;
  use the Chain node's buttons. The clip strip, status, player and
  settings still work.

**Follow** in the Chain card turns that off without unwiring: with it
off, making clips upscales nothing and the panel's buttons work again.

Chain Upscale only upscales when it is asked to: when its panel runs it,
or when it follows Save Latent with Follow on. Left in a workflow with
`latent_path` unwired, it skips itself when the rest of the workflow
runs, so the Chain node's Run and Re-roll make low-res clips without
starting an upscale. Tools that queue the workflow through ComfyUI's API
can turn on the hidden `run_upscale` setting to ask for an upscale the
way the panel does.

Feed Chain Upscale the same model as the low-res sampler, taken from
before any node that changes it only for the low-res pass (such as
another pack's protection node), and the plain Reference to Video
conditioning. Every clip is made from the prompt in that run, so H3
Chain Prompt is not needed here.

Making clips never joins the movie, so nothing is encoded twice while the
chain grows. The movie button works while following: it runs Chain
Upscale on its own, without Save Latent or any other part of the
workflow, so it never makes a new clip. To redo out of date clips from
the panel, turn Follow off, or bypass Save Latent (or the whole
generation group); the panel then runs on its own again.

Each run loads the base model, then the upscaler, then the base model
again for the refine, and the upscale's memory peak comes on top of the
low-res workflow's. Two separate passes are faster per clip and easier on
VRAM; one queue saves the second sitting.

Save Latent at `clip_index` 0 numbers its files by run rather than by
clip, so they are not part of a chain, and the upscale refuses them.

Chain Upscale, Save Latent and H3 Chain Prompt can each sit in a
subgraph or on the main canvas. The panel follows the `latent_path` wire
across subgraph edges, and keeps every H3 Chain Prompt in the workflow in
step, whichever subgraph it is in.

### The panel

The node is one panel. Its settings are set from there; the inputs on
the left are wired as usual.

The node keeps whatever size you drag it to. Opening or folding a section
never resizes it; the panel scrolls instead. It stays drawn at every zoom
level. Rows that do not apply are greyed out, with the reason in their
hover tip, rather than hidden, so the panel does not jump.

Always at the top:

- **Chain** picks the chain to upscale from every chain found under
  `output/`, low-res chains and upscale folders alike, with the size it
  comes out at beside it.
- **The clip strip** has one tile per clip, showing the clip's first
  frame: a rough preview straight from the latent at once, using
  ComfyUI's own sampler preview colors, and a sharp one decoded by the
  VAE after the node's first run on the chain. The border shows the
  state: green done, blue video needs re-encoding, amber out of date,
  striped stopped partway, grey not started. Click a tile to select that
  clip. The mark between two tiles turns amber when the second clip's
  head was faded into an older version of the first. Hover a tile for
  the reason it is out of date.
- **The status line** says what the selected clip, the chain and the
  movie are up to, or what a run is doing. Hover it for the full story.
- **The main button** always does the next thing the chain needs, and
  shows the run's progress inside it:
  - **Upscale clip 3**, **Upscale clips 2 to 5** and so on, while any
    clip needs it. Finished clips are skipped, stopped ones pick up
    where they left off, and out of date ones are made again. Stop it
    any time and press it again to carry on. It does not make the movie.
  - **Create movie** once every clip is upscaled and current. It joins
    every clip into one movie in one run, upscaling nothing. It reads
    **Rebuild movie** when a clip or a Video setting changed since the
    movie was made, and **Movie up to date** when there is nothing to
    do. Hover it to see which clips are not ready, or whether this movie
    will be quick or slow, and why.
  - **Stop** removes this panel's waiting prompt or interrupts its own
    running prompt. Finished work is kept.
- **Clip N only** runs the selected clip, if it needs it. Its tail is
  kept, so a single clip is always whole.
- **The menu** holds **Redo clip**, which throws away the selected clip's
  upscale and makes it again from the chain (click twice to confirm the
  same chain, output folder and clip), and
  **Clear frames**, which deletes the PNG frames of every clip and shows
  how much disk that frees. Latents and videos stay.

Under those are two tabs, Player and Settings.

- **Player:** plays the joined movie, or the selected clip's own video
  (whole, head and tail included), on a square black screen as wide as
  the node. Landscape clips get black bars above and below, portrait
  clips at the sides, so the panel never changes size with the clip.
  With nothing to play the screen stays, empty. Under the movie there is
  a marker at every join; click one to watch that join from a second
  before it.
  - The small buttons step a frame back or forward, jump to the previous or
    next join, and loop, with a frame counter alongside. Hover one to see
    what it does.
  - **1x** switches the speed: 1/2, then 1/4, then back.
  - **⟲ J** plays a second either side of the nearest join, over and over.
  - **⤢** fills the page. Scroll to zoom in, drag to move around,
    double-click to reset, Esc to close.
  - Keys, once you have clicked the player: Space plays or pauses, the
    arrows step a frame, Shift and the arrows jump to a join.
  - **⇩ PNG** drags the frame on screen out as a PNG, at full
    resolution: onto the canvas, onto a Load Image node, or into a
    folder.
  - **Save** copies the video on screen, a clip or the movie, to
    `output/video`, beside ComfyUI's own saved videos, with a numbered
    name like `h3_context_clip01_00001.mp4`. Later runs never overwrite
    it. The button reads **Saved** once that exact version is saved; a
    new version of the clip can be saved again, under the next number.
  - A movie that no longer matches the clips is flagged above the
    picture, naming the clips that changed since it was made.
  - While anything is queued or running, the player shows a still picture
    and closes the video file, because an open video, even a paused one,
    takes graphics card time from the render. The video comes back when the
    queue is empty. Press play or click a tile to watch one during a run.
    Nexus's players do the same.
  - While following Save Latent, the player switches to each clip as its
    run finishes, so the latest render is the one on screen. Click a
    tile to play that clip instead; it does not change the clip being
    made.
  - The line under it gives the size, frame rate, codec, whether it was
    encoded on the GPU or CPU, and the file size.
  - Browsers can't show ProRes, and most can't show H.265. For those the
    player makes a browser copy (H.264, kept in ComfyUI's temp folder,
    made once per version of the file) and plays that. The file itself
    is never changed, and dragged frames come from the real file.

- **Settings:** four cards. Each shows a one-line summary in its header
  and folds away. Refine and Video have their own on/off switch.
  - **Chain:** Joins (chained or separate), Follow (only with
    `latent_path` wired), Output, and **Pin**, which shows only when the
    chain does not record it.
  - **Upscale:** upscale model (greyed at 1x), scale, the size it comes
    out at, the shape of the join fade (refine off, chained only), and
    Geiru drop (only for chains that do not record it).
  - **Refine:** LoRAs (from the clip or from the wire), sampler, start
    noise and upscale steps. While on, it
    shows how the refine will be tiled and how many tokens each step
    takes against the crash ceiling. The token budget, tile overlap and
    smallest tile are under Advanced.
  - **Video:** sound, codec, frame rate and smoothing model, sharpen, CRF,
    encoder speed, audio quality, GPU encoding, whether to keep the
    frames, and Save copies. CRF, speed and audio are greyed out for
    ProRes, which has none of them. Smoothing is greyed out at 24 fps. GPU only works when
    the server found a working NVIDIA encoder.

If the clip before the selected one is not done yet, the panel says so,
since this clip will need redoing once that one is upscaled.

Changing `codec`, `crf`, `encoder_speed`, `audio_kbps`, `gpu_encode`,
`sound`, `frame_rate`, `smooth_model` or `sharpen` shows every clip made
with the old settings as needing re-encoding, and the movie as out of date. The main button then
re-encodes the clips from the saved upscales, without upscaling again,
and **Rebuild movie** remakes the movie.

New upscales also record the identity of the upscale model and any
LoRAs loaded from the clip record. Replacing those files under the same
names marks affected clips out of date. Older clips without those
identities stay playable; **Clip N only** rechecks them on the next run.

A new low-res take of a clip (the same index made again) deletes that
clip's old upscale as soon as the panel sees it, so the player never
shows the old take as that clip. Copies kept in `output/video` with Save
or `save_copies` are not touched. To keep the old take, save it first,
or save the new one to a different index.

Redoing a clip makes the clip after it out of date, because that clip's
head holds the old version's frames. The panel shows it as out of date,
and the main button redoes it. Clips refined with an older join method
show as out of date too, and are redone the same way.

With refine on, a different model, LoRA, prompt or reference image also
makes a clip out of date, and so does changed protection in the
upscale workflow. The panel can't see those ahead of time; the next
run finds it and makes the clip again.

### Settings

- `scale`: 1x, 1.5x, 2x, 3x, 4x, or Custom, which shows a box for any
  scale from 1.1x to 4x. The size snaps to the nearest 32 pixels. Every
  clip of a chain needs the same scale. 1x keeps the clip's size and
  skips the upscale model: only the refine (for detail) and the frame
  rate (for 48 fps smoothing) are applied. With refine off, 1x at 48 fps
  is smoothing only.
- `joins`: chained or separate. See "Clips made on their own" below.
- `save_copies`: on, every clip video and movie this node makes is also
  copied to `output/video`, the same as the player's Save button. A
  video already saved, unchanged, is not copied again. Use it when you
  make single clips into the same slot, so each take is kept.
- `refine`: re-sample the upscale. Off is faster and softer, and the
  model never loads.
- `lora_source`: from the clip or from the wire. See "Clips that carry
  their own conditioning and LoRAs" above.
- `sampler_name`: the sampler the refine uses. Default euler.
- `start_noise`: how much the refine changes the clip, in percent. Lower
  only sharpens; higher redraws more detail, but faces and small things
  can change. Default 63.
- `upscale_steps`: steps the refine takes. Default 4. 63 with 4 steps is
  the tested setting. More settles a heavy refine and helps tiles match,
  but each step is another pass over every tile.
- `make_video`: decode each clip and write its video. Off
  makes the upscaled latents only, for a first pass that a second H3
  Chain Upscale reads. The video settings are then not used.
- `sound`: `chain audio` uses the sound the chain made, including sound
  shaped by an audio reference on the Reference to Video node. `silent`
  has none. A wired `soundtrack` replaces the joined movie's sound either
  way, cut or padded to the movie's length.
- `codec`: H.264 plays almost everywhere. H.265 makes smaller files but
  encodes slower. ProRes 422 HQ makes a large `.mov` for editing
  software, visually lossless, with uncompressed sound. Changing codec
  replaces the old file rather than keeping both.
- `crf`: picture quality. Lower is better and makes bigger files. 10 to
  14 for files you will process further, 16 to 18 for a final movie (it
  looks the same at a fraction of the size), 23 for a quick draft. Avoid
  0: huge files that many players will not play. Default 14. Not used by
  ProRes.
- `encoder_speed`: CPU encoding only. Slower makes smaller files at the
  same quality. Default slow. Not used by ProRes.
- `audio_kbps`: sound quality, 128 to 320. 192 is fine for sharing, 320
  is the best. Not used by ProRes.
- `gpu_encode`: encode H.264 and H.265 on an NVIDIA card when it works
  here. Much faster at 4K and up. If the GPU encoder fails partway, that
  file is made again on the CPU, so a run never fails because of it.
- `keep_frames`: keep the PNG frames after the videos are built. Off,
  each clip's frames go as soon as its video is written. The movie does
  not need them. Kept, changing a Video setting later skips the decode.
- `frame_rate`: 24 or 48. See "48 fps" below.
- `smooth_model`: the model that makes the in-between frames at 48 fps.
- `sharpen`: crisps up the finished frames, after 48 fps. 0 is off, 0.35 is
  gentle, 1 the strongest. Soft edges get sharper and crisp ones are left
  alone (contrast adaptive sharpening, AMD's RCAS). The frames kept on disk
  are not sharpened.
- `follow_save_latent`, `pin_length`, `geiru_drop_last`: see "Make and
  upscale in one queue" and "Geiru drop" above.
- `token_budget`, `tile_overlap`, `min_tile_size`, `blend_curve`:
  advanced. Lower `token_budget` if the refine runs out of VRAM. Above
  about 74,900 the INT8 fast kernels crash. The held frames are part of
  the clip, so every clip uses the same budget as the first.
  `blend_curve` shapes the join fade, and is only used with refine off.

Changing any setting that alters the picture redoes the clips it
affects. Changing only a Video setting re-encodes without upscaling
again.

### A second pass

The upscaler goes up to 4x in one pass. For more, or for two 2x steps
with a refine at each size, run H3 Chain Upscale twice:

- Pass 1: **Chain** the low-res chain, **Output** for example
  `up_pass1`, **Video** off. It makes the upscaled latents only.
- Pass 2: **Chain** `up_pass1`, **Output** for example `up_pass2`,
  **Video** on. It reads pass 1's clips as its chain and makes the video.

Pass 2 reads the held frames, the pin, the Geiru drop and the prompts
from pass 1. Pass 2 only reads pass 1 clips whose upscale is finished
and current. Redo a clip in pass 1 and pass 2 shows it, and the clip
after it, as out of date.

Pass 2 refines at the larger size. At 2x that is four times the pixels,
so expect each clip to take about four times as long as in pass 1.

### Clips made on their own

Single clips made one after another, not carried on from each other,
can share a folder too: Save Latent writes each to its own index, with
no pin. They can't be joined as a chain, so the panel says which clips
were made on their own and offers **Upscale separately**. That sets
**Joins** to separate (Settings, Chain):

- each clip is upscaled on its own, as if it were the first. Nothing is
  read from the clip before it, and the pin and Geiru drop are not used.
- you pick clips in the strip the same way, and the main button
  upscales every clip that needs it.
- the movie puts every clip end to end, whole, with hard cuts and each
  clip's own sound. Clips of different sizes can't make one movie; the
  panel says so, and each clip can still be saved on its own.

Switching Joins marks clips 2 and on out of date, because they are made
differently. Clip 1 is the same either way.

### The joined movie

Each clip after the first starts with its own copy of the previous
clip's last frames. The movie keeps one copy, cut in the right place for
each:

- **Picture:** the previous clip's copy is dropped. With refine on, this
  clip's head already is the previous clip's upscaled frames, held
  through the refine. With refine off, this clip's head is faded in from
  the previous clip's frames instead.
- **Sound:** this clip's copy is dropped, which is where Motion Context's
  Trim cuts the low-res chain. The last 20 ms of the previous clip fade
  into this clip over the same moment, using real sound from both
  clips. Nothing is reversed or invented, so a beat on the join stays one
  beat.
- **Geiru drop:** with it on, each clip's last 17 frames are left out
  too, picture and sound, just as Trim leaves them out of the low-res
  chain.

The movie comes out exactly as long as the low-res chain, in sync.
The movie button stays off, naming the clips in its hover tip, while any
is not upscaled or is out of date.

Each clip's video is written with a keyframe, a self-contained frame,
exactly where the movie cuts it. The frames after a keyframe never look
back past it, so the cut never needs a frame from the other side. H.265
is always written so that holds for every frame group, not only at the
cut. So the movie is made by copying each clip's video up to its cut,
with nothing decoded or compressed again: a 4K movie takes seconds, and
it looks exactly like the clips. The sound is rebuilt from the clips'
audio with the crossfade above.

The movie is made the slow way, decoding every clip to frames and
encoding once, when:

- a clip was encoded without a keyframe where the movie cuts it. Change
  CRF and back, or redo the clip, to give it the keyframe.
- the clips were made with other Video settings than the movie's, or on
  a mix of GPU and CPU.

### 48 fps

H3 makes 24 frames a second. At 48, a frame interpolation model draws a
new frame halfway between every pair, so motion comes out smoother. It
uses ComfyUI's own frame interpolation (the Load and Run Frame
Interpolation Model nodes, ComfyUI 0.20.1 and newer). Nothing is
installed or copied into this pack.

- Put a RIFE or FILM model in `ComfyUI/models/frame_interpolation`.
  ComfyUI's own repackaged ones are at
  [Comfy-Org/Frame-Interpolation](https://huggingface.co/Comfy-Org/Frame-Interpolation/tree/main/frame_interpolation).
  `rife_v4.26_heavy` is picked first when it is there.
- Set **Frame rate** to 48 in the Video card and pick the model under
  **Smoothing**.
- The PNG frames on disk stay 24 fps. The new frames are made on the way
  into the video, a few at a time, so RAM use stays small at any size or
  length, 4K included.
- Each clip comes out with exactly twice the frames, so it is just as
  long as at 24 and the sound stays in sync. The model makes nothing
  after a clip's last frame, so that frame is shown twice.
- The movie still joins in seconds by copying. Each clip already holds
  the frame on the far side of its join (the next clip's head is its
  frames), so the frame between the two sides is made inside the clip,
  and the join stays smooth.
- Clips set to separate (see "Clips made on their own") are smoothed one
  at a time, so the hard cut between two clips is never blended.
- Switching between 24 and 48, or changing the model, re-encodes the
  clips from their frames. Nothing is upscaled again.
- It adds a little time per clip, mostly the bigger encode: twice the
  frames to compress. GPU encoding keeps that short. The file comes out
  somewhat bigger, not twice the size: the in-between frames are cheap
  to store.
- A hard cut inside a clip is not smoothed. Blending two different shots
  would make one muddy frame, so the frame before the cut is shown twice
  instead. Each pair is compared on a small copy with brightness taken
  out, so strobes, flashes and colored light are not mistaken for cuts,
  and fades and moving shots are smoothed as normal. The log lists the
  cuts it held.
- ComfyUI's progress bar for each batch of frames is kept out of the
  console. The node logs one line per clip instead.

If ComfyUI ever changes how its frame interpolation nodes work, the node
refuses to make a 48 fps video and says so, rather than writing a wrong
one. Set Frame rate to 24 until the pack catches up.

### Where files go

The chain is only read from. The upscale goes into **Output**, a folder
under `output/`, for example `renders/mall_final`. Leave it empty for
`output/h3_chain_upscale/<chain folder>/`.

- `clip_00001/clip_00001.mp4` and so on, each clip whole, head and tail
  included (`.mov` for ProRes)
- `clip_00001/frames/` while frames are kept
- `<folder name>_upscaled.mp4`, the joined movie (`.mov` for ProRes)
- `output/video/<chain>_clip01_00001.mp4` and on, `<chain>_movie_00001.mp4`
  and on: copies kept with Save or `save_copies`. Never overwritten.
- `temp/h3_preview/`, the player's browser copies. ComfyUI clears its
  temp folder when it starts.

One chain per output folder. The folder records which chain it holds,
and pointing a different chain at it is refused rather than mixing the
two.

## H3 Disk Decode

Decodes any H3 video+audio latent to PNG frames on disk, then builds an
MP4, so a large clip never has to fit in RAM. Use it for a single clip
outside the upscale pass.

- Writes frames to `output/h3_disk_decode/<output_name>/frames` and
  `<output_name>.mp4` beside them, at 24 fps.
- `frame_rate` 48 and `smooth_model` make the MP4 at 48 fps, the same
  way as Chain Upscale (see "48 fps" above). The frames on disk stay 24,
  so a stopped decode still resumes.
- `trim_frames` cuts frames off the front, picture and sound. For a
  chained clip, wire it from H3 Motion Context.
- Load the latent with Load Latent's `stock_format` on.
- A stopped decode resumes with the same `output_name`, latent, trim
  and video VAE. Use a new name if you switch VAEs or the saved frames
  predate VAE tracking. This prevents mixing frames from different decoders.
- The standard H3 video VAE decodes in tiles. Sol-H3-VAE also works, but
  holds the whole clip in VRAM at once.

## Story: an LLM writes the whole chain

**H3 Motion Context Story** has a local LLM write a whole chained film from a
general idea: the plan, the dialogue and every clip's prompt, each picking
up exactly where the last clip ended. You give the idea once and queue.

One node, one output (`prompt`, into H3's text input), and nothing else to
wire. It reads what it needs from your workflow:

- **The chain:** Motion Context's Save Latent, its folder and `clip_index`.
  The story is saved in that folder, next to the clips, as
  `<name>_story.json`. It follows the Chain node by itself: Approve and
  Chain write the next clip, Run/Re-roll and Reset reuse the clip's prompt,
  and a failed run gets the same prompt again. When a clip gets a new take,
  the prompt of the clip after it is marked **old take** and written again
  when the chain gets there. A prompt you edited is kept instead, and the
  panel says so.
- **The last clip's ending:** the tail of its saved latent, decoded with the
  video VAE wired into your H3 node, so no video has to be saved. The VAE
  loads for a moment, before the LLM, and is freed right after.
- **Timing:** Motion Context's hold and Geiru drop, and the H3 node's
  length, typed in or wired from a number node. The panel shows the length
  and how many spoken words fit. If your workflow only works a number out
  while it runs, the panel asks you to type it.
- **References:** the pictures wired into H3's Reference to Video node,
  followed back to their Load Image nodes, with H3's own numbers. The panel
  shows them with a note each. **Describe** has the LLM look at one now and
  write its note, which you can change. An empty note means the LLM describes
  the picture itself when it writes a clip, and remembers it for every story;
  its description then shows in the box. A picture that doesn't come from a Load Image node keeps
  its number, and its note is all the LLM knows about it. The list follows
  the workflow as you wire. Pictures can be added or swapped partway through
  a film: the next clip that's written uses them, and a swapped one gets a
  new definition, and the plan's character list is updated to match. A prompt already written with other references is marked
  **references changed**; press Rewrite to write it with the new ones. Add
  new pictures after the others, so the numbers in earlier prompts still fit.

- **Reference videos and sounds:** the ones wired into the same node, with
  H3's numbers. The LLM watches several frames of a video, or uses your
  note. It can't hear, so a sound needs a note saying what it is.
- **Prompt type:** Reference when H3's Reference to Video node is in the
  workflow, First / Last when its First / Last node is, Text otherwise. The
  panel shows which, and can set it by hand.
- **First and last frames:** the pictures wired into the First / Last node,
  followed back to their Load Image nodes. Clip 1 is written by Nexus's
  matching prompt (first frame, last frame, or both) with the LLM looking
  at the frames. With a last frame, every later clip is written to end on
  it.

**Carrying on a film Story didn't start.** Make the first clips with your
own prompts, set the Chain node to the next one, write in Story idea what
the film is and what happened so far, and queue. Story reads the prompts
Save Latent recorded (wire the prompt text into its `prompt` input) and how
the last clip ended, plans the film from there and writes the next clip. Your
own prompts are never written over by a run. Clips with no recorded prompt
still count, but Story only knows them from the idea and the last clip's
ending.

**Music videos.** Slice the song as you do now, one part per clip, wired into
H3 as `<Audio 1>`, and switch on **Music video**. Your dialogue box becomes
**Lyrics**. Every line is written as sung (`sings:`), the song is marked
`fully_copy`, and nobody talks. Two ways to give the lyrics:

- A clip at a time: the words sung in clip 1, an empty line, the words sung
  in clip 2, and so on. A lone `-` is a clip with no singing. You can add
  the next clip's words as you go.
- With times, `[mm:ss.xx]` in front of each line: each clip finds the words
  sung in its own part of the song, held frames and Geiru drop included, and
  a line that runs across a join is cut there. **Song starts at** says where
  in the song clip 1 begins. If every word has a time as well, as in an .lrc
  with `<mm:ss.xx>` in front of the words, it is cut at the word really sung
  there. Nexus can make one: see [Timing the lyrics](#timing-the-lyrics).

It also works outside Motion Context: name the story in the panel's
"Outside Motion Context" section, and it reads each clip's ending from the
newest video or image sequence this workflow wrote (saved or preview). It
moves to the next clip once the last one's output appears. After a ComfyUI
restart it looks in the folders of the workflow's save nodes instead.

### Story in Nexus

Set the Prompt tab to **Story**. It's the same writer as the Story node, with
nothing to wire:

- The clip length, carry over, Geiru drop, video VAE and chain are Nexus's
  own. So are the references: the ones switched on, in their order, with
  their notes, roles and RefMods.
- **Run/Re-roll** writes the clip's prompt if it has none, then renders it.
  Re-rolling keeps the prompt. **Rewrite** on the clip's card writes a new one.
- **Approve** and **Chain** write each next clip from how the last one ended.
  Chain stops at the story's last clip, or after **Chain makes** clips,
  whichever comes first.
- Picking another take brings back the prompt and the lines it was made from,
  and the next clip is written again to follow it. A take made in Single clip
  mode counts too, with its own prompt.
- With an **audio track** loaded, the film is a music video: the dialogue box
  takes the lyrics, and [mm:ss] times are times in the track. See
  [Timing the lyrics](#timing-the-lyrics).
- **Clear latents** deletes the chain's clips (latents, low-res videos and
  takes) and keeps the story, the chain movie and upscales. **Start over**
  wipes the story and goes back
  to clip 1. The old film's clips stay in the folder until you clear
  them, but the new story doesn't carry on from them.
- **Clear upscales** deletes every clip's upscale in the chain's upscale
  folder, clips that have left the chain included, after telling you how much
  space it frees. The upscaled movie and saved copies are kept.

The story is kept in `output/Nexus/<chain>/clip_story.json`.

### Timing the lyrics

For a music video in Nexus. Load an audio track, set the Prompt tab to
**Story** and put the whole song's words in **Lyrics**, a line to a row.
Headings like `[Chorus]` and empty rows may stay. The buttons are under the
waveform.

- **Time lyrics** listens to the track and puts a `[mm:ss.xx]` in front of
  every line. Your words stay as you typed them; only the times come from what
  it hears. The first time it asks to download its model, HeartTranscriptor,
  about 3 GB, into `ComfyUI/models/h3_lyrics/HeartTranscriptor`. It needs the
  graphics card for a moment, so it unloads the LLM and ComfyUI's models
  first, and itself afterwards. It can't run during a render.
- **Lines that have times already** are only replaced if you say so. **Keep my
  lines, find the words** leaves every line where you put it and finds only
  when its words are sung.
- **With the Lyrics box empty** it writes down what it hears as a first draft.
  Singing is often misheard: correct the words, then press Time lyrics again.
- **The lines under the waveform** sit where they're sung. Orange ones are
  guesses: hardly any of their words were heard, so they were placed between
  their neighbors. Click a line to go to it, double-click to hear it, drag it
  to move it.
- **Tap** (or T, with the waveform clicked): play the track and tap as each
  line starts. A line without a time goes in at the playhead. Once every line
  has one, the line nearest the playhead moves to it, so lines never jump over
  each other. This needs no model.
- **Follow** (or F) zooms in to 12 seconds and scrolls the waveform and the
  lyrics by as the track plays, with the playhead staying put, so you can see
  whether each line starts where you hear it. **-** and **+** set how much is
  on screen.
- **Undo** (or Ctrl+Z, with the waveform clicked) takes back taps, drags, Time
  lyrics, Load and Clear times. **Clear times** takes the times off every line,
  to tap the whole song in from the start.
- **Load .lrc** and **Save .lrc** keep the lyrics as a file. **Save word
  times** adds a time to every word, which Story also reads. Not every music
  player does. Both are saved in the chain's folder, named after the track, and
  the next save goes over the last. Clear latents leaves them alone.

Times are usually within a few tenths of a second. Long held notes and words
after an instrumental part are the ones to check. A line with no time is left
out of the clips once other lines have one.

### Which LLM

The prompting process is complex enough to need a capable model to run
it. For each clip, one model re-plans the story, reads the last clip's
ending from its frames, writes the dialogue, and then writes a long,
strictly structured prompt that has to keep every field and speech tag in
place.

**Recommended: Qwen4 35B A3B, with its vision file (mmproj).** It writes
the prompts well and follows the whole process closely. It also suits cards
with little memory. The A3B in its name means only about 3 of its 35
billion parameters work on each word, so most of the model can sit in
system RAM and it still writes at a usable speed. Qwen3.6 35B A3B works the
same way and handles the job too.

Running **Basalt** instead of llama.cpp? In Nexus's Enhancer section, or the
Story node's LLM section, pick My own server and type its address, such as `http://127.0.0.1:8080`. Start it
with `--vision dynamic` and a context of 24576 or more. Nexus tells it to
unload its model before every render, and it loads again when it's next
needed. When it has too little memory left to read a picture, Nexus and Story
unload it, clear ComfyUI's models off the card and try once more. Switch **Unload
the server before renders** off, under the address, if it runs on another card
or computer. Any other server of your own works too, but keeps its memory
during renders, unless it says it can unload.

**Making a server, or a proxy for one?** To be unloaded before renders, as Basalt
is, it needs two things:

- `GET /health` answers with `{"unload": true, "loaded": true}`. `loaded` is
  whether the model is in memory now.
- `POST /unload` drops the model and answers `{"status": "unloaded"}`, or
  `{"status": "not loaded"}` when there was nothing to drop. While it's busy
  with a request it answers with error 409, and Nexus asks again for a few
  seconds.

The model has to load again by itself with the next request.

**Ollama** works the same way: type its address, such as
`http://127.0.0.1:11434`, and the model's name as `ollama list` shows it.
Ollama sets the context size itself, so give it 24576 or more for Story.

The address has to be plain: `http://` or `https://`, a name or number, a
port and a path if your server has one. Nexus doesn't follow a server that
sends it on to another address, so type the final one.

Three boxes under the address are for any server of your own:

- **API key**, if the server asks for one. It is saved on this computer,
  only ever sent to that address, never shown again and never put in a
  workflow. Changing the address means typing the new server's key.
- **Model name**, for Ollama and servers with several models. Type
  it the way the server names it. It writes, and describes pictures if it
  can see them. Left empty, the server uses the model it has loaded.
- **Longest answer**, in tokens, the LLM's thinking included. Left on Auto
  it is 3072 for Enhance, 400 for Describe and 4096 for Story, with 12288
  more when thinking is on. Raise it if answers get cut off, for example
  with a model that always thinks, and keep it below the server's context
  size.

#### Online services

No graphics card memory to spare for an LLM? In Nexus's Enhancer section,
or the Story node's LLM section, pick **Online service**, then OpenRouter, ChatGPT, Gemini, Claude, or Other
for any more that speak the OpenAI chat API. OpenRouter reaches models from
many companies with one key.

- **Your prompts and reference pictures are sent to that service.** With a
  local LLM they never leave your computer or network.
- It needs an **API key** from the service. Most charge for what you use,
  and a ChatGPT or Claude subscription is not an API key. The key is saved
  on this computer, only ever sent to that service, never shown again and
  never put in a workflow. Each service keeps its own.
- **Find models** lists the service's models. Clear the box and type part of
  a name. Describe and Story need a model that can see pictures. For
  OpenRouter the list says which models can and which are free, free ones
  first; type "free" to see only those.
- **openrouter/free isn't one model.** OpenRouter picks a free one at random
  for every request, so one Story clip can be written by several. Pick a
  model by its own name for steadier results.
- **Free models are often busy.** Nexus asks a busy service again twice,
  after 5 and 20 seconds, then says who was busy. One that goes silent is
  given up on after 2 minutes (3 with Thinking on). Story shows what it is
  waiting for beside each step. It keeps the steps it
  finished, so press Write next again later, or pick another model. Story
  sends several long requests for each clip, so it needs a dependable one.
- Nothing loads on your computer, so renders keep all of its memory.
- **Thinking off** asks the model to think as little as it can. Some always
  think a bit. The answer gets 12288 tokens more for that whichever way the
  switch is, and you only pay for what it writes. **Longest answer** replaces
  that length.
- Temperature and the other sampling settings aren't sent, because several
  services refuse them.
- A service can decline a prompt. Nexus says so; change the prompt or use
  another model.

#### Sampling settings

An empty Temperature uses 0.7. Any other sampling box left empty sends
nothing, so llama-server uses its general value, not one tuned for your
model. Qwen's own settings for Qwen4 35B A3B, which the panel's LLM section
shows too:

| | Thinking off | Thinking on |
| --- | --- | --- |
| Temperature | 0.7 | 1.0 |
| Top P | 0.8 | 0.95 |
| Top K | 20 | 20 |
| Min P | 0 | 0 |
| Presence penalty | 1.5 | 0 |
| Repeat penalty | 1.0 | 1.0 |

Thinking off is the one to start with: it is faster, and Story already
works in small steps. Enhance follows the same setting, and Nexus has a
Thinking switch for it in its Enhancer section. With it on, Nexus starts
the LLM with a context size of at least 24576 so the thinking fits, and asks
once more without thinking if it still runs out of room.

**Extra flags** (in the LLM section here and under Nexus's enhancer
settings; shared, kept on this computer, never in a workflow) adds your
own llama-server flags to the end of its start line, typed as on a command
line: for example flash attention, KV cache types, thread counts, batch
size, or keeping some MoE expert layers in system RAM. A flag of yours that
sets the context size, GPU layers or thinking replaces the panel's setting.
Only flags for speed, memory and sampling are allowed, because anyone who
can open your ComfyUI page can change this box. Any other flag is refused,
the panel names it, and the LLM won't start until it's removed. If you need
one of those, start llama-server yourself and pick My own server. The
console's "Starting the LLM" line shows the full command. Story always
starts the LLM with a context size of at least 24576, whatever the panel
says, because prompts come out broken or cut short with less. A higher
number is used as it is. A context size in Extra flags replaces both, and
the panel warns when it's too small.

### The panel

- **Story:** the idea, your own dialogue (optional, one `Name: words` line
  per spoken line; when filled in, only your lines are spoken, word for
  word. With an empty line between blocks, block 1 is spoken in clip 1,
  block 2 in clip 2 and so on, and a lone `-` is a clip where no one speaks;
  the panel says when a block is too long for its clip. With no empty lines
  they're handed out across the clips by time, as much as fits in each, and the
  plan knows which clip each line lands in), the number of clips (0 =
  open-ended), **Beats ahead** (open-ended films only: how many beats each
  re-plan writes, 1 to 20, 6 to start; fewer is faster and follows what was
  made more closely, more keeps a steadier direction; with a set number of
  clips the whole film is planned and this is greyed out), the seed, a steer
  for each clip (below), and whether the model may think before writing dialogue. The number of
  clips can be changed partway through: the beats ahead are planned to fit.
- **Steer clip** says what should happen in a clip. Every clip has its own
  steer: pick a number, type, pick the next, and press Chain when you're done.
  The clips that have one are listed under it; click one to go to it. The
  number starts on the next clip that isn't rendered. The planner knows the
  steers ahead, so the story leads up to them. It writes that clip's beat to
  fit, and so do the lines Story writes; locked beats and lines you typed stay
  as they are. With your own dialogue in blocks as well, you can set both what
  happens and what's said in every clip before the chain starts. A clip that
  already has a prompt is written again with a new steer the next time it runs,
  once: later re-rolls keep the new prompt. **Rewrite** uses the clip's own
  steer. A prompt you edited is kept, and the panel says to press Rewrite.
- **Write next** writes the next clip's prompt right away, without a
  render, so you can read and edit it first. The run then uses it. The
  writing runs in the background and the status line shows each step;
  the clip appears when it's done, even after a page reload. **Stop** ends
  it. A write that's stopped or fails keeps its finished steps, so the next
  try carries on from there. The LLM stays loaded for five minutes, so a
  Rewrite starts at once, and is unloaded as soon as anything is queued.
- **Clips:** every clip's beat, its lines, the lines still waiting, and its
  prompt, which you can edit; an edit saves when you click out of the box,
  or when the clip being written is done. Change what's spoken in a prompt
  and the later clips carry on from your version. **Rewrite** gives a clip a new prompt and adds 1
  to the LLM seed, unless you changed the seed yourself; the clips after it
  are dropped. Each card shows the seed its prompt was written with.
- **Plan:** the characters, setting, style, way of speaking and arc, and
  the beats. Before each clip the LLM rewrites the beats still ahead from
  what was actually made. A beat you edit is saved and locked when you click out of it: the LLM keeps
  it word for word and plans the others around it. When its clip is
  written, a locked beat is your instruction, not a loose goal: it gets
  its own section in the message, the clip carries it out in full
  starting from where the last clip ended, and the dialogue serves it.
  Only the steer field and the required dialogue come before it. The lock button next to
  each beat locks or unlocks it, and **Lock all** and **Unlock all** above
  the beats do it for the whole plan. Rewriting clip 1 makes a new plan built
  around your locked beats, which stay locked. With every beat ahead
  locked, there's nothing to plan and that step is skipped.
- **References**, plus **Add picture** for workflows without a reference
  node. With one, H3 only gets the pictures wired into it.
- **Look:** the list at the top right. Nexus and Story nodes always wear the
  same look, whichever one you change it on, your own looks included.
- **LLM:** a llama-server Nexus runs, your own server or an
  [online service](#online-services), each with its settings. This
  is Nexus's enhancer setup, shared by both, kept on this computer and
  never in a workflow. Reading clip endings and describing references needs
  a vision file (mmproj). If Nexus has a separate caption model, that one
  looks at the pictures and the main model writes, which costs one more
  model load per clip.
- **Start over** wipes the story. With Motion Context, press Reset on the
  Chain node first. Clips left in the folder from an earlier film are not
  mistaken for the new one's. Running clip 1 with a new story idea starts
  the new film too, unless you edited clip 1's prompt.

### What happens for each clip

1. **Clip 1:** the node first checks that the later clips can be written too
   (a vision file, and the video VAE), so a chain doesn't stop after its
   first render. Then the LLM plans the film (characters with their looks and
   voices, including anyone off-screen such as the person holding the
   camera, setting, style, way of speaking, arc, one beat per clip),
   describes the references, writes the dialogue, then the prompt.
2. **Every clip after:** it reads the last clip's ending from its frames,
   rewrites the beats still ahead from what was actually made and which
   lines are still to be spoken, writes the dialogue, then the prompt. It sees the clip that just ended in full and
   earlier clips only as one-line summaries, so there's nothing to copy.
3. **Dialogue** is written by its own step, as whole exchanges, and only
   where the story calls for talk (or comes from your own lines). The code
   hands it out by time: each clip gets what fits at a conversational pace,
   split at a comma, a full stop or before a joining word, and the rest
   opens the next clip. Press **Rewrite**, edit a clip's beat or steer it, and
   that clip's talk is written anew instead: lines still waiting are dropped,
   and a sentence the last clip stopped in the middle of gets a new ending.
   Your own lines typed in blocks skip this: each block
   stays whole in its own clip. The prompt writer is told how long the lines take
   and where the spare time goes, so talk isn't stretched to fill the clip.
   Off-screen speakers get their own voice and ID.
   Dialogue can be in any language.
4. **Every prompt is checked:** a prompt that repeats an earlier clip is
   sent back once; a prompt with a field or two missing or empty is asked for
   just those, and for all of it only if that fails; a prompt missing one of its lines, or speaking lines
   nobody wrote, gets a focused repair that fixes the speech and changes
   nothing else. What was fixed or still looks wrong shows on the clip's
   card.
5. The LLM stops before the video model loads. Before the LLM loads, ComfyUI's
   models make room for it: on 8 and 16 GB cards they leave RAM as well as
   the graphics card, and the render loads them again. ComfyUI's own cancel button
   stops the writing too.

The console shows how long each step took and how fast the LLM read and
wrote, then the total for the clip. When a prompt has to be asked for again,
the console shows what the LLM wrote.

A run that hands out a prompt the clip already has (Run/Re-roll, or a
refine switched back on with a fixed seed) leaves ComfyUI's cache in
place, so everything after the Story node picks up where it left off.
Changing the Story panel's settings between those runs counts as a
change and starts over.

The system prompts are in `prompts/story/`. Your own versions go in
`ComfyUI/user/h3_motion_context/story/prompts/` under the same file name
and are used instead. Clip 1 in Text mode and the reference descriptions
use Nexus's `t2v` and `caption` prompts, so your own Nexus versions apply
there too.

## Writing prompts for a chain

The settings get motion and sound across the join. What happens in the
next clip is on you, and there are a few traps.

**The model renders contradictions as unions.** Clip N ends on a close-up
of A, clip N+1's prompt opens with "a two-shot of B and C," and the model
doesn't pick. You get all three. The carried frames aren't a suggestion,
so a prompt describing a different arrangement of people reads as an
addition to them, not a replacement.

**The airlock.** Don't ask for the change and the continuation at the same
moment. Open clip N+1 holding clip N's exact closing framing, no dialogue,
about two seconds, then cut to the new setup. Joins done this way measure
tighter than an ordinary frame-to-frame cut. Joins that skip it measure
like two different rooms spliced together.

**Give the hold something to do.** A held framing with nothing happening
renders as a literal freeze, and two seconds of a motionless actor looks
like the video stalled. Write in a breath, a weight shift, an eyeline
change. The camera holds still, the performer doesn't.

**Budget the carried head in your timecodes.** Every clip after the first
comes out `context_length` frames shorter than it was sampled. At 22
that's 0.92 seconds. Your prompt timings land against the sampled
version, which starts 0.92s earlier, so a beat you wrote for 4.0s shows
up at 3.08s in the file.

**With Geiru drop on, budget the tail too.** Trim also cuts each clip's
last 17 frames (0.71s), and the next clip carries on from before them.
Anything said in those frames is cut and never continued, so a line that
runs into them loses its last words. Keep dialogue inside this window,
in the sampled clip's timecodes:

- **Start** after the carried head, at frame `context_length`. The head
  is trimmed off, so anything before it is not in the clip.
- **Finish** by frame `length - 17`. After that is the dropped tail.

For 192 frame clips with `context_length` 22 at 24 fps:

| | Sampled clip | Delivered clip |
|---|---|---|
| Clip 2 onwards, length | 192 frames, 8.0s | 153 frames, 6.375s |
| Clip 2 onwards, dialogue | frame 22 to 175, 0.92s to 7.29s | 0s to 6.375s |
| Clip 1, length | 192 frames, 8.0s | 175 frames, 7.29s |
| Clip 1, dialogue | finish by frame 175, 7.29s | finish by 7.29s |

Write your timecodes against the sampled column; that is what the model
sees.

## Why the audio needed work

The first version ran the carried audio through H3's reference mechanism, which
is where audio conditioning normally goes. Every join had a small tick,
like the audio briefly sped up and went offbeat. Looking at the waveform
showed nothing wrong. Both sides of every join were smooth on their own.

Cross-correlating each clip's opening against the previous clip's ending
(that's `tests/seam_probe.py`) showed what was actually happening: the new
clip's audio resembled the old one. Same instruments, same groove, never
the same recording. A cover band. The model was reading the reference as
"a separate clip that sounds like this," which is what references are for
and exactly wrong for continuation.

The fix is the same one that already worked for video. The rows the model
sees are identical either way. What differs is their time coordinates, and
the coordinates are what say "separate clip" versus "this clip, earlier."
So the carried audio was placed on the new clip's own timeline, ending
exactly where the carried picture ends. The timing locked to a flat offset
that doesn't grow from join to join, and the tick was gone.

Even then the model redrew part of the carried sound. The hold used now
goes one step further: the sound under the held frames is written into the
clip and locked, so it is the previous clip's sound and not a copy. The
timeline placement is still how a longer `audio_context_length` lets the
model hear what came before it.

## Limitations

**Quality degrades down a chain.** The big one, and it's mostly audio.
Each clip is generated from the previous clip's output, which came from
the one before it. Losses compound like photocopying a photocopy, and in
audio the top end goes first. Timing and tempo stay locked, but after
several clips the sound gets duller and more muffled. Picture holds up
much better.

Two things stack per link: the model's own smoothing, and a round trip
out to pixels and back. `context_latent` removes the second one for both
streams. On picture that's the difference between a visible join and no
join at all. On sound it helps, but the model's own smoothing is still
there. Long chains are worth listening to critically, and restarts land
best at a natural musical transition.

**A small audio offset, now believed fixed.** Chained clips used to come
out about 8ms late. The cause was arithmetic: a frame is 5/3 of an audio
step, so unless the carried window's length works out to a whole number of
steps it landed between the ones the model was filling. The window is now
snapped to that grid. The offset was constant, well under where lip-sync
errors get noticeable, and it didn't grow down a chain, so this is a
tidy-up rather than a rescue. `tests/seam_probe.py` reports the lag in
milliseconds if you want to check it on your own material.

**H3 emits 32 kHz audio, not 48.** Read the rate off the clip in any script
that remuxes or concatenates. A stream-copy concat can't change rate
partway, so a hardcoded 48000 silently turns the tail of a long episode
into nothing while every duration check still passes.

**Turbo LoRAs and Spectrum both cost you audio.** A turbo LoRA hits a
result in very few steps, and fine detail is what those last steps were
for. It thickens the sound and softens the picture. Step-skipping
optimizers like ComfyUI-Spectrum-MiniMax-H3 do the same thing to the
audio, less so to the picture, and they also mispredict the held rows,
which never change. Run both together and it stacks. If a chain sounds
duller or closer than you expected, try turning these off before blaming
the chaining. **Keep Spectrum off for these graphs.**

**Resolution can't change mid-chain** while using `context_latent`. A
latent can't be resized, so the node refuses. Regenerate the previous clip
at the new resolution, or start a fresh chain there. To end up at a
higher resolution, upscale the finished chain instead; see "Upscaling a
chain" above.

**Prompting a chain takes work**, especially with reference mode. Every
reference conditions the whole clip; there's no way to say "this one
starts two seconds in." Timing has to come from the shot structure and
the description. See "Writing prompts for a chain" above.

**Tested narrowly.** Joins have been verified on dense beat-driven
electronic music, where timing errors are most audible, and on spoken word
through the latent path, where nothing hides a seam. One Windows machine,
one resolution, one sampler. The layout checks run the first time a Motion
Context node does. The perceptual results are one person's renders.

**ComfyUI's H3 support is young.** This pack no longer patches any of it,
but it still depends on how the layout places things, and one of those
dependencies has no upstream test behind it: the sound reference a longer
`audio_context_length` adds is positioned with a fractional, negative anchor index. That is legal
arithmetic in the layout and no stock node can produce one, so nothing
upstream exercises it. `layout_contract.py` checks it before the first
render and refuses if it ever stops holding.

The failure mode after a ComfyUI update is therefore "the node won't
run," not bad output. There is a worked example: when the layout
constructor changed, 0.3.0 of this pack refused until 0.3.1 caught up.
Annoying, but the alternative was joins landing at the wrong instant with
nothing to tell you.

**License.** The MiniMax H3 community license leaves out the US, the EU, the
UK and South Korea, for the model files and for what you make with them.
MiniMax takes requests for those places through its
[license form](https://platform.minimax.io/h3-license). Read the license
yourself before shipping anything on it.

## Recommended starting point

`geiru_drop` on (it is off by default), `context_length 22`,
`audio_context_length 18`, `context_latent` wired through the Save/Load
Latent pair, Trim node wired for picture and sound
with `match_tail` on, Spectrum off. Every "it works" in this README means
that config.

For Chain Upscale: refine on, start noise 63 with 4 steps, and CRF 16 to
18 for a final movie.

## Testing

These run without ComfyUI or a GPU.

```
python tests/_mock_harness.py        # the layout checks against a fake stock model
python tests/_node_smoke_test.py     # Motion Context, Trim and Save/Load end to end
python tests/_disk_plan_test.py      # upscale tiling, decode resume and audio fit math
python tests/_sparse_hold_test.py    # which rows run dense at the join, Sol-Attn, Spark and SLA
python tests/_upscale_plan_test.py   # chain upscale: clip state, joined movie and sound
python tests/_upscale_node_test.py   # chain upscale end to end with fakes
python tests/_geiru_drop_test.py     # Geiru drop from Motion Context through Trim, Save Latent and the upscale
python tests/_upscale_guard_test.py  # protection from other packs: the note, the saved settings, the upscale node
python tests/_video_out_test.py      # video writing, GPU fallback, copy join, browser copies, 48 fps (needs PyAV)
python tests/_frame_smooth_test.py   # 48 fps: frames stitched around ComfyUI's interpolation nodes
python tests/_frame_rate_node_test.py # chain upscale at 48 fps end to end with fakes
python tests/_separate_test.py       # 1x, clips made on their own, copies saved to output/video
python tests/_csrf_test.py           # the panel's requests pass over https and proxies, other sites refused
python tests/_safety_test.py         # what a browser or a shared workflow must not be able to do
python tests/_work_dirs_test.py      # working folders get normal permissions and are cleaned up
python tests/_files_test.py          # the panels' file menu: what it lists, what it can't see, and copies from output
python tests/_thumbs_test.py         # the small copies the panels show, and the route that sends them
python tests/_clip_record_test.py    # conditioning round trip, LoRAs read from a workflow, LoRAs swapped on a copy
python tests/_clip_record_node_test.py # chain upscale with clips that carry their conditioning and LoRAs
python tests/_sharpen_test.py        # sharpening, and that off changes nothing
python tests/_nexus_models_test.py   # Nexus: loading, LoRAs, speed patches
python tests/_nexus_pipeline_test.py # Nexus: a clip from prompt to saved take, plugins, upscale
python tests/_live_preview_test.py   # Nexus: which frames the live preview shows and when, and that it never stops a clip
python tests/_nexus_song_test.py     # Nexus: which part of the audio track each clip gets
python tests/_nexus_voices_test.py   # Nexus: saved voices, their numbers and how the prompt names them
python tests/_nexus_lyrics_test.py   # Nexus: timing lyrics, .lrc files, and Story's use of word times
python tests/_nexus_store_test.py    # Nexus: presets and settings files
python tests/_nexus_view_test.py     # Nexus: takes, players, movies
python tests/_nexus_import_test.py   # Nexus: upload a clip to the scene bar
python tests/_nexus_online_test.py   # Nexus: online services and Ollama, against a stand-in
python tests/_nexus_enhance_test.py  # Nexus: the enhancer, against a fake LLM server
python tests/_nexus_story_test.py    # Nexus: Story on Nexus's own settings, takes included
python tests/_story_engine_test.py   # Story: plan, dialogue, checks and a whole chain, against a stand-in LLM
python tests/_story_sources_test.py  # Story: reading the workflow, clip endings and the node (needs torch, PyAV, safetensors)
node tests/_chain_controls_test.mjs  # the Chain node's buttons
node tests/_chain_upscale_panel_test.mjs <chrome>   # the Chain Upscale panel
node tests/_nexus_panel_test.mjs <chrome>           # the Nexus panel
node tests/_player_rest_test.mjs <chrome>           # both players resting while ComfyUI works
node tests/_clip_editor_test.mjs <chrome>           # Upload a clip: picking the part that becomes the clip
node tests/_nexus_song_panel_test.mjs <chrome>      # the Nexus audio track strip
node tests/_story_panel_test.mjs <chrome>           # the Story panel
python tests/seam_probe.py A.flac B_untrimmed.flac    # is the join real continuation?
python tests/cut_probe.py clip.mp4                    # which frames 48 fps treats as scene cuts
```

The ones starting with an underscore print their checks and end with a
pass line. The panel tests drive a real Chrome or Chromium; give them its
path. The last two measure real output.

`tests/_disk_torch_test.py` checks the disk decode and the tiled upscale
against stock behavior with small fake networks. It needs ComfyUI's own
Python and torch, and runs from the ComfyUI folder. No checkpoints or GPU.

`seam_probe` is about timing: is the audio the same waveform continued, or
a sound-alike. Give it the UNTRIMMED audio of the new clip. Branch the
audio decode to a second Save Audio node alongside the Trim.

### Measuring a join in-graph

The H3 Motion Context Seam Probe node measures a join inside the graph,
where the seam position is known exactly rather than inferred from file
ends (that inference is where the CLI probe's phantom ~8 ms lag came
from). Wire it inline between the audio VAE decode and the Trim node:

```
clip_a_latent     the same latent wired into context_latent
audio_vae         the same audio VAE
clip_b_untrimmed  this clip's audio off the VAE decode, before the trim
trim_frames       from the Motion Context node, same value the Trim gets
```

The audio output is the input unchanged, so it drops into an existing
chain without changing the render. The report goes to a Preview Text
node: lag and correlation (is it the same recording), and any jump in
level or room tone at the cut.

## Upgrading

[CHANGELOG.md](CHANGELOG.md) lists what changed in each release and which
ComfyUI H3 layout it works with. Worth a look before opening an issue or
starting a fork: several fixes people have rebuilt from scratch were
already in an earlier release.

ComfyUI stores a node's settings by position. When a node loses a setting,
the values in an older workflow land in the wrong boxes, sometimes without
an error.

**Coming from 0.9 or older: delete H3 Motion Context and H3 Motion Context
Trim, add them again and rewire them.** Motion Context lost its `hold`
setting (the masked hold is the only one now) and its frame and audio
inputs. Trim lost `level_first_frame`. An old Trim can come up with
`last_clip` switched on, which keeps frames Geiru drop should cut.

Refine Blend, Join Match and Sigmas Tail are gone. Delete them if a
workflow still has them. If any other node's settings look scrambled after
an upgrade, replace it the same way.

**Only install this once.** A fork of this repo, a manual clone next to a
Manager install, or a renamed backup still sitting in `custom_nodes` will
all load. Renaming a folder does not stop ComfyUI loading it.

Older versions of this pack, and other H3 packs, patch ComfyUI's layout
code at runtime. This one does not, so it no longer competes for that
code and will run alongside them. If it finds the layout wrapped it says
who by, then checks whether anchors still land correctly and carries on
if they do. Keeping one H3 chaining pack installed is still the quiet
life.

## Credits

The Ref2VA multi-reference support was worked out by **seitanism** in the
Banodoco MiniMax H3 seamless-extension thread and first implemented in
**ethanfel**'s fork of this repo. The code here is written independently,
but the idea is theirs and they got there first.

The hold, and the finding that H3 reads mask-0 frames clean, are
**Roycho**'s (roycho87), from seitanism's MultiRef. Geiru drop comes from
Roycho's Geiru Context Suite. He also tested 0.8 before release, running
the chain and upscale workflow end to end.

**drozbay** wrote the ComfyUI changes this pack stands on: the H3 layout
rewrite that lets a keyframe anchor at any frame, which is why nothing in
ComfyUI is patched any more, and the mask path the hold uses.

Time lyrics listens with
[HeartTranscriptor](https://huggingface.co/HeartMuLa/HeartTranscriptor-oss)
by **HeartMuLa**, a Whisper model trained on singing (Apache 2.0). It isn't
part of this pack; Nexus downloads it when you ask.

The prompting section comes out of a 16-clip, 4:34 multicam sitcom episode
chained with this pack at 736x576 on a 5070 Ti, about two hours of
generation. The airlock, the freeze warning, the 32 kHz trap and the
timecode budget are all that build's findings. Same run measured a
video-only chain at a median seam level step of 0.905, dropping to 0.16
with the audio carried across.

**javawock7618** and **azra1l** reported the layout change that broke
0.3.0 and narrowed it to specific commits, which turned a hunt into a
diff. **ChimeraWerks** found and fixed the audio grid overhang.
**feigo313**'s issue #25 is why Load 0 means the first clip and why the
Chain node exists. **Pendair** added portable latents (PR #53), so tools
like Calliope can move clips through ComfyUI's HTTP API.

H3 Chain Upscale's refine tile grid solver, shared noise field and joint
stepping are ported from **bbaudio-2025**'s
[Comfyui-MMH3-UltimateUpscale](https://github.com/bbaudio-2025/Comfyui-MMH3-UltimateUpscale)
(MIT), in the form found in **PlagueKind**'s H3 Ultimate Upscale (LD)
node, from
[ComfyUI-PlagueKind-Nodes](https://github.com/PlagueKind/ComfyUI-PlagueKind-Nodes)
1.6.0 (MIT), which added auto tiling and joint steps.

The sharp live preview uses **madebyollin**'s
[TAEH3](https://github.com/madebyollin/taehv) (MIT), through ComfyUI's own
copy of its code.

If you build something long with this, numbers are more useful than praise.
Open an issue.

## Files

| File | Role |
|---|---|
| `layout_contract.py` | Proves ComfyUI still places anchors and the sound reference where this pack needs them, once, before the first render. Modifies nothing. |
| `nodes.py` | The core nodes: Motion Context (the hold, Geiru drop), Trim, the latent Save/Load pair, and Chain. |
| `csrf_guard.py` | Makes sure requests to the Chain node's and the Chain Upscale panel's routes come from ComfyUI's own page, however it is reached: locally, over https or through a proxy. |
| `tests/_clip_record_test.py`, `tests/_clip_record_node_test.py` | The clip record on its own, and Chain Upscale using it, no torch. |
| `tests/_csrf_test.py` | That check: ComfyUI's own page passes, other sites are refused. |
| `probe_node.py` | The Seam Probe node: measures a join in-graph, with the seam at a known sample instead of inferred from file ends. |
| `sigma_tools.py` | H3 Start Noise: the sigmas for a refine pass. |
| `sparse_hold.py` | H3 Sparse Hold: runs the join dense under ComfyUI's sparse attention. |
| `badge_node.py`, `web/h3_badge.js` | H3 Motion Context Badge: the pack's badge, on the canvas. |
| `upscale_pass.py` | H3 Chain Upscale: upscale, refine, join fade, decode and movie, one clip per run. Also H3 Chain Prompt, which hands it each clip's recorded prompt. |
| `upscale_plan.py` | Chain folders, clip state, recorded labels, and the joined movie's picture and sound cuts. No torch. |
| `chain_upscale.py` | The refine: tiles sized from a token budget, stepped together, with the head held. |
| `chain_noise.py` | Noise laid on the chain timeline, so clips share it across the overlap. |
| `video_out.py` | Writes clip and movie videos (H.264, H.265, ProRes) at 24 or 48 fps, on the GPU when it can with a CPU fallback, joins clips into the movie by copying their video, and makes the player's browser copies and dragged frames. No torch. |
| `safe_paths.py` | Keeps paths and media from a browser or workflow in bounds, and this computer's folders out of messages. |
| `work_dirs.py` | Working folders with the output folder's normal permissions, so finished clips aren't locked to one user. |
| `nexus_files.py`, `web/h3_file_menu.js` | The panels' own menu for picking files from the input and output folders. |
| `thumbs.py` | Small copies of the reference pictures and videos, for the panels to show. |
| `clip_record.py` | What each clip carries for Chain Upscale: its conditioning, stored as tensors plus JSON, and its LoRAs, read from the workflow. Also swaps the wired model's LoRAs for the clip's, on a copy. |
| `frame_smooth.py` | 48 fps: hands frames to ComfyUI's own frame interpolation nodes a few at a time and stitches what comes back. Checks the nodes still work the way it expects. |
| `upscale_join_blend.py` | The fade from the previous clip's upscale into this clip's head, with refine off. |
| `disk_upscale.py` | H3 Disk Decode, plus the tiled upscale and the video writer the upscale pass uses. |
| `tile_plan.py` | Upscale and refine tiling, decode resume and audio fit math. No torch. |
| `frame_grid.py` | How frames map onto H3's latent steps. No torch. |
| `sharpen.py` | The sharpening applied to finished frames. No torch. |
| `vram.py` | Clears the graphics card between steps, by how much memory the card has. No torch. |
| `nexus_node.py`, `nexus_pipeline.py` | H3 Motion Context Nexus, and what one run does, step by step. |
| `nexus_registry.py`, `nexus_models.py`, `nexus_refs.py` | What Nexus knows about H3, its model loading and speed patches, and its references. |
| `nexus_preview.py` | The live preview: each step's frames, rough or with taeh3, for the panel to loop. |
| `nexus_song.py` | The audio track: each clip's part, and the original sound put back. |
| `nexus_lyrics.py`, `web/h3_nexus_lyrics.js` | When each word of a song is sung, and the lyrics under the audio track. |
| `nexus_voices.py`, `web/h3_voice_saver.js` | Saved voices: cutting one out of a clip, the chain's list, and the Save voice window. |
| `nexus_online.py` | Online services as the LLM: OpenRouter, ChatGPT, Gemini, Claude and others. |
| `nexus_enhance.py`, `nexus_llm.py`, `prompts/` | The enhancer, the llama.cpp server it runs, and its built in system prompts. |
| `nexus_story.py` | Story inside Nexus: what Story reads from Nexus's panel instead of a workflow, and following takes. |
| `nexus_plugins.py` | Finds and runs Nexus plugins. |
| `nexus_presets.py`, `nexus_view.py`, `nexus_bridge.py`, `routes_nexus.py` | Presets, takes and players, calling other nodes by name, and the panel's routes. |
| `nexus_import.py` | Upload a clip to the scene bar: what a video becomes at the clip's length and size, and encoding it as a clip of the chain. |
| `nexus_whisper.py` | Optional transcript for Describe, with a faster-whisper model in models/whisper. |
| `web/h3_run_watch.js` | Tells the players in Nexus and Chain Upscale when ComfyUI is working, so they show a still picture instead of an open video. |
| `web/h3_nexus.js`, `web/h3_nexus_viewer.js`, `web/h3_nexus_help.js`, `web/fonts/` | The Nexus panel, its players, its help and its fonts. |
| `story_node.py`, `story_engine.py`, `story_sources.py`, `prompts/story/` | H3 Motion Context Story: the node and its routes, how a clip is written, what it reads from the workflow, and its system prompts. |
| `web/h3_story_panel.js`, `web/h3_story.js` | The Story panel, shared with Nexus, and the Story node's side of it. |
| `tests/_story_*_test.py`, `tests/_story_panel_test.mjs` | The Story engine, node and panel. |
| `web/h3_motion_context.js` | The Chain node's buttons, and keeping Load and Save indices in step. |
| `web/h3_chain_upscale.js` | The Chain Upscale panel: chain picker, clip strip, main button, player, settings cards, progress, and the whole-chain run. |
| `tests/seam_probe.py` | Is a join's audio a real continuation, a sound-alike, or drifting. |
| `tests/cut_probe.py` | How alike each pair of frames is, and which ones 48 fps holds as scene cuts. |
| `tests/_mock_harness.py`, `tests/_node_smoke_test.py` | Layout checks, and the core nodes end to end, numpy only. |
| `tests/_disk_plan_test.py` | Upscale and disk decode math, plain Python. |
| `tests/_upscale_plan_test.py`, `tests/_upscale_node_test.py` | Chain Upscale planning and the node end to end, numpy only. |
| `tests/_sparse_hold_test.py` | Sparse Hold: the join runs dense under Sol-Attn, Spark and SLA, and nothing else changes, no torch. |
| `tests/_geiru_drop_test.py` | Geiru drop through every node that uses it, no torch. |
| `tests/_upscale_guard_test.py` | Protection from other packs: the latent note, the saved settings, the node in the upscale workflow, no torch. |
| `tests/_video_out_test.py` | Video writing in every codec, the GPU fallback, B-frame copy joins, browser copies, frame grabs and 48 fps, with real PyAV. |
| `tests/_separate_test.py` | 1x, clips made on their own, and copies saved to output/video, end to end, no torch. |
| `tests/_frame_smooth_test.py`, `tests/_frame_rate_node_test.py` | 48 fps: the stitching around ComfyUI's nodes, and Chain Upscale at 48 end to end, no torch. |
| `tests/_disk_torch_test.py` | The disk decode and tiled upscale against stock behavior. Needs ComfyUI's Python. |
| `tests/_sharpen_test.py` | Sharpening. |
| `tests/_nexus_*_test.py`, `tests/_fake_llama_server.py` | Nexus, part by part, without ComfyUI or a GPU. |
| `tests/*.mjs` | The panels and the Chain node's buttons, with Node. |
| `CHANGELOG.md` | What changed in each release, and which ComfyUI H3 layout it works with. |
