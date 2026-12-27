# Licensing and distribution boundaries

The [MIT license](LICENSE) covers FrameFlow's own editor, HTTP clients, tests, documentation and packaging scripts. This tree contains no renderer implementation, renderer patch, tokenizer files, model weights, redistributable runtime or installer. Using a service or fetching a file does not grant permission to redistribute it.

## Running from source

- Install [Python](https://docs.python.org/3/license.html), [aiohttp](https://github.com/aio-libs/aiohttp/blob/master/LICENSE.txt), [Requests](https://github.com/psf/requests/blob/main/LICENSE) and [Pillow](https://github.com/python-pillow/Pillow/blob/main/LICENSE) under their respective terms. The browser tests also use Playwright and a separately installed Chromium. Review licenses for the actual versions and transitive dependencies you install.
- The editor uses external FFmpeg and ffprobe commands. The vision, video and optional image servers are separate processes accessed over HTTP. Connect only services that you are authorized to use. The optional Qwen bridge needs a separate compatible ComfyUI service.
- The weight manifest contains filenames, upstream locations, sizes and checksums. Before fetching or using any model, review the terms for the exact checkpoint, base model, encoder, codecs and LoRA. The [Comfy-Org set](https://huggingface.co/Comfy-Org/MiniMax-H3) and [Singularity checkpoint](https://huggingface.co/WarmBloodAban/Minimax-h3_Singularity) have separate provenance. A repository license tag alone cannot establish rights to a base model.
- The [MiniMax H3 agreement](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE) has territorial limits including the EU, UK, South Korea and US. Check sections I–V and Exhibit A, including restrictions on outputs, commercial terms, downstream notices, safeguards and reporting, before using H3 or offering access. Obtain separate permission where needed. The source editor supplies no H3 service or access credentials.

## Before distributing a bundled build

The build recipes describe private integration work. Binary redistribution is unresolved. Keep installers private pending a review of the precise build and the distributor's eligibility.

| Component | Check before release |
| --- | --- |
| [Tela 0.4.27](https://github.com/sfumato-ai/tela/releases/tag/v0.4.27) and the separate Motion Context modification | The [Sfumato Source-Available Community License](https://github.com/sfumato-ai/tela/blob/694a37177a438eb73c9f37e80482044a69e4a517/LICENSE) covers the original and modified renderer. Check eligibility or obtain a commercial license. Keep its full license and copyright notices, identify modifications clearly and preserve downstream terms. The unmodified build lacks the required motion extension. |
| Qwen tokenizer | The [pinned manifest](https://github.com/sfumato-ai/tela/blob/694a37177a438eb73c9f37e80482044a69e4a517/native/assets/qwen2-tokenizer/MANIFEST.json) traces three files to a ComfyUI snapshot. Confirm each file's origin, license and required notices. A matching checksum only verifies bytes. |
| FFmpeg | Windows pins a GPL shared build from [FFmpeg-Builds](https://github.com/FFmpeg-Builds/FFmpeg-Builds). Preserve the applicable license, corresponding source including dependencies, modifications, configuration and build scripts for the exact binaries. A link to a rolling build is insufficient. Linux uses system tools. Separately check any [FFmpeg libraries linked into Tela](https://github.com/sfumato-ai/tela/blob/694a37177a438eb73c9f37e80482044a69e4a517/native/third_party/ffmpeg_gazer/UPSTREAM) for LGPL source and relinking requirements. See [FFmpeg licensing](https://ffmpeg.org/legal.html). |
| Other runtimes | Check the [CUDA redistributables](https://docs.nvidia.com/cuda/archive/12.8.1/eula/index.html), [Visual C++ runtime](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files), CUTLASS, JSON library, Python distribution, wheels and native dependencies. Verify the actual payload against the redistribution lists and include all licenses and notices on both platforms. |

Retain an inventory with versions and hashes and test the final installer in a clean environment. Verify that no personal media, profiles, credentials, models or unrelated files enter the archive. A passing source test or a successful build does not clear an installer for publication.
