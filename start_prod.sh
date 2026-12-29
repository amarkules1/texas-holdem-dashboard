#!/bin/bash
set -e
app="texasholdem"
docker stop "${app}" || true
docker rm "${app}" || true
docker rmi "${app}" || true
docker build -t "${app}" -f Dockerfile.prod .
docker run -d \
  --restart unless-stopped \
  -p 443:443 \
  --name="${app}" \
  -v "$PWD:/app" "${app}"
