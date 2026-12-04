#!/usr/bin/env bash
# 在 instabox 盒子（默认 ib）上跑单测 + release 构建，然后把 APK 拉回本地。
# 用法: tools/instabox-build.sh [额外的 gradle 参数，例如 --offline]
# 详见 INSTABOX.md。
set -euo pipefail

BOX=${INSTABOX_BOX:-ib}
DEST=/data/workspace/agentping
SDK=/data/android-sdk
APK_REL=app/build/outputs/apk/release/app-release.apk

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"

BRANCH=$(git rev-parse --abbrev-ref HEAD)
if [ "$BRANCH" = "HEAD" ]; then
  echo "当前是 detached HEAD，先切到分支再同步" >&2
  exit 1
fi

TMPD=$(mktemp -d)
trap 'rm -rf "$TMPD"' EXIT

echo "== 同步 git 历史（含删除/改名）"
git bundle create "$TMPD/sync.bundle" "refs/heads/$BRANCH" >/dev/null
instabox cp "$TMPD/sync.bundle" "$BOX:/tmp/agentping-sync.bundle" >/dev/null
instabox ssh "$BOX" -- "mkdir -p $DEST && cd $DEST && { [ -d .git ] || git init -q; } && git fetch -q -f /tmp/agentping-sync.bundle 'refs/heads/$BRANCH:refs/instabox/sync' && git reset -q --hard refs/instabox/sync"

echo "== 同步未提交改动"
# 不能用 `instabox push "$BOX" . <dir>`：push 会按「本地目录名」把源目录塞成
# <dir>/<本地目录名>，本地 clone 名一变文件就落到别处、构建继续用旧代码。
# 改成自己打 tar，按工作区原样铺进 $DEST。
git ls-files -z --cached --others --exclude-standard > "$TMPD/files.z"
: > "$TMPD/existing.z"
while IFS= read -r -d '' f; do
  [ -e "$f" ] && printf '%s\0' "$f" >> "$TMPD/existing.z"
done < "$TMPD/files.z"
tar --no-xattrs --no-fflags -czf "$TMPD/src.tgz" --null -T "$TMPD/existing.z"
instabox cp "$TMPD/src.tgz" "$BOX:/tmp/agentping-src.tgz" >/dev/null
instabox ssh "$BOX" -- "cd $DEST && tar -xzf /tmp/agentping-src.tgz && rm -f /tmp/agentping-src.tgz"
# 本地删掉的 tracked 文件在盒子上也要删，否则会残留在编译里
git ls-files -z --deleted > "$TMPD/deleted.z"
if [ -s "$TMPD/deleted.z" ]; then
  instabox cp "$TMPD/deleted.z" "$BOX:/tmp/agentping-deleted.z" >/dev/null
  instabox ssh "$BOX" -- "cd $DEST && xargs -0 -r rm -f < /tmp/agentping-deleted.z; rm -f /tmp/agentping-deleted.z"
fi

echo "== 编译 + 单测"
instabox ssh "$BOX" -- "cd $DEST && ANDROID_HOME=$SDK /usr/local/bin/gradle $* :app:testDebugUnitTest assembleRelease"

echo "== 取回 APK"
mkdir -p "$(dirname "$APK_REL")"
instabox cp "$BOX:$DEST/$APK_REL" "$APK_REL" >/dev/null
ls -l "$APK_REL"
