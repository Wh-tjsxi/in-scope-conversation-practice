<p align="center"><a href="README.md"><img src="https://img.shields.io/badge/English-8a8a8a?style=for-the-badge" alt="English"></a> <a href="README.zh-CN.md"><img src="https://img.shields.io/badge/%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-c0521c?style=for-the-badge" alt="简体中文（本页）"></a></p>

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><img src="docs/brand/banner.png" alt="场景练习：从你会的第一个词开始，开口说一门新语言" width="100%"></a>
</p>

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><b>▶&nbsp; 现在就开口：免费，无需注册</b></a>
  &nbsp;·&nbsp; 英语 ⇄ 中文
  &nbsp;·&nbsp; <a href="#写给工程师它是怎么做出来的">技术原理</a> &nbsp;·&nbsp; <a href="#能支持多少学习者">容量</a> &nbsp;·&nbsp; <a href="#如何横向与纵向扩展">扩展</a> &nbsp;·&nbsp; <a href="#自己部署运行">自己部署运行</a>
</p>

---

## 认识几百个单词，为什么别人一跟你说话，你就卡住了？

因为 App 教的是单词，而对话靠的是**练习**：要开口说，要有一个耐心的人陪你，而且他说的话你都听得懂。

**认识一下 Mia。** 她开了一家小咖啡店。你走进去，开口点单；她也开口回答你，而且**只用你已经认识的词**。偶尔冒出一个新词，
意思就写在它下面。点一下，它就是你的了。

<p align="center"><img src="docs/brand/demo.gif" alt="在线网站上的一轮语音对话：学习者点按并开口，文字出现，Mia 开口回答" width="100%"></p>
<p align="center"><sub>在线网站实录：点一下，说一句，Mia 就开口回答你。</sub></p>

<p align="center"><b>⭐ 如果这正是你当初想要的语言练习，给仓库点个 Star 吧：能帮更多学习者找到它。</b></p>

## 为什么有效

- 🎙️ **开口说，不用打字。** 点一下，说出你的话，再点一下。Mia 听得见你，并用她自己的声音回答。
- 🎯 **绝不超纲。** Mia 说的每一个词，在你听到之前都会和*你的*词表逐一核对。在 7,772 轮测试对话中，她使用学习者词表以外的词的次数是**零**。
- 📖 **边聊边学。** 新词下面直接标着意思：给英语学习者标中文，给中文学习者标拼音和英文。**点一下就能收进单词本**；
  从那以后，Mia 就可以和你用这个词了。
- 📝 **用你自己的课文。** 粘贴课本上的文字，或者上传 PDF、拍一张课本照片。选出你想练的内容，Mia 会把这些词自然地带进对话里。
- ⚡ **不会冷场。** 她的回复在半秒之内就写好（我们测试中的中位数为 0.30–0.47 s），紧接着就读出来。
- 🔒 **你的声音只属于你。** 你的录音被转成文字后立即丢弃：从不存储，从不记录日志。
- 💸 **免费。** 每天 30 句，不用账号，不用绑卡。

## 三步上手，大约一分钟

1. **选择语言**：用中文学英语，或者用英语学中文。
2. **告诉 Mia 你会哪些词**：粘贴一份词表、任何你学过的文字，或者你的课文。
3. **点那个大按钮，开口说。** 就这么简单。

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><b>▶&nbsp; 走进咖啡店</b></a>
</p>

## 常见问题

**真的免费吗？** 是的：不用账号，每天 30 句。没有付费套餐。

**支持哪些语言？** 给中文母语者练英语，给英语母语者练中文（普通话）。目前只有一个场景：咖啡店。

**需要什么设备？** 一个麦克风，再加电脑上的 Chrome 或 Edge 浏览器。手机和 Safari 还在测试中。你随时都可以改用打字。

**为什么第一句回复等了好一会儿？** 如果几分钟内没人练习，Mia 需要一两分钟才能"醒过来"（她跑在一块空闲时会休眠的 GPU 上，
这样服务才能保持免费）。她的声音可能需要更久；在声音准备好之前，由你的浏览器替她朗读。之后回复就很快了。

**谁会听到我的录音？** 没有人。录音只为那一次回复转成文字，随后就被丢弃。

---

# 写给工程师：它是怎么做出来的

**一块每小时 $0.74 的 GPU：回复 0.38 s（p50），每秒约 22 句，7,772 句中没有一个词超出学习者的词汇。**

Mia 背后是一个开放模型：**Qwen3-4B-Instruct-2507（fp8），由 vLLM 部署在 Modal 上的一块 L4 GPU 上**。每位学习者认识的词都存放在一个词典里，
模型每写出一句话，都会被逐词检查。语音识别使用 vLLM 上的 Whisper large-v3-turbo，与对话模型共用同一块 GPU。她的声音
（英语用 Kokoro，中文用 Qwen3-TTS）跑在另一块独立的 L4 上。

| | 实测数据（[RESULTS.md](docs/RESULTS.md)） |
|---|---|
| 等待对方说完一整句，1 位学习者 | **p50 303–472 ms · p95 356–536 ms**，共 3 轮测试（第一个词：65–70 ms） |
| 同样的 96 轮对话，换成托管模型（Claude Haiku） | p50 810 ms · p95 942 ms |
| 吞吐量，一块 L4 | **≈ 每秒 22 句对方回复**，每一句都按对应学习者的词逐词检查 |
| 压力测试，一块 L4 | **16 位学习者，每人约每 0.7 s 发出一句**：p95 830 ms，94% 的回复来自模型 |
| 使用了学习者词典以外词语的句子 | **7,772 句中 0 句** |
| 冷启动 | 280.7 s → **121.1 s** |
| 成本 | 16 位学习者时 ≈ 每学习者每小时 $0.05；休眠时零成本 |

```mermaid
xychart-beta
    title "每轮等待时间 p95 (ms) 与同时对话的学习者数 - 一块 L4"
    x-axis "学习者" [1, 8, 16, 32, 64]
    y-axis "ms" 0 --> 1400
    bar [431, 582, 830, 1223, 1281]
    line [1000, 1000, 1000, 1000, 1000]
```

1000 ms 处的那条线是硬性截止：无论负载多高，任何学习者等待服务器的时间都不会超过它。

## 能支持多少学习者

**实测**（从 Modal 云端发起的负载测试，学习者**不停地**说话：对方一回答，下一句立刻发出，属于最坏情况；
[RESULTS.md](docs/RESULTS.md)）：

| 一块 L4 上同时对话的学习者 | 整句 p95 | 来自模型的回复占比 | 结论 |
|---|---|---|---|
| 1 | 431 ms | 95% | |
| 8 | 582 ms | 94% | 游刃有余 |
| **16** | **830 ms** | **94%** | **设计目标点** |
| 32 | 1,223 ms | 72% | GPU 已满；1.0 s 硬性截止依然守住，备用句增多 |
| 64 | 1,281 ms | 10% | 过载 |

- **准入控制：每块 GPU 最多 16 轮同时进行**，超出则返回"忙，请稍后再试"（HTTP 429，毫秒级响应）。在每位学习者都使用
  自己词表的情况下，完整回复率在 16 时为 90–92%，在 20 时为 83%，在 24 时为 71%，所以定为 16（`deploy/modal_vllm.py`）。
- **最多 2 块对话 GPU**（`SCENE_MAX_GPUS`）：约可支持 **32 位不停说话的学习者同时在线**。*估算：*扩展到第二块 GPU 尚未做过负载测试。
- **真实学习者会停顿**：听、想、再开口，所以每人只占用一个"不停说话的学习者"所需 GPU 时间的一部分。*尚未实测*：
  每块 GPU 能支持多少真实学习者，是下一项要做的测试。
- **每日上限，有意设定：**所有访客共享**每天 $10 的 GPU 时间**（809 L4 分钟，对话 GPU 与语音 GPU 合计），用完后网站会提示
  "明天再来"。每位访客：游客每天 30 句对方回复、每分钟 6 次请求，登录学习者每天 60 句（`deploy/modal_site.py`）。

## 如何横向与纵向扩展

在 Modal 上，一块 L4 约为**每小时 $0.74**（$0.000206/s；固定区域时为 1.15 倍），只在唤醒期间计费。
一块 L4 可以支撑设计目标点：**16 位不停说话的学习者**（见上方实测）。

**横向扩展（增加同型号 GPU）：**

| 手段 | 做法 | 换来什么 | 成本 | 状态 |
|---|---|---|---|---|
| 更多对话 GPU | `SCENE_MAX_GPUS=N`（默认 2）；当一块 GPU 承载 16 轮时，Modal 会再加一块 | 每多一块 GPU 约多支持 16 位不停说话的学习者 | 每块 GPU +$0.74/h，仅在繁忙时 | 一个设置项；超过 1 块 GPU 的扩展尚未做负载测试 |
| 语音识别独占一块 GPU | 对话应用设 `SCENE_ASR=0`，另加一个只跑 Whisper 的应用 | 消除大量用户同时说话时 92% → 54% 的资源争用 | 唤醒期间 +1 块 L4，并多一次唤醒 | 小改动 |
| 更多语音 GPU | 提高 `deploy/modal_tts.py` 中的 `max_containers`（目前为 1） | 同时为许多学习者合成语音 | 每块 GPU +$0.74/h | 一个设置项；语音负载尚未实测 |
| 更多区域 | `SCENE_REGION=eu` / `ap` 在当地学习者附近部署一份副本 | 远方学习者的网络时间更短 | 按区域计 | 已支持；目前每个区域各自保存自己的学习者 |
| 更大的每日预算 | `deploy/modal_site.py` 中的 `POOL_MINUTES`（809 = $10/天） | 每天更多学习者小时数 | 每 809 GPU 分钟 $10/天 | 一个设置项 |

**纵向扩展（从每块 GPU 榨出更多，或换更大的 GPU）：**

| 手段 | 换来什么 | 状态 |
|---|---|---|
| 繁忙时每轮减少尝试次数（3 → 2；`SCENE_BUSY_ATTEMPTS`） | 负载下每轮尝试次数减少三分之一（GPU 节省量未单独测量） | 已实现，繁忙时默认开启 |
| 更大的 GPU（L40S、A100、H100） | 更多显存容纳更多并行轮次，解码更快 | *未实测*；改一行 `gpu=` 即可，每小时价格请查 Modal 价格页 |
| vLLM 投机解码（speculative decoding） | 同一块 GPU 上出句更快 | *未尝试* |
| Modal GPU 显存快照 | 冷启动从约 2 分钟缩短到秒级，等待的学习者更少 | *未尝试*；是 [RESULTS.md](docs/RESULTS.md) 中列出的下一个手段 |
| 繁忙时段保持 GPU 常驻（按时间表设 `min_containers=1`） | 这些时段没有冷启动 | 每块常驻 GPU $0.74/h（对话 + 语音全天常驻约 $36/天） |

**下一个瓶颈在哪里：**一块 L4 上有 32 位不停说话的学习者时，GPU 几乎每一秒都在忙，而 API 的 Python 进程离占满一个 CPU 核心
还差得远（[RESULTS.md](docs/RESULTS.md)），所以应先加 GPU 或换更快的 GPU，再考虑重写 API。

## 优化措施及各自的收益

| 措施 | 优化前 → 优化后 | 依据 |
|---|---|---|
| API **与 vLLM 同处**一个 GPU 容器（走 localhost，而不是 Modal 的代理） | 32 位学习者：1,920 句中 1,903 句是备用句 → 1,388 句来自模型 | [RESULTS.md](docs/RESULTS.md) "How it got there" |
| **3 路尝试竞速**，每一路在流式输出时逐词检查；第一句合格的胜出；1.0 s 硬性截止 | 7,772 句中 0 句超出学习者的词；没有学习者等待超过 1.0 s | [DESIGN.md](docs/DESIGN.md) |
| **前缀缓存**：学习者自己说的那句放在最后，这样 3 路尝试共享它之前的全部内容 | 96.7–97.1% 的提示词 token 已经算过（vLLM 计数器） | [RESULTS.md](docs/RESULTS.md) |
| Qwen3-4B 在 L4 上使用 **fp8 权重**（量化） | 对话模型、Whisper 和 KV 缓存一起装进一块 24 GB 的 GPU | `deploy/modal_vllm.py` |
| **准入控制**：每块 GPU 16 轮 | 64 位学习者负载下，完整回复率 71% → 90–92% | `deploy/modal_vllm.py` |
| **冷启动**：torch.compile 的产物保存在 Volume 上，关闭 FlashInfer 采样器 | 280.7 s → 121.1 s | [RESULTS.md](docs/RESULTS.md) "Cold start" |
| **语音识别跑在 vLLM 上**（Whisper large-v3-turbo），与对话共用 GPU | 每句 118–123 ms，无需再唤醒第二块 GPU | [RESULTS.md](docs/RESULTS.md) "Speaking" |
| **语音 v2**：Kokoro（英语），Qwen3-TTS + CUDA graphs（普通话） | 首个声音：v1 在页面中实测 ≈ 2.2 s → v2 在语音服务器上实测 p50 0.30 s（英语） | commit 86615ce |
| **Kokoro 保留文本处理管线**，不再在每次停顿后重建 | 停顿 12 s 后的首字节 1.2–1.5 s → 0.31 s | PR #8 |
| **普通话语音从小分块开始输出**（vLLM-Omni `codec_chunk_ramp`） | 语音服务器内首段音频 53–78 ms | PR #8 |
| **每个语音轮次只发一个请求**：听 → 回复 → 发声，在一条流里完成，GPU 到 GPU | 松开按钮 → 首个声音 2,137 → 926 ms（英语，测试应用 + 本地网站） | PR #8 |
| **缩容到零** + 每日共享额度 | 没人练习时 $0 | `web/limits.py` |

## 目前的局限

如实列出，除特别标注外均为实测。

- **在线网站上的语音速度还没做到 1 s 以内。**一项独立检查在在线网站上测得，从松开按钮到听到第一个声音，p50 为
  **1.28 s（英语）和 2.17 s（普通话）**（各 3 轮）；用同样的 GPU、通过本地网站则为 1.15 s / 1.03 s。在线网站跑在欧洲，
  而 GPU 跑在美国，并且它的流是一整块到达的。修复正在进行中。
- **冷启动。**大约 2 分钟没人练习后，GPU 会进入休眠。下一位学习者需要等待对话 GPU 约 **1.5–2.5 分钟**（语音识别可能更久），
  等待语音 GPU 约 **6.5 分钟**；在此之前，由浏览器自带的语音朗读她的回复。
- **只有一块语音 GPU。**多人同时使用下的语音表现尚未做负载测试。
- **语音识别与对话共用 GPU。**正常节奏下，这不会带来可测量的开销；但在 32 位学习者毫无停顿地同时说话的极端情况下，
  完整回复率从 92% 降到了 54%。
- **识别错误。**英语：24 段测试音频中 24 段完全正确。普通话：24 段中 20 段完全正确（字错误率 4.7%），
  错误多为同音或近音字（茶 → 啥，坐 → 做）。
- **不超纲是有代价的。**当认识的词非常少时，Mia 有时会重复学习者的话，或退回到一句安全的备用句（"Sorry, I don't know."）。
- **词义来自开放词典**（CC-CEDICT、ECDICT）：释义简短，有时略显奇怪（napkin → 餐巾; 餐巾纸; 尿布）。
- **浏览器。**已在电脑上的 Chrome 中测试，并在实验环境中测试了 Safari 的引擎（WebKit）。真实的 Safari、iPhone 和
  Android 尚未测试。
- **登录功能尚未开启**（Google 和 GitHub 应用尚未配置），所以每个人都是游客。游客按网络地址计数，因此同一个 Wi-Fi 下的人
  共享每天 30 句。
- **只有一个场景**（咖啡店）和两个语言方向（中文 → 英语，英语 → 中文）。

## 一轮对话是如何运作的

```mermaid
flowchart LR
    L[学习者应用] -->|每轮 1 个请求| A[Scene API]
    subgraph C [一个 Modal 容器，一块 L4 GPU]
        A --> D[(学习者词典)]
        A -->|同时 3 路尝试，localhost| V[vLLM<br/>Qwen3-4B fp8]
        V -->|边写边传的词| A
    end
    A -->|第一句合格的回复，≤ 1.0 s| L
```

1. 范围（scope）由三部分组成：学习者的词典、场景中少量固定短语，以及学习者刚刚说过的词。
2. 三路尝试同时从 vLLM 流式输出；它们共享除最后一行之外的整个提示词，所以 vLLM 的前缀缓存只需计算一次
   （97% 的提示词 token 命中缓存）。
3. 每一段文字一到就检查：一旦出现第一个超出范围的词、重复、过早道别或违反其他场景规则，这一路尝试就结束，并关闭它的流。
4. 第一句合格的回复胜出（再多等 0.12 s，看有没有更好的）。到 1.0 s 时：取某一路尝试中最长的合格开头，否则使用场景的备用句。

更多内容见 [docs/DESIGN.md](docs/DESIGN.md)：范围锁、每一条场景规则，以及证明每条规则的测试。

## 自己部署运行

**1. 直接试用（0 分钟）：**[打开在线网站](https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run)。
无需注册。

**2. 在你的笔记本上，不需要 GPU（约一分钟）：**范围锁、竞速机制和每一条场景规则，都在一个替身模型上运行。

```bash
git clone https://github.com/Wh-tjsxi/in-scope-conversation-practice && cd in-scope-conversation-practice
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest -q                    # 378 个测试，无需 GPU
```

**3. 在 [Modal](https://modal.com) 上用你自己的 GPU**（一块 L4 唤醒期间约每小时 $0.74；休眠时零成本）：

```bash
pip install modal && modal setup                 # 登录你的 Modal 账号
modal secret create scene-model-token SCENE_MODEL_TOKEN=<a long random string>

modal deploy deploy/modal_tts.py                 # 她的声音（一块 L4）；会打印出它的 URL
SCENE_TTS_URL=<that URL> modal deploy deploy/modal_vllm.py   # 对话 + 语音识别（一块 L4）；会打印出 API 的 URL

SCENE_API_URL=<the API URL> SCENE_API_TOKEN=<your string> \
  .venv/bin/uvicorn web.dev_server:site_from_env --factory --port 8080   # 然后打开 http://127.0.0.1:8080
```

第一次访问会唤醒 GPU：请预留 2–7 分钟。在你自己的 GPU 上测一测：

```bash
modal run deploy/modal_bench.py --args "replay"  # 96 轮对话测试，从 Modal 云端发起
modal run deploy/modal_bench.py --args "load --learners 16 --seconds 60"
```

```bash
curl -X POST $URL/learners -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"learner_id": "lin"}'
curl -X POST $URL/learners/lin/entries -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"entries": ["hi", "thank you", "good", "how are you"]}'
curl -X POST $URL/talk -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"learner_id": "lin", "scene_id": "coffee", "conversation": []}'
```

公开网站、它的使用限制和登录：[docs/SITE.md](docs/SITE.md)。

## 目录结构

| 路径 | 内容 |
|---|---|
| `scene_practice/words.py` | 范围检查：在已知词和短语上做最长匹配，支持流式输入 |
| `scene_practice/dictionary.py` | 每位学习者认识的词 |
| `scene_practice/scene.py`, `scenes/coffee.json` | 以数据形式描述的场景：对话角色、短语、事实、备用句 |
| `scene_practice/rules.py` | 词汇之外的场景规则 |
| `scene_practice/race.py` | 一轮对话：3 路流式尝试、检查、硬性截止、兜底 |
| `scene_practice/model.py` | vLLM 的 OpenAI 兼容 API 的流式客户端 |
| `scene_practice/material.py` | 学习者的课文 -> 要学的词（只取真实的单个词；课文本身永远不会发给模型） |
| `scene_practice/wordlist.py` | 一个词有多常用（wordfreq 封装在一个函数后面，可替换） |
| `scene_practice/meanings.py`, `data/meanings/` | 用学习者的语言给每个新词一个简短释义（CC-CEDICT、ECDICT；查表，不用模型）；`/talk` 以 `meanings` 字段返回 |
| `scene_practice/hearing.py` | 语音输入：学习者说的一句话（16 kHz WAV，≤ 15 s）-> 文字，封装在一个 `Hearing` 接口后面；目前是 vLLM 上的 Whisper large-v3-turbo，跑在对话 GPU 上 |
| `scene_practice/voicing.py` | 每个语音轮次一个请求：听、回复，再从语音 GPU 取她的声音，一起流式返回 |
| `web/static/words/` | 给对方回复中的每个新词标注意思（写在词下面）；课文中的词带 ★ 目标标记；点一下即可收藏 |
| `web/static/lesson/` | 在浏览器**本地**读取课文文件：文本、PDF（pdf.js）、照片（Tesseract.js），各一个模块 |
| `web/static/speak/` | 页面以语音优先：`record.js`（麦克风 -> 16 kHz WAV，任何浏览器）、`turn.js`（每个语音轮次一个请求）、`server.js` / `device.js`（两种 `transcribe(blob, language)` 实现） |
| `web/static/signup/` | 游客第一次对话结束后，邀请其注册一次 |
| `scene_practice/app.py` | Web API（除 `/health` 外每个路由都需要 token） |
| `deploy/modal_vllm.py`, `deploy/modal_tts.py`, `deploy/modal_site.py` | 部署：对话 + 语音识别 GPU、语音 GPU、公开网站 |
| `bench/` | 96 轮对话测试、负载测试、原始结果 |
| `docs/brand/` | 图标、横幅、社交分享卡片和演示 GIF |

## 许可证

**源码公开（source-available），采用 [PolyForm Noncommercial License 1.0.0](LICENSE) 非商业许可。**可免费用于个人、研究、
教育及其他非商业用途：阅读、运行、学习和修改都可以。**商业用途**（出售、作为付费服务运营，或集成进产品）需要另行获得许可：
请提一个 issue 或联系 [@Wh-tjsxi](https://github.com/Wh-tjsxi)。

第三方软件、数据和模型保留各自的许可证（[NOTICE](NOTICE)）；改编自 CC-CEDICT 的中文释义表仍采用 CC BY-SA 4.0。

---

<p align="center"><b>⭐ 给仓库点个 Star，关注它的成长。</b></p>
