#!/usr/bin/env bash
set -euo pipefail

# Usage:
#   TARGET=linux ./build.sh   # Build for linux/amd64 (default)
#   TARGET=mac   ./build.sh   # Build for darwin/arm64

TARGET="${TARGET:-linux}"
REGISTRY="${REGISTRY:-agentkit-cn-beijing.cr.volces.com}"
IMAGE_NAME="${IMAGE_NAME:-arkclaw/supervisor}"
TAG="${TAG:-latest}"

case "$TARGET" in
  linux)
    PLATFORM="linux/amd64"
    DOCKERFILE="Dockerfile"
    ;;
  mac)
    PLATFORM="darwin/arm64"
    DOCKERFILE="Dockerfile.mac"
    ;;
  *)
    echo "ERROR: Unknown TARGET '$TARGET'. Use 'linux' or 'mac'."
    exit 1
    ;;
esac

FULL_TAG="${REGISTRY}/${IMAGE_NAME}:${TAG}"

echo "=== Building supervisor image ==="
echo "  TARGET:    ${TARGET}"
echo "  PLATFORM:  ${PLATFORM}"
echo "  DOCKERFILE:${DOCKERFILE}"
echo "  IMAGE:     ${FULL_TAG}"
echo ""

docker build \
  --no-cache \
  --platform "${PLATFORM}" \
  --ssh default \
  -f "${DOCKERFILE}" \
  -t "${FULL_TAG}" \
  .

echo ""
echo "=== Build complete ==="
echo "  ${FULL_TAG}"

# 本地执行 ssh-add ~/.ssh/id_rsa 复制权限
# 打包镜像 bash build.sh
# 构建标签 docker tag e9e4219dbae5 agentkit-center-test-cn-beijing.cr.volces.com/arkclaw/supervisor:v12
# 推到云端 docker push agentkit-center-test-cn-beijing.cr.volces.com/arkclaw/supervisor:v12
