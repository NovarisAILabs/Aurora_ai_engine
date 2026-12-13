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


## Hosted GPU inference through fal

AURORA also supports remote image and video inference through fal's asynchronous queue API. This keeps model execution off the AURORA API host: AURORA submits a prompt, waits for the queued job, retrieves the generated media, validates it, and passes it into the existing artifact pipeline.

- Image provider name: `fal`; default endpoint: `fal-ai/flux-1/schnell`.
- Video provider name: `fal`; default endpoint: `fal-ai/wan/v2.7/text-to-video` (override with `AURORA_FAL_VIDEO_MODEL`), then set `AURORA_VIDEO_PROVIDER=fal`.
- Authentication: `FAL_API_KEY` (or `FAL_KEY`).
- Optional wait limits: `AURORA_FAL_IMAGE_TIMEOUT` and `AURORA_FAL_VIDEO_TIMEOUT`.
- The queue adapter validates the queue host and returned media host, checks MIME types, and enforces bounded image/video download sizes.
- fal model APIs and serverless GPU execution are usage-metered. A free account or open model weights do not imply free unlimited inference. Review the chosen endpoint's current pricing and input schema before enabling it.

The fal API is an external provider, not a hard dependency. If its key/model is absent or a request fails, image generation continues through the configured provider chain and video generation falls back to AURORA's existing local narrated-scene renderer.

Official references:
- [fal queue API](https://fal.ai/docs/documentation/model-apis/inference/queue)
- [fal open-model inference and serverless deployment](https://fal.ai/docs/documentation/serverless/open-models)


### Paid inference approval is intentionally opt-in

Hosted model calls can incur charges. AURORA requires BOTH:
1. Server environment variable `AURORA_ALLOW_PAID_INFERENCE=true`.
2. Explicit per-request `allow_paid_inference: true` on `/api/v1/create` or `/api/v1/smart-create`.

The request flag defaults to false. This approval is propagated to embedded images in documents, presentations, spreadsheets, designs, and Code/App assets. Local Diffusers and AURORA's CPU slideshow fallback do not require hosted inference approval. Keep FAL credentials in the server's secret manager; never add them to the browser or repository.


## Unified Hugging Face Inference Providers

AURORA can use Hugging Face's unified Inference Providers client for both image and video generation. The router can select a compatible upstream provider automatically and fail over between providers serving the selected model.

- Credential: `HF_TOKEN2` is preferred for routed image/video generation and should be a fine-grained token with the **Make calls to Inference Providers** permission. If it is absent, AURORA falls back to `HF_TOKEN` for backwards compatibility. Keep an existing read-only `HF_TOKEN` unchanged if other Hub operations depend on it.
- Python client: `huggingface_hub` (included in the lightweight requirements).
- Image provider: `huggingface_providers` in `AURORA_IMAGE_PROVIDERS`; default model `black-forest-labs/FLUX.1-schnell`.
- Video provider: `huggingface_providers` in `AURORA_VIDEO_PROVIDERS`; default model `Wan-AI/Wan2.2-TI2V-5B`.
- Provider routing defaults to `auto`; override with `AURORA_HF_IMAGE_PROVIDER` or `AURORA_HF_VIDEO_PROVIDER`.
- Hosted inference requires both `AURORA_ALLOW_PAID_INFERENCE=true` and request-level `allow_paid_inference: true`. Free Hugging Face accounts currently have no included monthly inference credits; review billing before enabling.
- Official docs: [Inference Providers](https://huggingface.co/docs/inference-providers/en/index), [Text to Image](https://huggingface.co/docs/inference-providers/guides/text-to-image), [Text to Video](https://huggingface.co/docs/inference-providers/en/guides/text-to-video).
