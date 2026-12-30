// H3 Motion Context Nexus: the Help section's topics, and how they're drawn.
//
// A topic is {id, group, title, keys, body}. keys are extra search words.
// body is a list of blocks:
//   "text"                       a paragraph
//   {h: "text"}                  a heading
//   {steps: [...]}               numbered steps
//   {list: [...]}                bullets
//   {table: [[...], ...]}        a table, its first row the headings
//   {tip: "text"}, {warn: "text"}   a colored box
//   {q: "text", a: [blocks]}     a question and its answer
// In any text: **a button or setting**, `a file or folder`, {a key},
// [words](section) opens that section of the panel, [words](help:id) opens
// another topic.

export const HELP_GROUPS = ["Start here", "Making clips", "Story and prompts", "Music and sound", "Finishing and files"];

export const HELP = [
  // ------------------------------------------------------------------ Start here
  {
    id: "start", group: "Start here", title: "Your first clip",
    keys: "getting started first run begin quick start make a clip",
    body: [
      "Nexus does everything in this one node, so there's nothing to wire up. You only have to pick your models once.",
      { steps: [
        "Open [Model](model) and pick your diffusion model, text encoder, video VAE and audio VAE.",
        "Go to the **Prompt** tab and describe what happens, how the camera moves and what you hear.",
        "Press **Run/Re-roll**. When the clip is done, it plays in the Low-res player.",
        "If you like it, press **Approve** and Nexus starts on the next clip.",
      ] },
      "The boxes along the bottom light up as the run moves through each stage, so you can always tell what it's working on.",
      { tip: "Once your models and settings are how you like them, save them under [Presets](presets). Your prompt and pictures aren't part of a preset." },
    ],
  },
  {
    id: "faq", group: "Start here", title: "Common questions",
    keys: "faq questions why files disk short scroll seams reload 48 fps voices",
    body: [
      { q: "Why does Nexus write so many files?", a: [
        "It decodes your upscale straight to disk. Normally every finished frame sits in RAM until the whole clip is done, and at big sizes that can fill your RAM. Nexus decodes about 17 frames at a time, writes them out and moves on.",
        "The frames are kept so you can change a video setting later without decoding again. If you don't want them, turn off **Keep frames** under [Video](video).",
      ] },
      { q: "Why is clip 2 shorter than the length I set?", a: [
        "The start of clip 2 is the end of clip 1, which is what keeps the motion going. Those frames get trimmed so you don't see them twice. At 22 frames, that's a little under a second.",
      ] },
      { q: "Why do my models load again for every clip?", a: [
        "On 8 and 16 GB cards, the decode and 48 fps steps need all the room they can get. Loading the models again takes seconds, while leaving them loaded can cost you minutes. You can change this with **Memory** under [Speed and memory](speed).",
      ] },
      { q: "Why do I see seams when I use a different upscaler?", a: [
        "Every upscale makes up its own fine detail. If each clip is upscaled on its own, that detail doesn't match where they meet. Nexus holds the last upscaled frames of the previous clip and continues the detail from there.",
      ] },
      { q: "Can I get 48 fps without upscaling?", a: [
        "Yes. Set **Scale** to 1x under [Upscale](upscale), turn off [Upscale refine](uprefine), and pick 48 fps. You get your clip back at the same size, only smoother.",
      ] },
      { q: "How do I keep several voices the same across clips?", a: [
        "The held frames only carry the last second or so of sound. If someone spoke earlier than that, raise **Sound reaches back** under [Chain](chain). It counts back from the end of the last clip, so set it to the clip's full length to hear all of it.",
      ] },
    ],
  },
  {
    id: "layout", group: "Start here", title: "Finding your way around",
    keys: "look looks theme themes color colour font text size column width resize drag layout players split link full screen fullscreen shortcuts keys room pixel viewer magnifier search",
    body: [
      "You can search for anything. Press {Ctrl K} and type a word, and you'll get the settings and the help topics that mention it.",
      { h: "Making room" },
      { list: [
        "Drag the edge between two columns to make one wider. Double-click the edge to put it back.",
        "The **Low-res**, **Split** and **Upscaled** buttons at the top show one player or both.",
        "Click **Scene bar** or **Clips** under a player to fold the clips away.",
        "With an audio track loaded, drag the bar above it up for a taller waveform, or down for a taller player.",
        "The button at the far right of the top bar fills your whole screen. {Esc} gets you out.",
      ] },
      { h: "Making it yours" },
      "Pick a look at the top or under [Appearance](look). You can also make your own from three colors. **A-** and **A+** change the text size, and full screen remembers its own size.",
      { h: "Comparing the two players" },
      "Turn on **Link players** and both players play, pause and seek together. The magnifier at the top right of a player ({P}) shows the pixels up close, and when the same clip is in both players it shows the same spot in each. Click a pixel to copy its color.",
      { tip: "Hold down the - or + button on any number and it keeps counting." },
    ],
  },
  {
    id: "nodes2", group: "Start here", title: "Nodes 2.0",
    keys: "nodes 2.0 vue new node look scrolling scroll broken warning classic",
    body: [
      "Nexus is made for ComfyUI's classic nodes. With Nodes 2.0 turned on, some parts don't work, and scrolling is the one you'll notice first. Your runs still go through.",
      { steps: ["Click the ComfyUI logo.", "Switch **Nodes 2.0** off. The warning at the top of Nexus goes away by itself."] },
    ],
  },

  // ---------------------------------------------------------------- Making clips
  {
    id: "modes", group: "Making clips", title: "Text, First / Last and Reference",
    keys: "mode modes text first last frame reference picture video sound t2v i2v ref browse files add",
    body: [
      "The three buttons at the top left decide what H3 gets to work with.",
      { table: [
        ["Mode", "What it does"],
        ["**Text**", "Makes the clip from your prompt and nothing else."],
        ["**First / Last**", "Starts the clip on your picture, ends it on one, or both. You add them on the Frames tab."],
        ["**Reference**", "Uses pictures, video, sound or RefMods to show H3 what someone or something looks or sounds like."],
      ] },
      "In Reference mode, call each one by its number in your prompt, like Picture 1, Video 1 or Audio 1. If you put a video in a sound slot, H3 only gets its sound.",
      { h: "Adding files" },
      "The file menu opens inside Nexus and shows ComfyUI's input and output folders, so you never have to leave full screen. If you want your own folder in there, put it in `ComfyUI/input`. **Browse PC** opens the normal window from your computer.",
      { tip: "For a character, use a picture of them on a plain background. H3 tends to copy whatever is behind them." },
    ],
  },
  {
    id: "chain", group: "Making clips", title: "Chaining clips",
    keys: "chain approve reset carry over continue next clip join sound reach release clear latents upscales",
    body: [
      "Chaining is how you make a video longer than one clip. Each new clip starts from the last frames of the one before it, so the movement and sound keep going instead of starting over.",
      { steps: [
        "Make a clip with **Run/Re-roll** until you get one you like.",
        "Press **Approve** to keep it and start the next clip.",
        "If you'd rather not sit there and approve every one, press **Chain** and it keeps going by itself. **Chain makes** sets how many clips it makes. At 0 it goes until you press **Stop**, or until your story or song is finished.",
      ] },
      { h: "Starting over" },
      { table: [
        ["Button", "What it does"],
        ["**Reset**", "Takes you back to clip 1. Nothing gets deleted."],
        ["**Clear latents**", "Deletes the clips and all their takes. Your chain movie and upscales stay."],
        ["**Clear upscales**", "Deletes the upscaled clips. The finished upscaled movie stays."],
      ] },
      { h: "How much carries over" },
      { list: [
        "**Carry over** is how many frames of the last clip get held at the start of the next one. More frames give H3 more motion to follow, but each clip adds a little less new video.",
        "**Sound reaches back** is how much of the last clip's sound H3 can hear. Raise it when you need a voice from earlier in that clip.",
      ] },
      { tip: "22 frames of Carry over is a good place to start." },
      { warn: "If you go back and change a clip in the middle, the clips after it still follow the old version. You'll want to make those again too." },
    ],
  },
  {
    id: "takes", group: "Making clips", title: "Takes",
    keys: "take takes re-roll reroll use take check triangle delete old one back",
    body: [
      "Every time you run a clip, Nexus keeps it as a take. If you re-roll and decide the first one was better, it's still there.",
      "Click a take to play it, then press **Use take** to put it in your chain. Each take keeps its own upscale, so switching back and forth doesn't cost you anything.",
      { table: [
        ["Mark", "What it means"],
        ["✓", "This is the take your chain is using."],
        ["▲", "This take has been upscaled."],
        ["X", "Deletes the take and its upscale. It asks you first."],
      ] },
    ],
  },
  {
    id: "geiru", group: "Making clips", title: "Geiru drop",
    keys: "geiru drop adapter roycho 17 frames motion stiff slow join",
    body: [
      "H3 likes to wind things down at the end of a clip. The last few frames get a little worse and the movement slows, and then the next clip picks up that slow movement.",
      "**Geiru drop** skips the last 17 frames of each clip and has the next clip make them again, so it picks up while things are still moving.",
      { warn: "Pick on or off and leave it that way for the whole chain, including the last clip. If you mix them, the joins won't line up and the chain can't be upscaled." },
      "You won't lose the end of your video. The movie keeps the last clip's ending. The idea comes from Roycho.",
    ],
  },
  {
    id: "live", group: "Making clips", title: "Live preview",
    keys: "live preview watch progress sampling rough sharp blurry taeh3 vae_approx tae",
    body: [
      "Turn on **Live preview** above the Low-res player and you can watch the clip while it's being made. It's the easiest way to catch a bad one early and stop it. It never changes how the clip turns out.",
      "The first few steps are mostly noise, so give it a moment.",
      { h: "Getting a sharp preview" },
      "The normal preview is small and blurry, but it's basically free. For a sharp one, download madebyollin's `taeh3.safetensors` (about 23 MB) and put it in `ComfyUI/models/vae_approx`.",
      { warn: "Kijai has an older file with the same name. That one doesn't work here." },
    ],
  },
  {
    id: "refine", group: "Making clips", title: "Refine",
    keys: "refine low-res sharpen start noise steps pass",
    body: [
      "[Refine](lrrefine) gives each clip a second, shorter pass. It adds some noise back and finishes the clip again, which usually makes it sharper. The sound isn't touched.",
      { tip: "Leave it at 63% noise and 4 steps to begin with. Going higher than 4 steps barely changes anything." },
    ],
  },
  {
    id: "sigmas", group: "Making clips", title: "Custom sigmas",
    keys: "custom sigmas noise schedule scheduler steps turbo distilled list numbers",
    body: [
      "Some models are trained for an exact list of noise levels, and no scheduler gives you those numbers. This lets you type them in yourself. If your model didn't come with a list, you don't need it.",
      { steps: [
        "Open [Clip](clip), then More settings, and turn on custom sigmas.",
        "Type the numbers from 1 (all noise) down to 0 (clean), with commas or spaces between them.",
      ] },
      "You'll have one more number than you have steps. If you leave off the 0 at the end, Nexus adds it for you. **Fill from scheduler** gives you the numbers from your current settings, which is handy if you only want to change one or two.",
      "While it's on, your list replaces Steps and Scheduler for the main pass, and Video shift doesn't move your numbers. Refine and the upscale keep their own.",
    ],
  },
  {
    id: "speed", group: "Making clips", title: "Speed and memory",
    keys: "speed memory vram sage attention backend sparse sol spark sla chunk free memory class 8gb 16gb 24gb 32gb slow browser",
    body: [
      "[Speed and memory](speed) is where you make Nexus fit your card.",
      { h: "Memory" },
      "**Auto** looks at your card and picks for you. On 8 and 16 GB, Nexus clears your models out before the decode and 48 fps, so those steps have room. On 24 and 32 GB, the models stay in RAM and each step starts sooner.",
      { h: "Faster attention" },
      { table: [
        ["Option", "When to use it"],
        ["**Sage**", "A general speed-up. It can't run together with Sparse Attention."],
        ["**Sol-Attn**", "The Sparse Attention method to start with. It works with any H3 model."],
        ["**Spark**", "Also works with any H3 model, and needs ComfyUI 0.48.0 or newer. A higher Keep percent is closer to normal attention, but slower."],
        ["**SLA**", "Only for models or LoRAs that were trained for it."],
      ] },
      "Sparse Attention is a trade. You get speed and you can lose some quality. Nexus keeps the frames around each join at full quality for you.",
      { tip: "If your runs suddenly get slower, minimize your browser while it renders. The browser uses the same graphics card, and on a small one that makes a real difference." },
    ],
  },
  {
    id: "loras", group: "Making clips", title: "LoRAs",
    keys: "lora loras search find pick strength trigger words",
    body: [
      "Add as many as you like under [LoRAs](loras), each with its own strength. To find one, click its name and type any part of it. You can type part of the folder's name too, and the words can be in any order.",
      "The arrow keys and {Enter} work in the list.",
    ],
  },
  {
    id: "refmods", group: "Making clips", title: "RefMods",
    keys: "refmod refmods identity mod strength copies description",
    body: [
      "A RefMod is a small file that teaches H3 a person or a thing. They work in Reference mode, and you need the MiniMax H3 RefMod pack (ComfyUI-MiniMaxH3Mod) installed.",
      { list: [
        "**Strength** goes from 0 to 1.",
        "More **copies** make it stronger, but each clip takes longer.",
        "Under each one you'll see what its maker wrote about it. **Add to prompt** drops that into your prompt.",
      ] },
      { tip: "There's no trigger word. Describe the person or thing in plain words, the way you would without the RefMod." },
    ],
  },
  {
    id: "plugins", group: "Making clips", title: "Plugins",
    keys: "plugin plugins geiru protection adapter roycho degradation capstone keystone context suite other packs make your own",
    body: [
      "A plugin is a node from another pack that Nexus runs for you on every clip, right before sampling. Roycho's Geiru protection is the first one. Install the pack, and the plugin shows up as its own section on the left with an on/off switch.",
      { warn: "Don't put the plugin's node on your canvas. Nexus runs it for you, and it stops if it finds the node there as well." },
      { list: [
        "The settings come from the plugin itself. If some are grayed out, it's because another setting is choosing them.",
        "You can use more than one. If two of them change the same thing, Nexus tells you.",
        "If a plugin also protects the upscale, Nexus uses it there too. Only one of those can be on at a time.",
      ] },
      "You can make your own. The Plugins section of the README has everything you or your coding agent needs.",
    ],
  },

  // ---------------------------------------------------------- Story and prompts
  {
    id: "story", group: "Story and prompts", title: "Story: let an LLM write the chain",
    keys: "story film llm dialogue plan beats lyrics music video write next rewrite steer clips continuation single clip lock dash",
    body: [
      "You give Story an idea, and it plans the whole video and writes every prompt for you. It doesn't write them all at once. Before each clip, it looks at how the last one really ended and writes the next prompt from that. That's what keeps a long video from going off the rails.",
      { steps: [
        "Set up an LLM that can see pictures under [Enhancer](enhancer).",
        "Switch the Prompt tab to **Story** and type your idea in **Story idea**.",
        "Set **Clips** to how many clips you want.",
        "Press **Chain** and walk away. It stops when the story is finished.",
      ] },
      { tip: "Press **Write next** first if you want to read the plan before anything renders. It's a lot quicker to fix a beat than a finished clip." },
      { h: "Changing where it's going" },
      { table: [
        ["If you want to", "Do this"],
        ["Change one clip", "Say what should happen in **Steer clip**."],
        ["Change the plan", "Edit a beat. It gets locked, so the LLM leaves it alone. **Lock all** does that for the whole plan."],
        ["Try the same prompt again", "Press **Run/Re-roll**. Only the seed changes."],
        ["Get a new prompt", "Press **Rewrite** on the clip's card. It drops the clips after it, so it asks first."],
      ] },
      { h: "Using your own dialogue" },
      "Type each line as `Name: words`, and those words are spoken exactly as you wrote them. Leave an empty line to move on to the next clip. If you want a clip where nobody talks, put a single dash there.",
      "With an audio track loaded, that box takes your lyrics instead. See [Timing your lyrics](help:lyrics).",
      { h: "Starting over" },
      "**Start over** wipes the story and takes you back to clip 1. **Clear latents** only deletes the clips, and your story stays.",
    ],
  },
  {
    id: "enhancer", group: "Story and prompts", title: "Setting up an LLM",
    keys: "enhancer enhance llm llama llama.cpp llama-server gguf model setup install own server lm studio koboldcpp basalt ollama online service api key openrouter chatgpt openai gemini claude thinking cut off",
    body: [
      "You only need an LLM for Enhance, Describe and Story. Everything else works without one. You have three choices under [Enhancer](enhancer).",
      { h: "Let Nexus run it" },
      { steps: [
        "Go to the Releases page at github.com/ggml-org/llama.cpp and download the build for your card. For NVIDIA, that's the CUDA 12 zip and the CUDA 12.4 DLLs.",
        "Unzip both into the same folder inside `models/LLM`. Nexus finds it by itself.",
        "Put your GGUF model in `models/LLM` too, along with its vision file (mmproj) if it has one.",
        "Pick the model under **Enhancer model**, then press **Enhance** on the Prompt tab.",
      ] },
      "The first press takes longer because the model has to load. Nexus unloads it before every render, so it never takes memory away from your video.",
      { h: "Use a server you already run" },
      "Pick **My own server** and type its address. Basalt, Ollama, LM Studio and koboldcpp all work. Ollama also needs the model's name.",
      { warn: "Nexus can unload Basalt before a render, but not the others. On a small card, unload those yourself." },
      { h: "Use an online service" },
      "Pick **Online service** for OpenRouter, ChatGPT, Gemini or Claude. You need an API key from that company, and a ChatGPT or Claude subscription isn't one. Your prompts and reference pictures get sent to them, and most of them charge for it.",
      "Your keys are saved on this computer. They never go into a workflow, so it's safe to share yours.",
      { tip: "Leave **Thinking** off to start with, because it's a lot slower. If answers get cut off on your own server, raise **Longest answer**." },
    ],
  },
  {
    id: "describe", group: "Story and prompts", title: "Notes and Describe",
    keys: "describe caption note notes vision mmproj picture image see role subject scene appearance auto",
    body: [
      "Every picture and video you add has a note. The enhancer can't see your files, so the note is how it knows what's in them. You can write it yourself, or press **Describe** and let the LLM look at the picture and write it for you. For a video, it looks at the first frame.",
      { h: "What the picture is for" },
      { table: [
        ["Role", "What gets described"],
        ["**Subject**", "Only the person or thing. Use it for characters and props."],
        ["**Scene**", "The whole picture. Use it for places."],
        ["**Auto**", "The LLM looks at the picture and decides."],
      ] },
      "If you change the role, press **Describe** again so the note matches.",
      { tip: "Turn on **Describe before enhancing** and Enhance fills in any empty notes first." },
      { warn: "Your model has to be able to see. On your own computer, that means picking a vision file (mmproj) under [Enhancer](enhancer). A fine-tune that didn't come with one can usually use the one from the model it was made from." },
    ],
  },
  {
    id: "sysprompts", group: "Story and prompts", title: "System prompts",
    keys: "system prompt prompts built in save as new edit library txt",
    body: [
      "The system prompt is what tells the enhancer how to write. Each mode has its own, and Nexus picks the right one for you.",
      "The built-in ones can't be changed, but you can start from them. Press **Edit**, make your changes, and use **Save as new** to keep your own copy. Your copies are saved in your ComfyUI user folder, so updating the pack doesn't touch them.",
    ],
  },

  // ------------------------------------------------------------ Music and sound
  {
    id: "song", group: "Music and sound", title: "Audio track",
    keys: "audio track song music mp3 wav voice lip sync singing soundtrack start end waveform last clip fit playhead zoom loop join volume mute scrub follow hide buttons",
    body: [
      "Load a song and it plays under your whole chain. Each clip hears its own part, and H3 makes the picture to go with it. Your finished video uses your actual file, so the sound doesn't get worse as the chain gets longer.",
      { steps: [
        "Load your file under [Audio track](song).",
        "Click the waveform where you want clip 1 to start, press {Space} to listen, then press **Start here**.",
        "Say in your prompt who sings or plays. **Play clip's part** lets you hear exactly what the next clip will get.",
      ] },
      "Every clip after that finds its own place. Green on the waveform is what you've already made.",
      { h: "Working on the waveform" },
      { table: [
        ["Do this", "To"],
        ["Click or drag", "Move the playhead"],
        ["{Shift} and drag", "Mark a stretch"],
        ["{Ctrl} and wheel", "Zoom in and out"],
        ["{Space}", "Play or pause"],
        ["{Left} {Right}", "Step one frame, or a second with {Shift}"],
        ["{J}", "Play the nearest join"],
        ["{L}", "Loop"],
        ["{F}", "Follow: zoom in and let the waveform scroll by"],
        ["Double-click", "See the whole track again"],
      ] },
      "The keys work after you've clicked the waveform. If you want more room, **Hide buttons** folds the buttons away and the keys still work.",
      { h: "The end of the song" },
      "Approve and Chain shorten the last clip to fit and stop when the song is covered. H3 can only make certain lengths, so the last clip might run a little past the end. That bit is silent.",
      { warn: "If you remake an earlier clip with a different length, every clip after it moves. Nexus tells you which ones to make again." },
      { tip: "Got a recording of someone talking? Add it as a sound in Reference mode. The Audio track is meant for music under the whole video, and Story treats it as a song." },
    ],
  },
  {
    id: "lyrics", group: "Music and sound", title: "Timing your lyrics",
    keys: "lyrics lrc time tap words sing song music video karaoke transcribe whisper hearttranscriptor download follow undo clear",
    body: [
      "For a music video, Story needs to know which words are sung in which clip. Once your lyrics have times, every clip gets the right ones, even when a line starts in one clip and ends in the next.",
      { steps: [
        "Load your song, switch the Prompt tab to **Story**, and paste the whole song in **Lyrics**.",
        "Press **Time lyrics** under the waveform. The first time, it asks to download a model (about 3 GB).",
        "Turn on **Follow** and play the song. Each line should reach the playhead right as you hear it.",
        "Drag any line that's off. The orange ones are guesses, so check those first.",
      ] },
      "If you don't have the lyrics, leave the box empty and it writes down what it hears. It gets words wrong, so fix those and press **Time lyrics** again.",
      { h: "Doing it by ear" },
      "Press **Clear times**, play the song, and press **Tap** ({T}) as each line starts. You don't need the model for this. Once every line has a time, Tap moves whichever line is closest to the playhead.",
      { h: "Keeping your work" },
      { list: [
        "**Undo** ({Ctrl Z}) takes back taps, drags and everything else you do there.",
        "If you've moved lines by hand and still want times for each word, press **Time lyrics** and pick **Keep my lines, find the words**.",
        "**Save .lrc** and **Save word times** put your lyrics in the chain's folder.",
      ] },
    ],
  },

  // -------------------------------------------------------- Finishing and files
  {
    id: "upscale", group: "Finishing and files", title: "Upscaling and the movie",
    keys: "upscale upscaler scale movie join 48 fps frame rate smooth film rife sharpen sharpening rcas finish video codec crf prores auto refine",
    body: [
      "Make your whole chain small first, then upscale it. Nexus carries the detail from one upscaled clip into the next, so the joins stay hidden.",
      { steps: [
        "Pick your upscale model and size under [Upscale](upscale).",
        "Press **Upscale**. It works through every clip that needs it.",
        "Press **Create movie** to join them into one video.",
      ] },
      { h: "Auto upscale" },
      { table: [
        ["Choice", "What happens"],
        ["**Off**", "Nothing gets upscaled until you press the button."],
        ["**On Approve**", "Each clip is upscaled when you approve it, before the next one is made."],
        ["**Every take**", "Every run is upscaled right away, so you can compare the finished versions."],
      ] },
      { h: "48 fps" },
      "This adds a new frame between every two, which makes movement look smoother. The length and the sound stay the same.",
      { table: [
        ["Model", "Good for"],
        ["**RIFE**", "Speed. Start with this one."],
        ["**FILM**", "Big, fast movement. It's slower and needs a lot more memory as your video gets bigger. Nexus warns you when it won't fit."],
      ] },
      { h: "Sharpen" },
      "This crisps up soft edges and leaves sharp ones alone. 0.35 is gentle and 1 is the most. You can change it afterward without upscaling again.",
    ],
  },
  {
    id: "files", group: "Finishing and files", title: "Where your files go",
    keys: "folder folders output files save saved kept cuts movies upscale output folder chain folder where new project",
    body: [
      "Everything Nexus makes goes in `output/Nexus`, and every chain gets its own folder in there.",
      { table: [
        ["Folder", "What's in it"],
        ["`<chain folder>`", "Your clips, takes, upscales, story and lyrics"],
        ["`kept`", "Copies you saved from a player"],
        ["`cuts`", "Pieces you cut out with **Clip**"],
        ["`movies`", "Movies you made from the scene bar"],
      ] },
      { tip: "Starting a new video? Type a new **Chain folder** name under [Chain](chain). Your old one stays right where it is." },
      "If you want the upscaled clips and the movie somewhere else, set **Output folder** under [Video](video).",
    ],
  },
];

const blocksOf = (body) => body.flatMap((b) => typeof b === "string" ? [b]
  : [b.h, b.tip, b.warn, b.q, ...(b.steps || []), ...(b.list || []), ...(b.table || []).flat(), ...(b.a ? blocksOf(b.a) : [])]
    .filter(Boolean));
// a topic's words for the search, without the marks
export const helpText = (t) => `${t.title} ${t.group} ${t.keys} ${blocksOf(t.body).join(" ")}`
  .replace(/\]\([^)]*\)/g, "").replace(/[*`[\]{}]/g, "");

export const HELP_CSS = `
.h3nx .nx-help{display:flex;flex-direction:column;gap:6px;}
.h3nx .nx-help-g{margin:12px 2px 2px;font-size:.78em;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--dim);}
.h3nx .nx-help-g:first-child{margin-top:2px;}
.h3nx .nx-help details{border:1px solid var(--edge-soft);border-radius:var(--rs);background:var(--panel);overflow:hidden;}
.h3nx .nx-help summary{cursor:pointer;padding:9px 11px;font-weight:600;font-size:.95em;list-style:none;display:flex;align-items:center;gap:8px;}
.h3nx .nx-help summary::-webkit-details-marker{display:none;}
.h3nx .nx-help summary::after{content:"";width:6px;height:6px;margin:0 3px 0 auto;border:solid var(--dim);border-width:0 1.5px 1.5px 0;transform:rotate(-45deg);transition:transform .15s;flex-shrink:0;}
.h3nx .nx-help details[open]>summary::after{transform:rotate(45deg);}
.h3nx .nx-help summary:hover,.h3nx .nx-help details[open]>summary{color:var(--accent);}
.h3nx .nx-help details[open]>summary{border-bottom:1px solid var(--edge-soft);background:color-mix(in srgb,var(--accent) 7%,transparent);}
.h3nx .nx-help-b{padding:12px 13px 14px;font-size:.93em;line-height:1.6;color:var(--text);user-select:text;overflow-wrap:break-word;}
.h3nx .nx-help-b>*{margin:0 0 10px;}
.h3nx .nx-help-b>:last-child{margin-bottom:0;}
.h3nx .nx-help-b h4{margin:18px 0 7px;font-size:1.06em;font-weight:700;line-height:1.3;color:var(--accent);}
.h3nx .nx-help-b h4:first-child{margin-top:0;}
.h3nx .nx-help-b b{color:color-mix(in srgb,var(--accent) 72%,var(--text));font-weight:650;}
/* ComfyUI's page takes the marks off every list, so they are drawn here */
.h3nx .nx-help-b ol,.h3nx .nx-help-b ul{list-style:none;padding:0;display:flex;flex-direction:column;gap:7px;}
.h3nx .nx-help-b li{position:relative;margin:0;}
.h3nx .nx-help-b ol{counter-reset:step;gap:9px;}
.h3nx .nx-help-b ol>li{counter-increment:step;padding-left:2.3em;min-height:1.6em;}
.h3nx .nx-help-b ol>li::before{content:counter(step);position:absolute;left:0;top:.06em;width:1.55em;height:1.55em;border-radius:50%;background:var(--accent);color:var(--ink);font-size:.9em;font-weight:700;line-height:1.55em;text-align:center;}
.h3nx .nx-help-b ul>li{padding-left:1.2em;}
.h3nx .nx-help-b ul>li::before{content:"";position:absolute;left:.2em;top:.62em;width:5px;height:5px;border-radius:50%;background:var(--accent);}
.h3nx .nx-help-b table{width:100%;border-collapse:separate;border-spacing:0;border:1px solid var(--edge-soft);border-radius:var(--rs);overflow:hidden;line-height:1.45;}
.h3nx .nx-help-b th{padding:6px 9px;text-align:left;font-size:.86em;font-weight:600;color:var(--dim);background:var(--panel2);}
.h3nx .nx-help-b td{padding:7px 9px;vertical-align:top;border-top:1px solid var(--edge-soft);}
.h3nx .nx-help-b td:first-child{width:34%;}
.h3nx .nx-help-box{padding:9px 11px;border-radius:var(--rs);border-left:3px solid var(--ok);background:color-mix(in srgb,var(--ok) 11%,transparent);}
.h3nx .nx-help-box.warn{border-left-color:var(--warn);background:color-mix(in srgb,var(--warn) 11%,transparent);}
.h3nx .nx-help-box>span{display:block;margin-bottom:2px;font-size:.84em;font-weight:700;color:var(--ok);}
.h3nx .nx-help-box.warn>span{color:var(--warn);}
.h3nx .nx-help-b kbd{display:inline-block;padding:0 6px;border:1px solid var(--line);border-bottom-width:2px;border-radius:4px;background:var(--panel2);font-family:var(--mono);font-size:.86em;line-height:1.5;white-space:nowrap;}
.h3nx .nx-help-b code{padding:1px 5px;border-radius:4px;background:var(--panel2);font-family:var(--mono);font-size:.88em;overflow-wrap:anywhere;}
.h3nx .nx-help-b button.nx-help-go{display:inline;padding:0;border:0;background:none;color:var(--accent);font:inherit;font-weight:650;text-align:left;text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:3px;cursor:pointer;}
.h3nx .nx-help-b button.nx-help-go:hover{text-decoration-thickness:2px;}
.h3nx .nx-help-b mark{background:color-mix(in srgb,var(--accent) 30%,transparent);color:inherit;border-radius:2px;}
.h3nx .nx-sec.found{animation:nx-found 1.4s ease-out;}
@keyframes nx-found{0%,45%{box-shadow:0 0 0 2px var(--accent);}100%{box-shadow:0 0 0 2px transparent;}}
@media (prefers-reduced-motion:reduce){.h3nx .nx-sec.found{animation:none;}}
`;

/* The topics as HTML. words: what is being searched for, marked in the
   text and opening every topic shown. open(id): whether a topic is open. */
export function helpHTML(words, open, esc, icon) {
  const has = (t) => { const hay = helpText(t).toLowerCase(); return words.every((w) => hay.includes(w)); };
  const shown = words.length ? HELP.filter(has) : HELP;
  if (!shown.length) return `<div class="nx-note">Nothing in Help mentions "${esc(words.join(" "))}".</div>`;
  const seek = words.filter((w) => w.length > 2).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const find = seek.length ? new RegExp(`(${seek.join("|")})`, "ig") : null;
  const plain = (s) => find ? s.split(find).map((x, i) => i % 2 ? `<mark>${esc(x)}</mark>` : esc(x)).join("") : esc(s);
  const line = (s) => s.split(/(\*\*[^*]+\*\*|`[^`]+`|\{[^}]+\}|\[[^\]]+\]\([^)]+\))/).map((x) => {
    if (/^\*\*.+\*\*$/.test(x)) return `<b>${plain(x.slice(2, -2))}</b>`;
    if (/^`.+`$/.test(x)) return `<code>${plain(x.slice(1, -1))}</code>`;
    if (/^\{.+\}$/.test(x)) return `<kbd>${esc(x.slice(1, -1))}</kbd>`;
    const go = x.match(/^\[(.+)\]\((.+)\)$/);
    return go ? `<button class="nx-help-go" data-helpgo="${esc(go[2])}">${plain(go[1])}</button>` : plain(x);
  }).join("");
  const items = (tag, list) => `<${tag}>${list.map((x) => `<li>${line(x)}</li>`).join("")}</${tag}>`;
  const row = (cells, tag) => `<tr>${cells.map((c) => `<${tag}>${line(c)}</${tag}>`).join("")}</tr>`;
  const block = (b) => typeof b === "string" ? `<p>${line(b)}</p>`
    : b.h ? `<h4>${line(b.h)}</h4>`
    : b.steps ? items("ol", b.steps)
    : b.list ? items("ul", b.list)
    : b.table ? `<table><thead>${row(b.table[0], "th")}</thead><tbody>${b.table.slice(1).map((r) => row(r, "td")).join("")}</tbody></table>`
    : b.q ? `<h4>${line(b.q)}</h4>${b.a.map(block).join("")}`
    : `<div class="nx-help-box${b.warn ? " warn" : ""}"><span>${b.warn ? "Watch out" : "Tip"}</span>${line(b.warn || b.tip)}</div>`;
  return `<div class="nx-help">${HELP_GROUPS.map((g) => {
    const topics = shown.filter((t) => t.group === g);
    return !topics.length ? "" : `<div class="nx-help-g">${esc(g)}</div>${topics.map((t) => `
      <details${words.length || open(t.id) ? " open" : ""} data-help="${t.id}"><summary>${icon}<span>${plain(t.title)}</span></summary>
      <div class="nx-help-b">${t.body.map(block).join("")}</div></details>`).join("")}`;
  }).join("")}</div>`;
}
