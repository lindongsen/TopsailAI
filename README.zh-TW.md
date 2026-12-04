[English](README.md)

# Topsail AI

**Slogan: 在不確定中定義確定性** *(Defining certainty amid uncertainty)*

## Core Vision / Goal

We believe the future agent kernel will evolve to resemble the modern Linux
kernel:

- **Rich, well-defined parameters** — many tunable knobs whose semantics,
  scope, defaults, and effects are precisely documented and auditable.
- **Clear boundary between determinism and uncertainty** — deterministic parts
  (scheduling, concurrency, quotas, retries, permission checks, logging) stay
  explicit and controllable; nondeterministic parts (LLM inference, free-form
  generation, open-ended planning) are exposed as first-class interfaces rather
  than hidden black boxes.
- **Flexible dynamic module / plugin mechanism** — hot-pluggable, versioned
  components with dependency resolution and lifecycle hooks (load/unload/reload),
  loadable on demand without restarting the kernel.
- **First-class event mechanism** — a unified event channel for inter-member
  communication, task-state transitions, tool-call results, approval requests,
  errors, and recovery, instead of scattered callbacks or polling.

Just as the Linux kernel succeeds through stable ABIs and backward-compatible
contracts, the agent kernel must define stable external interfaces, upgrade
guarantees, and clear security/permission boundaries.

---

## 這是什麼

一個把工作交給 AI 助理、同時仍然掌握全局的地方。

你描述想要的結果，助理接手處理，工作在你離開螢幕之後繼續推進。你隨時可以
進來看一眼、修正方向，之後再讀取完成的成果。

## 適合誰使用

- 事情比時間多，希望協助不會因為關掉視窗就中斷的人。
- 需要好幾個助理共同處理同一件工作，而不是各自回答一個問題的團隊。
- 想從外地連回自己的電腦，又不想把那台電腦暴露在公開網路上的人。
- 希望例行雜事照時間自動完成、不必記得去啟動的人。

## 它解決什麼問題

現在的助理通常只是一個對話視窗。它不記得昨天發生什麼事，你一離開它就停下來，
它打不開你自己電腦裡的檔案，也沒辦法被交代每天早上做一件事。而且它工作的時候，
你看不見它在做什麼，也無法改變它的主意。

這讓助理很適合回答問題，卻不適合真正做事。

## 三個日常情境

**隔夜的工作。** 你下班前描述需要什麼，隔天早上成果已經在那裡，還附上它是怎麼
一步步完成的紀錄。

**助理團隊。** 一個助理規劃、一個撰寫、第三個檢查結果。你看著整個過程，發現
方向偏了就走進去調整。

**從家裡拿檔案。** 你在客戶現場，需要一份放在家裡電腦的檔案。你提出需求，
檔案送回來，而家裡的網路從頭到尾沒有對外開放。

## 使用它的一天是什麼樣子

```mermaid
flowchart LR
    A["你描述想要的結果"] --> B["助理接手處理"]
    B --> C["你離開時工作繼續推進"]
    C --> D["你進來看一眼並調整方向"]
    D --> E["你讀取完成的成果"]
```

## 它和別的做法有何不同

- **工作不會因為視窗關閉而結束。** 闔上筆電，事情照樣進行。
- **你隨時看得到。** 每一步都有紀錄，你能看見發生什麼、為什麼，而不只是最後答案。
- **多個助理可以共用一件工作。** 它們把工作交接給彼此，而不是各自從零開始。
- **你自己的機器保持私密。** 是它主動往外連，外面連不進來。
- **例行工作是一等公民。** 一件雜事可以直接存在於時間表上，不必有人記得去啟動。
- **你可以一次只採用一部分。** 每個部分都能獨立運作，從今天就能解決你問題的那塊開始。

## 實際運作畫面

目前還沒有公開的展示或畫面截圖。產品仍在建置中，等有真實內容時會補上這一節。

## 目前狀態

開發中。核心部分已可供作者日常使用，周邊部分正逐步拉到同樣的水準。預期會有
粗糙的地方，行為也可能改變。

## 授權與聯絡

以 Apache License 2.0 釋出，請見 [LICENSE](LICENSE)。

由 DawsonLin 維護。

開發者請見 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)。
