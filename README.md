# softiva-meeting-translator

Linux desktop recorder with Python, GTK 4, GStreamer and local Whisper. The included engine and multilingual model work without an account or internet connection on the target computer.

## Install on Ubuntu

Run the installer as the regular desktop user from the extracted folder. It copies the app to `~/meeting-translator` and installs a launcher in Applications and a shortcut on the XDG desktop. It can be run from the installed folder to refresh both launchers. It preserves recordings and preferences. From a separate source folder it replaces the listed program files in the installation, so back up local code edits first.

```sh
./install.sh --check
./install.sh
```

The installer requests sudo only if system dependencies are missing. Add `--with-copilot` to install the official GitHub Copilot CLI for Linux x86-64 inside `.tools` in the app directory. This optional download is approximately 190 MB and is verified against the npm SHA-512 digest. Copilot's license is in `.tools/LICENSE.md`. A previously installed project-local CLI is preserved. The installer also works without network access when the runtime is installed and no download is requested.

Search Applications for **softiva-meeting-translator** or double-click its desktop icon. On desktops without support for automatic shortcut trust, right-click the icon and select **Allow Launching**. A desktop with icons disabled still has the Applications entry.

## Start

```sh
cd /home/nightmare/meeting-translator
./softiva-meeting-translator
```

1. Join a meeting in Zoom, Google Meet, Teams or another app. Obtain permission from participants. This recorder does not join the call or notify others.
2. Under **Meeting audio**, select the speakers or headphones used by the call. This captures **all sound on that output**, including alerts. Refresh the device list after plugging in a headset. Use a dedicated output to isolate meeting audio.
3. Turn **Microphone** on to include yourself. It starts off each time you launch. This input is independent of the meeting app's mute button. Use headphones to limit echo. The recording mixes both inputs into one track.
4. Choose the spoken language for better speed and accuracy, or keep automatic detection. Set **Translation** on or off. Optional AI provider settings are described below.
5. Enter a meeting title and press **Start recording**. The waveform indicates input level. The app starts recognition after a short pause or about three seconds of continuous speech. If clips queue up, it collects up to seven seconds per clip to help the providers catch up. Model processing adds to these times. The two-panel icon opens a separate compact caption window. Use the copy button to copy the transcript.
6. Toggle **Translation** during recording. Off keeps original captions and recording active, suppresses pending translations and prevents new translation requests. A request already sent cannot be recalled. Earlier translations remain visible. Switching on covers subsequent speech. When speech is already in the target language, duplicate local captions are omitted.
7. **Pause** releases the inputs. **Resume** restarts them. **Stop** finishes pending captions. Skip pending captions if necessary to finish sooner. **Open files** shows the session folder. **Recordings** opens the archive.

## Burmese meetings

Select **Burmese** as the spoken language. The standard local setup switches to **Burmese ASR** automatically. You can also explicitly choose **AI settings → Speech recognition → Burmese ASR**. This runs a dedicated Burmese model on your CPU. It does not need an account or a network connection. Selecting another spoken language returns to Whisper. Automatic language detection uses Whisper, so explicitly select Burmese for a Burmese meeting.

For original Burmese captions, turn Translation off. For translation to a different language, select a suitable multilingual text model on the Translation tab and choose a different target. Whisper's built-in English translator works directly on audio and may struggle with Burmese. Test the text model before relying on it. The Burmese recognizer joins syllables into unpunctuated Myanmar script. English names and mixed-language speech may be inaccurate.

LM Studio receives text on the Translation tab. The Custom speech provider requires a multipart WAV transcription API. If a local Custom speech server rejects the upload with HTTP 415, Softiva retries the same clip on the device and uses the local engine for the rest of that recording. The next session uses the saved preference.

The Ubuntu installer checks for ONNX Runtime 1.20+ and can install a matching Ubuntu system package. See [Burmese engine notes](engine/burmese/README.md) for the model, license and runtime details.

## Models and authentication

Open **AI settings** before recording. Configure the two tabs independently and click **Apply**.

| Provider | Speech recognition | Translation |
| --- | --- | --- |
| Burmese ASR | Dedicated offline Burmese speech recognition | Use a multilingual chat model |
| Whisper | Included multilingual Base model or another compatible local multilingual .bin file | Direct speech to English only |
| LM Studio | Use Whisper for speech | Start the server at http://127.0.0.1:1234/v1, load a chat model, then use **Load models** or enter its model ID |
| Ollama | Use Whisper for speech | Run Ollama locally at http://127.0.0.1:11434/v1 and choose an installed chat model |
| Codex (ChatGPT) | Use Whisper or another speech provider | Uses the official Codex CLI sign-in |
| GitHub Copilot | Use Whisper or another speech provider | Uses the official GitHub Copilot CLI sign-in |
| OpenAI or Groq | Uploads short audio clips | Sends transcript text |
| Custom | OpenAI-compatible audio transcription server | OpenAI-compatible chat completions server |

For translation into languages other than English, select a chat provider in the **Translation** tab. Choose the target language back in the main window. Use a model that supports your language pair. To keep everything local, choose Whisper and a local chat model. A local server may itself contact a cloud service, so check its model and settings.

**Authentication** supports no auth, Bearer tokens, X-API-Key or api-key headers for configurable endpoints. OpenAI and Groq use Bearer authentication. Keys entered in the window are shared between tabs for the same provider, base URL and authentication method. They live only in memory. Clear both fields and apply to remove a shared key, or quit. For recurring use, the built-in endpoints support OPENAI_API_KEY, GROQ_API_KEY, LM_API_TOKEN or OLLAMA_API_KEY from the launching environment when Bearer is selected. No key goes in the URL. Remote servers require HTTPS.

Use the API base path, usually ending in /v1. The app appends /models, /audio/transcriptions or /chat/completions. Model discovery is optional. If the server lacks /models, type an ID directly. Hosted providers may charge for processing. **Translation off** still sends audio if hosted speech recognition is selected. The header badge and footer show the route.

## ChatGPT and GitHub sign-in

1. Open **AI settings → Translation**. Select **Codex (ChatGPT)** or **GitHub Copilot**. Keep Whisper selected on the speech tab if you want audio processed locally.
2. If you have already signed into the corresponding CLI, you can use the existing session. Otherwise, select **Sign in** to open the official login in a terminal. Complete the provider's browser or device flow. The provider CLI manages credentials. No account password or session token needs to be entered in Softiva.
3. Leave **Model ID** blank for the client's default or enter a model identifier available to your account. **Test translation** sends only “Good morning” for Spanish translation and uses account quota. Click **Apply** and choose your target language.
4. Enable **Translation** to send caption text. Each new clip uses a separate CLI invocation. Shorter clips can use more account quota. Up to two translation requests run at once while speech recognition continues. A translation appears under its own original as soon as it returns. The compact window shows timestamps when the latest translation belongs to an earlier line. Saved files stay in speech order. Account limits, charges, model availability and network latency apply. Neither CLI receives WAV audio. Treat transcripts as remote data when using these services. Codex sessions are ephemeral. Copilot history sync is disabled for these requests, but the CLI may retain a local history and provider retention policies still apply.

Softiva looks for the command in the project’s `.tools`, the executable search path and `~/.local/bin`. It also recognizes the ChatGPT desktop client's Codex binary on this Ubuntu host. An absolute `SOFTIVA_CODEX_CLI` or `SOFTIVA_COPILOT_CLI` override takes priority. Use a current CLI. The Codex account is distinct from the OpenAI API-key option. If the terminal does not appear, run the applicable command directly, such as `/usr/lib/chatgpt/resources/codex login` or `~/meeting-translator/.tools/copilot login`.

See the [Codex non-interactive guide](https://developers.openai.com/codex/noninteractive/), [Codex sign-in guide](https://developers.openai.com/codex/auth/) and [GitHub Copilot CLI reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference).

## Account names and sign-in status

The translation sidebar shows **Signed in as** for a connected GitHub Copilot or Codex account. Click that row when idle to open **AI settings → Translation**. The app asks the official local clients for account status in the background. This check sends no meeting content and uses no model requests. The refresh button checks again. After starting sign-in, the app watches for the new account for up to two minutes. A failed check is shown separately from a signed-out account.

GitHub normally supplies an @username. Codex may supply an email address instead of a personal name. The main window shortens email addresses, and the settings view shows the full identity. Enter a **Display name on this device** and click **Apply** to use a preferred name for just that login. Clear the field and apply to restore the provider identity. A chosen name and a fingerprint of the associated login are saved in local preferences. The app does not copy the account record into preferences or include account information in transcripts.

API key providers show whether a key is available or required. A key is not a verified user identity. Use **Load models** to check an API connection or **Test translation** to check a CLI model.

## Files and troubleshooting

- Each session has a dated folder under `~/Meetings/Softiva` with `meeting.wav`, `transcript.txt` and `captions.srt`. The title is in the transcript. The files are unencrypted. Keep the folder private. Set `SOFTIVA_RECORDINGS` before launching to change its location. WAV uses 16 kHz mono PCM, about 115 MB per hour. Sessions are limited to 36 hours.
- Non-secret preferences are in `~/.config/softiva-meeting-translator/settings.json` or the corresponding XDG configuration folder.
- If there is no waveform, check the selected output, the system volume and the PipeWire PulseAudio service. If the app shows queued clips, the provider is processing slower than real time. Set the spoken language or switch to a faster model for the next meeting. Very quiet speech, overlapping voices or mid-sentence cuts can reduce accuracy. Review important passages against the audio.
- On a different Ubuntu desktop the runtime packages are python3-gi, python3-requests, gir1.2-gtk-4.0, gir1.2-gstreamer-1.0, gir1.2-gst-plugins-base-1.0, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good and gstreamer1.0-pulseaudio. Use PulseAudio or pipewire-pulse.
- The supplied Linux x86-64 executable targets this machine's CPU features, including AVX2, FMA, BMI2 and F16C. For other systems, provide a compatible whisper-cli via `SOFTIVA_WHISPER_CLI`, or run `engine/rebuild.sh` with CMake, a C++ compiler, wget and build tools. Run offline tests from the project folder with `/usr/bin/python3 -B -m unittest -v`. They use synthetic audio and simulated providers.

## Engine credits

[whisper.cpp v1.8.2](https://github.com/ggml-org/whisper.cpp/tree/v1.8.2) is compiled for CPU. The included rebuild script records the small optimization for language detection on short clips. The bundled [multilingual Whisper Base Q5_1 model](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-base-q5_1.bin) has SHA-256 `422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898`. License notices are in the engine folder.
