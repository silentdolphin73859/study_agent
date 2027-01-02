# 第三方声明

`LICENSE` 适用于学习看板自身的 MIT 源代码。本项目使用以下第三方组件，第三方组件保留自己的许可。

| 组件 | 许可与来源 | 随源码包提供的文件 |
| --- | --- | --- |
| 个人自学教练 | MIT。[jeremylinnnnn/personal-study-coach](https://github.com/jeremylinnnnn/personal-study-coach) | 改编技能和原许可 `tools/study_console/coach_skill/LICENSE` |
| KaTeX | MIT。[KaTeX](https://github.com/KaTeX/KaTeX/blob/main/LICENSE) | 渲染器、样式和 `core/frontend/vendor_katex.LICENSE.txt` |
| KaTeX 字体 | SIL Open Font License 1.1。版权所有者与保留字体名见字体的元数据。[KaTeX 字体说明](https://github.com/KaTeX/KaTeX/issues/339) | 字体和 `core/frontend/katex_fonts/OFL.txt` |
| markdown-it | MIT。[markdown-it](https://github.com/markdown-it/markdown-it) | 渲染器和 `core/frontend/vendor_markdown_it.LICENSE.txt` |
| markdown-it-texmath | MIT。[goessner/markdown-it-texmath](https://github.com/goessner/markdown-it-texmath) | 插件和 `core/frontend/vendor_texmath.LICENSE.txt` |
| DeepSeek Harness | MIT。[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness) | SDK 安装脚本和本项目的接入代码 |
| PyMuPDF | AGPL-3.0 或 Artifex 商业许可。[官方许可说明](https://pymupdf.io/licensing) | Python 依赖清单 `requirements.txt` |
| bge-small-zh-v1.5 ONNX | [Xenova 模型卡](https://huggingface.co/Xenova/bge-small-zh-v1.5)及[原始模型](https://huggingface.co/BAAI/bge-small-zh-v1.5) | 模型下载脚本 |

Windows x64 压缩包附带 [Astral Python Build Standalone 的 CPython 3.13.18](https://github.com/astral-sh/python-build-standalone/releases/tag/20261208) 和 [Node.js 24.9.0](https://nodejs.org/en/blog/release/v24.9.0)，原发行物的许可证随各自运行时提供。运行 `install.cmd` 时另行下载应用依赖、Harness 和嵌入模型。另行制作含第三方依赖的安装包或提供托管服务时，请分别遵守适用许可，特别是 PyMuPDF 的许可和再分发条件。

## 可选的本地语音组件

用户选择「安装本地语音组件」后才从上游下载，源码及完整包均不包含这些权重或二进制库。

- SenseVoiceSmall 由 [SenseVoice 团队](https://github.com/QwenAudio/SenseVoice)提供，采用 [FunASR 模型开源许可协议 v1.1 及 SenseVoiceSmall 说明](https://github.com/QwenAudio/SenseVoice/blob/995f3f014d60436dd3f0272b1cad4daa6a46d35c/MODEL_LICENSE.md)。本项目使用 [csukuangfj 的 ONNX 量化版本](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/tree/2365baeacb507f821a0c8120fcee3d484dba7a07)。
- [Silero VAD](https://github.com/snakers4/silero-vad) 使用 MIT 许可。[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 使用 Apache-2.0 许可。
- [PyAV](https://github.com/PyAV-Org/PyAV) 使用 BSD-3-Clause 许可，音频库及其 FFmpeg 依赖适用各自的许可。请参阅所安装发行物中的声明。
