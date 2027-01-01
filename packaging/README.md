# FrameFlow for Windows x64

This recipe requires separately supplied, licensed inputs. Review [distribution requirements](../THIRD_PARTY.md) before sharing any build.

The per-user installer includes FrameFlow, the Tela-compatible Qwen2 tokenizer,
a private Python runtime, Python wheels, ffmpeg and ffprobe. It runs without
a package manager or a network connection. The private builds include a local Tela service. The vision
endpoint and all model weights remain external. See [the updated installation notes](Installation-064.txt) for connection,
startup and removal instructions.

## Tela 0.6.4 private update

Use Python 3.11+ with Pillow. The Windows target also requires the .NET Framework compiler on Windows. Supply the original private FrameFlow preview.1 installers
in BASE, the [official CUDA 12.8 archives](https://github.com/sfumato-ai/tela/releases/tag/v0.6.4)
in RELEASE and a fresh output directory. The offline updater checks both SHA-256 pins
before reusing the launchers and Python. It replaces the application, old patched
renderer, codecs used by Tela and tokenizer. It excludes weights and calibration files.

~~~sh
python packaging/upgrade.py windows --base BASE --release RELEASE --out OUT
python packaging/upgrade.py linux --base BASE --release RELEASE --out OUT
cd OUT
sha256sum FrameFlow-Setup.exe FrameFlow-Linux-x86_64.run install.yml > SHA256SUMS
~~~

Install to a new folder. Check both manifests and test a real H3 continuation
before release. Keep the original installers for rollback.

## Original 0.4.27 build

Use 64-bit Python 3.12 with Pillow, pip and the .NET Framework 4.8 compiler
on Windows. Pass a build directory outside the source tree. Supply the
four-file Tela tokenizer folder, including its original manifest. Set the environment variables below to your own paths for the output directory, tokenizer, patched Tela binary and matching source tree with the required native dependencies. Dependency
archives are hash checked. Keep the build cache for offline rebuilds.

~~~powershell
python -B packaging/build.py --out "$env:BUILD_DIR" --tokenizer "$env:TOKENIZER_DIR" --tela "$env:TELA_EXE" --source "$env:TELA_SOURCE"
~~~

Only files named in the application allowlist are included. The local data
directory, connection settings, external service settings and model weights stay out.
The output is an unsigned FrameFlow-Setup.exe. Preserve dependency license
notices and prepare the corresponding FFmpeg sources before public distribution.

## Test

Install in an unused folder with /NOLINKS. This also keeps settings and
projects beside the test application. Omit /S for the visible installer.
Use a free port for the smoke test. The normal launcher tries a free port
if the preferred one is occupied.

~~~powershell
$setup = Join-Path $env:BUILD_DIR 'FrameFlow-Setup.exe'
$target = Join-Path $env:BUILD_DIR 'Test A'
$proc = Start-Process -FilePath $setup -ArgumentList ('/S /NOLINKS /PORT=28791 /DIR="{0}"' -f $target) -PassThru -Wait -WindowStyle Hidden
if ($proc.ExitCode) { throw "Check the installation path" }
python -B packaging/verify.py "$target"
~~~

The smoke test checks all packaged hashes, runs the media tools, starts the
installed local service without opening a browser, creates a project and
exits the launcher. It refuses to use a profile containing existing projects.
Use FrameFlow.exe /EXIT to close only the instance associated with that
installation directory. Wait for active rendering jobs to complete first.