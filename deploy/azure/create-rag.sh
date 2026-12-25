#!/usr/bin/env bash
#
# Create what the policy search needs on Azure: a free AI Search service and an
# Azure OpenAI account with two deployments. Writes their endpoints and keys to
# an env file and prints none of them.
#
#     deploy/azure/create-rag.sh                          # into ./.env
#     ENV_FILE=deploy/.env deploy/azure/create-rag.sh     # into the production one
#
# Safe to re-run: existing resources are kept, never recreated or deleted.
#
# Cost: AI Search is on the free tier and this script refuses to use any other.
# Azure OpenAI has no standing charge; calls are paid from the student credit
# (about $0.001 per policy question). The deployments' capacities, in thousands
# of tokens a minute, are kept low so a runaway loop can't burn through it.
#
# Two regions, because no single one allowed by the student policy has both:
# UAE North has the chat-model quota but takes no new search services.
set -euo pipefail

RG=${RG:-voiceops-rag-rg}
OPENAI_LOCATION=${OPENAI_LOCATION:-uaenorth}
SEARCH_LOCATION=${SEARCH_LOCATION:-malaysiawest}
CHAT_MODEL=${CHAT_MODEL:-gpt-4.1-mini}
CHAT_VERSION=${CHAT_VERSION:-2025-04-14}
CHAT_CAPACITY=${CHAT_CAPACITY:-150}
EMBED_MODEL=text-embedding-3-small
EMBED_CAPACITY=${EMBED_CAPACITY:-50}
ENV_FILE=${ENV_FILE:-.env}

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

[ -f "$ENV_FILE" ] || { echo "no $ENV_FILE: run make setup first"; exit 1; }
SUB=$(az account show --query name -o tsv 2>/dev/null) || { echo "not logged in: run az login"; exit 1; }
case "$SUB" in
  *Student*) ;;
  *) echo "active subscription is '$SUB', expected Azure for Students."; exit 1 ;;
esac
# Both names are global. Derived from the subscription, so a re-run finds them.
SUFFIX=$(az account show --query id -o tsv | shasum -a 256 | cut -c1-6)
OPENAI=${OPENAI:-voiceops-openai-$SUFFIX}
SEARCH=${SEARCH:-voiceops-search-$SUFFIX}

say "Resource group $RG"
az group create -n "$RG" -l "$OPENAI_LOCATION" --tags project=voiceops -o none

say "AI Search $SEARCH (free tier, $SEARCH_LOCATION)"
if ! az search service show -g "$RG" -n "$SEARCH" -o none 2>/dev/null; then
  az search service create -g "$RG" -n "$SEARCH" -l "$SEARCH_LOCATION" --sku free \
    --partition-count 1 --replica-count 1 -o none
fi
SKU=$(az search service show -g "$RG" -n "$SEARCH" --query sku.name -o tsv)
[ "$SKU" = free ] || { echo "$SEARCH is on the '$SKU' tier, which costs money. Stopping."; exit 1; }

say "Azure OpenAI $OPENAI ($OPENAI_LOCATION)"
if ! az cognitiveservices account show -g "$RG" -n "$OPENAI" -o none 2>/dev/null; then
  az cognitiveservices account create -g "$RG" -n "$OPENAI" -l "$OPENAI_LOCATION" \
    --kind OpenAI --sku S0 --custom-domain "$OPENAI" --yes -o none
fi
deploy() {  # model version capacity
  az cognitiveservices account deployment show -g "$RG" -n "$OPENAI" --deployment-name "$1" -o none 2>/dev/null \
    || az cognitiveservices account deployment create -g "$RG" -n "$OPENAI" --deployment-name "$1" \
         --model-name "$1" --model-version "$2" --model-format OpenAI \
         --sku-name GlobalStandard --sku-capacity "$3" -o none
  echo "  $1 ready"
}
deploy "$EMBED_MODEL" 1 "$EMBED_CAPACITY"
deploy "$CHAT_MODEL" "$CHAT_VERSION" "$CHAT_CAPACITY"

say "Keys into $ENV_FILE"
put() {  # name value: replace the line if it is there, append it if not
  local tmp; tmp=$(mktemp)
  grep -v "^$1=" "$ENV_FILE" > "$tmp" || true
  [ -z "$(tail -c1 "$tmp")" ] || echo >> "$tmp"
  printf '%s=%s\n' "$1" "$2" >> "$tmp"
  cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"     # keeps the file's own permissions
  echo "  $1 set"
}
put AZURE_OPENAI_ENDPOINT "https://$OPENAI.openai.azure.com"
put AZURE_OPENAI_API_KEY "$(az cognitiveservices account keys list -g "$RG" -n "$OPENAI" --query key1 -o tsv)"
put AZURE_OPENAI_CHAT_DEPLOYMENT "$CHAT_MODEL"
put AZURE_OPENAI_EMBEDDING_DEPLOYMENT "$EMBED_MODEL"
put AZURE_SEARCH_ENDPOINT "https://$SEARCH.search.windows.net"
# The running service only ever reads, so it gets the query key. The admin key
# is for building the index and must not go to the server.
put AZURE_SEARCH_QUERY_KEY "$(az search query-key list -g "$RG" --service-name "$SEARCH" --query '[0].key' -o tsv)"
if [ "$ENV_FILE" = .env ]; then
  put AZURE_SEARCH_ADMIN_KEY "$(az search admin-key show -g "$RG" --service-name "$SEARCH" --query primaryKey -o tsv)"
fi
echo
