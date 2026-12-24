#!/bin/sh
# Runs the tests, then builds the files for a GitHub release in dist/. Uploads nothing.
set -eu
cd "$(dirname "$(dirname "$(readlink -f "$0")")")"
python3 -W ignore -m unittest discover -s tests -t .
version=$(python3 -c 'import opensnek; print(opensnek.__version__)')
name=opensnek-linux-$version
mkdir -p dist
# Fixed order, owner and date: the same source always gives the same file, and nothing about the builder is in it.
tar --create --sort=name --owner=0 --group=0 --numeric-owner --mode=u+rw,go+rX,go-w --mtime="@${SOURCE_DATE_EPOCH:-1767225600}" \
    --exclude=__pycache__ --transform="s,^,$name/," \
    LICENSE README.md opensnek opensnek.sh packaging screenshot.png tests | gzip -n9 > "dist/$name.tar.gz"
cd dist
sha256sum "$name.tar.gz" > SHA256SUMS
echo "Built dist/$name.tar.gz and dist/SHA256SUMS"
