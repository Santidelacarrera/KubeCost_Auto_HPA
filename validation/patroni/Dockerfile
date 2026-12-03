FROM postgres:17@sha256:ff87138949ad9a46f32ff23bd6852b52ce024a13dffe9b4087be98292cdd3b4f
RUN apt-get update \
    && apt-get install -y --no-install-recommends patroni python3-etcd etcd-server \
    && rm -rf /var/lib/apt/lists/*
