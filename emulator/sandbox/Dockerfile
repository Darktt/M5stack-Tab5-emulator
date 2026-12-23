FROM alpine:3.22
RUN apk add --no-cache python3 g++ micropython
COPY M5Unified.h WebServer.h Preferences.h M5.py machine.py worker.py settings.py /opt/tab5/
WORKDIR /work
USER 65534:65534
ENTRYPOINT ["/usr/bin/python3","-I","-B","-u","/opt/tab5/worker.py"]
