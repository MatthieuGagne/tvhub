# Deploy backend to Cloud Run

Run these commands in **Cloud Shell** in the browser (no local Docker or gcloud).
Create a GCP project with billing enabled and a budget alert at $1 first; send
only the project ID.

## One-time setup

```bash
PROJECT=<id>; REGION=northamerica-northeast1
gcloud config set project $PROJECT
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com secretmanager.googleapis.com iamcredentials.googleapis.com
# Each secret: paste the value at the (silent) prompt, then Enter. Never echo it.
# printf strips the newline: the backend compares tokens byte for byte.
secret() { read -rsp "$1: " v; echo; printf '%s' "$v" | gcloud secrets create "$1" --data-file=-; unset v; }
secret turso-token
secret deepseek-key
secret tmdb-key
secret youtube-key
openssl rand -hex 32 | tr -d '\n' | tee /dev/stderr | gcloud secrets create app-token --data-file=-   # note it for the phone
PN=$(gcloud projects describe $PROJECT --format='value(projectNumber)')
for s in turso-token deepseek-key tmdb-key app-token youtube-key; do
  gcloud secrets add-iam-policy-binding $s --member=serviceAccount:$PN-compute@developer.gserviceaccount.com --role=roles/secretmanager.secretAccessor
done
```

The secrets map to environment variables: `turso-token` → `TURSO_AUTH_TOKEN`,
`deepseek-key` → `DEEPSEEK_API_KEY`, `tmdb-key` → `TMDB_API_KEY`,
`app-token` → `TVHUB_API_TOKEN`, `youtube-key` → `YOUTUBE_API_KEY`.

## First deploy from source

```bash
git clone https://github.com/MatthieuGagne/tvhub && cd tvhub && git checkout feat/issue-55-android-app
gcloud run deploy tvhub --source . --region $REGION --allow-unauthenticated \
  --min-instances 0 --cpu 1 --memory 1Gi --cpu-throttling \
  --set-secrets TURSO_AUTH_TOKEN=turso-token:latest,DEEPSEEK_API_KEY=deepseek-key:latest,TMDB_API_KEY=tmdb-key:latest,TVHUB_API_TOKEN=app-token:latest,YOUTUBE_API_KEY=youtube-key:latest
```

`--allow-unauthenticated` is correct here: the app token, not IAM, guards `/api/*`.

Service URL: https://tvhub-452280614389.northamerica-northeast1.run.app

## Workload Identity Federation for GitHub

```bash
gcloud iam service-accounts create gh-deploy
SA=gh-deploy@$PROJECT.iam.gserviceaccount.com
for r in run.admin cloudbuild.builds.editor artifactregistry.admin storage.admin iam.serviceAccountUser serviceusage.serviceUsageConsumer; do
  gcloud projects add-iam-policy-binding $PROJECT --member=serviceAccount:$SA --role=roles/$r
done
gcloud iam workload-identity-pools create github --location=global
gcloud iam workload-identity-pools providers create-oidc github --location=global --workload-identity-pool=github \
  --issuer-uri=https://token.actions.githubusercontent.com \
  --attribute-mapping=google.subject=assertion.sub,attribute.repository=assertion.repository \
  --attribute-condition="assertion.repository=='MatthieuGagne/tvhub'"
gcloud iam service-accounts add-iam-policy-binding $SA --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/$PN/locations/global/workloadIdentityPools/github/attribute.repository/MatthieuGagne/tvhub"
```

Set these GitHub repository **variables**:

- `GCP_PROJECT`: the project ID.
- `GCP_WIF_PROVIDER`: `projects/$PN/locations/global/workloadIdentityPools/github/providers/github`.
- `GCP_SA`: `gh-deploy@$PROJECT.iam.gserviceaccount.com`.

## Cloud Run free tier

Request-based billing (this service's `--cpu-throttling` config), per billing
account, renewed monthly (Tier 1 / `us-central1` active pricing):

- Requests: 2 million per month
- CPU: 180,000 vCPU-seconds per month
- RAM: 360,000 GiB-seconds per month

Source: https://cloud.google.com/run/pricing

## Storage cleanup

Every `--source` deploy stores a container image in Artifact Registry and a
source archive in Cloud Storage. Keep only the last 2 images (each carries numpy, scipy, onnxruntime and the embedding model) and drop source
archives after 7 days, so storage stays inside the free tier:

```bash
gcloud artifacts repositories set-cleanup-policies cloud-run-source-deploy \
  --location $REGION --policy deploy/artifact-cleanup.json --no-dry-run
gcloud storage buckets update gs://run-sources-$PROJECT-$REGION \
  --lifecycle-file=deploy/source-lifecycle.json
```

Google runs cleanup policies in the background, up to a day after a deploy.

## Weekly recommendation model (`tvhub-model`)

The deploy workflow keeps the Cloud Run Job `tvhub-model` on the service's image; it runs
`tvhub reco build` (MovieLens crowd neighbours + content embeddings, written to Turso as a new active
version; a failed run keeps the previous one). Schedule it once (Mondays 04:00 Montreal):

```bash
PN=$(gcloud projects describe $PROJECT --format='value(projectNumber)')
gcloud services enable cloudscheduler.googleapis.com
gcloud run jobs add-iam-policy-binding tvhub-model --region $REGION \
  --member=serviceAccount:$PN-compute@developer.gserviceaccount.com --role=roles/run.invoker
gcloud scheduler jobs create http tvhub-model-weekly --location $REGION \
  --schedule "0 4 * * 1" --time-zone America/Toronto \
  --uri "https://run.googleapis.com/v2/projects/$PROJECT/locations/$REGION/jobs/tvhub-model:run" \
  --http-method POST --oauth-service-account-email $PN-compute@developer.gserviceaccount.com
```

Run it by hand with `gcloud run jobs execute tvhub-model --region $REGION --wait`.
The first run fetches TMDB details for ~17k films (22 min locally, 0 throttled); later runs fetch only new
films (8 min locally for the second run; films TMDB has deleted or left without an overview are
re-asked every 30 days), well inside the Cloud Run Jobs free tier at 2 vCPU / 8 GiB;
Cloud Scheduler's first 3 jobs are free.
