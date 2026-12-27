# Testing FrameFlow

Use a fresh Python 3.11 or 3.12 environment on Windows or Linux. Install FFmpeg 4.4+ and ffprobe on PATH. The tests need libx264, AAC, libvpx-vp9 and libopus. After installing dependencies, tests use temporary projects and local servers. No API keys, personal media, live inference or model downloads are required.

```sh
python -m pip install -r requirements-dev.txt
python -m coverage run -m unittest discover -v
python -m coverage report
python -m coverage json -o coverage.json
python -m playwright install chromium --only-shell
python -m unittest discover -s browser_tests -v
```

On Linux, use `python -m playwright install --with-deps chromium --only-shell` to install missing browser libraries. The [CI workflow](.github/workflows/tests.yml) runs the Python and Chromium suites on both platforms with read-only repository permissions. It saves only coverage reports. It has no installer build, signing or release step.

## What the tests exercise

- The browser suite drives the real local editor through import, drag and drop, editing a middle keyframe, undo and redo, split and merge, boundary sharing, Motion Context and conflicting voice files. It also exercises weight management with tiny fixtures, switches between cached takes and downloads a film.
- API tests use loopback HTTP to check project revisions, plan and prompt workflows, connection failures, media access, render jobs and the optional image bridge. Model responses are scripted. The download manager uses temporary files and simulated responses.
- The render test serves synthetic clips over HTTP and uses FFmpeg to verify a 22-frame motion prefix, trim padding, assemble a 44-frame film and check cache reuse. It validates duration and streams with ffprobe.
- Packaging tests stage synthetic inputs and inspect the selected files and hashes. They do not compile or install the native runtime. GPU inference, actual installer behavior and third-party redistribution require separate checks.

## Coverage

Coverage.py 7.10.7 uses [the same configuration](.coveragerc) for both measurements. Include all production Python, including the optional image bridge and the four packaging scripts. Exclude tests, local QA files and the virtual environment. JavaScript, C# and shell code are outside this Python metric. Browser tests run separately. CI checks a minimum of 90% of executable lines and 82% of branch exits on each platform.

| Windows, Python 3.12 | Lines | Branches |
| --- | ---: | ---: |
| Original 34 tests | 1,065 / 1,935 (55.04%) | 296 / 710 (41.69%) |
| Expanded 87 tests | 1,788 / 1,956 (91.41%) | 609 / 718 (84.82%) |

For comparison, the application subset (all 11 root modules, including the image bridge) rose from 1,065/1,649 lines (64.58%) to 1,576/1,670 (94.37%) and from 296/618 branches (47.90%) to 537/626 (85.78%). The CI thresholds apply to the larger scope above.

Two Linux-specific tests are skipped on Windows. The percentages above divide covered lines by executable statements and covered branches by total branches in the JSON totals. The single percentage printed by `coverage report` combines both measures.
