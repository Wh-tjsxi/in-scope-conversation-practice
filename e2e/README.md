# End-to-end runs with video

`run.js` opens the practice page in Chrome, uses it as a learner would, and records one video per scenario with a
caption that names each check. `scope_check.py` judges every partner line with the project's own scope code
(`scene_practice`), so "only words the learner knows" is checked by the same rules the server uses.

Needs: Google Chrome, Node 18+, `playwright-core` (any recent version), the repo's `.venv`, and `ffmpeg` for .mp4
(without it the videos stay .webm). The local site must be running (`web/dev_server.py`, port 8080).

    PW_CORE=/path/to/node_modules/playwright-core E2E_OUT=/path/for/videos node e2e/run.js [scenario ...]

Scenarios (all by default, in this order):

| name       | site   | what it shows                                                                    | GPU lines |
|------------|--------|----------------------------------------------------------------------------------|-----------|
| `1-en-zh`  | local  | English speaker learns Chinese: dropdown, words, 4 turns, "+ word", goodbye      | about 6   |
| `1b-en-zh-few-words` | local | same as 1, knowing only 你好 (to coax out new words)                     | up to 5   |
| `2-zh-en`  | local  | Chinese speaker learns English, page in Chinese, same checks                      | about 6   |
| `6-zh-word`| local  | canned Chinese line with new word 冰: marked, "+ 冰" lands in My words (page only) | 0         |
| `3-busy`   | local  | first two `/api/talk` answered 429 (Retry-After 1): busy note, then the reply     | 1         |
| `4-limit`  | local  | `/api/talk` answered 429 (Retry-After 3600): message shown, no retries            | 0         |
| `5-speech` | local  | "read aloud" on, no voice server (`/api/speak` 404): `speechSynthesis.speak` gets each line (stubbed) | 2 |
| `7-voice-en`, `7-voice-zh` | local | lines read by the open-model voice (`/api/speak`, voice GPU): requested, played back to back, sound within 1.5 s, face speaking with it; saves `<name>-played.wav` and `<name>-with-audio.mp4` | 2 each + voice |
| `8-voice-refused`, `8-voice-slow` | local | `/api/speak` 429, or no sound in 1.5 s (mocked): the browser voice says the line; the slow request still finishes (the wake-up) | 0 |
| `C-login`  | local  | top-right Log in menu links to `/auth/google/start` and `/auth/github/start`       | 0         |
| `B-public` | public | a guest plays until the 31st line is refused; uses up this address's guest day    | 30 (+1)   |
| `P-paste-en`, `P-paste-zh` | local | paste a lesson (with an injection line) -> plan -> remove a word -> practise: scope, goal marks, a used lesson word is learned, sign-up prompt at goodbye | 5 each |
| `P-pdf-en/zh`, `P-photo-en/zh` | local | a PDF / photo of a lesson (made by Chrome at run time) is read in the browser; only text is sent; plan equals the one from the exact text; read time and recall logged | 0 |
| `spoken-conversation-en`, `-zh` | local | a whole conversation SPOKEN: 12 learner clips (`E2E_CLIPS`, made by `bench/speak_clips.py`) said into a fake mic; each turn is ONE request (`/api/learners/{id}/turn`: heard, answered and voiced on the server; a site without it: `/hear` + `/talk` + `/speak`); shown, answered aloud; per turn "stops speaking -> partner's first sound" (p50 and p90) and its parts (`heard_ms`, `asr_ms`, `line_ms`, `race_ms`, `voice_ms`, `voice_first_ms` = scene GPU -> voice GPU, `playback_start_ms`, `network_ms`); the sign-up prompt is closed before each tap; `<name>-with-audio.mp4` has the learner's AND the partner's voice | 13 + voice + speech recognition |
| `D-signup` | local | canned `/talk`: prompt after the first conversation ends, real allowance text, button opens sign-in, never again (also after reload) | 0 |
| `W-labels-canned` | local | canned `/talk`: each new word shows its meaning under it, a lesson word also "★ goal", "＋" buttons show it; a tap opens the whole meaning | 0 |
| `W-words-en`, `W-words-zh` | local | a learner who knows only greetings, with a lesson: every line's scope and labels (meaning per new word) checked; the partner's voice laid onto the video, checked with ffprobe + volumedetect | 6 each + voice |

`E2E_REPLAY=<file>` with `W-words-<lang>`: gives back an earlier real run's `/talk` answers (a JSON list, in order)
instead of asking the scene GPU, so the page, its labels and its voice can be recorded again (`W-words-<lang>-replay`).

`meanings_check.py` (no browser): learners who know only greetings (half with a lesson) talk through the local site,
28 partner lines per language by default; it counts the lines with labelled words, the labels with a meaning, and the
lines within the allowance (`scope_check.py`). `.venv/bin/python e2e/meanings_check.py --site http://127.0.0.1:8080`

Nothing plays sound: every scenario stubs `speechSynthesis` and routes Web Audio through a gain of 0 (SILENCE in run.js).
The fake microphone is fed in the page (FAKE_MIC in run.js): Chrome's `--use-file-for-fake-audio-capture` restarts its
file at every new recording, so one file could only ever say the same line. Chrome runs with `--use-fake-ui-for-media-stream`
and `--use-fake-device-for-media-stream` (permission granted, no real microphone used).

Other settings: `E2E_LOCAL`, `E2E_PUBLIC` (site addresses), `CHROME` (browser path).
Output in `E2E_OUT`: `<scenario>.mp4`, screenshots of every non-passing check, `run-<time>.log`, `results-<time>.json`.
