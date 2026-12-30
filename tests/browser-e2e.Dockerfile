# Separate from the emulator sandbox. Only test dependencies are in the image.
FROM alpine:3.22
RUN apk add --no-cache python3 micropython g++ nodejs chromium font-noto-cjk \
    && apk add --no-cache --virtual .install npm \
    && npm install --prefix /opt/e2e --ignore-scripts --no-audit --no-fund playwright@1.66.1 \
    && apk del .install && rm -rf /root/.npm
ENV NODE_PATH=/opt/e2e/node_modules TAB5_TEST_BROWSER=chromium \
    TAB5_CHROMIUM_PATH=/usr/bin/chromium HOME=/tmp
WORKDIR /work
USER 65534:65534
