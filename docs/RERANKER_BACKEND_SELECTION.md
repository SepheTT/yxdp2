# BGE reranker execution location

The deployment chooses **one** reranker path at process startup. The default is
`RERANKER_BACKEND=local`, which retains the existing `FlagReranker` behavior and
does not send ranking inputs to a remote service. Use this for an isolated
hospital deployment with local model weights.

For a deployment authorized to send retrieval text to an external endpoint,
set these values in its private runtime environment (never in a tracked file):

```text
RERANKER_BACKEND=remote
RERANKER_API_BASE=https://aiapi.chocwell.com/v1
RERANKER_API_KEY=<private key>
RERANKER_MODEL_NAME=bge-reranker-v2-m3
RERANKER_REQUEST_TIMEOUT_SECONDS=15
```

The remote path posts the complete query and candidate texts to `/v1/rerank`
and accepts a ranking only when every input has exactly one finite score and a
valid original index. It does not silently fall back to local inference. A
failed or late call uses the existing unranked-candidate fallback, subject to
the request's remaining retrieval deadline. Startup checks use one synthetic
pair; remote mode skips the larger local-model warm-up batch.

`RERANKER_REQUEST_TIMEOUT_SECONDS` is an upper bound on the HTTP call, not an
extension of the retrieval deadline. Set the latter separately using the
existing request deadline configuration. Changing either deployment setting
requires restarting the Python processes that perform reranking. Both ordinary
source QA and enhanced retrieval use the selected deployment path; this is
not a per-user Chat mode setting.

The endpoint may run the same model with different tokenization, truncation or
precision. A successful API response proves protocol compatibility, not score
or answer equivalence with the local model. Compare actual read sets and
citations before treating the remote path as a quality improvement.

## Administrator UI

`/admin-settings` → **检索重排** provides local/remote selection, remote HTTPS API base,
model identifier, encrypted API key, timeout, save and explicit synthetic connection test.
Local means the application server, not the browser machine. The local model remains
provisioned by the deployment environment. Remote can point to a public or hospital HTTPS
service implementing `/rerank`; there is no automatic public fallback.

The administrator-owned `system_settings` record `retrieval_reranker_v1` overrides environment
routing for subsequent scoring attempts in API and workers. A single scoring attempt retains
its resolved configuration. Save performs no inference; the test button performs a synthetic
score and is not a Chat-quality test. Environment `RERANKER_ENABLED` remains the master switch.
Changing an endpoint requires re-entering its key. Concurrent saves use a version check and
transaction advisory lock. Persist `SETTINGS_ENCRYPTION_KEY` consistently across API/workers.
A settings read/decryption failure disables that scoring attempt and preserves retrieval fallback,
never silently restoring an old external destination. Existing total retrieval deadlines still apply.
