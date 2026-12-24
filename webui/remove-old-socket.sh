#!/bin/sh
# After a crash the socket is still there, and nginx would not start because of it.
rm -f /run/webui/web.sock
