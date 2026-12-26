#!/bin/bash
# Open the node's web console from your own computer, over SSH and nothing else: no port is published.
# open-console.sh SSH_HOST NODE_ADDRESS       SSH_HOST is the Virtax host as ssh knows it; NODE_ADDRESS as "vx.py show" says
# The tunnel closes when the browser window is closed. Sign in as kubeadmin; the password is in the install folder on
# the host: ssh SSH_HOST cat okd/sno/auth/kubeadmin-password
set -eu
HOST=$1 NODE=$2 PORT=${PORT:-1088}
CHROME=${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}
ssh -N -o ExitOnForwardFailure=yes -D "127.0.0.1:$PORT" "$HOST" & TUNNEL=$!
trap 'kill $TUNNEL' EXIT
sleep 3
# A browser of its own: only it goes through the tunnel, and only it takes *.okd.test for the node. The names are mapped
# here because the host's sshd need not know them.
"$CHROME" --user-data-dir="$(mktemp -d)" --no-first-run --proxy-server="socks5://127.0.0.1:$PORT" \
    --host-resolver-rules="MAP *.okd.test $NODE" ${FLAGS:-} \
    "${URL:-https://console-openshift-console.apps.sno.okd.test}"
