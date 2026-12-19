# 聊天布局的字符选择 · Chat layout characters

[中文](#中文) · [English](#english)

## 中文

本文记录 `chat` 布局为什么用这些字符补位，以及各种替代方案为什么被否决。修改 `agent_quota/report.py` 里的 `_gauge_row` 和 `quota_heading` 之前请先读完，避免再走一遍已经试过的方案。

### 要满足哪些显示端

`chat` 布局是输出不在终端时的默认布局，同一段文字会出现在下面这些地方。Hermes 的 exec 快捷命令拿不到平台信息，插件命令虽然能拿到 `platform`，但桌面、iPhone 和终端同属 `local`，所以无法按显示端分别排版。一种布局必须同时满足：

| 显示端 | 字体 | 特点 |
|---|---|---|
| Hermes iPhone、Mac、Windows 应用的命令卡片 | 等宽（近似 SF Mono / JetBrains Mono） | 中文按 1em 绘制，不是终端里的 2 格 |
| Telegram、Claude 桌面应用 | 比例字体（SF Pro 等） | 普通空格很窄（17pt 时约 4.3pt） |
| WhatsApp（经 Hermes） | 比例字体 | Hermes 发送前把 U+00A0、U+1680、U+180E、U+2000–200A、U+202F、U+205F、U+3000 全部换成 ASCII 空格，并删除 U+200B、U+2060、U+2063、U+FEFF（`gateway/platforms/whatsapp_common.py`） |
| 终端 | 等宽，按单元格计宽 | 使用 `monospace` 布局，只用 ASCII 空格 |

### 一行由什么组成

```
周期 ␠ 进度条(8 个盲文字符) ␠ 百分比(补足 3 位)% ␠ · ␠ 距重置
```

数字和字母用数学等宽字符（`𝟶–𝟿`、`𝚑 𝚍 𝚖`），进度条用盲文点阵 `⣀⣄⣤⣦⣶⣷⣿`。它们在各端字体中宽度一致，所以只有补位和表头间距需要选择字符。

### 补位：盲文空白 U+2800

周期或百分比的位数不足时，每缺一位补一个盲文空白 U+2800（终端布局补 ASCII 空格）。原因：

- 它和进度条来自同一字体，在所有测过的字体里都是 11.62pt（17pt 字号），数学等宽数字是 10.20pt，每缺一位只偏差约 1.4pt。
- 它不是 Unicode 空白字符，任何聊天适配器都不会改写或删除它，WhatsApp 也不例外。
- 终端里 `wcwidth` 为 1，和一个数字同宽。

**已接受的代价：** Hermes Mac 应用所用的字体把盲文的未凸起点画成浅色圆点，所以 U+2800 在那里看起来像一个空的进度条格，表头「剩余额度」和「距重置」之间会出现一串浅点。v2.0.1 到 v2.5.6 因此禁用了 U+2800。2026-12-18 在 iPhone、Mac、Windows、Telegram 和 WhatsApp 上逐一对比后，维护者决定接受这一代价，因为其他方案都至少在一个显示端错位。

### 表头间距

表头的间距与数据行逐项对应：每个分隔空格对应一个不换行空格 U+00A0，每个进度条格对应一个 U+2800。比例字体中 U+00A0 与 ASCII 空格同宽，所以 WhatsApp 把它换成普通空格后宽度不变。

- 中文：`剩余额度` + 4 个 U+00A0 + 8 个 U+2800 + `距重置`
- 英文：`Remaining` + 2 个 U+00A0 + 8 个 U+2800 + `Resets in`（标签更长，少两个空格）
- 周期列超过 2 位时，每多一位再加一个 U+2800。

**剩余误差：** 英文表头与时间列的偏差在 2pt 以内；中文表头在所有显示端都比时间列偏左 3–5pt。要完全对齐，需要一个在各端都是 1em、又不会被 WhatsApp 改写的字符，只有可见的全角字符符合，例如把表头改成「剩余额度：」（偏差约 1pt）。这会改动文案，所以暂未采用。

### 否决过的方案

以下宽度均为 17pt 字号下用 CoreText 测得的值。

| 方案 | 否决原因 |
|---|---|
| U+2007 数字空格补位（第一版） | iPhone、Mac、Windows、Telegram 都对齐，但 WhatsApp 会把它换成窄的 ASCII 空格，100% 行错位；在 PingFang 中只有 4.72pt，在 Helvetica / Arial 中为 9.45pt |
| U+3000 全角空格、U+2005 等组合的表头（第一版） | 同样会被 WhatsApp 换成 ASCII 空格，表头左移约 62pt；终端里 U+3000 占 2 格 |
| 每缺一位补 2 个 U+00A0（v2.5.6） | 比例字体中合适，但等宽卡片里 U+00A0 是 10.51pt，两个就太宽，iPhone 上错位 |
| U+180E 蒙古文元音分隔符 | 不是零宽，CoreText 画成 6.61pt，且会被 WhatsApp 改写 |
| U+3164、U+FFA0、U+115F 韩文填充符 | 宽度为 0，补不出空位 |
| U+1D159 等音乐符号空白 | 18.7pt，太宽，且各字体差异大 |
| 按显示端切换布局 | 拿不到可靠的显示端信息（见上文） |

### 如何验证

- `Tests/test_core.py` 的 `LayoutTests` 用 CoreText 在系统字体、Helvetica Neue、Arial、等宽系统字体、Menlo 中测量各行时间列的起点，并模拟 WhatsApp 的替换规则，要求数据行偏差小于 3pt、表头偏差小于 5pt，并打印每种字体的实际偏差。
- `Tests/test_runtime.py`、`Tests/test_core.py` 检查表头的字符组成，以及聊天输出中没有连续的 ASCII 空格。
- 想在真实客户端上核对，就截图后对比时间列和「距重置」的横坐标；用 SF Mono 测得的数值与 iPhone 截图吻合（预测 228px，实测 230px）。

修改补位或表头字符时，请同时更新本文、上述测试和 `report.py` 中的注释。

## English

This note explains which characters the `chat` layout uses for padding and why the alternatives were rejected. Read it before you change `_gauge_row` or `quota_heading` in `agent_quota/report.py`.

### Surfaces

`chat` is the default layout when output is not a terminal. Hermes exec quick commands get no platform information, and plugin commands see `local` for the desktop, iPhone and terminal alike, so one layout has to work everywhere:

| Surface | Font | Notes |
|---|---|---|
| Command card in the Hermes iPhone, Mac and Windows apps | Monospace (SF Mono / JetBrains Mono) | CJK is drawn 1em wide, not two cells |
| Telegram, Claude desktop app | Proportional (SF Pro and similar) | An ASCII space is narrow (about 4.3pt at 17pt) |
| WhatsApp through Hermes | Proportional | Before sending, Hermes turns U+00A0, U+1680, U+180E, U+2000–200A, U+202F, U+205F and U+3000 into ASCII spaces and drops U+200B, U+2060, U+2063 and U+FEFF (`gateway/platforms/whatsapp_common.py`) |
| Terminal | Monospace, cell based | Uses the `monospace` layout with ASCII spaces only |

A row is `period ␠ bar (8 braille cells) ␠ percent (padded to 3 digits)% ␠ · ␠ reset`. Digits and letters use mathematical monospace characters and the bar uses braille, which have the same width in every font, so only padding and the header gap need a choice.

### Padding: braille blank U+2800

Each missing digit in the period or percent becomes one U+2800 (an ASCII space in the terminal layout). It comes from the same font as the bar, measures 11.62pt at 17pt in every font tested against 10.20pt for a digit (about 1.4pt drift per missing digit), is not Unicode whitespace so no chat adapter rewrites it, and has `wcwidth` 1.

**Accepted trade-off:** the Hermes Mac app's font draws unraised braille dots as faint circles, so U+2800 looks like an empty bar cell and a row of faint dots appears between the two header labels. Versions 2.0.1 to 2.5.6 avoided U+2800 for this reason. On 2026-12-18 the maintainer compared the iPhone, Mac, Windows, Telegram and WhatsApp output and accepted it, because every alternative misaligned on at least one surface.

### Header gap

The gap mirrors a row: one U+00A0 per separator and one U+2800 per bar cell. In proportional fonts U+00A0 is as wide as an ASCII space, so the WhatsApp rewrite keeps the width.

- Chinese: `剩余额度` + 4 × U+00A0 + 8 × U+2800 + `距重置`
- English: `Remaining` + 2 × U+00A0 + 8 × U+2800 + `Resets in` (the label is longer)
- One more U+2800 for each period cell beyond two.

**Residual drift:** within 2pt for English; the Chinese header sits 3–5pt left of the reset column on every surface. Exact alignment needs a character that is 1em everywhere and survives the WhatsApp rewrite; only visible full-width characters qualify, for example the heading 「剩余额度：」 (about 1pt). That changes the wording, so it is not used yet.

### Rejected alternatives (CoreText widths at 17pt)

| Option | Why not |
|---|---|
| U+2007 figure space as padding (first attempt) | Aligned on iPhone, Mac, Windows and Telegram, but WhatsApp turns it into a narrow ASCII space; only 4.72pt in PingFang and 9.45pt in Helvetica and Arial |
| Header built from U+3000, U+2005 and similar (first attempt) | Also rewritten for WhatsApp, which moved the header about 62pt left; U+3000 is two terminal cells |
| Two U+00A0 per missing digit (v2.5.6) | Fine in proportional fonts, but U+00A0 is 10.51pt in the monospace card, so two are too wide on the iPhone |
| U+180E Mongolian vowel separator | Not zero width (6.61pt) and rewritten for WhatsApp |
| U+3164, U+FFA0, U+115F Hangul fillers | Zero width |
| U+1D159 and other musical-symbol blanks | 18.7pt and inconsistent across fonts |
| A layout per surface | No reliable surface information (see above) |

### Verification

- `LayoutTests` in `Tests/test_core.py` measures the reset column with CoreText in the system font, Helvetica Neue, Arial, the monospaced system font and Menlo, also after the WhatsApp rewrite. Rows must stay within 3pt and the header within 5pt; the test prints the drift per font.
- `Tests/test_runtime.py` and `Tests/test_core.py` check the header characters and that chat output has no double ASCII spaces.
- To check a real client, compare the x position of the reset column in a screenshot. SF Mono measurements matched an iPhone screenshot (228px predicted, 230px observed).

When you change the padding or header characters, update this note, these tests and the comments in `report.py` together.
