# The backend's schemas are the contract with the app

Request and response shapes are pydantic models in `src/tvhub/schemas.py`. The frontend's types in `frontend/src/lib/api.gen.ts` are generated from the backend's OpenAPI schema (`tvhub openapi`, then `npm run gen:api` in `frontend/`), and CI fails when the committed `frontend/openapi.json` or `api.gen.ts` differ from what the code generates (`.github/workflows/check.yml`). Before #210 the TypeScript types were a hand-kept copy and had drifted (#116).

## Consequences

- `openapi.json` and `api.gen.ts` are never edited by hand; a shape change starts in `schemas.py`.
- Frontend code uses the generated types as they are and does not fill in fields the backend omitted (#271).
