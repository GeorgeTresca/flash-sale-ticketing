#!/bin/sh
set -eu

package_dir=/tmp/ticket-qr-package
archive=/tmp/ticket-qr-lambda.zip
rm -rf "$package_dir"
mkdir -p "$package_dir"
python3 -m pip install --no-cache-dir --target "$package_dir" 'qrcode>=7.4,<9'
cp /opt/lambda-src/handler.py "$package_dir/handler.py"
python3 - "$package_dir" "$archive" <<'PY'
import os
import sys
import zipfile

source, archive = sys.argv[1:]
with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
    for root, _, files in os.walk(source):
        for filename in files:
            path = os.path.join(root, filename)
            bundle.write(path, os.path.relpath(path, source))
PY

QR_SIGNING_SECRET=${QR_SIGNING_SECRET:-local-dev-signing-key}
if awslocal lambda get-function --function-name generate-ticket-qr >/dev/null 2>&1; then
    awslocal lambda update-function-configuration \
        --function-name generate-ticket-qr \
        --environment "Variables={QR_SIGNING_SECRET=$QR_SIGNING_SECRET}" >/dev/null
    awslocal lambda update-function-code \
        --function-name generate-ticket-qr \
        --zip-file "fileb://$archive"
else
    awslocal lambda create-function \
        --function-name generate-ticket-qr \
        --runtime python3.12 \
        --handler handler.handler \
        --role arn:aws:iam::000000000000:role/lambda-role \
        --environment "Variables={QR_SIGNING_SECRET=$QR_SIGNING_SECRET}" \
        --zip-file "fileb://$archive"
fi