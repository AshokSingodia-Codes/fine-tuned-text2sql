#!/usr/bin/env bash
set -e

echo "Downloading Spider dataset..."
mkdir -p data/raw
python -m t2s.data.download
