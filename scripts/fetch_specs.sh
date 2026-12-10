#!/bin/sh
# Download the public OpenAPI specs used in docs/results.md into ./specs.
# They belong to their owners and are not part of this repository.
set -e
mkdir -p specs && cd specs
D=https://raw.githubusercontent.com/APIs-guru/openapi-directory/main/APIs
curl -fsSL -o github.json https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json
curl -fsSL -o stripe.json https://raw.githubusercontent.com/stripe/openapi/master/openapi/spec3.json
curl -fsSL -o openai.yaml https://raw.githubusercontent.com/openai/openai-openapi/master/openapi.yaml
curl -fsSL -o bungie.yaml $D/bungie.net/2.18.0/openapi.yaml
curl -fsSL -o codat.yaml $D/codat.io/accounting/2.1.0/openapi.yaml
curl -fsSL -o configcat.yaml $D/configcat.com/v1/openapi.yaml
echo "specs/ ready"
