# Jarvis: a voice assistant with an animated face, built for a low-end laptop

Jarvis is a desktop voice assistant for Windows. You talk to it, it talks back with a lip-synced animated avatar,
controls your laptop, remembers your conversations, and plays chess with you while chatting.
It was built and tuned on an old **Ryzen 3 3250U laptop with 8 GB RAM and a hard drive**, so almost everything
runs locally and offline. Only the "smart brain" can optionally use the internet.

> Add a screenshot or a short demo video here: `docs/screenshot.png`

---

## What it can do

### Voice
- **Offline speech recognition** with `faster-whisper` (English). Push-to-talk, stops listening when you go quiet.
- **Adaptive microphone handling:** measures room noise, ignores clicks, and filters out Whisper's "hallucinated" text.
- **Offline natural speech** with Piper TTS. Replies are spoken sentence by sentence while they are still being written.

### Animated avatar and subtitles
- Drawn character that **breathes, blinks, looks around and lip-syncs to the real loudness of the voice**.
- A ring around the avatar shows the state: ready, listening (bars react to your voice), thinking, speaking.
- **Live subtitles** that reveal word by word as Jarvis speaks.
- Optional custom avatar: drop `closed.png` and `open.png` (plus `half.png`, `blink.png`) in an `avatar/` folder.

### Hybrid brain (online when possible, offline when not)
- Online: Groq or Anthropic API (paste your own key with the Key button).
- Offline fallback: a local model through **Ollama** (`llama3.2:3b` by default).
- Automatic switching with fast timeouts, so a bad connection doesn't freeze it.
- Local model stays loaded in RAM and uses a cache-friendly prompt to cut the wait before the first word.

### Understands natural sentences, not just exact commands
1. **Quick patterns:** "could we go to chrome", "what is the time", "turn the sound up a bit".
2. **Meaning matching (offline):** compares your sentence with example phrasings using local embeddings,
   so "my laptop feels slow" or "it's too quiet" map to the right command. The chat shows what it understood.
3. **The brain can trigger actions itself** from a fixed whitelist of safe commands.

### Controls your laptop
- Open and close apps, open websites, web search
- Volume, mute, media keys (pause, next, previous)
- Screenshot, show desktop, lock computer, shutdown and restart (**always with a yes/no confirmation**)
- Type text, press key combinations, switch / minimize / maximize windows, scroll
- Battery, CPU and RAM status
- Find, open and create files and folders
- Notes, remembered facts, time and date

### Writes and runs code
- "write code for a calculator in python" generates a file, saves it in `Documents\Jarvis Projects`
  and opens it in your editor. Running it needs your confirmation.

### Long-term memory
- Every conversation is saved **locally forever** in SQLite.
- Search by **meaning** (embeddings) and by **keywords** (full-text search), then the most relevant old chats are
  quietly added to the answer.
- Works offline. Commands: `search memory <topic>`, `memory stats`.

### Chess with a talking opponent
- Play against **Stockfish** with selectable strength (Beginner, Elo 1350 to 2400, Maximum), colour and think time.
- Click, **drag and drop**, or **say your moves** ("knight to f3", "castle kingside").
- Vector-drawn pieces, **sliding move animation**, six board themes, adjustable piece size, legal-move dots,
  last-move highlight, coordinates, flip board, promotion menu, undo, hints, resign.
- **Evaluation bar**, move list, captured pieces and material lead.
- **Jarvis talks while you play:** announces his moves, reacts to blunders, captures and checks, answers
  "who's winning?" and can chat about the position. Commentary is Off, Occasional or Chatty, with optional
  witty lines from the online brain.
- All settings are saved between games.

### Safety and privacy
- The brain can only run commands from a whitelist; destructive ones ask for confirmation.
- Memory, notes and settings are stored on your machine. Your API key is stored locally and never in this repo.
- Without an API key, nothing leaves your laptop.

---

## Requirements
- Windows 10/11, **Python 3.12 (64-bit)**
- [Ollama](https://ollama.com) with the models below
- A microphone and speakers
- Roughly 8 GB RAM recommended

## Setup
```bash
# 1. Python packages
py -3.12 -m pip install -r requirements.txt

# 2. Local models (Ollama)
ollama pull llama3.2:3b
ollama pull nomic-embed-text

# 3. A Piper voice, downloaded into your user folder (C:\Users\<you>)
cd %USERPROFILE%
py -3.12 -m piper.download_voices en_GB-jenny_dioco-medium

# 4. Speech recognition model downloads itself the first time (about 140 MB)

# 5. Chess (optional): download Stockfish from https://stockfishchess.org
#    and unzip it into your Downloads folder, Jarvis finds it automatically.
```

## Run
```bash
py -3.12 assistant_3.py
```
Or double-click `Jarvis.bat`.

Optional: press the **Key** button and paste a Groq or Anthropic key to enable the fast online brain.

## Things to say
- "Could we go to chrome?" / "What is the time?" / "Take a screenshot"
- "Write code for a snake game in python"
- "Find file resume" / "Open folder downloads"
- "Search memory exam"
- "Play chess", then "e4", "knight to f3", "hint", "who is winning?", "make it harder"
- "help" lists everything

## Project layout
```
assistant_3.py      the whole assistant (UI, voice, brain, memory, chess)
Jarvis.bat          launcher that always uses Python 3.12
requirements.txt    Python packages
avatar/             optional custom avatar images
Jarvis Memory/      created at runtime, your private data (git-ignored)
```

## Known limitations
- English only for now (Hindi and Telugu are planned; stock Whisper is weak at them, so they need fine-tuned models).
- The offline model is slow on a very low-end CPU; the online brain is much faster.
- Windows only (uses Windows audio and system calls).
- The meaning-matching thresholds are tuned by hand: `SEMANTIC_MIN` in the code.

## Roadmap
- Telugu and Hindi voice
- Wake word, hands-free mode
- More games and more app integrations

## Credits and licenses
Built on: [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [Piper](https://github.com/rhasspy/piper),
[Ollama](https://ollama.com), [Stockfish](https://stockfishchess.org), [python-chess](https://github.com/niklasf/python-chess),
[PyQt6](https://www.riverbankcomputing.com/software/pyqt/), Groq / Anthropic APIs (optional).
Stockfish, python-chess and PyQt6 are GPL-licensed, so this project is released under the **GPL-3.0**.
