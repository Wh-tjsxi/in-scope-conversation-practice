<p align="center"><a href="README.md"><img src="https://img.shields.io/badge/English-8a8a8a?style=for-the-badge" alt="English"></a> <a href="README.zh-CN.md"><img src="https://img.shields.io/badge/%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-c0521c?style=for-the-badge" alt="简体中文（本页）"></a></p>

<h1 align="center">会什么，说什么</h1>

<p align="center"><b>和一位只用你认识的词的 AI 伙伴开口对话。</b><br>
她说的每一句话，在你听到之前都会和你的词表逐词核对。</p>

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><img src="docs/brand/banner-zh.png" alt="会什么，说什么：从你会的第一个词开始，开口说一门新语言" width="100%"></a>
</p>

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><b>现在就开口：免费，无需注册</b></a>
  &nbsp;·&nbsp; <a href="#写给工程师它是怎么做出来的">它如何不超纲</a>
  &nbsp;·&nbsp; <a href="#自己运行">自己运行</a>
</p>

---

## 她说的每个词，你都认识

你认识几百个单词，可别人一跟你说话，你就卡住了：一个生词，整段对话就断了。

**认识一下 Mia。** 她开了一家小咖啡店。你走进去，开口点单；她也开口回答你，而且始终**只用你认识的词**。

<p align="center"><img src="docs/brand/demo.gif" alt="在线网站上的一轮语音对话：学习者点按并开口，文字出现，Mia 开口回答" width="100%"></p>
<p align="center"><sub>在线网站实录：点一下，说一句，Mia 就开口回答你。</sub></p>

<p align="center"><img src="docs/brand/scope-lock-zh.png" alt="Mia 如何始终不超出你的词：你的词表；同时写出三个回复，每写一个词就核对一次，其中一个在你不认识的词处被丢弃；你听到第一句完全在你词汇范围内的回复，课文新词的意思写在下面" width="100%"></p>

- **从设计上就不超纲。** 你认识的词存放在一个词典里。Mia 写出的每一个词，都在生成的同时和词典核对；一旦越界，这句话在你听到之前就被丢弃。**54,183 句测试回复中，超纲 0 句。**
- **新词只在你想学的时候出现。** 你正在学的词，下面直接标着意思。**点一下就收进单词本**，从此它也在你的范围之内。
- **你的课文决定范围。** 粘贴课本上的文字，或者上传 PDF、拍一张课本照片。
- **开口说，不用打字。** 点一下，说出来，她用自己的声音回答你。

<p align="center"><b>如果这正是你当初想要的练习方式，给仓库点个 Star 吧：能帮更多学习者找到它。</b></p>

## 一分钟上手

1. **选择语言**：用中文学英语，或者用英语学中文。
2. **告诉 Mia 你会哪些词**：粘贴一份词表、任何你学过的文字，或者你的课文。
3. **点那个大按钮，开口说。**

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><b>走进咖啡店</b></a>
</p>

免费：每天 30 句，不用账号。目前只有一个场景：咖啡店。需要电脑上的 Chrome 或 Edge 和一个麦克风（手机和 Safari 还在测试中）。
你的录音只为那一次回复转成文字，随后就被丢弃。

## 写给工程师：它是怎么做出来的

**这把"范围锁"跑在一块每小时 $0.74 的 GPU 上。** Mia 背后是 Qwen3-4B-Instruct-2507（fp8），由 vLLM 部署在 Modal 的一块 L4 上。
三路尝试同时流式生成，每一路都按学习者的词典逐词检查；第一句合格的回复胜出；没有人会等超过 1.0 s。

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

| | 实测数据（[RESULTS.md](docs/RESULTS.md)） |
|---|---|
| 用了学习者词典以外的词的回复 | **54,183 句中 0 句**（[核查](bench/results/capacity/VERDICT.md)） |
| 对方说完一整句，1 位学习者 | **p50 0.30–0.47 s**，共 3 轮测试 |
| 吞吐量，一块 L4 | **≈ 每秒 22 句**，每一句都经过检查 |
| 3 路尝试共享的提示词（vLLM 前缀缓存命中率） | **96.7–97.1%** |

**容量、扩展方式、每一项优化的前后对比，以及目前的局限：[docs/ENGINEERING.zh-CN.md](docs/ENGINEERING.zh-CN.md)。**
范围锁的设计以及每条规则背后的测试：[docs/DESIGN.md](docs/DESIGN.md)。

## 自己运行

```bash
git clone https://github.com/Wh-tjsxi/in-scope-conversation-practice && cd in-scope-conversation-practice
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest -q                    # 378 个测试，无需 GPU：用替身模型检验范围锁
```

在你自己的 Modal GPU 上部署：[docs/ENGINEERING.zh-CN.md](docs/ENGINEERING.zh-CN.md#自己部署运行)。

## 许可证

源码公开，采用 [PolyForm Noncommercial License 1.0.0](LICENSE)（非商业许可）：个人、研究和教育用途免费。商业用途需要另行授权：
请提交 issue 或联系 [@Wh-tjsxi](https://github.com/Wh-tjsxi)。第三方组件保留各自的许可证（[NOTICE](NOTICE)）。

---

<p align="center"><b>点个 Star，关注它的成长。</b></p>
