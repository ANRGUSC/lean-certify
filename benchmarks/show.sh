#!/bin/sh
# Print a result so that it can be copied from the job log: show.sh NAME FILE
echo "=====BEGIN $1====="; gzip -9 < "$2" | base64 -w 200; echo "=====END $1====="
