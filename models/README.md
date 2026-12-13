# AURORA Open Model Integrations

AURORA can use open-weight models through optional local Diffusers backends. The model repositories are separate from AURORA's source code; users must review each model's license and provide suitable compute.

## Image generation: FLUX.1-schnell

- Model: [black-forest-labs/FLUX.1-schnell](https://huggingface.co/black-forest-labs/FLUX.1-schnell)
- Upstream implementation: [black-forest-labs/flux](https://github.com/black-forest-labs/flux)
- License: Apache-2.0 for FLUX.1-schnell.
- AURORA adapter: `ImageEngine` provider `diffusers`.
- Configure: `AURORA_IMAGE_PROVIDERS=diffusers,pollinations_v2,huggingface,pollinations` and `AURORA_LOCAL_IMAGE_MODEL=black-forest-labs/FLUX.1-schnell`.
- Optional runtime packages: compatible `torch` and `diffusers` builds. These are deliberately not installed by the default lightweight requirements because they are large and hardware-specific.

## Video generation: Wan2.1 T2V 1.3B

- Model: [Wan-AI/Wan2.1-T2V-1.3B-Diffusers](https://huggingface.co/Wan-AI/Wan2.1-T2V-1.3B-Diffusers)
- Upstream implementation: [Wan-Video/Wan2.1](https://github.com/Wan-Video/Wan2.1)
- License: Apache-2.0.
- AURORA adapter: `VideoEngine` provider `wan_diffusers`.
- Configure: `AURORA_VIDEO_PROVIDER=wan_diffusers`; optionally set `AURORA_WAN_MODEL` to another compatible Wan Diffusers model ID.
- Optional runtime packages: `torch`, `diffusers`, `transformers`, and `accelerate`.
- Compute note: the upstream project reports about 8.19 GB VRAM for its 1.3B text-to-video model. The weights themselves are large (the model repository is roughly 29 GB), and model download/inference may require substantial storage, bandwidth, and GPU time.

## Hosted provider adapters

The current Pollinations API can provide image and video generation through `POLLINATIONS_API_KEY`. This is an optional hosted service, not a free open-weight runtime; usage and model prices can change. Set `AURORA_VIDEO_PROVIDER=pollinations` to opt into hosted video generation. The default video provider remains the existing local narrated-scene renderer.

Hugging Face Inference Providers can route to many models, but current free accounts do not receive included monthly inference credits. Do not describe hosted inference as guaranteed free.

## Free-first operating principle

- Prefer an already provisioned local model runtime when compatible GPU compute is available.
- Keep the lightweight local renderer as a no-hosted-inference fallback.
- Do not silently switch to a billable provider. Hosted Pollinations video is opt-in, and hosted image generation requires its configured key.
- A model's open license does not pay for GPU hosting, model downloads, storage, or bandwidth.
