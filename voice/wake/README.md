# Wake word (optional)

Push-to-talk is the default and needs nothing from this folder. A wake word lets you start talking
hands-free by saying a phrase you choose, like "hey juno". Personal Agent ships **no** wake model:
you train your own, on your own voice, on your own computer. Nothing is uploaded.

Status: training, evaluation and the daemon work today. The core's side is still being added: until it
lands, the core does not act on the daemon's detections, does not send the `voice_status` frames the
daemon uses to share the microphone, and does not start the daemon for you when the microphone mode is
"Wake word". You start `wake.py` yourself.

What is here:

| File | What it does |
|---|---|
| `wake.py` | The daemon. Listens to the microphone, scores audio with your model, tells the core when it hears the phrase. |
| `wake_gate.py` | The decision itself: a loudness gate that adapts to the room, N frames in a row above the threshold, a cooldown. |
| `record_samples.sh`, `record_sample.py` | Record your phrase and some background noise. |
| `train.py` | Train a model for your phrase, then install it. |
| `evaluate_wake.py` | Measure a model on your recordings before you trust it. |

Where things live (macOS paths; on Windows the same folders sit under `%LOCALAPPDATA%\PersonalAgent`):

| Folder | Contents |
|---|---|
| `~/Library/Application Support/PersonalAgent/private-wake-data/` | Your recordings and training files. Private to you (mode 700). Never put them in a repository. |
| `~/Library/Application Support/PersonalAgent/voice/wake/` | The installed model and its `manifest.json`. |
| `~/Library/Application Support/PersonalAgent/state/wake-triggers/` | Clips of recent detections, only while you have debug audio on (see step 6). |

## Train your own wake word

### 0. Set up a Python environment

Use any Python 3.11 or newer. A separate environment keeps the training packages (PyTorch is large)
away from everything else:

```bash
cd voice/wake
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-train.txt     # just requirements.txt if you only run the daemon
```

openWakeWord turns audio into features with two small models of its own. If training stops saying
those are missing, download them once:

```bash
python -c "import openwakeword.utils as u; u.download_models()"
```

### 1. Pick a phrase

Two or three syllables at least, with sounds that do not come up in everyday talk. "Hey juno" works
better than "okay" or "computer". The phrase becomes the model's name: "hey juno" is `hey_juno`.

### 2. Record about 50 samples and some noise

```bash
PA_WAKE_PYTHON="$(which python)" ./record_samples.sh "hey juno"
```

It asks you to press Enter before each 3-second clip. Say the phrase once per clip, the way you will
say it in real life. Vary it a little: near and far from the microphone, louder and softer, faster
and slower, from the places in the room where you usually sit. Then it records 10 clips of your
room with nobody talking.

At least 20 phrase clips are required; 50 gives a much steadier model. The last 5 are held out to
check the result. You can run the script again to add more (it overwrites clips with the same
number, so pass a different count or move the old ones first).

### 3. Train

```bash
python train.py --phrase "hey juno"
```

The first run streams about two hours of ordinary read speech (LibriSpeech, from Hugging Face) to
learn what is *not* your phrase, and caches it as features, so later runs are faster
(`--reuse-negatives`). Training runs on the CPU, usually in a few minutes after the download.

At the end it prints:

- the scores of the held-out clips: you want all of them close to 1.0;
- the highest score on the negatives: you want it well below 0.5.

The model is written to `private-wake-data/work/hey_juno/hey_juno.onnx`. It is not used yet.

Optional: `--music-dataset <id>` adds music as negatives, from any Hugging Face audio dataset with a
`tags` column. Useful if you often play music near the microphone.

### 4. Evaluate

```bash
python evaluate_wake.py --phrase "hey juno" --streamed
```

It plays your recordings through the model the way the daemon does, and reports:

- `streamed_positives_recall`: the share of your phrase clips it caught. Aim for 1.0, at least 0.95.
- `streamed_negatives_fired_count`: how many noise clips set it off. Aim for 0.
- `saturated`: true means every clip scores the same, which usually means the model learned nothing
  useful. Record more varied samples and train again.

Judge by the streamed numbers. The model keeps a little memory between frames, so a single clip
scored on its own can look worse than it does in a live stream.

### 5. Install

```bash
python train.py --phrase "hey juno" --install
python wake.py --check        # lists microphones and confirms the model loads
python wake.py --once         # say the phrase; it prints the detection and exits
```

`--install` copies the model into `voice/wake/` and writes `manifest.json` with the file's SHA-256.
The daemon loads only a model that matches its manifest, so a changed or half-copied file is refused.
Then run `python wake.py` to listen. It connects to the core on `127.0.0.1:47810` with the core's
local token and reports each detection. It waits quietly if the core is not running yet.

With no model installed, `wake.py` prints one line saying so and exits. Push-to-talk keeps working
either way.

### 6. Tune the threshold

The defaults: threshold `0.40`, and the score must stay above it for 3 frames in a row (about a
quarter of a second), with a 4-second cooldown after each detection.

```bash
PA_WAKE_THRESHOLD=0.6 python wake.py
```

- It wakes up when nobody said the phrase: raise the threshold (0.5, then 0.6), or better, teach the
  model with the loop below.
- It misses you: lower the threshold (0.3), and record more samples in the way you actually speak.

A well-trained model scores your phrase near 1.0 and everything else near 0.0, so the threshold
matters less than the training data. Fix false wake-ups with the loop below rather than by turning
the threshold all the way up.

The daemon ignores quiet audio below a loudness gate that follows the room's background level: in a
noisy room the bar goes up, but never above the level of ordinary speech.

## The active-learning loop: teach it with its own mistakes

False wake-ups are the most useful training data you can get, because they are exactly the sounds
your model confuses with your phrase.

1. Turn on debug audio, then use the computer normally for a day or two:

   ```bash
   PA_WAKE_DEBUG_AUDIO=1 python wake.py
   ```

   Every detection saves the 5 seconds before it to `state/wake-triggers/` (the newest 50 are kept,
   readable only by you).

2. Listen to the clips. **Delete every clip where you really did say the phrase.** Whatever is left
   in that folder is trained as "not the phrase", so a real wake-up left there would teach the model
   to ignore you.

3. Train again. The clips in `state/wake-triggers/` are added as negatives automatically, weighted
   up:

   ```bash
   python train.py --phrase "hey juno" --reuse-negatives
   ```

   Check the line `saved false wake-ups: max=...`: you want it below 0.5, with the held-out clips
   still near 1.0.

4. Evaluate and install as in steps 4 and 5, then restart `wake.py`.

5. Repeat when new false wake-ups appear. Empty the folder after a retrain you are happy with, so
   the next round starts clean.

## Notes

- **Do not gate scoring with voice activity detection.** The model's score peaks just *after* the
  phrase, in the trailing quiet; cutting that audio off hides the very frames that fire. Training
  places each phrase near the end of its window for the same reason.
- **Confirmation is done here, not by the library.** openWakeWord's `patience` option buffers its
  smoothed outputs and does not fire reliably for single-frame streaming, so `wake_gate.py` counts
  consecutive frames itself.
- **The microphone is shared.** While the core reports that it is recording or speaking (a
  `voice_status` frame), the daemon stops scoring, and after 1.5 seconds
  (`PA_WAKE_RELEASE_AFTER`) it closes its input stream so the recorder gets the device. It takes the
  microphone back when the core is idle.
- Recordings and models are personal. Keep them out of repositories, backups you share, and bug
  reports.
