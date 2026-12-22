# girl face pack: where it comes from

> **About this document.** Written by tools/companions/build.py with the pack (7.05.04, 2026-11-05). It says where each
> part of this face comes from and what that asks of us.

| Part | Source | What it asks of us |
|---|---|---|
| The pictures (base 15, stand-ins 31, 29, 16) | The founder's AI picture tool | The founder's own art (the founder holds the rights, 2026-12-22) |
| The layers and depth maps | Made once from the base picture by See-through (code Apache-2.0, weights OpenRAIL++-M) | We ship only layers it made, not its code or weights. The weights' use restrictions (no use for harm, deception, or against the law; the same restrictions go with any derivative of the weights we pass on) apply to how we use it |
| The drawn mouth | Code (web/face_src/faceRig.ts, copied from the old app's frontend/src/companions/faceRig.ts) with colours sampled from the pictures | Ours |
| Drawing on the phone | PixiJS 7.4.2 | MIT: keep its notice |
