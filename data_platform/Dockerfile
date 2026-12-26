FROM prefecthq/prefect@sha256:cb6874b745d3c61b0bcfd6a1d65c6bf7bd1427aaceea203625ce5923ce8a61f8
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt && python -m pip check
COPY *.py data_platform/
COPY datasets data_platform/datasets
ENV PYTHONPATH=/app
ARG GIT_HEAD=""
ARG GIT_STATE=unknown
ARG DEPLOYMENT_ID=""
LABEL platform.deployment=$DEPLOYMENT_ID
ENV PLATFORM_DEPLOYMENT_ID=$DEPLOYMENT_ID
ENV PLATFORM_GIT_HEAD=$GIT_HEAD PLATFORM_GIT_STATE=$GIT_STATE
