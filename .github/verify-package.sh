#!/usr/bin/env bash
# Verify the two published platform manifests in a fresh, signed-out Docker configuration.
set -euo pipefail
image=$1
version=$2
dir=$3
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
export DOCKER_CONFIG="$scratch"
docker buildx imagetools inspect "$image:$version" --raw > "$scratch/index.json"
for arch in amd64 arm64; do
  digest=$(jq -er --arg arch "$arch" '
    [.manifests[] | select(.platform.os == "linux" and .platform.architecture == $arch)]
    | select(length == 1) | .[0].digest' "$scratch/index.json")
  [[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]]
  ref="$image@$digest"
  docker pull --platform "linux/$arch" "$ref"
  # Inspect by digest for Docker Engine versions before API 1.49.
  docker image inspect "$ref" > "$scratch/image.json"
  jq -e --arg arch "$arch" --arg version "$version" --arg source "$GITHUB_SERVER_URL/$GITHUB_REPOSITORY" '
    .[0] | .Os == "linux" and .Architecture == $arch and .Config.Labels["io.hass.version"] == $version
    and .Config.Labels["org.opencontainers.image.source"] == $source' "$scratch/image.json"
  revision=$(jq -er '.[0].Config.Labels["org.opencontainers.image.revision"]' "$scratch/image.json")
  [[ "$revision" =~ ^[a-f0-9]{40}$ ]]
  git merge-base --is-ancestor "$revision" "$GITHUB_SHA"
  # A workflow-only retry may read a completed image. Require the identical app tree.
  git diff --exit-code --quiet "$revision" "$GITHUB_SHA" -- "$dir"
  if [[ -n "${source_revision:-}" ]]; then test "$source_revision" = "$revision"; fi
  source_revision="$revision"
  echo "Verified anonymous download $image:$version linux/$arch $digest built from $revision"
done
