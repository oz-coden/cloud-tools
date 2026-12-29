#!/usr/bin/env bash
# Run after deploying the disabled controller. Keep the old guard isolated.
set -euo pipefail
set +x
: "${PROJECT:?Runner project}" "${GUARD:?Guard project}" "${LIMIT_JPY:?Monthly gross JPY threshold}"
[[ $PROJECT != "$GUARD" && $PROJECT =~ ^[a-z][a-z0-9-]+$ && $GUARD =~ ^[a-z][a-z0-9-]+$ ]]
[[ $LIMIT_JPY =~ ^[1-9][0-9]*$ ]]
cd "$(dirname "$0")"
gc(){ gcloud "$@" --project="$GUARD" --quiet; }
controller(){ gcloud run services "$@" --project="$PROJECT" --region=us-central1; }
controller describe sarm --format=json | python3 -c '
import json,sys
env={v["name"]:v.get("value") for v in json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0]["env"]}
if env.get("ENABLED")!="false" or not env.get("MONTHLY_STARTS") or not env.get("LEDGER_BUCKET"):
    sys.exit("Disable provisioning and configure the launch ledger first")'
number=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
owner=$(gcloud projects describe "$GUARD" --format='value(projectNumber)')
[[ $number =~ ^[0-9]+$ && $owner =~ ^[0-9]+$ && $owner != "$number" ]]
account=$(gcloud billing projects describe "$PROJECT" --format='value(billingAccountName)')
[[ $account == billingAccounts/?* && $(gcloud billing projects describe "$GUARD" --format='value(billingAccountName)') == "$account" ]]
account=${account##*/}
bucket="sarm-guard-$number"
topic="sarm-cost-$number"
trigger="sarm-trigger@$GUARD.iam.gserviceaccount.com"
sa="sarm-budget@$GUARD.iam.gserviceaccount.com"
gc services enable cloudfunctions.googleapis.com run.googleapis.com cloudbuild.googleapis.com \
  eventarc.googleapis.com pubsub.googleapis.com artifactregistry.googleapis.com \
  billingbudgets.googleapis.com iam.googleapis.com storage.googleapis.com
gc iam service-accounts describe "$sa" >/dev/null 2>&1 ||
  gc iam service-accounts create sarm-budget --display-name='Runner budget notifications'
gc iam service-accounts describe "$trigger" >/dev/null 2>&1 ||
  gc iam service-accounts create sarm-trigger --display-name="Runner budget trigger"
gc storage buckets describe "gs://$bucket" >/dev/null 2>&1 ||
  gc storage buckets create "gs://$bucket" --location=us-central1 --uniform-bucket-level-access --public-access-prevention
[[ $(gc storage buckets describe "gs://$bucket" --raw --format='value(projectNumber)') == "$owner" ]]
gc storage buckets add-iam-policy-binding "gs://$bucket" --member="serviceAccount:$sa" --role=roles/storage.objectUser >/dev/null
gc storage buckets add-iam-policy-binding "gs://$bucket" \
  --member="serviceAccount:sarm-control@$PROJECT.iam.gserviceaccount.com" --role=roles/storage.objectViewer >/dev/null
gc pubsub topics describe "$topic" >/dev/null 2>&1 || gc pubsub topics create "$topic"
gc pubsub topics add-iam-policy-binding "$topic" \
  --member=serviceAccount:billing-budget-alert@system.gserviceaccount.com --role=roles/pubsub.publisher >/dev/null
full="projects/$GUARD/topics/$topic"
name="Runner-$number"
budgets(){ gc billing budgets "$@" --billing-account="$account"; }
id=$(budgets list --filter="displayName=$name" --format='value(name)')
if [[ -z $id ]]; then
  id=$(budgets create --display-name="$name" --budget-amount="${LIMIT_JPY}JPY" \
    --filter-projects="projects/$number" --credit-types-treatment=exclude-all-credits \
    --notifications-rule-pubsub-topic="$full" --threshold-rule=percent=0.8 \
    --threshold-rule=percent=1.0 --format='value(name)')
fi
[[ $id != *$'\n'* && $id == "billingAccounts/$account/budgets/"* ]]
id=${id##*/}
budgets describe "$id" --format=json | python3 -c '
import json,sys
b=json.load(sys.stdin)
f=b["budgetFilter"]
m=b["amount"]["specifiedAmount"]
if (f.get("projects")!=["projects/"+sys.argv[1]] or f.get("calendarPeriod","MONTH")!="MONTH"
    or set(f)-{"projects","creditTypesTreatment","calendarPeriod"}
    or f.get("creditTypesTreatment")!="EXCLUDE_ALL_CREDITS"
    or b["notificationsRule"]["pubsubTopic"]!=sys.argv[2]
    or m["currencyCode"]!="JPY" or str(m["units"])!=sys.argv[3] or m.get("nanos",0)):
    sys.exit("Budget scope mismatch. Inspect existing budget.")' "$number" "$full" "$LIMIT_JPY"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp guard/main.py guard/requirements.txt "$tmp/"
gc functions deploy "sarm-budget-$number" --gen2 --region=us-central1 --runtime=python312 \
  --source="$tmp" --entry-point=receive --trigger-topic="$topic" --service-account="$sa" \
  --max-instances=1 --trigger-service-account="$trigger" --retry \
  --set-env-vars="ACCOUNT=$account,BUDGET_ID=$id,GUARD_BUCKET=$bucket,LIMIT_JPY=$LIMIT_JPY"
gc run services add-iam-policy-binding "sarm-budget-$number" --region=us-central1 \
  --member="serviceAccount:$trigger" --role=roles/run.invoker >/dev/null
controller update sarm --update-env-vars="GUARD_BUCKET=$bucket,BUDGET_ID=$id,ENABLED=false"
echo "Provisioning disabled. Wait for a real notification under gs://$bucket/$id/"
