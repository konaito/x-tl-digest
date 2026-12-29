#!/bin/sh
# launchd に登録し直す。plist を変えたときもこれを実行する。
# 登録するジョブは2本ある。
#   送信の回:     launchd/x-tl-digest.plist          ラベルは $LABEL
#   取得だけの回: launchd/x-tl-digest-collect.plist  ラベルは $LABEL-collect
# plist の __LABEL__ を $LABEL に、__ROOT__ をこのスクリプトの置き場所に、__HOME__ をホームディレクトリに置き換えて登録する。
# $LABEL の既定は local.x-tl-digest で、環境変数 LABEL で変えられる。
#
# --laptop: 持ち歩く Mac で取得だけをして、送信の回を別の台で動かすときの登録。config.toml の [state] が要る。
#   取得だけの回は launchd/x-tl-digest-laptop-collect.plist を登録し、手元の送信の回は外す。
set -eu
MODE=default
case "${1:-}" in
  "") ;;
  --laptop) MODE=laptop ;;
  *) echo "使い方: sh install-launchd.sh [--laptop]" >&2; exit 2 ;;
esac
LABEL="${LABEL:-local.x-tl-digest}"
ROOT="$(cd "$(dirname "$0")" && pwd)"
DOMAIN="gui/$(id -u)"
if [ "$MODE" = laptop ] && ! grep -Eq '^[[:space:]]*\[state\]' "$ROOT/config.toml" 2>/dev/null; then
  echo "--laptop には config.toml の [state] が要る。何も変えていない" >&2
  exit 1
fi
mkdir -p "$ROOT/logs"

install_job() {
  src="$ROOT/launchd/$1.plist"
  label="$2"
  dst="$HOME/Library/LaunchAgents/$label.plist"
  launchctl bootout "$DOMAIN/$label" 2>/dev/null || true
  sed -e "s#__LABEL__#$LABEL#g" -e "s#__ROOT__#$ROOT#g" -e "s#__HOME__#$HOME#g" "$src" > "$dst"
  plutil -lint "$dst"
  launchctl bootstrap "$DOMAIN" "$dst"
}

if [ "$MODE" = laptop ]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
  install_job x-tl-digest-laptop-collect "$LABEL-collect"
  set -- "$LABEL-collect"
else
  install_job x-tl-digest "$LABEL"
  install_job x-tl-digest-collect "$LABEL-collect"
  set -- "$LABEL" "$LABEL-collect"
fi

# 登録できたかを表示する。どれかが見つからなくても、残りは表示してから失敗で終わる。
status=0
for label in "$@"; do
  echo "== $label"
  launchctl print "$DOMAIN/$label" | grep -E 'state|path =' || {
    echo "登録を確かめられない: $label" >&2
    status=1
  }
done
exit "$status"
