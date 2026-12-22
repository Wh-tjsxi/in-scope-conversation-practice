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
| `B-public` | public | a guest plays until the 9th line is refused; uses up this address's guest day     | 8 (+1)    |

Other settings: `E2E_LOCAL`, `E2E_PUBLIC` (site addresses), `CHROME` (browser path).
Output in `E2E_OUT`: `<scenario>.mp4`, screenshots of every non-passing check, `run-<time>.log`, `results-<time>.json`.
