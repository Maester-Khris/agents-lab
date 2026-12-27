# The Cloud Run job's image. Build context: the repository root (.gcloudignore lists what is sent).
# Two images from one file. `sandbox` is what a Cloud Run sandbox starts from: tools only, nothing of the program or a pack.
# The job's image, the last stage, continues from it.
FROM mirror.gcr.io/library/python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS sandbox

RUN apt-get update \
    && apt-get install -y --no-install-recommends git bubblewrap \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /pack/repo /pack/hidden

FROM sandbox

# Outside /usr: the sandbox binds /usr, so candidate code does not see the program's packages.
COPY lab/cloud/requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt
ENV PATH=/opt/venv/bin:$PATH

RUN useradd --create-home lab \
    && install -d -o lab -g lab /app/pack

# Named one by one: lab/ also holds folders that git ignores, which a local build would otherwise copy in.
COPY lab/cloud/*.py /app/lab/cloud/
COPY lab/host/*.py /app/lab/host/
COPY lab/job/wrapper/*.py /app/lab/job/wrapper/
COPY --chown=lab:lab examples/llm-chat-blocking /app/pack

# As `lab`: git refuses a repository owned by another user.
USER lab
RUN bash /app/pack/setup.sh
