# AURORA Creation Engine SDKs

The service is an independent API provider. Use the Python or Node.js client to call the same endpoints that AURORA Personal Intelligence or another application may call.

## Python

Add `sdks/python` to your package path (or package it in your environment), then:

```python
from aurora_creation_engine import AuroraClient

with AuroraClient("https://your-engine.example", api_key="YOUR_KEY") as aurora:
    artifact = aurora.smart_create("presentation", "Create a launch deck")
    with open(artifact.filename, "wb") as output:
        output.write(artifact.content)

    job = aurora.submit_job({
        "engine_type": "video",
        "mode": "smart",
        "prompt": "Create a narrated product introduction",
    })
    result = aurora.wait_for_job(job["job_id"], timeout=900)
```

## Node.js 18+

```js
import { AuroraClient } from "./sdks/javascript/index.js";

const aurora = new AuroraClient({
  baseUrl: "https://your-engine.example",
  apiKey: process.env.AURORA_API_KEY,
});

const result = await aurora.smartCreate("document", "Prepare a project brief");
console.log(result.filename, result.mediaType);
```

Both SDKs support capabilities, providers, usage, structured creation, smart creation, asynchronous jobs, job downloads, cancellation and research search. Errors include HTTP status and request ID when supplied by the server. Keep API keys in server-side environment variables; do not put service keys in public web bundles.
