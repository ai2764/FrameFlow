# FrameFlow

FrameFlow – experimental keyframe-conditioned film editor. Windows and Linux releases.

Arrange pictures in a local browser timeline and add rough ideas as you go. A vision model plans the timeline first and writes shot directions on request. Tela renders the approved cut directly over HTTP. No ComfyUI installation is needed for the editor, the vision agent or Tela rendering.

**Windows and Linux** · [Run from source](#run-from-source) · [Editing](#edit) · [Tests](TESTING.md) · [MIT license](LICENSE)

The source distribution and editor-only preview run separately from the private offline builds. It includes neither installers nor third-party runtimes, weights, tokenizer files or the Tela modification. Review [third-party terms](THIRD_PARTY.md) before choosing a renderer, downloading models or preparing a bundle. In particular, [MiniMax H3](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE) has territorial and use restrictions.

## Run from source

Use Python 3.11 or 3.12 with FFmpeg 4.4 or newer and ffprobe on PATH. Choose a build with libx264 and AAC for film export. Activate a virtual environment and run the following from the repository root.

```sh
python -m pip install -r requirements.txt
python server.py
```

Open http://127.0.0.1:8791/ in a browser on the same machine. The service binds only to loopback. Use `python server.py --port 9090` to choose another port. Keep the service running during jobs.

### Try the timeline without a GPU

1. Start a project and import two images. Select the first tile and choose **＋ New shot**. Add the second tile to that shot.
2. Edit a keyframe's rough idea in **Asset**. In **Shot**, enter Opening, Action, Ending and Sound, then inspect **Full H3 prompt**.
3. Use **Storyboard** to play the cut. Adjust the duration and check the updated timing. You can edit and review the storyboard without entering credentials or contacting a model.

Automatic planning and prompt writing use a vision endpoint. Rendering new footage requires a compatible Tela service. For offline tests using synthetic media, see [Testing](TESTING.md).

## Connections

Click the model name to open **Connections**. Enter the OpenAI-compatible base URL including /v1, exact vision model ID and Tela server root. Under **Advanced**, change **Model response format** only if your server requires another format. Tool calls, JSON schema and JSON are different ways to return a shot plan or prompt. FrameFlow validates the fields. Use **Render shot** for a single shot or **Export film** for the whole timeline. Test connections checks model listings and Tela health. A real planning run also requires multimodal chat completions with tool calls, JSON schema or JSON output. Your selected endpoints receive images and text. Choose local services to keep them local.

For a vision server requiring a key, set both FRAMEFLOW_API_KEY and FRAMEFLOW_KEY_ORIGIN in the process environment before launch. The latter must match the full vision base URL including /v1. The browser never receives the secret. Settings live in settings.local.json. Existing FRAMEHEARTH_ variables still work. FRAMEFLOW_ takes priority. Keep the API key and key origin under the same prefix. FRAMEFLOW_CONFIG and FRAMEFLOW_HOME override the settings path and data root.

Use a running Tela H3 Ref2VA service with compatible weights, the Pika six-step profile and generated audio. FrameFlow submits ordered multipart references to /v1/videos, tracks the ticket and saves the returned MP4 locally. The output is 1280 × 704 at 24 fps. For source installs, supply your own Tela service. The 0.6.4 offline build uses upstream Tela with its H3 preset, not the MAGI-2 pipeline. For an external server use the server root URL and keep /health accessible. Test connections displays the detected version. The editor-only download still requires a separate server.

## Edit

1. Start a project with **+**. A brief in **Direction** is optional. You can start with one image and no script.
2. Drop a whole folder onto the preview or Media panel, or use **Import folder**. Nested folders are scanned for PNG, JPEG and WebP images. Voice files are imported separately. Put identity sheets in a `refs` or `references` subfolder. For example, use `01_Alex sees a balloon.png`, `02_Sam asks “Where did it go？”.png`, `refs/Alex.png` and `refs/Sam.png`. Each import sorts naturally by filename. Drag bin tiles to set the final order. Edit **Rough idea + dialogue** in **Asset**. Use one quoted line per picture with a named speaker and says, asks, shouts, yells or whispers. No durations or A/B markers needed.
3. **Plan timeline** reads every image and its description in order, estimates durations, groups one to three layouts per shot and chooses references. The project can contain more than nine pictures. In **Connections → Advanced · Planning**, set the maximum number of images per vision request from 5 to 24. The default of 9 includes up to three identity sheets and one previous boundary image. When a larger batch receives HTTP 400, 413, 422 or 500, the planner retries from the same position with a limit of 9 for this run. On long sequences the last provisional group is reconsidered with the next batch whenever at least two groups fit. Each keyframe is scheduled once. Shots start with empty prompts.
4. The model compares the first three reference sheets visually. Give each sheet a unique short name. Later sheets match their names in the rough idea. The planner looks for visible faces or recognizable heads. For silent close-ups of hands or objects, it is asked to skip face references even when the description names a character. Named speakers and pinned sheets are included automatically. Check the green **Images** track. Drag a sheet onto it to add a reference or click a reference chip to remove it. H3 accepts up to nine images per shot, including the keyframes. The **Voice** track below it shows the selected speaker in blue, a missing recording in amber and shots without dialogue in grey.
5. For an evolving story, import the next images, then click **Append**. All unused keyframes, including those removed from shots, go to the end in bin order. The agent sees the previous boundary and preserves existing shots, references, timing and prompts. **Replan all** replaces the cut after confirmation.
6. Drag a keyframe onto the left or right half of a shot to add an opening or ending layout. To connect A→B and B→C, click the cut between the shots and choose **Start 02 with the last frame of 01** for the first pair. The first image is marked **Shared**. B stays in both shots as the same image, but its action and dialogue belong to the first shot. Only the second shot needs a new prompt. The editor asks the model to describe the opening crop, scale and visible landmarks before the camera moves. Check that description against the previous ending. The image guides the new shot without motion history or a guaranteed pixel match. This applies when adjacent shots share the same bin item, so check the Shared marker after reordering. A shot still has a maximum of three images plus references within the nine-input limit. Drag clips to reorder and drag an edge to trim. Timing snaps to the H3 frame grid. Merge and split change the layout and clear its prompt after confirmation. Use Undo to revert.
7. **Write shot** directs the selected shot. **Rewrite shot** replaces its motion and sound after confirmation. The model uses the current layouts, selected sheets and short text notes from adjacent shots. Neighbours are never added as H3 inputs. **Write prompts** fills blank fields across the timeline one shot at a time, saving after each. Re-run to resume after a failure. Select any timeline shot to see its **H3 prompt** directly in the **Shot** panel. The Action tab opens first. Switch to Opening, Ending or Sound to edit those parts. Use **Full H3 prompt** to inspect the compiled request. Expand **References** to review image and voice matches, or **Shot tools** to work on the cut. Changes to ideas, camera notes or references leave your existing prompt intact. Rewrite when needed.
8. Review **H3 prompt** and use **Export film** once all prompts are complete. FrameFlow keeps the selected takes, renders missing shots in order, and assembles the film. Download the result or open `data/<project-id>/output/Film-704p.mp4`.

## Preview the cut

**Storyboard** plays the keyframes at the planned pace with shot directions and references. Use **Render shot** to generate just one clip. FrameFlow then switches to **Film**, which plays rendered clips and shows a timed keyframe marked **Pending** wherever a video is missing. Green dots mark available videos. The loop icon repeats the selected shot.

**New take** renders another version with a new seed. If there are multiple compatible versions, choose one from the Take menu. Your choice immediately becomes part of the film. The playhead stays on the same frame. Select the earlier take to switch back. Only the selected clip loads in the monitor.

If you change a shot that feeds motion into the next shot, that continuation may become pending. Render the continuation again or restore the matching take. Original media stays on disk.

**Stop after step** stops local work at a checkpoint. An already submitted GPU job can still finish. A saved ticket can be polled again on the next render. If a submission is ambiguous, check the remote history before clearing a pending ticket. Use one editor tab per project. A stale revision is rejected.

## Character sheets and motion

Use the character's look for this story. Include the hairline, full hairstyle and side profile on the same sheet. A character sheet guides facial features and hair. The layouts guide composition, lighting, costume and props.

Click **Cut** between two shots to see their keyframes and numbers. Turn on **Motion Context** to continue the movement from left to right. The boundary now reads **Motion →**. Click it again to turn off the link. Sharing a still is independent of sharing motion. Reordering clears a motion link if the preceding shot changes.

Tela 0.6.4 supports this through native `extend` with `:22:at=0:tail:no-audio`. The older patched 0.4.27 service uses `motion_context_frames=22`. Both receive the preceding rendered MP4 and reuse its last 22 pictures. The 0.6.4 profile sends `audio=generate` via `options`, since the multipart `audio` field is reserved for file uploads. Unrecognized versions retain the legacy protocol. FrameFlow checks the returned prefix, trims the corresponding picture and audio, and removes grid padding. The timeline length stays unchanged. Changing the preceding video invalidates the continuation cache. Voice WAVs on the incoming shot are incompatible with this profile. Use a shared image alone for those shots. Motion continuity does not guarantee continuous sound.

## Voice references

FrameFlow supports one spoken line and one matching voice per shot. For an exchange between Alex and Sam, put each speaker's turn in a separate shot. With the tested Tela 0.4.27 Ref2VA server, `audio=generate` uses the WAV as guidance. Listen for extra words and changes in voice before publishing.

In **Media → Voice references**, use **+ Add** or drop one or more uncompressed PCM WAVs, up to 24 MB each. Add these separately from picture folders. Use one speaker per file and name each file for that speaker, such as `Alex.wav` and `Sam.wav`. Preview the recording with ▶. Click the name to correct it. The × removes a voice from this project. As with pictures, local files remain on disk for undo.

A keyframe idea such as `Alex asks “Where are we?”` matches Alex regardless of capitalization. The Shot panel displays the matching name or **No WAV**. With a match, the H3 prompt includes `<Audio 1>` and the editor submits the WAV as the last multipart `ref` after all images. Tela generates the soundtrack. Silent shots and unmatched lines send no WAV. A shared opening does not repeat the previous speaker. The agent receives no WAVs during planning or writing. Only use recordings you have permission to send to the configured Tela service.

## Experimental image service

Disabled by default. Set `FRAMEFLOW_IMAGE_LAB=1` before starting the server to enable the optional image settings and **+ Keyframe** preview. The regular editing workflow never calls an image service.

FrameFlow calls an image endpoint with an OpenAI-style /v1/images/generations or /v1/images/edits contract. It expects b64_json, a 1280x704 canvas and repeated image[] form parts for edits. The server must support that contract without authentication. You may leave the image endpoint empty when importing stills.

For the locally tested Qwen Image 2.1 runtime, the optional adapter in qwen_bridge.py talks to a separate ComfyUI installation. The dependency applies only to this adapter. In a second terminal run

```sh
python qwen_bridge.py --backend http://127.0.0.1:8297
```

Use http://127.0.0.1:8792/v1 and model ID `qwen-image-2.1` in the image fields. This adapter uses TextEncodeQwenImage21, QwenImage21Cache, the INT8 ConvRot diffusion and Qwen3-VL weights and the BF16 VAE named in qwen_bridge.py. It defaults to 40 steps. On a dedicated single GPU, optionally append `--share-gpu http://127.0.0.1:8766` to release idle Tela weights before generating and idle image weights after completion. Avoid concurrent GPU work during the swap. Each service remains separately managed.

## Optional bundled builds

These instructions apply only if you already have an authorized private build. The recipes for [Windows](packaging/README.md) and [Linux](packaging/linux/README.md) require separately obtained components. The source checkout defaults to an external Tela service.

Connect your own OpenAI-compatible vision server for shot planning. Enter its /v1 URL and exact model ID. The installers include Tela and the tokenizer. The six rendering weights are a separate download.

In Connections, choose Bundled Tela and click Manage weights.
Choose a writable H3 models folder and click Check files. An empty folder
needs about 59 GB. For existing files, select the folder above vae, loras,
diffusion_models and text_encoders. FrameFlow checks names and sizes.
Click Download missing to get only missing H3 files from Hugging Face.
You can pause and resume in the same folder. FrameFlow verifies SHA-256
for each new download. When all six are ready, click Use folder, then
Test connections and Save. The first test may take a minute to load H3.
The H3 text encoder is separate from your vision server's planning model.

| H3 rendering file | Download size |
| --- | ---: |
| [diffusion_models/Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors](https://huggingface.co/WarmBloodAban/Minimax-h3_Singularity/blob/c3acd74387f9d63eb949b89a0ae931d359a64583/Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors) | 20.97 GB |
| [loras/pika_h3_flex_ref2va_v1_bf16.safetensors](https://huggingface.co/Comfy-Org/MiniMax-H3/blob/7361244d1a5a44bb6d1b3e72b9b2fe3d7bba968e/loras/pika_h3_flex_ref2va_v1_bf16.safetensors) | 1.96 GB |
| [text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors](https://huggingface.co/Comfy-Org/MiniMax-H3/blob/7361244d1a5a44bb6d1b3e72b9b2fe3d7bba968e/text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors) | 27.14 GB |
| [vae/minimax_h3_audio_vae_fp32.safetensors](https://huggingface.co/Comfy-Org/MiniMax-H3/blob/7361244d1a5a44bb6d1b3e72b9b2fe3d7bba968e/vae/minimax_h3_audio_vae_fp32.safetensors) | 0.61 GB |
| [vae/minimax_h3_video_vae_fp16.safetensors](https://huggingface.co/Comfy-Org/MiniMax-H3/blob/7361244d1a5a44bb6d1b3e72b9b2fe3d7bba968e/vae/minimax_h3_video_vae_fp16.safetensors) | 5.21 GB |
| [vae/minimax_h3_video_vae_int8_convrot.safetensors](https://huggingface.co/Comfy-Org/MiniMax-H3/blob/7361244d1a5a44bb6d1b3e72b9b2fe3d7bba968e/vae/minimax_h3_video_vae_int8_convrot.safetensors) | 2.81 GB |

### Linux x86_64 installer

Use `bash FrameFlow-Linux-x86_64.run` as your regular user. Run
`~/.local/opt/FrameFlow/frameflow` to open the local editor. For a custom
location, pass `--prefix /absolute/path` to the installer. Keep the terminal
open and press Ctrl+C after jobs finish. Use `--no-browser` for SSH with local
port forwarding. Projects and settings live in `$XDG_DATA_HOME/frameflow`
or `~/.local/share/frameflow`.

The Linux installer includes Python, the editor, Qwen tokenizer, Tela 0.6.4
and CUDA runtime libraries. Install FFmpeg including ffprobe with your system
package manager. A compatible NVIDIA driver is required for local H3 rendering.
Use your own OpenAI-compatible vision endpoint and model weights. Paste the
models path in Connections or install Zenity for a desktop folder picker.
The install directory contains Installation.txt. Manage weights lists the required files.

For an optional local Ansible install, keep the Linux installer, SHA256SUMS
and install.yml together. Run `ansible-playbook -i localhost, install.yml`.
Set `-e frameflow_prefix=/absolute/path` to choose another directory.

### Windows installer

Run FrameFlow-Setup.exe, choose an empty folder and click Install. Select **Open FrameFlow**. The updated build includes the editor, Python, FFmpeg, the Qwen tokenizer, CUDA libraries and Tela 0.6.4. Install a compatible NVIDIA driver separately. The updated build still needs full GPU inference validation. After installation, **Manage weights** lets you download the H3 files.

Under **Configure LLM → Connections**, enter your own OpenAI-compatible vision endpoint and exact model ID. For **H3 models folder**, select the parent of diffusion_models, text_encoders, vae and loras. See Installation.txt for the six required filenames. **Test connections** starts the bundled server on a private local port. Save the settings and render. Closing the browser leaves the service available. **Quit FrameFlow** in the tray closes the editor and its private server. Advanced settings allow an external Tela service instead.

## Development

See [Testing](TESTING.md) for offline API, FFmpeg, browser and coverage checks. Keep projects, reference media, credentials, model files and local profiles outside version control. Removing an asset from a project preserves its underlying file for undo.
