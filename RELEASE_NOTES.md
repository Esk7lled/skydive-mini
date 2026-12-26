## Skydive Mini 0.1.0 for Windows

This first packaged release brings microphone setup, voice previews, model discovery and permission controls together in a six-step wizard. Choose a local vision model for offline tasks or connect an OpenAI, Anthropic or compatible API account.

### Install

1. Download **Skydive-Mini-setup.exe** from the assets below. For a portable copy, extract **Skydive-Mini-0.1.0.zip** into a writable folder.
2. Review the MIT license and privacy notice. Choose the installation folder and the desktop and Start menu shortcuts you want.
3. Pick a language, test three seconds of microphone audio and audition installed Windows voices.
4. Scan local models, download a recommended model with its vision projector, or enter an API key. Test the model with a synthetic blue image before starting a task.
5. Choose the command and file-sharing prompts, then launch Skydive Mini. Reopen setup from Settings at any time.

### Requirements

- Windows 10 or Windows 11 x64 on a modern x64 processor. The package includes its Python runtime.
- Allow 1 GB of free space for the app and runtime. Local vision models require additional space and memory. Allow about 2 GB for Qwen3-VL 2B or 6.2 GB for 8B. At least 8 GB RAM is recommended for the smaller model and 16 GB or more for the larger model.
- A microphone for speech input, speakers and installed Windows SAPI voices for speech output. An internet connection is required for model downloads, cloud providers and GitHub updates. Direct inference and cached Whisper work offline.
- Online providers may charge for API use. The wizard uses API keys. Subscriptions to consumer chat apps do not supply credentials here.

### Privacy and updates

API credentials go to Windows Credential Manager. Remote models receive screen images and task context. File-sharing confirmations cover potentially sensitive actions, including clicks and drags. They cannot identify every upload in third-party software. Use Guide mode or dry run for a preview. Press Esc twice to stop a task.

Updates require approval and a valid Ed25519 manifest signature and SHA-256 installer hash. SHA256SUMS.txt covers both binaries and manifest files. The Windows executables do not have an Authenticode publisher certificate, so Windows may show an unknown-publisher warning.

### Verification and limitations

Tested on Windows 11 x64 with installed SAPI voices, microphone playback, LM Studio and a direct Qwen3-VL 2B vision model. Cloud account authentication and Windows 10 were not tested on the build machine. The setup screens localize navigation and primary controls. Some technical descriptions, errors, and the main launcher remain in English.

This is an independent project, unaffiliated with OpenAI or Anthropic.
