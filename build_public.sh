#!/usr/bin/env bash
# Builds the static frontend for hosting the UI separately from the API (hosted mode: SAGE_PUBLIC=1).
set -e; cd "$(dirname "$0")"; rm -rf dist; mkdir -p dist; cp -r static dist/static
sed -e 's#"/static/#"./static/#g' static/index.html | sed -e 's#<script src="./static/vendor/marked#<script>window.__API_BASE__ = "__PORT_8000__";</script>\n<script src="./static/vendor/marked#' > dist/index.html
echo built dist
