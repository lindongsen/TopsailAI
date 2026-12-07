[English](README.md)

# Topsail AI

**Slogan: 在不確定中定義確定性** *(Defining certainty amid uncertainty)*

把工作交給 AI 助理，同時仍然掌握它們做了什麼；你關掉視窗之後，工作照樣繼續推進。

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

## 它真正要處理的場景

按你一天裡怎麼遇到它來分組。前三組是作者每天都在用的。最後一組收的是它自己會做
什麼、不會做什麼，以及它從一件工作帶到下一件工作的東西。

### 不用你盯著就會跑完的活

**你丟進資料夾的那件工作。** 星期五你把要做的事寫成一個單純的 Markdown 檔案，
放進一個資料夾，旁邊再放一個小小的設定檔說明什麼時候要跑。星期一早上成果已經
在那裡。你沒有啟動任何東西，也沒有重啟任何東西：TopsailAI Scheduler 找到那個
檔案，在你設定的時間交給一個助理，助理把它做完。加一件工作就是加檔案，刪一件
工作就是刪檔案。第三個檔案會標記某次執行正在進行中，所以同一件工作不會同時
跑兩份。如果時間到的時候機器是關著的，那一次就跳過不補跑，跟原生的 cron 一樣。

**半夜來的那個告警。** 值班工程師請它先看一眼某個告警。答案會送到整個值班團隊
都會讀的佇列裡，所以早上有人打開終端機時，它還在那裡。

### 看著它做，隨時插手

**現在到底還有哪些在跑。** 你的助理分散在好幾台機器上。你不必一台一台登進去，
問一次就拿到全貌：哪一台在跑什麼、各自做到哪裡。TopsailAI Agent Cluster 留著
這個視野，因為每一台機器都會回報自己正在做什麼。

**它到底收到了什麼。** 某個助理跑偏了，你想知道為什麼。你讀的是真正送進模型
的那段對話，而不是助理自己轉述的說法。誤解通常就出在那裡。

**它還在跑，再補一句。** 它做到一半，你想起還有一個情況也該測。你往正在跑的
對話裡補一句話，它在同一份上下文裡接住，繼續做下去；沒有被打斷，也沒有從頭
再來。

**一張乾淨的桌子，然後收掉。** 新的一件工作不該和上一件混在一起。你起一個
全新的助理，給它一個自己的空工作目錄，它的檔案和它的歷史都歸它自己。做完
之後你把它收掉，機器回到原本在做的事。

**昨晚那次為什麼掛掉。** 它給你真正關鍵的那二十行，並告訴你另外還跳過了多少行，
而不是全部貼上來然後被截斷。你不必自己去翻。

**「它到底做了什麼？」** 出事之後，你問這台機器上跑了什麼。你拿到的是簡短的
摘要，而不是一堆要自己讀的原始檔案。

### 在手機上就能用

**現場拍的一張照片。** 你站在某個東西前面，用文字講不清楚。你拍一張照片，
在微信裡傳給助理，問它這有什麼問題。照片會以一個它看得到的檔案送到助理手上，
答案回到同一個聊天視窗，在手機上，不必打開筆電。

**它會說它正在做。** 長時間的工作很安靜，而安靜看起來跟壞掉一樣。它做的時候，
簡短的訊息會回到微信對話裡：訊息收到了、助理起來了、工作正在進行。你不必
守著看，也不必猜它到底有沒有收到。

### 它不會亂來

**那條它不該自己跑的命令。** 你叫它清理一個目錄。它停下來先問你，因為這條命令
在「要人點頭」的名單上。你說了可以，它才動手。你不必盯著它每一步，只需要決定
那一步。

**你正要發佈的那個版本。** 發佈之前，你問這棵工作樹是否安全。助理只會看，
它沒辦法自作主張下一個會丟掉未提交工作的指令。

**它上個月學到的東西。** 你問一件幾週前處理過的事，它答得出來。同一則筆記也在
團隊其他工具會讀的共享索引裡，所以它沒有被困在單一個助理裡面。

**同一件事，換台機器就不對。** 同一個任務在這台機器上好好的，在那台上就不對。
你問它實際跑的是什麼設定。它給你一份清單，但密碼那幾行是打碼的，因為原樣印出來
會把它們放到不該放的地方。

**從家裡拿檔案。** 你在客戶現場，需要一份放在家裡電腦的檔案。你提出需求，
檔案送回來，而家裡的網路從頭到尾沒有對外開放。

**助理團隊。** 一個助理規劃、一個撰寫、第三個檢查結果。它們處理同一件工作，
而不是各自從零開始；你看著整個過程，發現方向偏了就走進去調整。

## 使用它的一天是什麼樣子

```mermaid
flowchart LR
    A["一則訊息在微信裡找到你"] --> B["你在同一個聊天裡回一句"]
    B --> C["一個助理開始處理"]
    C --> D["它回你一條短訊：正在做"]
    E["你丟進資料夾的那件工作"] --> F["TopsailAI Scheduler 在設定的時間交給另一個助理"]
    F --> G["兩件工作同時在跑，各做各的"]
    D --> G
    G --> H["你在手機上看見哪一個還在跑"]
    H --> I["晚上你讀取完成的成果"]
```

## 它和別的做法有何不同

- **工作不會因為視窗關閉而結束。** 闔上筆電，事情照樣進行。
- **你隨時看得到。** 每一步都有紀錄，你能看見發生什麼、為什麼，而不只是最後答案。
- **多個助理可以共用一件工作。** 它們把工作交接給彼此，而不是各自從零開始。
- **你自己的機器保持私密。** 是它主動往外連，外面連不進來。
- **例行工作是一等公民。** 一件雜事可以直接存在於時間表上，不必有人記得去啟動。
- **它就在你本來就在講話的地方。** 你可以從手機上的聊天軟體找到它，包括傳一張
  照片，不必打開終端機。
- **你可以一次只採用一部分。** 每個部分都能獨立運作，從今天就能解決你問題的那塊開始。

## 怎麼開始

目前還沒有公開發行版本，所以沒有東西可以下載，也沒有展示可以點。現階段唯一的
入口，是在你自己掌控的機器上從原始碼建置；這屬於開發者的工作，而不是使用者的工作。

如果你想早點試用，誠實的做法是持續關注這個專案，準備好時自己建置起來。

## 目前狀態

開發中。核心部分已可供作者日常使用，周邊部分正逐步拉到同樣的水準。目前還沒有
公開的展示、畫面截圖或發行版本；等有真實內容時會補上。預期會有粗糙的地方，
行為也可能改變。

## 授權與聯絡

以 Apache License 2.0 釋出，請見 [LICENSE](LICENSE)。

由 DawsonLin 維護。

開發者請見 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)。
