FROM python:3.13-slim-trixie
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip uninstall --yes wheel setuptools pip \
    && rm -rf /usr/local/lib/python3.13/ensurepip
COPY app ./app
USER 65532:65532
CMD ["python", "-m", "app.main"]
