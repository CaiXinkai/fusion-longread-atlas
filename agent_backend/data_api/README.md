# Fusion Atlas read-only data API

This service is the only component that opens the SQLite database. The browser,
language model and future Skill scripts call controlled HTTP resources instead
of reading database files or issuing SQL.

## Start

Set a long random internal token and bind the service only to localhost:

```bash
cd /data4/cxk/PC-FRIA_database/agent_backend
export FUSION_DATABASE=/data4/cxk/PC-FRIA_database/fusion_longread_core.sqlite
export DATA_API_TOKEN='replace-with-a-long-random-secret'
/home/cxk/fusion-agent-env/bin/python run_data_api.py
```

The default address is `http://127.0.0.1:18100`. Do not forward this port to the
browser and do not expose it through a public reverse proxy. Only the Agent
service should receive `DATA_API_TOKEN`.

Check readiness from the server:

```bash
curl -H "X-Internal-Token: $DATA_API_TOKEN" http://127.0.0.1:18100/api/ready
```

## Resources

- `GET /api/health`
- `GET /api/ready`
- `GET /api/v1/metadata`
- `GET /api/v1/fusions`
- `GET /api/v1/fusions/{gene_pair_id}`
- `GET /api/v1/breakpoints/{breakpoint_id}`
- `GET /api/v1/isoforms/{isoform_id}`
- `POST /api/v1/isoforms/compare`
- `GET /api/v1/normal-evidence/{isoform_id}`
- `GET /api/v1/research/gene-pairs/{gene_pair_id}/brief`
- `POST /api/v1/research/cell-lines/compare`
- `GET /api/v1/research/cancers/{cancer}/context`
- `GET /api/v1/graph/{entity_type}/{entity_id}`
- `GET /api/v1/annotations/coverage`
- `GET /api/v1/statistics`
- `GET /api/v1/methodology/{topic}`

All resources except the liveness check require `X-Internal-Token` when
`DATA_API_TOKEN` is configured. Collection queries have fixed maximum result
sizes. SQLite is opened with `mode=ro&immutable=1`, `PRAGMA query_only=ON`, and a
progress-handler timeout.

Gene-pair, breakpoint and isoform detail resources return sample observations
with `ffpm`, `mapped_reads` and `ffpm_type: RECONSTRUCTED_FFPM`. FFPM is computed
at query time as `sample_support_reads * 1,000,000 / mapped_reads`; it is `null`
when the denominator is unavailable and is not a gene/transcript TPM or FPKM.

`postgres.py` provides a lazy PostgreSQL connection factory that enforces
read-only transactions and timeouts. PostgreSQL resources stay disabled until
`FUSION_POSTGRES_DSN` points to the reviewed `fusion_api_ro` role and approved
views are available.

## Test

```powershell
cd agent_backend
.venv\Scripts\python.exe -m unittest data_api.test_api
```
