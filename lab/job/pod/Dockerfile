# Build inside the cluster node so the image is stored once:  minikube image build -p agent -t triage-agent:local pod/
# (prep.sh puts requirements.txt, minus the heavy eval-only package, next to this file first).
FROM node:22-slim AS cli
RUN npm install -g @anthropic-ai/claude-code@2.1.345

FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends git curl ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=cli /usr/local/bin/node /usr/local/bin/node
COPY --from=cli /usr/local/lib/node_modules /usr/local/lib/node_modules
# the package's bin is a native executable (bin/claude.exe); DRY-RUN ITEM 2: `claude --version` must print 2.1.345
RUN ln -s /usr/local/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe /usr/local/bin/claude
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt
COPY omni_gate.py /opt/gate/omni_gate.py
USER 1000:1000
ENV HOME=/work/home PYTHONDONTWRITEBYTECODE=1
